import logging
from datetime import timedelta

from homeassistant.components.select import SelectEntity
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity

from .const import (
    AMP_TYPE_EPISODE_AMP,
    BASS_SHELF_INDICES,
    CONF_AMP_TYPE,
    CONF_ENABLE_DSP_PRESET,
    CONF_ENABLE_OUTPUT_MODE,
    CONF_ENABLE_PARAMETRIC_EQ,
    CONTROL4_EQ_PRESET_CUSTOM,
    CONTROL4_PEQ_PRESETS,
    CONTROL4_TONE_PRESETS,
    DEFAULT_BASS_SHELF_INDEX,
    DEFAULT_TREBLE_SHELF_INDEX,
    DOMAIN,
    EPISODE_DSP_PRESET_BY_LABEL,
    EPISODE_DSP_PRESETS,
    OUTPUT_MODE_OPTIONS,
    PEQ_FREQUENCIES,
    TREBLE_SHELF_INDICES,
    get_entity_name,
    get_unique_id,
)
from .media_player import build_device_info

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=60)

_LABEL_TO_MODE = {label: key for key, label in OUTPUT_MODE_OPTIONS.items()}


def _supports(manager, flag: str, default: bool = True) -> bool:
    val = getattr(manager, flag, default)
    return val if isinstance(val, bool) else default


def _cleanup_select_uids(hass, uids: list[str]) -> None:
    from homeassistant.helpers import entity_registry as er

    ent_reg = er.async_get(hass)
    for uid in uids:
        entity_id = ent_reg.async_get_entity_id("select", DOMAIN, uid)
        if entity_id:
            ent_reg.async_remove(entity_id)


async def async_setup_entry(hass, config_entry, async_add_entities):
    host = config_entry.data.get("host")
    channel = config_entry.data.get("channel")
    entry_store = hass.data[DOMAIN][config_entry.entry_id]
    manager = entry_store["manager"]
    detected = entry_store.get("device_info")
    amp_label = config_entry.data.get("name", "Matrix Amp")
    zone_custom_name = config_entry.data.get("zone_custom_name", f"Zone {channel}")
    device_info = build_device_info(host, amp_label, detected, manager)

    entities: list = []

    if config_entry.data.get(CONF_ENABLE_OUTPUT_MODE, False) and _supports(
        manager, "supports_output_mode", True
    ):
        entities.append(
            C4OutputModeSelect(config_entry, manager, host, channel, device_info, amp_label, zone_custom_name)
        )
    else:
        _cleanup_select_uids(hass, [get_unique_id(host, channel, "output_mode")])

    if config_entry.data.get(CONF_ENABLE_PARAMETRIC_EQ, False) and _supports(
        manager, "supports_parametric_eq", True
    ):
        entities.extend(
            [
                C4ShelfFreqSelect(
                    config_entry,
                    manager,
                    host,
                    channel,
                    device_info,
                    amp_label,
                    zone_custom_name,
                    kind="bass",
                    indices=BASS_SHELF_INDICES,
                    default_index=DEFAULT_BASS_SHELF_INDEX,
                ),
                C4ShelfFreqSelect(
                    config_entry,
                    manager,
                    host,
                    channel,
                    device_info,
                    amp_label,
                    zone_custom_name,
                    kind="treble",
                    indices=TREBLE_SHELF_INDICES,
                    default_index=DEFAULT_TREBLE_SHELF_INDEX,
                ),
            ]
        )
    else:
        _cleanup_select_uids(
            hass,
            [
                get_unique_id(host, channel, "bass_shelf_freq"),
                get_unique_id(host, channel, "treble_shelf_freq"),
            ],
        )

    is_episode = (
        config_entry.data.get(CONF_AMP_TYPE) == AMP_TYPE_EPISODE_AMP
        or getattr(manager, "supports_dsp_preset", False) is True
    )
    if is_episode and config_entry.data.get(CONF_ENABLE_DSP_PRESET, True):
        entities.append(
            EpisodeDSPPresetSelect(
                config_entry, manager, host, channel, device_info, amp_label, zone_custom_name
            )
        )
    elif (
        not is_episode
        and config_entry.data.get(CONF_ENABLE_DSP_PRESET, True)
        and (_supports(manager, "supports_parametric_eq", False) or _supports(manager, "supports_tone_eq", False))
    ):
        entities.append(
            C4EQPresetSelect(
                config_entry, manager, host, channel, device_info, amp_label, zone_custom_name
            )
        )
    else:
        _cleanup_select_uids(hass, [get_unique_id(host, channel, "dsp_preset")])

    if entities:
        async_add_entities(entities)


class C4OutputModeSelect(SelectEntity, RestoreEntity):
    """Per-zone output topology selector (Stereo / Mono Summed / Bridged Mono)."""

    _attr_has_entity_name = False
    _attr_options = list(OUTPUT_MODE_OPTIONS.values())

    def __init__(self, config_entry, manager, host, channel, device_info, amp_label, zone_custom_name):
        self._config_entry = config_entry
        self._manager = manager
        self._channel = channel
        self._has_live_state = False
        self._attr_should_poll = (
            config_entry.data.get(CONF_AMP_TYPE) == AMP_TYPE_EPISODE_AMP
            or getattr(manager, "amp_type", None) == AMP_TYPE_EPISODE_AMP
        )
        self._attr_name = get_entity_name(zone_custom_name, "Output Mode")
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"
        self._attr_unique_id = get_unique_id(host, channel, "output_mode")
        self._attr_device_info = device_info
        self._attr_current_option = OUTPUT_MODE_OPTIONS["stereo"]

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if self._has_live_state:
            return
        last_state = await self.async_get_last_state()
        if last_state and last_state.state in self._attr_options:
            self._attr_current_option = last_state.state

    async def async_update(self):
        if not self._attr_should_poll:
            return
        mode_key = await self._manager.async_get_mode(self._channel, respect_backoff=True)
        if mode_key and mode_key in OUTPUT_MODE_OPTIONS:
            self._attr_current_option = OUTPUT_MODE_OPTIONS[mode_key]
            self._has_live_state = True

    async def async_select_option(self, option: str) -> None:
        mode_key = _LABEL_TO_MODE.get(option)
        if mode_key is None:
            raise ValueError(f"Unsupported output mode: {option}")
        await self._manager.async_set_mode(self._channel, mode_key)
        self._attr_current_option = option
        self.async_write_ha_state()


class C4ShelfFreqSelect(SelectEntity, RestoreEntity):
    """Per-zone Bass or Treble shelf crossover frequency selector."""

    _attr_has_entity_name = False
    _attr_should_poll = True

    def __init__(
        self,
        config_entry,
        manager,
        host,
        channel,
        device_info,
        amp_label,
        zone_custom_name,
        *,
        kind: str,
        indices: tuple[int, ...],
        default_index: int,
    ):
        self._config_entry = config_entry
        self._manager = manager
        self._channel = channel
        self._kind = kind
        self._index_by_label = {PEQ_FREQUENCIES[i]: i for i in indices}
        self._label_by_index = {i: PEQ_FREQUENCIES[i] for i in indices}

        label_kind = "Bass" if kind == "bass" else "Treble"
        self._attr_name = get_entity_name(zone_custom_name, f"{label_kind} Shelf Frequency")
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"
        self._attr_unique_id = get_unique_id(host, channel, f"{kind}_shelf_freq")
        self._attr_device_info = device_info
        self._attr_options = list(self._index_by_label.keys())
        self._attr_current_option = self._label_by_index[default_index]

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state and last_state.state in self._index_by_label:
            self._attr_current_option = last_state.state

    async def async_update(self):
        shelves = await self._manager.async_get_shelf_freqs(self._channel, respect_backoff=True)
        idx = shelves.get("bass_freq" if self._kind == "bass" else "treble_freq")
        if idx in self._label_by_index:
            self._attr_current_option = self._label_by_index[idx]

    async def async_select_option(self, option: str) -> None:
        idx = self._index_by_label.get(option)
        if idx is None:
            raise ValueError(f"Unsupported shelf frequency: {option}")
        if self._kind == "bass":
            await self._manager.async_set_bass_freq(self._channel, idx)
        else:
            await self._manager.async_set_treble_freq(self._channel, idx)
        self._attr_current_option = option
        self.async_write_ha_state()


class EpisodeDSPPresetSelect(SelectEntity, RestoreEntity):
    """Per-zone Episode Response DSP Preset selector (Flat / Classic / Pop / Rock / Jazz)."""

    _attr_has_entity_name = False
    _attr_should_poll = True
    _attr_options = list(EPISODE_DSP_PRESETS.values())

    def __init__(self, config_entry, manager, host, channel, device_info, amp_label, zone_custom_name):
        self._config_entry = config_entry
        self._manager = manager
        self._channel = channel
        self._has_live_state = False
        self._attr_name = get_entity_name(zone_custom_name, "DSP Preset")
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"
        self._attr_unique_id = get_unique_id(host, channel, "dsp_preset")
        self._attr_device_info = device_info
        self._attr_current_option = EPISODE_DSP_PRESETS[0]

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if self._has_live_state:
            return
        last_state = await self.async_get_last_state()
        if last_state and last_state.state in self._attr_options:
            self._attr_current_option = last_state.state

    async def async_update(self):
        preset_idx = await self._manager.async_get_dsp_preset(self._channel, respect_backoff=True)
        if preset_idx in EPISODE_DSP_PRESETS:
            self._attr_current_option = EPISODE_DSP_PRESETS[preset_idx]
            self._has_live_state = True

    async def async_select_option(self, option: str) -> None:
        preset_idx = EPISODE_DSP_PRESET_BY_LABEL.get(option)
        if preset_idx is None:
            raise ValueError(f"Unsupported Episode DSP preset: {option}")
        await self._manager.async_set_dsp_preset(self._channel, preset_idx)
        self._attr_current_option = option
        self.async_write_ha_state()


class C4EQPresetExtraStoredData(ExtraStoredData):
    """Persist user's custom 5-band PEQ or Bass/Treble tone snapshot across restarts."""

    def __init__(
        self,
        custom_peq: list[list[int]] | None = None,
        custom_tone: list[int] | None = None,
    ) -> None:
        self.custom_peq = custom_peq
        self.custom_tone = custom_tone

    def as_dict(self) -> dict:
        return {
            "custom_peq": self.custom_peq,
            "custom_tone": self.custom_tone,
        }

    @classmethod
    def from_dict(cls, restored: dict) -> "C4EQPresetExtraStoredData | None":
        if not isinstance(restored, dict):
            return None
        return cls(
            custom_peq=restored.get("custom_peq"),
            custom_tone=restored.get("custom_tone"),
        )


def _match_peq_preset(bands: list[tuple[int, int, int]] | tuple[tuple[int, int, int], ...]) -> str:
    """Return matching named PEQ preset label or Custom."""
    norm = tuple((int(g), int(f), int(q)) for g, f, q in bands)
    for label, curve in CONTROL4_PEQ_PRESETS.items():
        if norm == curve:
            return label
    return CONTROL4_EQ_PRESET_CUSTOM


def _match_tone_preset(bass: int, treble: int) -> str:
    """Return matching named Bass/Treble tone preset label or Custom."""
    pair = (int(bass), int(treble))
    for label, curve in CONTROL4_TONE_PRESETS.items():
        if pair == curve:
            return label
    return CONTROL4_EQ_PRESET_CUSTOM


class C4EQPresetSelect(SelectEntity, RestoreEntity):
    """Software-mapped per-zone EQ / DSP Preset selector for Control4 Amps & Matrix Switches.

    - Control4 Matrix Amps (`supports_parametric_eq`): writes curated 5-band PEQ curves and
      matches live PEQ bands on poll.
    - Control4 Audio Matrix Switches (`supports_tone_eq` only): maps to Bass/Treble tone curves.
    - Switching away from `Custom` snapshots the user's current PEQ / tone adjustments into
      `ExtraStoredData` so switching back to `Custom` restores them without losing manual tuning.
    """

    _attr_has_entity_name = False
    _attr_options = [*CONTROL4_PEQ_PRESETS.keys(), CONTROL4_EQ_PRESET_CUSTOM]

    def __init__(self, config_entry, manager, host, channel, device_info, amp_label, zone_custom_name):
        self._config_entry = config_entry
        self._manager = manager
        self._channel = channel
        self._use_peq = _supports(manager, "supports_parametric_eq", False)
        self._attr_should_poll = self._use_peq
        self._has_live_state = False
        self._custom_peq: list[list[int]] | None = None
        self._custom_tone: list[int] | None = None
        self._attr_name = get_entity_name(zone_custom_name, "DSP Preset")
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"
        self._attr_unique_id = get_unique_id(host, channel, "dsp_preset")
        self._attr_device_info = device_info
        self._attr_current_option = "Flat"

    @property
    def extra_restore_state_data(self) -> C4EQPresetExtraStoredData:
        return C4EQPresetExtraStoredData(
            custom_peq=self._custom_peq,
            custom_tone=self._custom_tone,
        )

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_extra = await self.async_get_last_extra_data()
        if last_extra:
            restored = C4EQPresetExtraStoredData.from_dict(last_extra.as_dict())
            if restored:
                self._custom_peq = restored.custom_peq
                self._custom_tone = restored.custom_tone
        if self._has_live_state:
            return
        last_state = await self.async_get_last_state()
        if last_state and last_state.state in self._attr_options:
            self._attr_current_option = last_state.state

    async def async_update(self):
        if not self._use_peq:
            return
        bands = await self._manager.async_get_parametric_eq(self._channel, respect_backoff=True)
        if not bands or len(bands) != 5:
            return
        matched = _match_peq_preset(bands)
        if matched == CONTROL4_EQ_PRESET_CUSTOM:
            self._custom_peq = [[int(g), int(f), int(q)] for g, f, q in bands]
        self._attr_current_option = matched
        self._has_live_state = True

    async def _async_snapshot_custom(self) -> None:
        """Snapshot the user's current Custom PEQ or Tone settings before applying a named preset."""
        if self._use_peq:
            bands = await self._manager.async_get_parametric_eq(self._channel)
            if bands and len(bands) == 5 and _match_peq_preset(bands) == CONTROL4_EQ_PRESET_CUSTOM:
                self._custom_peq = [[int(g), int(f), int(q)] for g, f, q in bands]
        elif self._attr_current_option == CONTROL4_EQ_PRESET_CUSTOM and self._custom_tone is None:
            bass_val, treble_val = 0, 0
            if self.hass is not None:
                from homeassistant.helpers import entity_registry as er

                ent_reg = er.async_get(self.hass)
                host = self._config_entry.data.get("host")
                for kind in ("bass", "treble"):
                    ent_id = ent_reg.async_get_entity_id("number", DOMAIN, get_unique_id(host, self._channel, kind))
                    st = self.hass.states.get(ent_id) if ent_id else None
                    if st is not None:
                        try:
                            val = int(round(float(st.state)))
                            if kind == "bass":
                                bass_val = val
                            else:
                                treble_val = val
                        except (TypeError, ValueError):
                            pass
            self._custom_tone = [bass_val, treble_val]

    def _sync_sibling_eq_entities(
        self,
        *,
        bands: list[tuple[int, int, int]] | None = None,
        bass: int | None = None,
        treble: int | None = None,
    ) -> None:
        """Immediately push updated PEQ / Tone values to sibling number entities so UI sliders move right away."""
        if self.hass is None:
            return
        entry_store = self.hass.data.get(DOMAIN, {}).get(self._config_entry.entry_id)
        if not isinstance(entry_store, dict):
            return
        if bands is not None:
            peq_map = entry_store.get("peq_gain_entities") or {}
            for idx, (gain, _f, _q) in enumerate(bands, start=1):
                ent = peq_map.get(idx)
                if ent is not None:
                    ent._attr_native_value = float(gain)
                    ent._has_live_state = True
                    ent.async_write_ha_state()
        if bass is not None or treble is not None:
            tone_map = entry_store.get("tone_entities") or {}
            for key, val in (("bass", bass), ("treble", treble)):
                ent = tone_map.get(key)
                if ent is not None and val is not None:
                    ent._attr_native_value = float(val)
                    ent._has_live_state = True
                    ent.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        if option not in self._attr_options:
            raise ValueError(f"Unsupported EQ preset: {option}")

        if option == CONTROL4_EQ_PRESET_CUSTOM:
            if self._use_peq and self._custom_peq and len(self._custom_peq) == 5:
                bands = [(int(g), int(f), int(q)) for g, f, q in self._custom_peq]
                await self._manager.async_set_parametric_eq(self._channel, bands)
                self._sync_sibling_eq_entities(bands=bands)
            elif not self._use_peq and self._custom_tone and len(self._custom_tone) == 2:
                await self._manager.async_set_tone(self._channel, "bass", self._custom_tone[0])
                await self._manager.async_set_tone(self._channel, "treble", self._custom_tone[1])
                self._sync_sibling_eq_entities(bass=self._custom_tone[0], treble=self._custom_tone[1])
            self._attr_current_option = CONTROL4_EQ_PRESET_CUSTOM
            self.async_write_ha_state()
            return

        # Switching to a named preset: snapshot any live Custom tuning first
        await self._async_snapshot_custom()

        if self._use_peq:
            bands = list(CONTROL4_PEQ_PRESETS[option])
            await self._manager.async_set_parametric_eq(self._channel, bands)
            self._sync_sibling_eq_entities(bands=bands)
        else:
            bass, treble = CONTROL4_TONE_PRESETS[option]
            await self._manager.async_set_tone(self._channel, "bass", bass)
            await self._manager.async_set_tone(self._channel, "treble", treble)
            self._sync_sibling_eq_entities(bass=bass, treble=treble)

        self._attr_current_option = option
        self.async_write_ha_state()
