import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    BASS_SHELF_INDICES,
    CONF_AUTO_NAME_LINKED_INPUTS,
    CONF_ENABLE_INPUT_GAINS,
    CONF_ENABLE_OUTPUT_MODE,
    CONF_ENABLE_PARAMETRIC_EQ,
    CONF_ENABLE_POWER_SAVE_SWITCH,
    CONF_ENABLE_PUSH_EVENTS,
    CONF_FORWARD_LINKED_TRANSPORT,
    CONF_INPUT_GAIN_PROTOCOL,
    CONF_MARK_UNAVAILABLE,
    CONF_POLL_EQ_STATE,
    DEFAULT_BASS_SHELF_INDEX,
    DEFAULT_PEQ_BANDS,
    DEFAULT_TREBLE_SHELF_INDEX,
    DEFAULT_UDP_TIMEOUT,
    DOMAIN,
    INPUT_GAIN_PROTOCOL_IGAIN,
    INPUT_GAIN_PROTOCOL_LEGACY,
    PEQ_FREQUENCIES,
    PEQ_Q_VALUES,
    TREBLE_SHELF_INDICES,
    parse_input_links,
)


def int_to_little_endian_hex(val: int) -> str:
    """Convert an integer to a little-endian hex string for Control4."""
    if val > 65535 or val < 0:
        val = max(0, min(val, 65535))
    hex_str = f"{val:04x}"
    if val <= 255:
        return f"{val:02x}"
    return f"{hex_str[2:4]} {hex_str[0:2]}"


class Control4ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Control4 Media Player."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Register the standalone options flow handler."""
        return OptionsFlowHandler(config_entry)

    def __init__(self):
        """Initialize the config flow."""
        self.init_info = {}

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            self.init_info = user_input
            return await self.async_step_zones()

        default_sources = "\n".join([f"Input {i}" for i in range(1, 9)])

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Required(CONF_PORT, default=8750): int,
                    vol.Optional(CONF_NAME, default="Matrix Amp"): str,
                    vol.Required("amp_size", default="8"): vol.In({"4": "4-Zone", "8": "8-Zone"}),
                    vol.Required("source_list", default=default_sources): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    ),
                    vol.Optional("enable_eq", default=False): bool,
                    vol.Optional("udp_timeout", default=DEFAULT_UDP_TIMEOUT): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0.25,
                            max=2.0,
                            step=0.25,
                            mode=selector.NumberSelectorMode.SLIDER,
                        )
                    ),
                }
            ),
        )

    async def async_step_zones(self, user_input=None):
        """Zone naming step."""
        if user_input is not None:
            for key, zone_name in user_input.items():
                if zone_name.strip():
                    await self.hass.config_entries.flow.async_init(
                        DOMAIN,
                        context={"source": config_entries.SOURCE_IMPORT},
                        data={**self.init_info, "channel": int(key.replace("zone", "")), "zone_custom_name": zone_name},
                    )
            return self.async_abort(reason="bulk_add_success")

        fields = {
            vol.Optional(f"zone{i}", default=f"Zone {i}"): str
            for i in range(1, int(self.init_info.get("amp_size", 8)) + 1)
        }
        return self.async_show_form(step_id="zones", data_schema=vol.Schema(fields))

    async def async_step_import(self, data):
        """Create entry with v27 prefix to ensure clean registration."""
        await self.async_set_unique_id(f"v27_{data[CONF_HOST]}_ch{data['channel']}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=data["zone_custom_name"], data=data)


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Standalone options flow handler with menu for zone, linked inputs, advanced features, and PEQ."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize with a private entry reference."""
        self._entry = config_entry
        self._preset_data = {}

    async def async_step_init(self, user_input=None):
        """Manage the settings menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "zone_settings",
                "input_links",
                "advanced_features",
                "parametric_eq",
            ],
        )

    def _same_host_entries(self):
        host = self._entry.data.get(CONF_HOST)
        return [
            e
            for e in self.hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != self._entry.entry_id and e.data.get(CONF_HOST) == host
        ]

    async def async_step_zone_settings(self, user_input=None):
        if user_input is not None:
            sync_all = user_input.pop("copy_to_all", False)
            sync_timeout = user_input.pop("copy_timeout_to_all", False)
            new_data = {**self._entry.data, **user_input}
            self.hass.config_entries.async_update_entry(self._entry, data=new_data)

            if sync_all or sync_timeout:
                for entry in self.hass.config_entries.async_entries(DOMAIN):
                    if entry.entry_id != self._entry.entry_id:
                        updated_data = {**entry.data}
                        if sync_all:
                            updated_data["source_list"] = user_input.get("source_list")
                            updated_data["input_gains"] = user_input.get("input_gains", "")
                            updated_data["enable_eq"] = user_input.get("enable_eq", False)
                        if sync_timeout:
                            updated_data["udp_timeout"] = user_input.get("udp_timeout", DEFAULT_UDP_TIMEOUT)
                        self.hass.config_entries.async_update_entry(entry, data=updated_data)

            return self.async_create_entry(title="", data=None)

        return self.async_show_form(
            step_id="zone_settings",
            data_schema=vol.Schema(
                {
                    vol.Required("zone_custom_name", default=self._entry.data.get("zone_custom_name", "")): str,
                    vol.Required("on_volume", default=self._entry.data.get("on_volume", 50)): vol.All(
                        vol.Coerce(int), vol.Range(min=0, max=100)
                    ),
                    vol.Required("source_list", default=self._entry.data.get("source_list", "")): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    ),
                    vol.Optional("enable_eq", default=self._entry.data.get("enable_eq", False)): bool,
                    vol.Optional(
                        "input_gains",
                        default=self._entry.data.get("input_gains") or "0\n0\n0\n0\n0\n0\n0\n0"
                    ): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    ),
                    vol.Optional(
                        "udp_timeout",
                        default=self._entry.data.get("udp_timeout", DEFAULT_UDP_TIMEOUT),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0.25,
                            max=2.0,
                            step=0.25,
                            mode=selector.NumberSelectorMode.SLIDER,
                        )
                    ),
                    vol.Optional("copy_to_all", default=False): bool,
                    vol.Optional("copy_timeout_to_all", default=False): bool,
                }
            ),
        )

    async def async_step_input_links(self, user_input=None):
        """Link physical amp inputs to Home Assistant media_player entities."""
        raw_sources = self._entry.data.get("source_list", "")
        sources = [s.strip() for s in raw_sources.split("\n") if s.strip()]
        input_count = max(min(len(sources), 8), 4)

        if user_input is not None:
            copy_all = user_input.pop("copy_to_all", True)
            updates: dict = {
                CONF_AUTO_NAME_LINKED_INPUTS: bool(user_input.get(CONF_AUTO_NAME_LINKED_INPUTS, False)),
                CONF_FORWARD_LINKED_TRANSPORT: bool(user_input.get(CONF_FORWARD_LINKED_TRANSPORT, False)),
            }
            for idx in range(1, input_count + 1):
                key = f"link_input_{idx}"
                updates[key] = (user_input.get(key) or "").strip()

            self.hass.config_entries.async_update_entry(self._entry, data={**self._entry.data, **updates})
            if copy_all:
                for entry in self._same_host_entries():
                    self.hass.config_entries.async_update_entry(entry, data={**entry.data, **updates})
            return self.async_create_entry(title="", data=None)

        existing_links = parse_input_links(self._entry.data)
        fields: dict = {}
        entity_sel = selector.EntitySelector(selector.EntitySelectorConfig(domain="media_player"))
        for idx in range(1, input_count + 1):
            key = f"link_input_{idx}"
            current = existing_links.get(idx)
            if current:
                fields[vol.Optional(key, description={"suggested_value": current})] = entity_sel
            else:
                fields[vol.Optional(key)] = entity_sel

        fields[
            vol.Optional(
                CONF_AUTO_NAME_LINKED_INPUTS,
                default=self._entry.data.get(CONF_AUTO_NAME_LINKED_INPUTS, False),
            )
        ] = bool
        fields[
            vol.Optional(
                CONF_FORWARD_LINKED_TRANSPORT,
                default=self._entry.data.get(CONF_FORWARD_LINKED_TRANSPORT, False),
            )
        ] = bool
        fields[vol.Optional("copy_to_all", default=True)] = bool

        return self.async_show_form(step_id="input_links", data_schema=vol.Schema(fields))

    async def async_step_advanced_features(self, user_input=None):
        """Opt-in hardware, polling, and availability controls (all default to non-breaking v2.3.9 behavior)."""
        if user_input is not None:
            copy_all = user_input.pop("copy_to_all", True)
            self.hass.config_entries.async_update_entry(self._entry, data={**self._entry.data, **user_input})
            if copy_all:
                for entry in self._same_host_entries():
                    self.hass.config_entries.async_update_entry(entry, data={**entry.data, **user_input})
            return self.async_create_entry(title="", data=None)

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_MARK_UNAVAILABLE,
                    default=self._entry.data.get(CONF_MARK_UNAVAILABLE, False),
                ): bool,
                vol.Optional(
                    CONF_POLL_EQ_STATE,
                    default=self._entry.data.get(CONF_POLL_EQ_STATE, False),
                ): bool,
                vol.Optional(
                    CONF_ENABLE_OUTPUT_MODE,
                    default=self._entry.data.get(CONF_ENABLE_OUTPUT_MODE, False),
                ): bool,
                vol.Optional(
                    CONF_ENABLE_POWER_SAVE_SWITCH,
                    default=self._entry.data.get(CONF_ENABLE_POWER_SAVE_SWITCH, False),
                ): bool,
                vol.Optional(
                    CONF_ENABLE_INPUT_GAINS,
                    default=self._entry.data.get(CONF_ENABLE_INPUT_GAINS, False),
                ): bool,
                vol.Optional(
                    CONF_INPUT_GAIN_PROTOCOL,
                    default=self._entry.data.get(CONF_INPUT_GAIN_PROTOCOL, INPUT_GAIN_PROTOCOL_LEGACY),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=INPUT_GAIN_PROTOCOL_LEGACY,
                                label="Legacy ingain (-6 to +6 dB, default)",
                            ),
                            selector.SelectOptionDict(
                                value=INPUT_GAIN_PROTOCOL_IGAIN,
                                label="Verified igain with read-back (C4-8AMP1 / C4-16AMP3)",
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_ENABLE_PARAMETRIC_EQ,
                    default=self._entry.data.get(CONF_ENABLE_PARAMETRIC_EQ, False),
                ): bool,
                vol.Optional(
                    CONF_ENABLE_PUSH_EVENTS,
                    default=self._entry.data.get(CONF_ENABLE_PUSH_EVENTS, False),
                ): bool,
                vol.Optional("copy_to_all", default=True): bool,
            }
        )
        return self.async_show_form(step_id="advanced_features", data_schema=schema)

    async def async_step_parametric_eq(self, user_input=None):
        """Read and write 5-band Parametric EQ + Bass/Treble shelf frequencies directly."""
        store = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id, {})
        manager = store.get("manager")
        channel = self._entry.data.get("channel", 1)

        if user_input is not None:
            if manager is not None:
                copy_all = bool(user_input.get("copy_to_all", False))
                targets = [(manager, channel)]
                if copy_all:
                    for entry in self._same_host_entries():
                        other_store = self.hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
                        if other_store.get("manager"):
                            targets.append((other_store["manager"], entry.data.get("channel", 1)))

                if user_input.get("reset_defaults", False):
                    for mgr, ch in targets:
                        await mgr.async_reset_parametric_eq(ch)
                else:
                    bands = [
                        (
                            int(user_input[f"b{i}_gain"]),
                            PEQ_FREQUENCIES.index(user_input[f"b{i}_freq"]),
                            PEQ_Q_VALUES.index(user_input[f"b{i}_q"]),
                        )
                        for i in range(1, 6)
                    ]
                    bass_idx = PEQ_FREQUENCIES.index(user_input["bass_shelf"])
                    treble_idx = PEQ_FREQUENCIES.index(user_input["treble_shelf"])
                    for mgr, ch in targets:
                        await mgr.async_set_parametric_eq(ch, bands)
                        await mgr.async_set_bass_freq(ch, bass_idx)
                        await mgr.async_set_treble_freq(ch, treble_idx)
            return self.async_create_entry(title="", data=None)

        live_bands = await manager.async_get_parametric_eq(channel) if manager else None
        bands = live_bands if live_bands and len(live_bands) == 5 else list(DEFAULT_PEQ_BANDS)
        shelves = await manager.async_get_shelf_freqs(channel) if manager else {}
        bass_idx = (
            shelves.get("bass_freq")
            if shelves.get("bass_freq") in BASS_SHELF_INDICES
            else DEFAULT_BASS_SHELF_INDEX
        )
        treble_idx = (
            shelves.get("treble_freq")
            if shelves.get("treble_freq") in TREBLE_SHELF_INDICES
            else DEFAULT_TREBLE_SHELF_INDEX
        )

        freq_sel = selector.SelectSelector(
            selector.SelectSelectorConfig(options=list(PEQ_FREQUENCIES), mode=selector.SelectSelectorMode.DROPDOWN)
        )
        q_sel = selector.SelectSelector(
            selector.SelectSelectorConfig(options=list(PEQ_Q_VALUES), mode=selector.SelectSelectorMode.DROPDOWN)
        )
        gain_sel = selector.NumberSelector(
            selector.NumberSelectorConfig(min=-24, max=6, step=1, mode=selector.NumberSelectorMode.SLIDER)
        )

        fields: dict = {}
        for i in range(1, 6):
            g, f_idx, q_idx = bands[i - 1]
            f_idx = max(0, min(len(PEQ_FREQUENCIES) - 1, f_idx))
            q_idx = max(0, min(len(PEQ_Q_VALUES) - 1, q_idx))
            fields[vol.Required(f"b{i}_gain", default=max(-24, min(6, g)))] = gain_sel
            fields[vol.Required(f"b{i}_freq", default=PEQ_FREQUENCIES[f_idx])] = freq_sel
            fields[vol.Required(f"b{i}_q", default=PEQ_Q_VALUES[q_idx])] = q_sel

        fields[vol.Required("bass_shelf", default=PEQ_FREQUENCIES[bass_idx])] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[PEQ_FREQUENCIES[i] for i in BASS_SHELF_INDICES],
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )
        fields[vol.Required("treble_shelf", default=PEQ_FREQUENCIES[treble_idx])] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[PEQ_FREQUENCIES[i] for i in TREBLE_SHELF_INDICES],
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )
        fields[vol.Optional("reset_defaults", default=False)] = bool
        fields[vol.Optional("copy_to_all", default=False)] = bool

        return self.async_show_form(step_id="parametric_eq", data_schema=vol.Schema(fields))
