import inspect
import logging
from datetime import timedelta

from homeassistant.components.number import RestoreNumber

from .const import (
    AMP_TYPE_EPISODE_AMP,
    CONF_AMP_TYPE,
    CONF_ENABLE_INPUT_GAINS,
    CONF_ENABLE_PARAMETRIC_EQ,
    CONF_INPUT_GAIN_PROTOCOL,
    CONF_POLL_EQ_STATE,
    DEFAULT_PEQ_BANDS,
    DOMAIN,
    INPUT_GAIN_PROTOCOL_IGAIN,
    INPUT_GAIN_PROTOCOL_LEGACY,
    get_chassis_unique_id,
    get_entity_name,
    get_unique_id,
)
from .media_player import build_device_info

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=30)

INPUT_GAIN_PROTOCOL_EPISODE = "episode"


def _supports(manager, flag: str, default: bool = True) -> bool:
    val = getattr(manager, flag, default)
    return val if isinstance(val, bool) else default


def _cleanup_registry_uids(hass, uids: list[str]) -> None:
    """Remove disabled entities from Home Assistant's entity registry."""
    from homeassistant.helpers import entity_registry as er

    ent_reg = er.async_get(hass)
    for uid in uids:
        entity_id = ent_reg.async_get_entity_id("number", DOMAIN, uid)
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

    poll_eq = bool(config_entry.data.get(CONF_POLL_EQ_STATE, False))

    entity = C4MaxVolumeNumber(hass, config_entry, manager, host, channel, device_info, zone_custom_name)
    entry_store["max_volume_entity"] = entity

    entities: list = [entity]
    if config_entry.data.get("enable_eq", False) and _supports(manager, "supports_tone_eq", True):
        entities.extend(
            [
                C4EQNumber(
                    hass,
                    config_entry,
                    manager,
                    host,
                    channel,
                    device_info,
                    zone_custom_name,
                    name_suffix="Treble",
                    unique_id_suffix="treble",
                    default_val=0.0,
                    config_key="treble",
                    min_value=-12,
                    max_value=12,
                    cmd_prefix="c4.amp.trebgain",
                    poll_eq=poll_eq,
                ),
                C4EQNumber(
                    hass,
                    config_entry,
                    manager,
                    host,
                    channel,
                    device_info,
                    zone_custom_name,
                    name_suffix="Bass",
                    unique_id_suffix="bass",
                    default_val=0.0,
                    config_key="bass",
                    min_value=-12,
                    max_value=12,
                    cmd_prefix="c4.amp.bassgain",
                    poll_eq=poll_eq,
                ),
                C4EQNumber(
                    hass,
                    config_entry,
                    manager,
                    host,
                    channel,
                    device_info,
                    zone_custom_name,
                    name_suffix="Balance",
                    unique_id_suffix="balance",
                    default_val=0.0,
                    config_key="balance",
                    min_value=-10,
                    max_value=10,
                    cmd_prefix="c4.amp.bal",
                    poll_eq=poll_eq,
                ),
            ]
        )
    else:
        _cleanup_registry_uids(
            hass,
            [
                get_unique_id(host, channel, "treble"),
                get_unique_id(host, channel, "bass"),
                get_unique_id(host, channel, "balance"),
            ],
        )

    # Optional per-zone 5-band Parametric EQ gain sliders (Control4 Matrix Amplifier only)
    if config_entry.data.get(CONF_ENABLE_PARAMETRIC_EQ, False) and _supports(
        manager, "supports_parametric_eq", True
    ):
        for band_idx in range(1, 6):
            entities.append(
                C4PEQBandGainNumber(
                    hass, config_entry, manager, host, channel, device_info, zone_custom_name, band_idx
                )
            )
    else:
        _cleanup_registry_uids(
            hass,
            [get_unique_id(host, channel, f"peq_band_{i}_gain") for i in range(1, 6)],
        )

    # Optional per-input Gain / Volume sliders (chassis-wide, registered on Channel 1)
    if channel == 1:
        raw_sources = config_entry.data.get("source_list", "")
        sources = [s.strip() for s in raw_sources.split("\n") if s.strip()]
        input_count = max(len(sources), 1)
        if config_entry.data.get(CONF_ENABLE_INPUT_GAINS, False) and _supports(
            manager, "supports_input_gains", True
        ):
            is_episode = (
                config_entry.data.get(CONF_AMP_TYPE) == AMP_TYPE_EPISODE_AMP
                or getattr(manager, "amp_type", None) == AMP_TYPE_EPISODE_AMP
            )
            protocol = (
                INPUT_GAIN_PROTOCOL_EPISODE
                if is_episode
                else config_entry.data.get(CONF_INPUT_GAIN_PROTOCOL, INPUT_GAIN_PROTOCOL_LEGACY)
            )
            for idx in range(1, input_count + 1):
                src_label = sources[idx - 1] if idx <= len(sources) else f"Input {idx}"
                entities.append(
                    C4InputGainNumber(
                        hass, config_entry, manager, host, device_info, amp_label, idx, src_label, protocol
                    )
                )
            _cleanup_registry_uids(
                hass,
                [get_chassis_unique_id(host, f"input_gain_{idx}") for idx in range(input_count + 1, 17)],
            )
        else:
            _cleanup_registry_uids(
                hass,
                [get_chassis_unique_id(host, f"input_gain_{idx}") for idx in range(1, 17)],
            )

    async_add_entities(entities, update_before_add=False)


def int_to_signed_hex(val: int) -> str:
    """Convert a signed integer to an 8-bit signed hex byte (two's complement)."""
    signed_val = int(val)
    if signed_val < 0:
        return f"{256 + signed_val:02x}"
    return f"{signed_val:02x}"


class C4NumberEntity(RestoreNumber):
    """Base class for Control4/Episode Number entities using RestoreNumber persistence."""

    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(
        self,
        hass,
        config_entry,
        manager,
        host,
        channel,
        device_info,
        zone_custom_name,
        name_suffix,
        unique_id_suffix,
        default_val,
        config_key,
        min_value,
        max_value,
        step=1,
        cmd_prefix=None,
    ):
        self.hass = hass
        self._config_entry = config_entry
        self._manager = manager
        self._channel = channel
        self._config_key = config_key
        self._default_val = default_val
        self._cmd_prefix = cmd_prefix
        self._has_live_state = False

        amp_label = config_entry.data.get("name", "Matrix Amp")
        self._attr_name = get_entity_name(zone_custom_name, name_suffix)
        self._attr_suggested_object_id = f"{amp_label}_{self._attr_name}"
        self._attr_unique_id = get_unique_id(host, channel, unique_id_suffix)
        self._attr_device_info = device_info

        self._attr_native_min_value = min_value
        self._attr_native_max_value = max_value
        self._attr_native_step = step
        self._attr_native_value = default_val

    async def async_added_to_hass(self):
        """Restore native value on startup."""
        await super().async_added_to_hass()

        if self._has_live_state:
            return

        last_number_data = await self.async_get_last_number_data()
        if last_number_data and last_number_data.native_value is not None:
            self._attr_native_value = float(last_number_data.native_value)

            # For Max Volume, PEQ bands, or live-polled EQ entities, do NOT push restored
            # values back to hardware on startup (avoids volume jumps and startup stalls).
            if self._config_key != "max_volume" and not self._attr_should_poll:
                await self._async_send_value_command(self._attr_native_value)

    async def async_set_native_value(self, value: float):
        self._attr_native_value = value
        await self._async_send_value_command(value)
        self.async_write_ha_state()

    async def _async_send_value_command(self, value: float):
        """Send specific hardware command for the value."""
        if self._config_key in ("bass", "treble", "balance") and inspect.iscoroutinefunction(
            getattr(self._manager, "async_set_tone", None)
        ):
            await self._manager.async_set_tone(self._channel, self._config_key, value)
            return
        if self._cmd_prefix:
            zone_hex = f"{int(self._channel):02x}"
            val_hex = int_to_signed_hex(value)
            await self._manager.async_send_command(f"{self._cmd_prefix} {zone_hex} {val_hex}")


class C4MaxVolumeNumber(C4NumberEntity):
    """Entity representing a zone's max volume limit (hardware-backed when supported, software-capped otherwise)."""

    def __init__(self, hass, config_entry, manager, host, channel, device_info, zone_custom_name):
        super().__init__(
            hass,
            config_entry,
            manager,
            host,
            channel,
            device_info,
            zone_custom_name,
            name_suffix="Max Volume",
            unique_id_suffix="max_volume",
            default_val=100.0,
            config_key="max_volume",
            min_value=0,
            max_value=100,
        )
        self._supports_hw_max_volume = (
            getattr(manager, "supports_hardware_max_volume", False) is True
            and inspect.iscoroutinefunction(getattr(manager, "async_set_max_volume", None))
        )
        self._attr_should_poll = self._supports_hw_max_volume and inspect.iscoroutinefunction(
            getattr(manager, "async_get_max_volume", None)
        )

    async def async_update(self):
        """Poll live hardware max volume when supported (e.g. Episode amps)."""
        if not self._attr_should_poll:
            return
        val = await self._manager.async_get_max_volume(self._channel, respect_backoff=True)
        if val is not None:
            self._has_live_state = True
            self._attr_native_value = float(val)

    async def _async_send_value_command(self, value: float):
        # Write hardware max volume when supported (Episode `set_maxvol`).
        if self._supports_hw_max_volume:
            await self._manager.async_set_max_volume(self._channel, value)

        # Also enforce the cap on the active play volume in HA if it exceeds the new maximum.
        media_player = self.hass.data[DOMAIN][self._config_entry.entry_id].get("media_player")
        if media_player:
            current_volume = media_player.volume_level  # float 0.0 to 1.0
            max_volume_float = value / 100.0
            if current_volume > max_volume_float:
                current_volume = max_volume_float
                media_player._volume = current_volume
                media_player.async_write_ha_state()
                await media_player._amp.async_set_volume(current_volume)


class C4EQNumber(C4NumberEntity):
    """Generic class representing EQ adjustments (Treble, Bass, Balance) of a zone."""

    def __init__(
        self,
        hass,
        config_entry,
        manager,
        host,
        channel,
        device_info,
        zone_custom_name,
        name_suffix,
        unique_id_suffix,
        default_val,
        config_key,
        min_value,
        max_value,
        cmd_prefix,
        poll_eq: bool = False,
    ):
        super().__init__(
            hass,
            config_entry,
            manager,
            host,
            channel,
            device_info,
            zone_custom_name,
            name_suffix=name_suffix,
            unique_id_suffix=unique_id_suffix,
            default_val=default_val,
            config_key=config_key,
            min_value=min_value,
            max_value=max_value,
            cmd_prefix=cmd_prefix,
        )
        self._attr_should_poll = bool(poll_eq)

    async def async_update(self):
        """Read live Bass/Treble/Balance from the chassis when EQ polling is enabled."""
        if not self._attr_should_poll:
            return
        eq_status = await self._manager.async_eq_status()
        if not eq_status:
            return
        values = eq_status.get(self._config_key)
        idx = int(self._channel) - 1
        if values and 0 <= idx < len(values):
            self._attr_native_value = float(values[idx])
            self._has_live_state = True


class C4PEQBandGainNumber(C4NumberEntity):
    """Per-zone 5-band Parametric EQ band gain slider (-24 to +6 dB)."""

    def __init__(self, hass, config_entry, manager, host, channel, device_info, zone_custom_name, band_num: int):
        self._band_num = band_num
        super().__init__(
            hass,
            config_entry,
            manager,
            host,
            channel,
            device_info,
            zone_custom_name,
            name_suffix=f"EQ Band {band_num} Gain",
            unique_id_suffix=f"peq_band_{band_num}_gain",
            default_val=0.0,
            config_key=f"peq_band_{band_num}_gain",
            min_value=-24,
            max_value=6,
            step=1,
        )
        self._attr_should_poll = True
        self._attr_native_unit_of_measurement = "dB"

    async def async_update(self):
        bands = await self._manager.async_get_parametric_eq(self._channel, respect_backoff=True)
        if bands and len(bands) >= self._band_num:
            self._attr_native_value = float(bands[self._band_num - 1][0])
            self._has_live_state = True

    async def _async_send_value_command(self, value: float):
        current = await self._manager.async_get_parametric_eq(self._channel, max_age=0.0)
        bands = list(current) if current and len(current) == 5 else list(DEFAULT_PEQ_BANDS)
        _, freq_idx, q_idx = bands[self._band_num - 1]
        bands[self._band_num - 1] = (int(round(value)), freq_idx, q_idx)
        await self._manager.async_set_parametric_eq(self._channel, bands)


class C4InputGainNumber(RestoreNumber):
    """Chassis-wide per-input gain trim / volume slider."""

    _attr_has_entity_name = False

    def __init__(
        self,
        hass,
        config_entry,
        manager,
        host: str,
        device_info,
        amp_label: str,
        input_num: int,
        source_label: str,
        protocol: str,
    ):
        self.hass = hass
        self._config_entry = config_entry
        self._manager = manager
        self._input_num = input_num
        self._protocol = protocol
        self._has_live_state = False

        self._attr_name = f"{source_label} Input Gain"
        self._attr_suggested_object_id = f"{amp_label}_input_{input_num}_gain"
        self._attr_unique_id = get_chassis_unique_id(host, f"input_gain_{input_num}")
        self._attr_device_info = device_info
        self._attr_native_step = 1

        if protocol == INPUT_GAIN_PROTOCOL_EPISODE:
            self._attr_native_min_value = 0
            self._attr_native_max_value = 100
            self._attr_native_unit_of_measurement = "%"
            self._attr_native_value = 50.0
            self._attr_should_poll = True
        elif protocol == INPUT_GAIN_PROTOCOL_IGAIN:
            self._attr_native_min_value = -12
            self._attr_native_max_value = 0
            self._attr_native_unit_of_measurement = "dB"
            self._attr_native_value = 0.0
            self._attr_should_poll = True
        else:
            self._attr_native_min_value = -6
            self._attr_native_max_value = 6
            self._attr_native_unit_of_measurement = "dB"
            self._attr_native_value = 0.0
            self._attr_should_poll = False

    async def async_update(self):
        if not self._attr_should_poll:
            return
        val = await self._manager.async_get_input_gain(self._input_num, respect_backoff=True)
        if val is not None:
            self._attr_native_value = float(val)
            self._has_live_state = True

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if self._has_live_state:
            return
        last_data = await self.async_get_last_number_data()
        if last_data and last_data.native_value is not None:
            self._attr_native_value = float(last_data.native_value)

    async def async_set_native_value(self, value: float):
        self._attr_native_value = float(value)
        await self._manager.async_set_input_gain(self._input_num, value, protocol=self._protocol)
        self.async_write_ha_state()
