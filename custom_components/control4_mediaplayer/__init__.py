import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service

from .const import (
    AMP_TYPE_EPISODE_AMP,
    CONF_ENABLE_PUSH_EVENTS,
    CONF_INPUT_GAIN_PROTOCOL,
    DEFAULT_UDP_TIMEOUT,
    DOMAIN,
    INPUT_GAIN_PROTOCOL_LEGACY,
    PREFIX,
)
from .frontend import async_register_frontend
from .manager import _EPISODE_CLIENTS, create_amp_manager, set_protocol_debug

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["media_player", "number", "select", "switch", "button"]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def _extract_target_entity_ids(call) -> list[str]:
    entity_ids = call.data.get("entity_id", [])
    if isinstance(entity_ids, str):
        return [entity_ids]
    return list(entity_ids)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Control4 Media Player integration."""
    await async_register_frontend(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    prefix = PREFIX

    # Legacy pre-v27 registry cleanup scoped to this domain
    entities_to_remove = [
        entity.entity_id
        for entity in ent_reg.entities.values()
        if entity.platform == DOMAIN and not str(entity.unique_id).startswith(prefix)
    ]
    for entity_id in entities_to_remove:
        ent_reg.async_remove(entity_id)

    devices_to_remove = [
        device.id
        for device in dev_reg.devices
        if any(
            identifier[0] == DOMAIN and not str(identifier[1]).startswith(prefix)
            for identifier in device.identifiers
        )
    ]
    for device_id in devices_to_remove:
        dev_reg.async_remove_device(device_id)

    host = entry.data.get("host")
    amp_label = entry.data.get("name", "Matrix Amp")
    udp_timeout = float(entry.data.get("udp_timeout", DEFAULT_UDP_TIMEOUT))

    # Persist the default on first load for entries created before this field existed
    if "udp_timeout" not in entry.data:
        hass.config_entries.async_update_entry(entry, data={**entry.data, "udp_timeout": udp_timeout})
        _LOGGER.info("Control4: migrated entry %s, saved udp_timeout default %.2f", entry.entry_id, udp_timeout)

    hass.data.setdefault(DOMAIN, {})
    manager = create_amp_manager(entry.data)
    _LOGGER.info(
        "Initialized %s manager for %s:%s (timeout %.2fs)",
        manager.amp_type,
        host,
        manager.port,
        manager.timeout,
    )

    detected_info = await manager.async_device_info()
    digital_inputs: dict[int, bool] = {}
    if entry.data.get("channel") == 1 and detected_info and manager.amp_type != AMP_TYPE_EPISODE_AMP:
        raw_sources = entry.data.get("source_list", "")
        src_count = max(len([s for s in raw_sources.split("\n") if s.strip()]), 4)
        digital_inputs = await manager.async_get_digital_inputs(min(src_count, 8))

    hass.data[DOMAIN][entry.entry_id] = {
        "manager": manager,
        "device_info": detected_info,
        "digital_inputs": digital_inputs,
    }

    # Optional unsolicited 0t push event listener (Control4 UDP hardware only, off by default)
    if entry.data.get(CONF_ENABLE_PUSH_EVENTS, False) and manager.supports_push_events:
        listener = manager.get_or_create_push_listener()
        await listener.async_start(manager)

    # Keep device name, manufacturer, model, and firmware in sync when detected
    device = dev_reg.async_get_device_by_identifier((DOMAIN, f"v27_{host}_main_amp"), entry.entry_id)
    if device:
        update_kwargs: dict = {}
        expected_mfr = detected_info.get("manufacturer") or manager.manufacturer
        expected_model = detected_info.get("model") or manager.default_model
        if device.name != amp_label:
            update_kwargs["name"] = amp_label
        if expected_mfr and getattr(device, "manufacturer", None) != expected_mfr:
            update_kwargs["manufacturer"] = expected_mfr
        if expected_model and device.model != expected_model:
            update_kwargs["model"] = expected_model
        if detected_info.get("sw_version") and device.sw_version != detected_info["sw_version"]:
            update_kwargs["sw_version"] = detected_info["sw_version"]
        if update_kwargs:
            _LOGGER.info("Updating device registry metadata for %s: %s", amp_label, update_kwargs)
            dev_reg.async_update_device(device.id, **update_kwargs)

    # Apply legacy startup input gains from config entry (Channel 1 only)
    if entry.data.get("channel") == 1 and manager.supports_input_gains:
        input_gains_str = entry.data.get("input_gains", "")
        if input_gains_str:
            protocol = (
                "episode"
                if manager.amp_type == AMP_TYPE_EPISODE_AMP
                else entry.data.get(CONF_INPUT_GAIN_PROTOCOL, INPUT_GAIN_PROTOCOL_LEGACY)
            )
            _LOGGER.info("Applying input gains for %s (protocol=%s)", amp_label, protocol)
            gains = input_gains_str.split("\n")
            for i, gain in enumerate(gains):
                if gain.strip():
                    try:
                        gain_val = float(gain.strip())
                        reply = await manager.async_set_input_gain(i + 1, gain_val, protocol=protocol)
                        if reply is None:
                            _LOGGER.debug(
                                "Stopping startup input gain sync for %s after timeout on input %d",
                                amp_label,
                                i + 1,
                            )
                            break
                    except ValueError:
                        _LOGGER.warning("Invalid input gain value in config: %s", gain)

    _register_services(hass)

    entry.async_on_unload(entry.add_update_listener(update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _register_services(hass: HomeAssistant) -> None:
    """Register domain services once."""
    if not hass.services.has_service(DOMAIN, "party_mode"):

        async def handle_party_mode(call):
            source = call.data.get("source")
            volume = float(call.data.get("volume", 50))
            for current_entry in hass.config_entries.async_entries(DOMAIN):
                store = hass.data.get(DOMAIN, {}).get(current_entry.entry_id)
                if not store:
                    continue
                manager = store["manager"]
                channel = current_entry.data.get("channel")
                source_list = current_entry.data.get("source_list", "").split("\n")
                sources = [s.strip() for s in source_list if s.strip()]
                if source in sources:
                    idx = sources.index(source) + 1
                    mp = store.get("media_player")
                    target_pct = min(volume, mp.max_volume * 100.0) if mp is not None else volume
                    await manager.async_turn_zone_on(channel, idx, volume_pct=target_pct)

        hass.services.async_register(DOMAIN, "party_mode", handle_party_mode)

    if not hass.services.has_service(DOMAIN, "send_raw_command"):

        async def handle_send_raw_command(call):
            command = call.data.get("command")
            ent_reg = er.async_get(hass)
            for entity_id in _extract_target_entity_ids(call):
                entity = ent_reg.async_get(entity_id)
                if entity and entity.config_entry_id in hass.data.get(DOMAIN, {}):
                    manager = hass.data[DOMAIN][entity.config_entry_id]["manager"]
                    await manager.async_send_command(command)

        async_register_admin_service(hass, DOMAIN, "send_raw_command", handle_send_raw_command)

    if not hass.services.has_service(DOMAIN, "turn_on_with_source"):

        async def handle_turn_on_with_source(call):
            input_entity_id = call.data.get("input_entity_id")
            ent_reg = er.async_get(hass)
            for entity_id in _extract_target_entity_ids(call):
                entity = ent_reg.async_get(entity_id)
                if entity and entity.config_entry_id in hass.data.get(DOMAIN, {}):
                    mp = hass.data[DOMAIN][entity.config_entry_id].get("media_player")
                    if mp is not None:
                        await mp.async_turn_on_with_source(input_entity_id)

        hass.services.async_register(DOMAIN, "turn_on_with_source", handle_turn_on_with_source)

    if not hass.services.has_service(DOMAIN, "set_route"):

        async def handle_set_route(call):
            output_zone = int(call.data["output"])
            input_num = int(call.data["input"])
            target_host = call.data.get("host")
            for current_entry in hass.config_entries.async_entries(DOMAIN):
                if current_entry.entry_id not in hass.data.get(DOMAIN, {}):
                    continue
                if target_host and current_entry.data.get("host") != target_host:
                    continue
                manager = hass.data[DOMAIN][current_entry.entry_id]["manager"]
                await manager.async_set_route(output_zone, input_num)
                return

        hass.services.async_register(DOMAIN, "set_route", handle_set_route)

    if not hass.services.has_service(DOMAIN, "set_protocol_debug"):

        async def handle_set_protocol_debug(call):
            set_protocol_debug(bool(call.data.get("enabled", False)))

        async_register_admin_service(hass, DOMAIN, "set_protocol_debug", handle_set_protocol_debug)

    if not hass.services.has_service(DOMAIN, "set_parametric_eq"):

        async def handle_set_parametric_eq(call):
            raw_bands = call.data.get("bands", [])
            bands: list[tuple[int, int, int]] = []
            for item in raw_bands:
                if isinstance(item, dict):
                    bands.append((int(item["gain"]), int(item["freq"]), int(item["q"])))
                else:
                    bands.append((int(item[0]), int(item[1]), int(item[2])))
            ent_reg = er.async_get(hass)
            for entity_id in _extract_target_entity_ids(call):
                entity = ent_reg.async_get(entity_id)
                if entity and entity.config_entry_id in hass.data.get(DOMAIN, {}):
                    store = hass.data[DOMAIN][entity.config_entry_id]
                    manager = store["manager"]
                    mp = store.get("media_player")
                    if mp is not None and getattr(manager, "supports_parametric_eq", False):
                        await manager.async_set_parametric_eq(mp._channel, bands)

        hass.services.async_register(DOMAIN, "set_parametric_eq", handle_set_parametric_eq)

    if not hass.services.has_service(DOMAIN, "reset_parametric_eq"):

        async def handle_reset_parametric_eq(call):
            ent_reg = er.async_get(hass)
            for entity_id in _extract_target_entity_ids(call):
                entity = ent_reg.async_get(entity_id)
                if entity and entity.config_entry_id in hass.data.get(DOMAIN, {}):
                    store = hass.data[DOMAIN][entity.config_entry_id]
                    manager = store["manager"]
                    mp = store.get("media_player")
                    if mp is not None and getattr(manager, "supports_parametric_eq", False):
                        await manager.async_reset_parametric_eq(mp._channel)

        async_register_admin_service(hass, DOMAIN, "reset_parametric_eq", handle_reset_parametric_eq)


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok and entry.entry_id in hass.data.get(DOMAIN, {}):
        store = hass.data[DOMAIN].pop(entry.entry_id)
        manager = store.get("manager")
        if entry.data.get(CONF_ENABLE_PUSH_EVENTS, False) and getattr(manager, "supports_push_events", False):
            if hasattr(manager, "get_or_create_push_listener"):
                await manager.get_or_create_push_listener().async_stop()
        if getattr(manager, "amp_type", None) == AMP_TYPE_EPISODE_AMP:
            still_loaded = any(
                getattr(s.get("manager"), "host", None) == manager.host
                and getattr(s.get("manager"), "port", None) == manager.port
                for s in hass.data.get(DOMAIN, {}).values()
            )
            if not still_loaded:
                await manager.async_close()
                _EPISODE_CLIENTS.pop((manager.host, manager.port), None)
    return unload_ok
