import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    AMP_SIZE_OPTIONS,
    AMP_TYPE_AUTO,
    AMP_TYPE_CONTROL4_MATRIX,
    AMP_TYPE_EPISODE_AMP,
    AMP_TYPE_SETUP_OPTIONS,
    BASS_SHELF_INDICES,
    CONF_AMP_TYPE,
    CONF_AUTO_NAME_LINKED_INPUTS,
    CONF_ENABLE_DSP_PRESET,
    CONF_ENABLE_INPUT_GAINS,
    CONF_ENABLE_OUTPUT_MODE,
    CONF_ENABLE_PARAMETRIC_EQ,
    CONF_ENABLE_POWER_SAVE_SWITCH,
    CONF_ENABLE_PUSH_EVENTS,
    CONF_FORWARD_LINKED_TRANSPORT,
    CONF_INPUT_GAIN_PROTOCOL,
    CONF_MARK_UNAVAILABLE,
    CONF_PASSWORD,
    CONF_POLL_EQ_STATE,
    CONF_USERNAME,
    CONF_VOLUME_MAX_BYTE,
    CONTROL4_VOLUME_MAX_BYTE_D8,
    CONTROL4_VOLUME_MAX_BYTE_DEFAULT,
    DEFAULT_AMP_TYPE,
    DEFAULT_BASS_SHELF_INDEX,
    DEFAULT_EPISODE_PORT,
    DEFAULT_EPISODE_USERNAME,
    DEFAULT_PEQ_BANDS,
    DEFAULT_PORT,
    DEFAULT_TREBLE_SHELF_INDEX,
    DEFAULT_UDP_TIMEOUT,
    DOMAIN,
    INPUT_GAIN_PROTOCOL_IGAIN,
    INPUT_GAIN_PROTOCOL_LEGACY,
    PEQ_FREQUENCIES,
    PEQ_Q_VALUES,
    REDACTED_PASSWORD,
    TREBLE_SHELF_INDICES,
    parse_input_links,
)
from .manager import (
    EpisodeAmpManager,
    async_detect_hardware,
    async_discover_lan_devices,
    get_manager_class,
    normalize_volume_max_byte,
    parse_volume_max_byte,
)

_MANUAL_HOST_OPTION = "__manual__"

_AMP_SIZE_LABELS: dict[str, str] = {
    "1": "1-Zone (e.g. EA-RSP-2D)",
    "4": "4-Zone (e.g. C4-8AMP1 / EA-RSP-8D)",
    "6": "6-Zone (e.g. EA-RSP-12D)",
    "8": "8-Zone (e.g. C4-16AMP3 / EA-RSP-16D)",
    "16": "16-Zone (e.g. C4-16ZAMSV3)",
}


def _snap_amp_size(zone_count: int | None) -> str:
    """Snap a detected zone count to a valid `AMP_SIZE_OPTIONS` value (`1/4/6/8/16`)."""
    if zone_count is None or zone_count <= 0:
        return "8"
    for opt in AMP_SIZE_OPTIONS:
        if zone_count <= int(opt):
            return opt
    return AMP_SIZE_OPTIONS[-1]


def _default_sources_text(count: int = 8) -> str:
    return "\n".join(f"Input {i}" for i in range(1, max(count, 4) + 1))


def _password_selector() -> selector.TextSelector:
    pw_type = getattr(getattr(selector, "TextSelectorType", None), "PASSWORD", "password")
    return selector.TextSelector(selector.TextSelectorConfig(type=pw_type))


class Control4ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Control4 & Episode matrix amplifiers and audio switches."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Register the standalone options flow handler."""
        return OptionsFlowHandler(config_entry)

    def __init__(self):
        """Initialize the config flow."""
        self.init_info: dict = {}
        self._detected: dict = {}
        self._lan_devices: dict[str, dict] = {}

    def _configured_hosts(self) -> set[str]:
        fn = getattr(self, "_async_current_entries", None)
        entries = fn() if callable(fn) else []
        return {str(e.data.get(CONF_HOST)).strip() for e in entries if e.data.get(CONF_HOST)}

    async def async_step_dhcp(self, discovery_info):
        """Handle background Home Assistant DHCP discovery (`00:0F:FF` OUI / `ea-rsp-*`)."""
        ip = getattr(discovery_info, "ip", None) or (
            discovery_info.get("ip") if isinstance(discovery_info, dict) else None
        )
        if not ip:
            return self.async_abort(reason="not_supported")
        ip = str(ip).strip()
        if ip in self._configured_hosts():
            return self.async_abort(reason="already_configured")

        await self.async_set_unique_id(f"v27_{ip}_chassis")
        self._abort_if_unique_id_configured(reload_on_update=False)

        detected = await async_detect_hardware(ip)
        if detected is None:
            # Silently ignore Control4 Directors, touchscreens, switches, or non-amp gear
            return self.async_abort(reason="not_supported")

        self._detected = detected
        self.init_info = {
            CONF_HOST: ip,
            CONF_AMP_TYPE: detected["amp_type"],
        }
        model_label = detected.get("model") or "Amplifier"
        if isinstance(getattr(self, "context", None), dict):
            self.context["title_placeholders"] = {"name": f"{model_label} ({ip})"}
        return await self.async_step_details()

    async def async_step_user(self, user_input=None):
        """Step 1: Zero-IP LAN broadcast/SDDP picker or manual IP + hardware auto-detection."""
        errors: dict[str, str] = {}
        default_host = ""
        default_type = AMP_TYPE_AUTO

        if user_input is None:
            configured = self._configured_hosts()
            found = await async_discover_lan_devices()
            self._lan_devices = {
                d["host"]: d for d in found if d.get("host") and d["host"] not in configured
            }

        if user_input is not None:
            picked = user_input.get("discovered_host")
            manual_host = (user_input.get(CONF_HOST) or "").strip()
            host = manual_host if (not picked or picked == _MANUAL_HOST_OPTION) else str(picked).strip()
            selected_type = user_input.get(CONF_AMP_TYPE, AMP_TYPE_AUTO)
            default_host = manual_host
            default_type = selected_type

            if not host:
                errors[CONF_HOST] = "invalid_host"
            else:
                hint = selected_type
                if hint == AMP_TYPE_AUTO and host in self._lan_devices:
                    hint = self._lan_devices[host].get("amp_type", AMP_TYPE_AUTO)
                detected = await async_detect_hardware(host, amp_type_hint=hint)
                if selected_type == AMP_TYPE_AUTO and detected is None and host not in self._lan_devices:
                    errors["base"] = "cannot_auto_detect"
                else:
                    lan_fallback = self._lan_devices.get(host, {})
                    resolved_type = (
                        detected["amp_type"]
                        if detected
                        else (lan_fallback.get("amp_type") if selected_type == AMP_TYPE_AUTO else selected_type)
                    )
                    self._detected = detected or lan_fallback
                    self.init_info = {
                        CONF_HOST: host,
                        CONF_AMP_TYPE: resolved_type,
                    }
                    return await self.async_step_details()

        type_options = [
            selector.SelectOptionDict(value=key, label=label)
            for key, label in AMP_TYPE_SETUP_OPTIONS.items()
        ]
        fields: dict = {}
        if self._lan_devices:
            disc_options = [
                selector.SelectOptionDict(
                    value=ip,
                    label=f"{dev.get('model') or 'Amplifier'} ({ip})",
                )
                for ip, dev in self._lan_devices.items()
            ]
            disc_options.append(
                selector.SelectOptionDict(
                    value=_MANUAL_HOST_OPTION,
                    label="Enter IP address manually...",
                )
            )
            first_ip = next(iter(self._lan_devices))
            fields[vol.Required("discovered_host", default=first_ip)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=disc_options,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
            fields[vol.Optional(CONF_HOST, default=default_host)] = str
        else:
            fields[vol.Required(CONF_HOST, default=default_host)] = str

        fields[vol.Required(CONF_AMP_TYPE, default=default_type)] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=type_options,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )
        return self.async_show_form(step_id="user", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_details(self, user_input=None):
        """Step 2: Confirm port, credentials (Episode), model/zone count, and input names."""
        errors: dict[str, str] = {}
        amp_type = self.init_info.get(CONF_AMP_TYPE, DEFAULT_AMP_TYPE)
        host = self.init_info.get(CONF_HOST, "")
        mgr_cls = get_manager_class(amp_type)

        detected_port = self._detected.get("port") or (
            DEFAULT_EPISODE_PORT if amp_type == AMP_TYPE_EPISODE_AMP else DEFAULT_PORT
        )
        detected_model = self._detected.get("model")
        if detected_model and detected_model not in ("Matrix Amplifier", "Response Matrix Amplifier"):
            default_name = detected_model
        elif amp_type == AMP_TYPE_EPISODE_AMP:
            default_name = "Episode Amp"
        elif amp_type == AMP_TYPE_CONTROL4_MATRIX:
            default_name = "Audio Matrix Switch"
        else:
            default_name = "Matrix Amp"

        default_size = _snap_amp_size(self._detected.get("zone_count"))
        detected_inputs = self._detected.get("input_names") or []
        default_input_count = self._detected.get("input_count") or int(default_size)
        placeholder_sources = _default_sources_text(default_input_count)
        default_sources = "\n".join(detected_inputs) if detected_inputs else placeholder_sources

        if user_input is not None:
            if amp_type == AMP_TYPE_EPISODE_AMP:
                port = int(user_input.get(CONF_PORT, DEFAULT_EPISODE_PORT))
                username = (user_input.get(CONF_USERNAME) or DEFAULT_EPISODE_USERNAME).strip()
                password = user_input.get(CONF_PASSWORD) or ""
                timeout = float(user_input.get("udp_timeout", DEFAULT_UDP_TIMEOUT))
                user_input[CONF_USERNAME] = username
                user_input[CONF_PASSWORD] = password

                ep_mgr = EpisodeAmpManager(
                    host=host,
                    port=port,
                    username=username,
                    password=password,
                    timeout=timeout,
                )
                ok, err_key = await ep_mgr.async_validate_connection()
                if not ok:
                    errors["base"] = err_key or "cannot_connect"
                else:
                    # If Step 1 required custom credentials, enrich model, zone names, and input names now
                    if not self._detected.get("zone_names"):
                        info = await ep_mgr.async_device_info()
                        z_names = await ep_mgr.async_get_zone_names()
                        in_names = await ep_mgr.async_get_input_names()
                        if z_names:
                            self._detected["zone_names"] = z_names
                            if user_input.get("amp_size") == default_size:
                                user_input["amp_size"] = _snap_amp_size(len(z_names))
                        if in_names and user_input.get("source_list", "").strip() == placeholder_sources.strip():
                            user_input["source_list"] = "\n".join(in_names)
                        if info.get("model") and user_input.get(CONF_NAME) in (
                            "Episode Amp",
                            "Response Matrix Amplifier",
                        ):
                            user_input[CONF_NAME] = info["model"]

            if not errors:
                self.init_info = {**self.init_info, **user_input}
                return await self.async_step_zones()

        cur = user_input or {}
        fields: dict = {
            vol.Required(CONF_PORT, default=cur.get(CONF_PORT, detected_port)): int,
        }
        if amp_type == AMP_TYPE_EPISODE_AMP:
            fields[vol.Required(CONF_USERNAME, default=cur.get(CONF_USERNAME, DEFAULT_EPISODE_USERNAME))] = str
            fields[
                vol.Required(
                    CONF_PASSWORD,
                    default=cur.get(CONF_PASSWORD, self._detected.get("password_used", "")),
                )
            ] = _password_selector()

        fields[vol.Optional(CONF_NAME, default=cur.get(CONF_NAME, default_name))] = str
        fields[vol.Required("amp_size", default=cur.get("amp_size", default_size))] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    selector.SelectOptionDict(value=k, label=v)
                    for k, v in _AMP_SIZE_LABELS.items()
                ],
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )
        fields[vol.Required("source_list", default=cur.get("source_list", default_sources))] = selector.TextSelector(
            selector.TextSelectorConfig(multiline=True)
        )
        if mgr_cls.supports_tone_eq:
            fields[vol.Optional("enable_eq", default=cur.get("enable_eq", False))] = bool
        if mgr_cls.supports_dsp_preset:
            fields[vol.Optional(CONF_ENABLE_DSP_PRESET, default=cur.get(CONF_ENABLE_DSP_PRESET, True))] = bool

        fields[vol.Optional("udp_timeout", default=cur.get("udp_timeout", DEFAULT_UDP_TIMEOUT))] = (
            selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0.25,
                    max=5.0,
                    step=0.25,
                    mode=selector.NumberSelectorMode.SLIDER,
                )
            )
        )
        return self.async_show_form(step_id="details", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_zones(self, user_input=None):
        """Step 3: Zone naming step (pre-populated from Episode `get_outputname` when available)."""
        if user_input is not None:
            for key, zone_name in user_input.items():
                if zone_name.strip():
                    await self.hass.config_entries.flow.async_init(
                        DOMAIN,
                        context={"source": config_entries.SOURCE_IMPORT},
                        data={
                            **self.init_info,
                            "channel": int(key.replace("zone", "")),
                            "zone_custom_name": zone_name.strip(),
                        },
                    )
            return self.async_abort(reason="bulk_add_success")

        zone_names = self._detected.get("zone_names") or []
        zone_total = int(self.init_info.get("amp_size", 8))
        fields = {
            vol.Optional(
                f"zone{i}",
                default=zone_names[i - 1] if i <= len(zone_names) and zone_names[i - 1] else f"Zone {i}",
            ): str
            for i in range(1, zone_total + 1)
        }
        return self.async_show_form(step_id="zones", data_schema=vol.Schema(fields))

    async def async_step_import(self, data):
        """Create entry with v27 prefix to ensure clean registration."""
        await self.async_set_unique_id(f"v27_{data[CONF_HOST]}_ch{data['channel']}")
        self._abort_if_unique_id_configured(reload_on_update=False)
        return self.async_create_entry(title=data["zone_custom_name"], data=data)


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Standalone options flow handler with capability-gated menus for Control4 & Episode hardware."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize with a private entry reference."""
        self._entry = config_entry

    def _amp_type(self) -> str:
        return str(self._entry.data.get(CONF_AMP_TYPE) or DEFAULT_AMP_TYPE)

    def _manager_cls(self):
        return get_manager_class(self._amp_type())

    async def async_step_init(self, user_input=None):
        """Manage the capability-gated settings menu."""
        menu_options = [
            "zone_settings",
            "input_links",
            "advanced_features",
        ]
        if self._manager_cls().supports_parametric_eq:
            menu_options.append("parametric_eq")
        return self.async_show_menu(step_id="init", menu_options=menu_options)

    def _same_host_entries(self):
        host = self._entry.data.get(CONF_HOST)
        return [
            e
            for e in self.hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != self._entry.entry_id and e.data.get(CONF_HOST) == host
        ]

    async def async_step_zone_settings(self, user_input=None):
        is_episode = self._amp_type() == AMP_TYPE_EPISODE_AMP

        if user_input is not None:
            sync_timeout = user_input.pop("copy_timeout_to_all", False)
            return_to_menu = user_input.pop("return_to_menu", False)

            if is_episode:
                user_input[CONF_USERNAME] = (
                    user_input.get(CONF_USERNAME) or DEFAULT_EPISODE_USERNAME
                ).strip()
                submitted_pw = user_input.get(CONF_PASSWORD, "")
                if submitted_pw == REDACTED_PASSWORD:
                    user_input[CONF_PASSWORD] = self._entry.data.get(CONF_PASSWORD, "")

            new_data = {**self._entry.data, **user_input}
            self.hass.config_entries.async_update_entry(self._entry, data=new_data)

            if sync_timeout or is_episode:
                for entry in self._same_host_entries():
                    shared_updates: dict = {}
                    if sync_timeout:
                        shared_updates["udp_timeout"] = user_input.get("udp_timeout", DEFAULT_UDP_TIMEOUT)
                    if is_episode:
                        shared_updates[CONF_USERNAME] = new_data.get(CONF_USERNAME, DEFAULT_EPISODE_USERNAME)
                        shared_updates[CONF_PASSWORD] = new_data.get(CONF_PASSWORD, "")
                    if shared_updates:
                        self.hass.config_entries.async_update_entry(entry, data={**entry.data, **shared_updates})

            if return_to_menu:
                return await self.async_step_init()
            return self.async_create_entry(title="", data=None)

        fields: dict = {
            vol.Required("zone_custom_name", default=self._entry.data.get("zone_custom_name", "")): str,
            vol.Required("on_volume", default=self._entry.data.get("on_volume", 50)): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=100)
            ),
        }
        if is_episode:
            has_saved_pw = bool(self._entry.data.get(CONF_PASSWORD))
            fields[
                vol.Required(
                    CONF_USERNAME,
                    default=self._entry.data.get(CONF_USERNAME, DEFAULT_EPISODE_USERNAME),
                )
            ] = str
            fields[
                vol.Optional(
                    CONF_PASSWORD,
                    default=REDACTED_PASSWORD if has_saved_pw else "",
                )
            ] = _password_selector()

        fields[
            vol.Optional(
                "udp_timeout",
                default=self._entry.data.get("udp_timeout", DEFAULT_UDP_TIMEOUT),
            )
        ] = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0.25,
                max=5.0,
                step=0.25,
                mode=selector.NumberSelectorMode.SLIDER,
            )
        )
        fields[vol.Optional("copy_timeout_to_all", default=False)] = bool
        fields[vol.Optional("return_to_menu", default=False)] = bool

        return self.async_show_form(step_id="zone_settings", data_schema=vol.Schema(fields))

    async def async_step_input_links(self, user_input=None):
        """Configure input names and link physical inputs to Home Assistant media_player entities."""
        is_episode = self._amp_type() == AMP_TYPE_EPISODE_AMP
        raw_sources = self._entry.data.get("source_list", "")
        sources = [s.strip() for s in raw_sources.split("\n") if s.strip()]
        input_count = max(min(len(sources), 16), 4)

        if user_input is not None:
            copy_all = user_input.pop("copy_to_all", True)
            return_to_menu = user_input.pop("return_to_menu", False)
            refresh_ep = user_input.pop("refresh_episode_input_names", False)

            resolved_sources = user_input.get("source_list", raw_sources)
            if is_episode and refresh_ep:
                store = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id, {})
                manager = store.get("manager")
                if manager is not None:
                    live_names = await manager.async_get_input_names()
                    if live_names:
                        resolved_sources = "\n".join(live_names)

            updates: dict = {
                "source_list": resolved_sources,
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
            if return_to_menu:
                return await self.async_step_init()
            return self.async_create_entry(title="", data=None)

        existing_links = parse_input_links(self._entry.data)
        fields: dict = {
            vol.Required("source_list", default=raw_sources): selector.TextSelector(
                selector.TextSelectorConfig(multiline=True)
            )
        }
        if is_episode:
            fields[vol.Optional("refresh_episode_input_names", default=False)] = bool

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
        fields[vol.Optional("return_to_menu", default=False)] = bool

        return self.async_show_form(step_id="input_links", data_schema=vol.Schema(fields))

    async def async_step_advanced_features(self, user_input=None):
        """Capability-gated opt-in hardware, EQ/DSP, polling, and availability controls."""
        mgr_cls = self._manager_cls()
        is_episode = self._amp_type() == AMP_TYPE_EPISODE_AMP
        errors: dict[str, str] = {}
        invalid_volume_default: str | None = None

        if user_input is not None:
            copy_all = user_input.pop("copy_to_all", True)
            return_to_menu = user_input.pop("return_to_menu", False)

            if mgr_cls.supports_volume_scale and CONF_VOLUME_MAX_BYTE in user_input:
                raw_max_byte = user_input[CONF_VOLUME_MAX_BYTE]
                try:
                    user_input[CONF_VOLUME_MAX_BYTE] = parse_volume_max_byte(raw_max_byte)
                except ValueError:
                    errors[CONF_VOLUME_MAX_BYTE] = "invalid_volume_max_byte"
                    invalid_volume_default = str(raw_max_byte)

            if not errors:
                self.hass.config_entries.async_update_entry(self._entry, data={**self._entry.data, **user_input})
                if copy_all:
                    for entry in self._same_host_entries():
                        self.hass.config_entries.async_update_entry(entry, data={**entry.data, **user_input})
                if return_to_menu:
                    return await self.async_step_init()
                return self.async_create_entry(title="", data=None)

        fields: dict = {}
        if mgr_cls.supports_tone_eq:
            fields[vol.Optional("enable_eq", default=self._entry.data.get("enable_eq", False))] = bool
            fields[
                vol.Optional(
                    CONF_POLL_EQ_STATE,
                    default=self._entry.data.get(CONF_POLL_EQ_STATE, False),
                )
            ] = bool

        if mgr_cls.supports_parametric_eq:
            fields[
                vol.Optional(
                    CONF_ENABLE_PARAMETRIC_EQ,
                    default=self._entry.data.get(CONF_ENABLE_PARAMETRIC_EQ, False),
                )
            ] = bool

        if mgr_cls.supports_dsp_preset:
            fields[
                vol.Optional(
                    CONF_ENABLE_DSP_PRESET,
                    default=self._entry.data.get(CONF_ENABLE_DSP_PRESET, True),
                )
            ] = bool

        if mgr_cls.supports_output_mode:
            fields[
                vol.Optional(
                    CONF_ENABLE_OUTPUT_MODE,
                    default=self._entry.data.get(CONF_ENABLE_OUTPUT_MODE, False),
                )
            ] = bool

        if mgr_cls.supports_power_save:
            fields[
                vol.Optional(
                    CONF_ENABLE_POWER_SAVE_SWITCH,
                    default=self._entry.data.get(CONF_ENABLE_POWER_SAVE_SWITCH, False),
                )
            ] = bool

        if mgr_cls.supports_input_gains:
            fields[
                vol.Optional(
                    CONF_ENABLE_INPUT_GAINS,
                    default=self._entry.data.get(CONF_ENABLE_INPUT_GAINS, False),
                )
            ] = bool
            if not is_episode:
                fields[
                    vol.Optional(
                        CONF_INPUT_GAIN_PROTOCOL,
                        default=self._entry.data.get(CONF_INPUT_GAIN_PROTOCOL, INPUT_GAIN_PROTOCOL_LEGACY),
                    )
                ] = selector.SelectSelector(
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
                )

        if mgr_cls.supports_volume_scale:
            cur_max_byte = normalize_volume_max_byte(self._entry.data.get(CONF_VOLUME_MAX_BYTE))
            vol_options = [
                selector.SelectOptionDict(
                    value=str(CONTROL4_VOLUME_MAX_BYTE_DEFAULT),
                    label="Standard — 0xFF / 255 (0x9B–0xFF, default)",
                ),
                selector.SelectOptionDict(
                    value=str(CONTROL4_VOLUME_MAX_BYTE_D8),
                    label="C4-16AMP3-B Reduced — 0xD8 / 216 (0x9B–0xD8)",
                ),
            ]
            if cur_max_byte not in (CONTROL4_VOLUME_MAX_BYTE_DEFAULT, CONTROL4_VOLUME_MAX_BYTE_D8):
                vol_options.append(
                    selector.SelectOptionDict(
                        value=str(cur_max_byte),
                        label=f"Custom — 0x{cur_max_byte:02X} / {cur_max_byte} (0x9B–0x{cur_max_byte:02X})",
                    )
                )
            default_vol_opt = invalid_volume_default if invalid_volume_default is not None else str(cur_max_byte)
            fields[
                vol.Optional(
                    CONF_VOLUME_MAX_BYTE,
                    default=default_vol_opt,
                )
            ] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=vol_options,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                )
            )

        fields[
            vol.Optional(
                CONF_MARK_UNAVAILABLE,
                default=self._entry.data.get(CONF_MARK_UNAVAILABLE, False),
            )
        ] = bool

        if mgr_cls.supports_push_events:
            fields[
                vol.Optional(
                    CONF_ENABLE_PUSH_EVENTS,
                    default=self._entry.data.get(CONF_ENABLE_PUSH_EVENTS, False),
                )
            ] = bool

        fields[vol.Optional("copy_to_all", default=True)] = bool
        fields[vol.Optional("return_to_menu", default=False)] = bool

        return self.async_show_form(step_id="advanced_features", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_parametric_eq(self, user_input=None):
        """Read and write 5-band Parametric EQ + Bass/Treble shelf frequencies directly."""
        if not self._manager_cls().supports_parametric_eq:
            return await self.async_step_init()

        store = self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id, {})
        manager = store.get("manager")
        channel = self._entry.data.get("channel", 1)

        if user_input is not None:
            return_to_menu = bool(user_input.get("return_to_menu", False))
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
            if return_to_menu:
                return await self.async_step_init()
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
        fields[vol.Optional("return_to_menu", default=False)] = bool

        return self.async_show_form(step_id="parametric_eq", data_schema=vol.Schema(fields))
