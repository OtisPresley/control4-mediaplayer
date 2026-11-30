import logging
from datetime import timedelta

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
)
from homeassistant.const import STATE_OFF, STATE_ON

try:
    from homeassistant.helpers.device_registry import DeviceInfo
except ImportError:
    from homeassistant.helpers.entity import DeviceInfo
try:
    from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
except ImportError:
    from homeassistant.helpers.restore_state import RestoreEntity

    class ExtraStoredData:  # type: ignore[no-redef]
        """Fallback for test environments without ExtraStoredData."""

from .const import DOMAIN, get_entity_name, get_unique_id
from .control4Amp import control4AmpChannel
from .manager import zone_state

_LOGGER = logging.getLogger(__name__)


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
    manager = hass.data[DOMAIN][config_entry.entry_id]["manager"]
    
    entity = C4MediaPlayer(host, port, channel, name, config_entry, manager)
    hass.data[DOMAIN][config_entry.entry_id]["media_player"] = entity
    async_add_entities([entity], update_before_add=True)

class C4MediaPlayer(MediaPlayerEntity, RestoreEntity):
    _attr_should_poll = True
    _attr_supported_features = (
        MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.VOLUME_STEP |
        MediaPlayerEntityFeature.TURN_ON | MediaPlayerEntityFeature.TURN_OFF |
        MediaPlayerEntityFeature.SELECT_SOURCE | MediaPlayerEntityFeature.VOLUME_MUTE
    )

    def __init__(self, host, port, channel, zone_custom_name, config_entry, manager):
        self._amp = control4AmpChannel(manager, channel)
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
        
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"v27_{host}_main_amp")},
            name=amp_label,
            manufacturer="Control4",
            model="Matrix Amplifier",
        )
        
        raw_sources = config_entry.data.get("source_list", "")
        self._source_list = [s.strip() for s in raw_sources.split("\n") if s.strip()]

    @property
    def state(self): return self._state
    @property
    def volume_level(self): return self._volume
    @property
    def is_volume_muted(self): return self._muted
    @property
    def source_list(self): return self._source_list
    @property
    def source(self): return self._source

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

    async def async_turn_on(self):
        # 1. Calculate and cap the play volume
        on_vol_percent = self._config_entry.data.get("on_volume", 50)
        self._volume = on_vol_percent / 100.0
        max_vol = self.max_volume
        if self._volume > max_vol:
            self._volume = max_vol

        # 2. Pre-load the correct play volume into the amp BEFORE waking it from
        #    power save. This ensures the register is already at the right level
        #    the instant the amp resumes routing, preventing any volume blast.
        await self._amp.async_set_volume(self._volume)

        # 3. Wake the system out of power save (amp now resumes at the correct volume)
        await self._amp._manager.async_set_power_save(False)

        # 4. Route the input to start playing
        if self._source in self._source_list:
            idx = self._source_list.index(self._source) + 1
        else:
            idx = 1
        self._amp._source = idx
        await self._amp.async_set_source(idx)

        self._state = STATE_ON
        if self._volume > 0 and self._muted and self._amp._volume_mute_fallback:
            self._muted = False
        self.async_write_ha_state()

    async def async_turn_off(self):
        await self._amp.async_turn_off()
        self._state = STATE_OFF
        self.async_write_ha_state()

    async def async_set_volume_level(self, volume):
        max_vol = self.max_volume
        if volume > max_vol:
            volume = max_vol
        await self._amp.async_set_volume(volume)
        self._volume = volume
        if volume > 0 and self._muted and self._amp._volume_mute_fallback:
            self._muted = False
        self.async_write_ha_state()

    async def async_mute_volume(self, mute):
        await self._amp.async_mute_volume(mute)
        self._muted = mute
        self.async_write_ha_state()

    async def async_select_source(self, source):
        if source in self._source_list:
            idx = self._source_list.index(source) + 1
            await self._amp.async_set_source(idx)
            self._source = source
            self.async_write_ha_state()

    async def async_update(self):
        """Read the zone back from the amp. An amp that does not answer
        leaves the last known state as it was."""
        manager = self._amp._manager
        live = zone_state(await manager.async_status(), self._channel, self._source_list)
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
                self._state = last_state.state
            if restored_volume is not None:
                self._volume = restored_volume
                self._amp._volume = restored_volume
            if restored_muted is not None:
                self._muted = restored_muted
            if restored_source:
                self._source = restored_source
                if self._source in self._source_list:
                    self._amp._source = self._source_list.index(self._source) + 1
        else:
            # Initial live poll ran before async_added_to_hass (update_before_add=True):
            # 1. If the zone was off during the initial poll, preserve the last selected source.
            if self._source is None and restored_source:
                self._source = restored_source
                if self._source in self._source_list:
                    self._amp._source = self._source_list.index(self._source) + 1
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