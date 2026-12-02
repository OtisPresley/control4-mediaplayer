import logging
from datetime import timedelta

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    CONF_ENABLE_POWER_SAVE_SWITCH,
    DOMAIN,
    get_chassis_unique_id,
)
from .media_player import build_device_info

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=60)


def _supports(manager, flag: str, default: bool = True) -> bool:
    val = getattr(manager, flag, default)
    return val if isinstance(val, bool) else default


async def async_setup_entry(hass, config_entry, async_add_entities):
    channel = config_entry.data.get("channel")
    if channel != 1:
        return

    host = config_entry.data.get("host")
    uid = get_chassis_unique_id(host, "power_save")
    entry_store = hass.data[DOMAIN][config_entry.entry_id]
    manager = entry_store["manager"]

    if not config_entry.data.get(CONF_ENABLE_POWER_SAVE_SWITCH, False) or not _supports(
        manager, "supports_power_save", True
    ):
        from homeassistant.helpers import entity_registry as er

        ent_reg = er.async_get(hass)
        entity_id = ent_reg.async_get_entity_id("switch", DOMAIN, uid)
        if entity_id:
            ent_reg.async_remove(entity_id)
        return

    detected = entry_store.get("device_info")
    amp_label = config_entry.data.get("name", "Matrix Amp")
    device_info = build_device_info(host, amp_label, detected, manager)

    async_add_entities([C4PowerSaveSwitch(manager, host, device_info, amp_label)])


class C4PowerSaveSwitch(SwitchEntity, RestoreEntity):
    """Chassis-wide Power Save / Standby switch (`c4.amp.psave` or Episode `powerstatus`)."""

    _attr_has_entity_name = False
    _attr_should_poll = True

    def __init__(self, manager, host: str, device_info, amp_label: str):
        self._manager = manager
        self._attr_name = f"{amp_label} Power Save"
        self._attr_suggested_object_id = f"{amp_label}_power_save"
        self._attr_unique_id = get_chassis_unique_id(host, "power_save")
        self._attr_device_info = device_info
        self._attr_is_on = False

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._attr_is_on = last_state.state == STATE_ON

    async def async_update(self):
        live = await self._manager.async_get_power_save(respect_backoff=True)
        if live is not None:
            self._attr_is_on = live

    async def async_turn_on(self, **kwargs) -> None:
        await self._manager.async_set_power_save(True)
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self._manager.async_set_power_save(False)
        self._attr_is_on = False
        self.async_write_ha_state()
