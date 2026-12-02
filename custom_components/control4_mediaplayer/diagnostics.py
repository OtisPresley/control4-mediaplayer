"""Diagnostics support for Control4 Media Player."""

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN

try:
    from homeassistant.components.diagnostics import async_redact_data
except ImportError:

    def async_redact_data(data: Any, to_redact: set[str]) -> Any:
        if isinstance(data, dict):
            return {
                k: ("**REDACTED**" if k in to_redact else async_redact_data(v, to_redact))
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [async_redact_data(v, to_redact) for v in data]
        if isinstance(data, tuple):
            return tuple(async_redact_data(v, to_redact) for v in data)
        return data


TO_REDACT = {"host", "mac", "raw_info", "password"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a Control4 / Episode config entry."""
    entry_store = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    manager = entry_store.get("manager")
    mp = entry_store.get("media_player")

    zone_diag: dict[str, Any] | None = None
    if mp is not None:
        zone_diag = {
            "entity_id": getattr(mp, "entity_id", None),
            "state": mp.state,
            "available": mp.available,
            "volume_level": mp.volume_level,
            "is_volume_muted": mp.is_volume_muted,
            "volume_mute_fallback": getattr(mp._amp, "_volume_mute_fallback", False),
            "source": mp.source,
            "source_list": mp.source_list,
            "linked_input_entity_id": mp._current_linked_entity_id(),
            "has_live_state": getattr(mp, "_has_live_state", False),
        }

    payload = {
        "entry": {
            "entry_id": entry.entry_id,
            "title": entry.title,
            "data": dict(entry.data),
        },
        "manager": manager.get_diagnostics() if manager and hasattr(manager, "get_diagnostics") else None,
        "digital_inputs": entry_store.get("digital_inputs"),
        "zone": zone_diag,
    }
    return async_redact_data(payload, TO_REDACT)
