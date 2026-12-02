import logging

from homeassistant.components.button import ButtonEntity

from .const import (
    CONF_ENABLE_PARAMETRIC_EQ,
    DOMAIN,
    get_entity_name,
    get_unique_id,
)
from .media_player import build_device_info

_LOGGER = logging.getLogger(__name__)


def _supports(manager, flag: str, default: bool = True) -> bool:
    val = getattr(manager, flag, default)
    return val if isinstance(val, bool) else default


async def async_setup_entry(hass, config_entry, async_add_entities):
    host = config_entry.data.get("host")
    channel = config_entry.data.get("channel")
    uid = get_unique_id(host, channel, "reset_eq")
    entry_store = hass.data[DOMAIN][config_entry.entry_id]
    manager = entry_store["manager"]

    if not config_entry.data.get(CONF_ENABLE_PARAMETRIC_EQ, False) or not _supports(
        manager, "supports_parametric_eq", True
    ):
        from homeassistant.helpers import entity_registry as er

        ent_reg = er.async_get(hass)
        entity_id = ent_reg.async_get_entity_id("button", DOMAIN, uid)
        if entity_id:
            ent_reg.async_remove(entity_id)
        return

    detected = entry_store.get("device_info")
    amp_label = config_entry.data.get("name", "Matrix Amp")
    zone_custom_name = config_entry.data.get("zone_custom_name", f"Zone {channel}")
    device_info = build_device_info(host, amp_label, detected, manager)

    async_add_entities([C4ResetEQButton(manager, host, channel, device_info, amp_label, zone_custom_name)])


class C4ResetEQButton(ButtonEntity):
    """Per-zone button to reset 5-band PEQ, bass/treble gains, and shelf frequencies to Composer defaults."""

    _attr_has_entity_name = False

    def __init__(self, manager, host: str, channel: int, device_info, amp_label: str, zone_custom_name: str):
        self._manager = manager
        self._channel = channel
        self._attr_name = get_entity_name(zone_custom_name, "Reset EQ to Defaults")
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"
        self._attr_unique_id = get_unique_id(host, channel, "reset_eq")
        self._attr_device_info = device_info

    async def async_press(self) -> None:
        await self._manager.async_reset_parametric_eq(self._channel)
