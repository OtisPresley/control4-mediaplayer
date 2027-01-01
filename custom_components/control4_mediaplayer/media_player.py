import logging
from datetime import timedelta

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
)
from homeassistant.const import STATE_OFF, STATE_ON

try:
    from homeassistant.components.media_player import MediaPlayerDeviceClass
except ImportError:
    MediaPlayerDeviceClass = None  # type: ignore[assignment]

try:
    from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
except ImportError:
    CONNECTION_NETWORK_MAC = "mac"
    try:
        from homeassistant.helpers.device_registry import DeviceInfo
    except ImportError:
        from homeassistant.helpers.entity import DeviceInfo

try:
    from homeassistant.core import callback
except ImportError:
    def callback(func):  # type: ignore[misc]
        return func

try:
    from homeassistant.helpers.event import async_track_state_change_event
except ImportError:
    async_track_state_change_event = None  # type: ignore[assignment]

try:
    from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
except ImportError:
    from homeassistant.helpers.restore_state import RestoreEntity

    class ExtraStoredData:  # type: ignore[no-redef]
        """Fallback for test environments without ExtraStoredData."""

from .const import (
    CONF_AMP_TYPE,
    CONF_AUTO_NAME_LINKED_INPUTS,
    CONF_ENABLE_PUSH_EVENTS,
    CONF_FORWARD_LINKED_TRANSPORT,
    CONF_MARK_UNAVAILABLE,
    DEFAULT_AMP_TYPE,
    DOMAIN,
    OFFLINE_FAILURE_THRESHOLD,
    get_entity_name,
    get_unique_id,
    parse_input_links,
)
from .control4Amp import AmpChannel
from .manager import (
    CONTROL4_VOLUME_MAX_BYTE_DEFAULT,
    decode_control4_volume,
    is_control4_reply_code,
    zone_state,
)

_LOGGER = logging.getLogger(__name__)

_LINKED_PLAYBACK_STATES = frozenset({"playing", "paused", "buffering", "idle"})
_BASE_FEATURES = (
    MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_STEP
    | MediaPlayerEntityFeature.TURN_ON
    | MediaPlayerEntityFeature.TURN_OFF
    | MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.VOLUME_MUTE
)


def build_device_info(
    host: str,
    amp_label: str,
    detected: dict | None = None,
    manager=None,
) -> DeviceInfo:
    """Build DeviceInfo preserving v27 identifiers/name while dynamically setting manufacturer/model/fw/MAC."""
    mgr_mfr = getattr(manager, "manufacturer", None)
    manufacturer = (detected or {}).get("manufacturer") or (mgr_mfr if isinstance(mgr_mfr, str) else "Control4")
    mgr_model = getattr(manager, "default_model", None)
    model = (detected or {}).get("model") or (mgr_model if isinstance(mgr_model, str) else "Matrix Amplifier")

    kwargs: dict = {
        "identifiers": {(DOMAIN, f"v27_{host}_main_amp")},
        "name": amp_label,
        "manufacturer": manufacturer,
        "model": model,
    }
    if detected and detected.get("sw_version"):
        kwargs["sw_version"] = detected["sw_version"]
    if detected and detected.get("mac"):
        kwargs["connections"] = {(CONNECTION_NETWORK_MAC, detected["mac"])}
    return DeviceInfo(**kwargs)


class C4ExtraStoredData(ExtraStoredData):
    """Extra stored data for C4MediaPlayer to persist mute, volume, and source even when OFF."""

    def __init__(
        self,
        volume_level: float | None,
        is_volume_muted: bool,
        source: str | None,
        volume_mute_fallback: bool = False,
    ) -> None:
        self.volume_level = volume_level
        self.is_volume_muted = is_volume_muted
        self.source = source
        self.volume_mute_fallback = volume_mute_fallback

    def as_dict(self) -> dict:
        return {
            "volume_level": self.volume_level,
            "is_volume_muted": self.is_volume_muted,
            "source": self.source,
            "volume_mute_fallback": self.volume_mute_fallback,
        }

    @classmethod
    def from_dict(cls, restored: dict) -> "C4ExtraStoredData | None":
        if not isinstance(restored, dict):
            return None
        return cls(
            volume_level=restored.get("volume_level"),
            is_volume_muted=bool(restored.get("is_volume_muted", False)),
            source=restored.get("source"),
            volume_mute_fallback=bool(restored.get("volume_mute_fallback", False)),
        )


# The amp is read back this often (one read per chassis, shared by its zones):
# a zone changed by Control4, a keypad or a power cut shows within this time.
SCAN_INTERVAL = timedelta(seconds=15)


async def async_setup_entry(hass, config_entry, async_add_entities):
    host = config_entry.data.get("host")
    port = config_entry.data.get("port")
    channel = config_entry.data.get("channel")
    name = config_entry.data.get("zone_custom_name")

    # Retrieve the manager initialized in __init__.py
    entry_store = hass.data[DOMAIN][config_entry.entry_id]
    manager = entry_store["manager"]
    detected = entry_store.get("device_info")

    entity = C4MediaPlayer(host, port, channel, name, config_entry, manager, detected_info=detected)
    entry_store["media_player"] = entity
    async_add_entities([entity], update_before_add=True)


class C4MediaPlayer(MediaPlayerEntity, RestoreEntity):
    _attr_should_poll = True
    _attr_supported_features = _BASE_FEATURES
    if MediaPlayerDeviceClass is not None:
        _attr_device_class = MediaPlayerDeviceClass.SPEAKER

    def __init__(self, host, port, channel, zone_custom_name, config_entry, manager, detected_info=None):
        self._amp = AmpChannel(manager, channel)
        self._host, self._port, self._channel = host, port, channel
        self._config_entry = config_entry

        amp_label = config_entry.data.get("name", "Matrix Amp")

        self._state, self._volume, self._muted, self._source = STATE_OFF, 0.5, False, None
        self._has_live_state = False

        self._attr_has_entity_name = False

        self._attr_name = get_entity_name(config_entry.data.get("zone_custom_name", zone_custom_name))
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"

        # Maintaining the v27_ prefix as explicitly requested by the user
        self._attr_unique_id = get_unique_id(host, channel)

        self._attr_device_info = build_device_info(host, amp_label, detected_info, manager)

        raw_sources = config_entry.data.get("source_list", "")
        self._base_source_list = [s.strip() for s in raw_sources.split("\n") if s.strip()]
        self._source_list = list(self._base_source_list)

        self._input_links: dict[int, str] = parse_input_links(config_entry.data)
        self._auto_name_linked = bool(config_entry.data.get(CONF_AUTO_NAME_LINKED_INPUTS, False))
        self._forward_transport = bool(config_entry.data.get(CONF_FORWARD_LINKED_TRANSPORT, False))
        self._mark_unavailable = bool(config_entry.data.get(CONF_MARK_UNAVAILABLE, False))
        self._enable_push = bool(config_entry.data.get(CONF_ENABLE_PUSH_EVENTS, False))

        self._link_unsub = None
        self._tracked_link_entity: str | None = None
        self._push_cb = None

    def _volume_max_byte(self) -> int:
        val = getattr(self._amp._manager, "volume_max_byte", CONTROL4_VOLUME_MAX_BYTE_DEFAULT)
        return val if isinstance(val, int) and not isinstance(val, bool) else CONTROL4_VOLUME_MAX_BYTE_DEFAULT

    # ── Linked input media player helpers ────────────────────────────────────

    def _get_ha_state(self, entity_id: str | None):
        if not entity_id or not getattr(self, "hass", None):
            return None
        states = getattr(self.hass, "states", None)
        if states is None:
            return None
        st = states.get(entity_id)
        if st is None or not isinstance(getattr(st, "state", None), str):
            return None
        return st

    def _effective_source_list(self) -> list[str]:
        if not self._auto_name_linked or not self._input_links:
            return self._base_source_list
        max_len = max(len(self._base_source_list), max(self._input_links.keys(), default=0))
        out: list[str] = []
        for idx in range(1, max_len + 1):
            base = self._base_source_list[idx - 1] if idx <= len(self._base_source_list) else f"Input {idx}"
            linked_id = self._input_links.get(idx)
            if linked_id:
                st = self._get_ha_state(linked_id)
                friendly = st.attributes.get("friendly_name") if st else None
                if isinstance(friendly, str) and friendly.strip():
                    out.append(friendly.strip())
                    continue
            out.append(base)
        return out

    def _active_input_index(self) -> int | None:
        if self._state != STATE_ON:
            return None
        if self._source:
            eff = self._effective_source_list()
            if self._source in eff:
                return eff.index(self._source) + 1
            if self._source in self._base_source_list:
                return self._base_source_list.index(self._source) + 1
        if self._amp._source:
            return int(self._amp._source)
        return None

    def _current_linked_entity_id(self) -> str | None:
        if not self._input_links:
            return None
        idx = self._active_input_index()
        if idx is None:
            return None
        return self._input_links.get(idx)

    def _linked_state(self):
        return self._get_ha_state(self._current_linked_entity_id())

    def _linked_attr(self, key: str):
        st = self._linked_state()
        return st.attributes.get(key) if st else None

    def _update_link_subscription(self) -> None:
        if async_track_state_change_event is None or not getattr(self, "hass", None):
            return
        wanted: set[str] = set()
        if self._auto_name_linked:
            wanted.update(self._input_links.values())
        else:
            cur = self._current_linked_entity_id()
            if cur:
                wanted.add(cur)

        wanted_key = ",".join(sorted(wanted)) if wanted else None
        if wanted_key == self._tracked_link_entity:
            return
        if self._link_unsub is not None:
            self._link_unsub()
            self._link_unsub = None
        self._tracked_link_entity = wanted_key
        if wanted:
            self._link_unsub = async_track_state_change_event(
                self.hass,
                sorted(wanted),
                self._handle_linked_state_change,
            )

    @callback
    def _handle_linked_state_change(self, _event) -> None:
        if getattr(self, "entity_id", None):
            self.async_write_ha_state()

    @callback
    def _handle_push_frame(self, parsed: dict) -> None:
        """Apply an unsolicited `0t` frame (`c4.amp.*` or `c4.asw.*`) targeting this zone immediately."""
        if parsed.get("zone") != int(self._channel):
            return
        cmd = parsed.get("command") or ""
        vals = parsed.get("values") or []
        changed = False
        if cmd.endswith(".out") and vals:
            inp = vals[0]
            self._has_live_state = True
            self._state = STATE_ON if inp != 0 else STATE_OFF
            if inp != 0:
                self._amp._source = inp
                eff = self._effective_source_list()
                self._source = eff[inp - 1] if inp <= len(eff) else f"Input {inp}"
            changed = True
        elif cmd.endswith(".chvol") and vals:
            vol = decode_control4_volume(vals[0], self._volume_max_byte())
            if not (self._muted and vol == 0.0 and self._amp._volume_mute_fallback):
                self._volume = vol
                self._amp._volume = vol
                changed = True
        elif cmd.endswith(".mute") and vals:
            self._muted = vals[0] == 1
            changed = True
        if changed:
            self._update_link_subscription()
            if getattr(self, "entity_id", None):
                self.async_write_ha_state()

    # ── Core MediaPlayerEntity properties ────────────────────────────────────

    @property
    def available(self) -> bool:
        if not self._mark_unavailable:
            return True
        is_offline = getattr(self._amp._manager, "is_offline", None)
        if callable(is_offline):
            return not bool(is_offline(OFFLINE_FAILURE_THRESHOLD))
        return True

    @property
    def supported_features(self):
        features = _BASE_FEATURES
        if self._current_linked_entity_id():
            features |= getattr(MediaPlayerEntityFeature, "SEEK", 0)
            if self._forward_transport:
                for flag in ("PLAY", "PAUSE", "STOP", "NEXT_TRACK", "PREVIOUS_TRACK"):
                    features |= getattr(MediaPlayerEntityFeature, flag, 0)
        return features

    @property
    def state(self):
        if self._state == STATE_ON:
            linked = self._linked_state()
            if linked and linked.state in _LINKED_PLAYBACK_STATES:
                return linked.state
        return self._state

    @property
    def volume_level(self):
        return self._volume

    @property
    def is_volume_muted(self):
        return self._muted

    @property
    def source_list(self):
        return self._effective_source_list()

    @property
    def source(self):
        if self._auto_name_linked and self._input_links:
            idx = self._active_input_index()
            eff = self._effective_source_list()
            if idx and idx <= len(eff):
                return eff[idx - 1]
        return self._source

    @property
    def media_title(self):
        return self._linked_attr("media_title")

    @property
    def media_artist(self):
        return self._linked_attr("media_artist")

    @property
    def media_album_name(self):
        return self._linked_attr("media_album_name")

    @property
    def media_position(self):
        return self._linked_attr("media_position")

    @property
    def media_position_updated_at(self):
        return self._linked_attr("media_position_updated_at")

    @property
    def media_duration(self):
        return self._linked_attr("media_duration")

    @property
    def media_content_id(self):
        return self._linked_attr("media_content_id")

    @property
    def media_content_type(self):
        return self._linked_attr("media_content_type")

    @property
    def entity_picture(self):
        return self._linked_attr("entity_picture")

    @property
    def extra_state_attributes(self):
        attrs: dict = {
            "channel": self._channel,
            "host": self._host,
            "port": self._port,
            "amp_type": self._config_entry.data.get(CONF_AMP_TYPE, DEFAULT_AMP_TYPE),
        }
        linked = self._current_linked_entity_id()
        if linked:
            attrs["linked_input_entity_id"] = linked
        if self._input_links:
            eff = self._effective_source_list()
            linked_map: dict[str, str] = {}
            for idx, ent_id in self._input_links.items():
                src_name = eff[idx - 1] if 1 <= idx <= len(eff) else f"Input {idx}"
                linked_map[src_name] = ent_id
            if linked_map:
                attrs["linked_inputs"] = linked_map
        return attrs

    @property
    def extra_restore_state_data(self) -> C4ExtraStoredData:
        """Return extra state data to be restored across HA restarts (even when zone is OFF)."""
        return C4ExtraStoredData(
            volume_level=self._volume,
            is_volume_muted=self._muted,
            source=self._source,
            volume_mute_fallback=self._amp._volume_mute_fallback,
        )

    @property
    def max_volume(self) -> float:
        """Return the current maximum volume level as a float (0.0 to 1.0)."""
        max_vol_entity = self.hass.data[DOMAIN][self._config_entry.entry_id].get("max_volume_entity")
        if max_vol_entity and max_vol_entity.native_value is not None:
            return float(max_vol_entity.native_value) / 100.0
        return 1.0

    # ── Commands ─────────────────────────────────────────────────────────────

    def _resolve_source_index(self, source: str) -> int | None:
        eff = self._effective_source_list()
        if source in eff:
            return eff.index(source) + 1
        if source in self._base_source_list:
            return self._base_source_list.index(source) + 1
        return None

    async def async_turn_on(self):
        # 1. Calculate and cap the play volume
        on_vol_percent = self._config_entry.data.get("on_volume", 50)
        self._volume = on_vol_percent / 100.0
        max_vol = self.max_volume
        if self._volume > max_vol:
            self._volume = max_vol

        # 2. Resolve target physical input and run hardware-appropriate turn-on sequence
        #    (Control4 preloads chvol -> wakes psave -> routes out;
        #     Matrix Switch sets chvol -> routes asw.out;
        #     Episode wakes powerstatus:1 -> routes outputsource1 -> unmutes -> sets outputvol)
        idx = self._resolve_source_index(self._source) if self._source else None
        if idx is None:
            idx = 1
        self._amp._source = idx
        await self._amp.async_turn_on(volume=self._volume)

        self._state = STATE_ON
        supports_fallback = getattr(self._amp._manager, "supports_volume_mute_fallback", True)
        if supports_fallback is False:
            # Episode turn-on explicitly sends set_muteoutput: "0"
            self._muted = False
        elif self._volume > 0 and self._muted and self._amp._volume_mute_fallback:
            self._muted = False
        self._update_link_subscription()
        self.async_write_ha_state()

    async def async_turn_on_with_source(self, input_entity_id: str) -> None:
        """Turn on this zone and route it to the input linked to `input_entity_id`."""
        target_idx = None
        for idx, ent_id in self._input_links.items():
            if ent_id == input_entity_id:
                target_idx = idx
                break
        if target_idx is None:
            raise ValueError(f"No input is linked to {input_entity_id} on {self.entity_id}")
        eff = self._effective_source_list()
        self._source = eff[target_idx - 1] if target_idx <= len(eff) else f"Input {target_idx}"
        self._amp._source = target_idx
        await self.async_turn_on()

    async def async_turn_off(self):
        await self._amp.async_turn_off()
        self._state = STATE_OFF
        self._update_link_subscription()
        self.async_write_ha_state()

    async def async_set_volume_level(self, volume):
        max_vol = self.max_volume
        if volume > max_vol:
            volume = max_vol
        res = await self._amp.async_set_volume(volume)
        if is_control4_reply_code(res, "v01"):
            self._amp._volume = self._volume
            self.async_write_ha_state()
            return
        self._volume = volume
        if volume > 0 and self._muted and self._amp._volume_mute_fallback:
            self._muted = False
        self.async_write_ha_state()

    async def async_mute_volume(self, mute):
        await self._amp.async_mute_volume(mute)
        self._muted = mute
        self.async_write_ha_state()

    async def async_select_source(self, source):
        idx = self._resolve_source_index(source)
        if idx is not None:
            await self._amp.async_set_source(idx)
            self._source = source
            self._update_link_subscription()
            self.async_write_ha_state()

    async def _forward_linked_service(self, service: str, extra_data: dict | None = None) -> None:
        linked = self._current_linked_entity_id()
        if not linked or not getattr(self, "hass", None):
            return
        data = {"entity_id": linked}
        if extra_data:
            data.update(extra_data)
        await self.hass.services.async_call("media_player", service, data, blocking=True)

    async def async_media_seek(self, position: float) -> None:
        await self._forward_linked_service("media_seek", {"seek_position": position})

    async def async_media_play(self) -> None:
        if self._forward_transport:
            await self._forward_linked_service("media_play")

    async def async_media_pause(self) -> None:
        if self._forward_transport:
            await self._forward_linked_service("media_pause")

    async def async_media_stop(self) -> None:
        if self._forward_transport:
            await self._forward_linked_service("media_stop")

    async def async_media_next_track(self) -> None:
        if self._forward_transport:
            await self._forward_linked_service("media_next_track")

    async def async_media_previous_track(self) -> None:
        if self._forward_transport:
            await self._forward_linked_service("media_previous_track")

    # ── Polling & Lifecycle ──────────────────────────────────────────────────

    async def async_update(self):
        """Read the zone back from the amp. An amp that does not answer
        leaves the last known state as it was."""
        manager = self._amp._manager
        eff = self._effective_source_list()
        live = zone_state(
            await manager.async_status(),
            self._channel,
            eff,
            volume_max_byte=self._volume_max_byte(),
        )
        if live is None:
            return
        self._has_live_state = True
        self._state = STATE_ON if live["on"] else STATE_OFF
        if live["on"] and live["source_index"]:
            self._amp._source = live["source_index"]
            self._source = (
                live["source"]
                if live["source"] is not None
                else f"Input {live['source_index']}"
            )
        self._update_link_subscription()
        # Amps that do not support native c4.amp.mute fall back to setting hardware
        # volume to 0x9b (0.0) while keeping amut=0. Preserve software mute and
        # pre-mute volume when the hardware reports volume 0.0 and unmuted.
        if self._muted and live.get("volume") == 0.0 and not live.get("muted"):
            return
        if live["volume"] is not None:
            self._volume = live["volume"]
            self._amp._volume = live["volume"]
        if live["muted"] is not None:
            # When a zone is OFF, some amps reset amut to 0; preserve the saved
            # mute state across polls while the zone remains off.
            if not live["on"] and self._muted and not live["muted"]:
                return
            self._muted = live["muted"]

    async def async_added_to_hass(self):
        """Restore state on startup."""
        await super().async_added_to_hass()

        last_state = await self.async_get_last_state()
        extra_fn = getattr(self, "async_get_last_extra_data", None)
        last_extra = await extra_fn() if extra_fn else None
        extra_dict = last_extra.as_dict() if last_extra else {}

        if "volume_mute_fallback" in extra_dict:
            self._amp._volume_mute_fallback = bool(extra_dict["volume_mute_fallback"])

        restored_muted = None
        if "is_volume_muted" in extra_dict and extra_dict["is_volume_muted"] is not None:
            restored_muted = bool(extra_dict["is_volume_muted"])
        elif last_state:
            if "is_volume_muted" in last_state.attributes:
                restored_muted = bool(last_state.attributes["is_volume_muted"])
            elif "muted" in last_state.attributes:
                restored_muted = bool(last_state.attributes["muted"])

        restored_volume = None
        if extra_dict.get("volume_level") is not None:
            restored_volume = float(extra_dict["volume_level"])
        elif last_state and "volume_level" in last_state.attributes:
            restored_volume = float(last_state.attributes["volume_level"])

        restored_source = extra_dict.get("source")
        if restored_source is None and last_state and "source" in last_state.attributes:
            restored_source = last_state.attributes["source"]

        if not self._has_live_state:
            if last_state:
                self._state = STATE_ON if last_state.state in _LINKED_PLAYBACK_STATES else last_state.state
            if restored_volume is not None:
                self._volume = restored_volume
                self._amp._volume = restored_volume
            if restored_muted is not None:
                self._muted = restored_muted
            if restored_source:
                self._source = restored_source
                idx = self._resolve_source_index(self._source)
                if idx is not None:
                    self._amp._source = idx
        else:
            # Initial live poll ran before async_added_to_hass (update_before_add=True):
            # 1. If the zone was off during the initial poll, preserve the last selected source.
            if self._source is None and restored_source:
                self._source = restored_source
                idx = self._resolve_source_index(self._source)
                if idx is not None:
                    self._amp._source = idx
            # 2. If the zone was muted via volume-fallback (hardware reports volume 0.0 and amut=0),
            #    restore the muted flag and pre-mute volume so mute state survives HA restarts.
            if restored_muted and not self._muted and self._volume == 0.0:
                self._muted = True
                self._amp._volume_mute_fallback = True
                if restored_volume is not None and restored_volume > 0.0:
                    self._volume = restored_volume
                    self._amp._volume = restored_volume
            elif not self._state == STATE_ON and restored_muted is not None:
                # When the zone is OFF, some amps reset amut to 0; preserve the saved mute state
                self._muted = restored_muted

        # Software cap the restored volume on load (completely silent/passive)
        max_vol = self.max_volume
        if self._volume > max_vol:
            self._volume = max_vol
            self._amp._volume = max_vol

        self._update_link_subscription()

        supports_push = getattr(self._amp._manager, "supports_push_events", True)
        if (
            self._enable_push
            and supports_push is not False
            and hasattr(self._amp._manager, "get_or_create_push_listener")
        ):
            listener = self._amp._manager.get_or_create_push_listener()
            self._push_cb = self._handle_push_frame
            listener.add_callback(self._push_cb)

    async def async_will_remove_from_hass(self):
        """Clean up state listeners and push callbacks."""
        if self._link_unsub is not None:
            self._link_unsub()
            self._link_unsub = None
        if self._push_cb is not None and hasattr(self._amp._manager, "get_or_create_push_listener"):
            listener = self._amp._manager.get_or_create_push_listener()
            listener.remove_callback(self._push_cb)
            self._push_cb = None
        if hasattr(super(), "async_will_remove_from_hass"):
            await super().async_will_remove_from_hass()
