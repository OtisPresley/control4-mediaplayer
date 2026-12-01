import logging
from datetime import timedelta

from homeassistant.components.select import SelectEntity
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    BASS_SHELF_INDICES,
    CONF_ENABLE_OUTPUT_MODE,
    CONF_ENABLE_PARAMETRIC_EQ,
    DEFAULT_BASS_SHELF_INDEX,
    DEFAULT_TREBLE_SHELF_INDEX,
    DOMAIN,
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
    device_info = build_device_info(host, amp_label, detected)

    entities: list = []

    if config_entry.data.get(CONF_ENABLE_OUTPUT_MODE, False):
        entities.append(
            C4OutputModeSelect(config_entry, manager, host, channel, device_info, amp_label, zone_custom_name)
        )
    else:
        _cleanup_select_uids(hass, [get_unique_id(host, channel, "output_mode")])

    if config_entry.data.get(CONF_ENABLE_PARAMETRIC_EQ, False):
        entities.extend([
            C4ShelfFreqSelect(
                config_entry, manager, host, channel, device_info, amp_label, zone_custom_name,
                kind="bass",
                indices=BASS_SHELF_INDICES,
                default_index=DEFAULT_BASS_SHELF_INDEX,
            ),
            C4ShelfFreqSelect(
                config_entry, manager, host, channel, device_info, amp_label, zone_custom_name,
                kind="treble",
                indices=TREBLE_SHELF_INDICES,
                default_index=DEFAULT_TREBLE_SHELF_INDEX,
            ),
        ])
    else:
        _cleanup_select_uids(
            hass,
            [
                get_unique_id(host, channel, "bass_shelf_freq"),
                get_unique_id(host, channel, "treble_shelf_freq"),
            ],
        )

    if entities:
        async_add_entities(entities)


class C4OutputModeSelect(SelectEntity, RestoreEntity):
    """Per-zone output topology selector (Stereo / Mono Summed / Bridged Mono)."""

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_options = list(OUTPUT_MODE_OPTIONS.values())

    def __init__(self, config_entry, manager, host, channel, device_info, amp_label, zone_custom_name):
        self._config_entry = config_entry
        self._manager = manager
        self._channel = channel
        self._attr_name = get_entity_name(zone_custom_name, "Output Mode")
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"
        self._attr_unique_id = get_unique_id(host, channel, "output_mode")
        self._attr_device_info = device_info
        self._attr_current_option = OUTPUT_MODE_OPTIONS["stereo"]

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state and last_state.state in self._attr_options:
            self._attr_current_option = last_state.state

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
