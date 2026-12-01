"""Unit tests for Triad-parity features and opt-in Control4 hardware controls."""

import asyncio
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

# Ensure HA stubs exist when running outside pytest-homeassistant-custom-component
try:
    import homeassistant  # noqa: F401
    HAS_HOMEASSISTANT = True
except ModuleNotFoundError:
    HAS_HOMEASSISTANT = False

if not HAS_HOMEASSISTANT:
    # Ensure base stubs are loaded via test_volume_capping first
    import tests.test_volume_capping  # noqa: F401

    ha_mp = sys.modules["homeassistant.components.media_player"]
    if not hasattr(ha_mp, "MediaPlayerDeviceClass"):
        class DummyMediaPlayerDeviceClass:
            SPEAKER = "speaker"
        ha_mp.MediaPlayerDeviceClass = DummyMediaPlayerDeviceClass
    feat = ha_mp.MediaPlayerEntityFeature
    for idx, name in enumerate(("SEEK", "PLAY", "PAUSE", "STOP", "NEXT_TRACK", "PREVIOUS_TRACK"), start=6):
        if not hasattr(feat, name):
            setattr(feat, name, 1 << idx)

    if "homeassistant.components.select" not in sys.modules:
        ha_sel = ModuleType("homeassistant.components.select")
        class DummySelectEntity:
            def async_write_ha_state(self):
                pass
            @property
            def current_option(self):
                return getattr(self, "_attr_current_option", None)
            @property
            def options(self):
                return getattr(self, "_attr_options", [])
        ha_sel.SelectEntity = DummySelectEntity
        sys.modules["homeassistant.components.select"] = ha_sel

    if "homeassistant.components.switch" not in sys.modules:
        ha_sw = ModuleType("homeassistant.components.switch")
        class DummySwitchEntity:
            def async_write_ha_state(self):
                pass
            @property
            def is_on(self):
                return getattr(self, "_attr_is_on", False)
        ha_sw.SwitchEntity = DummySwitchEntity
        sys.modules["homeassistant.components.switch"] = ha_sw

    if "homeassistant.components.button" not in sys.modules:
        ha_btn = ModuleType("homeassistant.components.button")
        class DummyButtonEntity:
            pass
        ha_btn.ButtonEntity = DummyButtonEntity
        sys.modules["homeassistant.components.button"] = ha_btn

    if "voluptuous" not in sys.modules:
        vol_mod = ModuleType("voluptuous")
        class _Marker:
            def __init__(self, schema, **_kwargs):
                self.schema = schema
            def __hash__(self):
                return hash(self.schema)
            def __eq__(self, other):
                return isinstance(other, _Marker) and self.schema == other.schema
        class _Schema:
            def __init__(self, schema):
                self.schema = schema
        vol_mod.Schema = _Schema
        vol_mod.Required = _Marker
        vol_mod.Optional = _Marker
        vol_mod.In = lambda v: v
        vol_mod.All = lambda *a: a
        vol_mod.Coerce = lambda t: t
        vol_mod.Range = lambda **_kw: None
        sys.modules["voluptuous"] = vol_mod

    ha_ce = sys.modules["homeassistant.config_entries"]
    if not hasattr(ha_ce, "ConfigFlow"):
        class DummyConfigFlow:
            def __init_subclass__(cls, **_kwargs):
                pass
        ha_ce.ConfigFlow = DummyConfigFlow
    if not hasattr(ha_ce, "OptionsFlow"):
        class DummyOptionsFlow:
            pass
        ha_ce.OptionsFlow = DummyOptionsFlow
    if not hasattr(ha_ce, "SOURCE_IMPORT"):
        ha_ce.SOURCE_IMPORT = "import"

    ha_const = sys.modules["homeassistant.const"]
    for cname, cval in (("CONF_HOST", "host"), ("CONF_NAME", "name"), ("CONF_PORT", "port")):
        if not hasattr(ha_const, cname):
            setattr(ha_const, cname, cval)

    ha_core = sys.modules["homeassistant.core"]
    if not hasattr(ha_core, "callback"):
        def _mock_callback(fn):
            fn._hass_callback = True
            return fn
        ha_core.callback = _mock_callback

    if "homeassistant.helpers.selector" not in sys.modules:
        sel_mod = ModuleType("homeassistant.helpers.selector")
        class _Sel:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
        sel_mod.TextSelector = _Sel
        sel_mod.TextSelectorConfig = _Sel
        sel_mod.NumberSelector = _Sel
        sel_mod.NumberSelectorConfig = _Sel
        sel_mod.NumberSelectorMode = SimpleNamespace(SLIDER="slider")
        sel_mod.EntitySelector = _Sel
        sel_mod.EntitySelectorConfig = _Sel
        sel_mod.SelectSelector = _Sel
        sel_mod.SelectSelectorConfig = _Sel
        sel_mod.SelectSelectorMode = SimpleNamespace(DROPDOWN="dropdown")
        sel_mod.SelectOptionDict = dict
        sys.modules["homeassistant.helpers.selector"] = sel_mod
        sys.modules["homeassistant.helpers"].selector = sel_mod

from custom_components.control4_mediaplayer import button as button_mod  # noqa: E402
from custom_components.control4_mediaplayer import diagnostics as diag_mod  # noqa: E402
from custom_components.control4_mediaplayer import manager as mgr_mod  # noqa: E402
from custom_components.control4_mediaplayer import number as number_mod  # noqa: E402
from custom_components.control4_mediaplayer import select as select_mod  # noqa: E402
from custom_components.control4_mediaplayer import switch as switch_mod  # noqa: E402
from custom_components.control4_mediaplayer.const import (  # noqa: E402
    CONF_AUTO_NAME_LINKED_INPUTS,
    CONF_ENABLE_INPUT_GAINS,
    CONF_ENABLE_OUTPUT_MODE,
    CONF_ENABLE_PARAMETRIC_EQ,
    CONF_ENABLE_POWER_SAVE_SWITCH,
    CONF_FORWARD_LINKED_TRANSPORT,
    CONF_INPUT_GAIN_PROTOCOL,
    CONF_MARK_UNAVAILABLE,
    CONF_POLL_EQ_STATE,
    DEFAULT_PEQ_BANDS,
    DOMAIN,
    INPUT_GAIN_PROTOCOL_IGAIN,
    INPUT_GAIN_PROTOCOL_LEGACY,
)
from custom_components.control4_mediaplayer.media_player import C4MediaPlayer  # noqa: E402


class TestProtocolHelpers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mgr_mod._STATUS_CACHE.clear()
        mgr_mod._STATUS_BACKOFF.clear()
        mgr_mod._EQ_STATUS_CACHE.clear()
        mgr_mod._DEVICE_INFO_CACHE.clear()
        mgr_mod._PUSH_LISTENERS.clear()

    def test_parse_signed_list_reply(self):
        got = mgr_mod.parse_signed_list_reply("0r1234 000 c4.amp.abss 00 ff fe 03", "c4.amp.abss")
        self.assertEqual(got, [0, -1, -2, 3])
        self.assertIsNone(mgr_mod.parse_signed_list_reply("0r1234 n01", "c4.amp.abss"))

    def test_parse_and_encode_parametric_eq(self):
        reply = "0r1234 000 c4.amp.eq 01 030605 e80805 000b05 001105 001705"
        bands = mgr_mod.parse_eq_reply(reply)
        self.assertEqual(bands, [(3, 6, 5), (-24, 8, 5), (0, 11, 5), (0, 17, 5), (0, 23, 5)])
        self.assertEqual(mgr_mod.encode_eq_bands(bands), "030605 e80805 000b05 001105 001705")
        with self.assertRaises(ValueError):
            mgr_mod.encode_eq_bands([(0, 6, 5)])

    def test_parse_device_info(self):
        info = mgr_mod.parse_device_info(
            "0r1111 000 c4.sy.info v1_8chanamp:c4-8AMP1-B:00:0f:ff:aa:bb:cc",
            '0r2222 000 c4.sy.fwv "03.24.45"',
        )
        self.assertEqual(info["model"], "C4-8AMP1-B")
        self.assertEqual(info["mac"], "00:0f:ff:aa:bb:cc")
        self.assertEqual(info["sw_version"], "03.24.45")

    def test_has_free_sub_slot_protects_director(self):
        self.assertTrue(mgr_mod.has_free_sub_slot('0r1111 000 c4.sy.sub "ethernet 192.168.1.50:8750" "none"'))
        self.assertFalse(
            mgr_mod.has_free_sub_slot('0r1111 000 c4.sy.sub "ethernet 192.168.1.50:8750" "ethernet 192.168.1.51:8750"')
        )
        self.assertFalse(mgr_mod.has_free_sub_slot("0r1111 n01"))

    def test_parse_push_frame(self):
        parsed = mgr_mod.parse_push_frame("0t0040 sa c4.amp.mute 02 01")
        self.assertEqual(parsed, {"command": "c4.amp.mute", "zone": 2, "values": [1]})
        self.assertIsNone(mgr_mod.parse_push_frame("0r0040 000 c4.amp.ain 01"))

    async def test_input_gain_protocols_and_reset_peq(self):
        mgr = mgr_mod.Control4Manager("10.0.0.5", 8750, 0.05)
        mgr.async_send_command = AsyncMock(return_value="0r2a10 000")
        mgr.async_query = AsyncMock(return_value="0r1234 000 c4.amp.igain 01 fd")

        await mgr.async_set_input_gain(1, -2, protocol=INPUT_GAIN_PROTOCOL_LEGACY)
        mgr.async_send_command.assert_called_with("c4.amp.ingain 01 7e")

        await mgr.async_set_input_gain(1, -2, protocol=INPUT_GAIN_PROTOCOL_IGAIN)
        mgr.async_send_command.assert_called_with("c4.amp.igain 01 fe")

        self.assertEqual(await mgr.async_get_input_gain(1), -3)

        mgr.async_send_command.reset_mock()
        await mgr.async_reset_parametric_eq(2)
        sent = [c.args[0] for c in mgr.async_send_command.call_args_list]
        self.assertEqual(
            sent,
            [
                "c4.amp.eq 02 000605 000805 000b05 001105 001705",
                "c4.amp.bassgain 02 00",
                "c4.amp.trebgain 02 00",
                "c4.amp.bassfreq 02 08",
                "c4.amp.trebfreq 02 18",
            ],
        )

    async def test_push_listener_refuses_when_slots_full_and_dispatches_frames(self):
        mgr = mgr_mod.Control4Manager("10.0.0.5", 8750, 0.05)
        mgr.async_query = AsyncMock(
            return_value='0r1111 000 c4.sy.sub "ethernet 10.0.0.2:8750" "ethernet 10.0.0.3:8750"'
        )
        listener = mgr.get_or_create_push_listener()
        self.assertFalse(await listener.async_start(mgr))
        self.assertFalse(listener.active)

        seen = []
        listener.add_callback(seen.append)
        mgr_mod._STATUS_CACHE[("10.0.0.5", 8750)] = (0.0, {"ain": [1]})
        listener.handle_frame("0t0042 sa c4.amp.out 01 03")
        self.assertEqual(seen, [{"command": "c4.amp.out", "zone": 1, "values": [3]}])
        self.assertNotIn(("10.0.0.5", 8750), mgr_mod._STATUS_CACHE)


class TestLinkedInputsAndOptInEntities(unittest.IsolatedAsyncioTestCase):
    def _make_hass(self, entry_id, manager, states_map=None):
        hass = MagicMock()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        hass.data = {DOMAIN: {entry_id: {"manager": manager}}, "entity_registry": ent_reg}
        states_map = states_map or {}
        hass.states.get = lambda eid: states_map.get(eid)
        hass.services.async_call = AsyncMock()
        return hass

    async def test_defaults_preserve_non_breaking_behavior(self):
        manager = MagicMock()
        manager.is_offline = MagicMock(return_value=True)
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {
            "host": "10.0.0.5",
            "port": 8750,
            "channel": 1,
            "zone_custom_name": "Kitchen",
            "source_list": "Input 1\nInput 2",
        }
        hass = self._make_hass("e1", manager)
        mp = C4MediaPlayer("10.0.0.5", 8750, 1, "Kitchen", entry, manager)
        mp.hass = hass
        mp.entity_id = "media_player.kitchen"

        # Default mark_unavailable_on_offline is False -> stays available even if offline
        self.assertTrue(mp.available)
        self.assertEqual(mp.source_list, ["Input 1", "Input 2"])

        # Default opt-in platforms register zero entities
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        hass.data["entity_registry"] = ent_reg
        added = []
        await select_mod.async_setup_entry(hass, entry, added.extend)
        await switch_mod.async_setup_entry(hass, entry, added.extend)
        await button_mod.async_setup_entry(hass, entry, added.extend)
        self.assertEqual(added, [])

    async def test_mark_unavailable_when_opted_in(self):
        manager = MagicMock()
        manager.is_offline = MagicMock(return_value=True)
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {
            "host": "10.0.0.5",
            "port": 8750,
            "channel": 1,
            CONF_MARK_UNAVAILABLE: True,
        }
        mp = C4MediaPlayer("10.0.0.5", 8750, 1, "Kitchen", entry, manager)
        self.assertFalse(mp.available)
        manager.is_offline.return_value = False
        self.assertTrue(mp.available)

    async def test_linked_input_mirroring_auto_naming_and_transport_forwarding(self):
        manager = MagicMock()
        manager.async_send_command = AsyncMock(return_value="0r2a10 000")
        manager.async_set_power_save = AsyncMock()
        wiim_state = SimpleNamespace(
            state="playing",
            attributes={
                "friendly_name": "WiiM Pro",
                "media_title": "Time",
                "media_artist": "Pink Floyd",
                "media_album_name": "DSOTM",
                "entity_picture": "/api/media_player_proxy/wiim",
                "media_position": 42.0,
                "media_duration": 413,
            },
        )
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {
            "host": "10.0.0.5",
            "port": 8750,
            "channel": 1,
            "zone_custom_name": "Kitchen",
            "source_list": "Input 1\nInput 2",
            "link_input_2": "media_player.wiim_pro",
            CONF_AUTO_NAME_LINKED_INPUTS: True,
            CONF_FORWARD_LINKED_TRANSPORT: True,
        }
        hass = self._make_hass("e1", manager, {"media_player.wiim_pro": wiim_state})
        mp = C4MediaPlayer("10.0.0.5", 8750, 1, "Kitchen", entry, manager)
        mp.hass = hass
        mp.entity_id = "media_player.kitchen"

        self.assertEqual(mp.source_list, ["Input 1", "WiiM Pro"])

        # Turn on straight to linked player via turn_on_with_source
        await mp.async_turn_on_with_source("media_player.wiim_pro")
        self.assertEqual(mp.state, "playing")
        self.assertEqual(mp.source, "WiiM Pro")
        self.assertEqual(mp.media_title, "Time")
        self.assertEqual(mp.media_artist, "Pink Floyd")
        self.assertEqual(mp.entity_picture, "/api/media_player_proxy/wiim")
        self.assertEqual(mp.extra_state_attributes["linked_input_entity_id"], "media_player.wiim_pro")

        # Forwarded seek and pause call HA service on the linked entity
        await mp.async_media_seek(100.0)
        hass.services.async_call.assert_any_call(
            "media_player", "media_seek", {"entity_id": "media_player.wiim_pro", "seek_position": 100.0}, blocking=True
        )
        await mp.async_media_pause()
        hass.services.async_call.assert_any_call(
            "media_player", "media_pause", {"entity_id": "media_player.wiim_pro"}, blocking=True
        )

        # Unlinked entity raises ValueError
        with self.assertRaises(ValueError):
            await mp.async_turn_on_with_source("media_player.unknown")

    async def test_poll_eq_state_reads_live_and_skips_startup_overwrite(self):
        manager = MagicMock()
        manager.async_send_command = AsyncMock()
        manager.async_eq_status = AsyncMock(return_value={"bass": [4], "treble": [-2], "balance": [1]})
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {
            "host": "10.0.0.5",
            "port": 8750,
            "channel": 1,
            "zone_custom_name": "Kitchen",
            "enable_eq": True,
            CONF_POLL_EQ_STATE: True,
        }
        hass = self._make_hass("e1", manager)
        eq = number_mod.C4EQNumber(
            hass, entry, manager, "10.0.0.5", 1, MagicMock(), "Kitchen",
            name_suffix="Bass", unique_id_suffix="bass", default_val=0.0,
            config_key="bass", min_value=-12, max_value=12, cmd_prefix="c4.amp.bassgain",
            poll_eq=True,
        )
        eq.entity_id = "number.kitchen_bass"
        eq.async_get_last_number_data = AsyncMock(return_value=SimpleNamespace(native_value=-7.0))

        await eq.async_update()
        await eq.async_added_to_hass()
        self.assertEqual(eq.native_value, 4.0)
        manager.async_send_command.assert_not_called()

    async def test_opt_in_select_switch_button_and_peq_entities(self):
        manager = MagicMock()
        manager.async_set_mode = AsyncMock()
        manager.async_set_bass_freq = AsyncMock()
        manager.async_set_treble_freq = AsyncMock()
        manager.async_get_shelf_freqs = AsyncMock(return_value={"bass_freq": 0x05, "treble_freq": 0x16})
        manager.async_set_power_save = AsyncMock()
        manager.async_get_power_save = AsyncMock(return_value=True)
        manager.async_reset_parametric_eq = AsyncMock()
        manager.async_get_parametric_eq = AsyncMock(return_value=list(DEFAULT_PEQ_BANDS))
        manager.async_set_parametric_eq = AsyncMock()
        manager.async_get_input_gain = AsyncMock(return_value=-4)
        manager.async_set_input_gain = AsyncMock()

        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {
            "host": "10.0.0.5",
            "port": 8750,
            "channel": 1,
            "name": "Matrix Amp",
            "zone_custom_name": "Kitchen",
            "source_list": "WiiM\nTV",
            CONF_ENABLE_OUTPUT_MODE: True,
            CONF_ENABLE_POWER_SAVE_SWITCH: True,
            CONF_ENABLE_PARAMETRIC_EQ: True,
            CONF_ENABLE_INPUT_GAINS: True,
            CONF_INPUT_GAIN_PROTOCOL: INPUT_GAIN_PROTOCOL_IGAIN,
        }
        hass = self._make_hass("e1", manager)

        selects = []
        await select_mod.async_setup_entry(hass, entry, selects.extend)
        self.assertEqual(len(selects), 3)  # Output Mode + Bass Shelf + Treble Shelf
        mode_sel = selects[0]
        mode_sel.hass = hass
        mode_sel.entity_id = "select.kitchen_output_mode"
        await mode_sel.async_select_option("Mono Summed")
        manager.async_set_mode.assert_called_with(1, "mono_summed")

        bass_sel = selects[1]
        bass_sel.hass = hass
        bass_sel.entity_id = "select.kitchen_bass_shelf_freq"
        await bass_sel.async_update()
        self.assertEqual(bass_sel.current_option, "63 Hz")
        await bass_sel.async_select_option("80 Hz")
        manager.async_set_bass_freq.assert_called_with(1, 0x06)

        switches = []
        await switch_mod.async_setup_entry(hass, entry, switches.extend)
        self.assertEqual(len(switches), 1)
        psave = switches[0]
        psave.hass = hass
        psave.entity_id = "switch.matrix_amp_power_save"
        await psave.async_update()
        self.assertTrue(psave.is_on)
        await psave.async_turn_off()
        manager.async_set_power_save.assert_called_with(False)

        buttons = []
        await button_mod.async_setup_entry(hass, entry, buttons.extend)
        self.assertEqual(len(buttons), 1)
        await buttons[0].async_press()
        manager.async_reset_parametric_eq.assert_called_with(1)

        numbers = []
        await number_mod.async_setup_entry(hass, entry, lambda ents, update_before_add=False: numbers.extend(ents))
        # 1 Max Volume + 5 PEQ bands + 2 Input Gains = 8
        self.assertEqual(len(numbers), 8)
        peq1 = next(e for e in numbers if isinstance(e, number_mod.C4PEQBandGainNumber) and e._band_num == 1)
        peq1.hass = hass
        peq1.entity_id = "number.kitchen_peq_1"
        await peq1.async_set_native_value(-3.0)
        expected_bands = [(-3, 0x06, 0x05), *DEFAULT_PEQ_BANDS[1:]]
        manager.async_set_parametric_eq.assert_called_with(1, expected_bands)

        in1 = next(e for e in numbers if isinstance(e, number_mod.C4InputGainNumber) and e._input_num == 1)
        in1.hass = hass
        in1.entity_id = "number.matrix_amp_input_1_gain"
        await in1.async_update()
        self.assertEqual(in1.native_value, -4.0)

    async def test_diagnostics_redacts_sensitive_fields(self):
        manager = mgr_mod.Control4Manager("10.0.0.5", 8750, 0.5)
        mgr_mod._DEVICE_INFO_CACHE[("10.0.0.5", 8750)] = {
            "model": "C4-16AMP3-B",
            "sw_version": "03.26.52",
            "mac": "00:0f:ff:11:22:33",
            "raw_info": "v1_16chanamp:c4-16AMP3-B:00:0f:ff:11:22:33",
        }
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.title = "Kitchen"
        entry.data = {"host": "10.0.0.5", "port": 8750, "channel": 1}
        hass = self._make_hass("e1", manager)
        hass.data[DOMAIN]["e1"]["digital_inputs"] = {1: True, 2: False}

        result = await diag_mod.async_get_config_entry_diagnostics(hass, entry)
        self.assertEqual(result["entry"]["data"]["host"], "**REDACTED**")
        self.assertEqual(result["manager"]["device_info"]["model"], "C4-16AMP3-B")
        self.assertEqual(result["manager"]["device_info"]["mac"], "**REDACTED**")
        self.assertEqual(result["digital_inputs"], {1: True, 2: False})

    async def test_options_flow_reorganized_and_return_to_menu(self):
        from custom_components.control4_mediaplayer.config_flow import OptionsFlowHandler

        entry1 = MagicMock()
        entry1.entry_id = "e1"
        entry1.data = {
            "host": "10.0.0.5",
            "port": 8750,
            "channel": 1,
            "zone_custom_name": "Great Room",
            "source_list": "Input 1\nInput 2\nInput 3\nInput 4",
            "enable_eq": False,
        }
        entry2 = MagicMock()
        entry2.entry_id = "e2"
        entry2.data = {
            "host": "10.0.0.5",
            "port": 8750,
            "channel": 2,
            "zone_custom_name": "Kitchen",
            "source_list": "Input 1\nInput 2\nInput 3\nInput 4",
            "enable_eq": False,
        }

        hass = MagicMock()
        hass.data = {DOMAIN: {}}
        hass.config_entries.async_entries.return_value = [entry1, entry2]

        def _update_entry(e, data=None, **_kwargs):
            if data is not None:
                e.data = data

        hass.config_entries.async_update_entry.side_effect = _update_entry

        flow = OptionsFlowHandler(entry1)
        flow.hass = hass
        flow.async_show_menu = lambda **kw: {"type": "menu", **kw}
        flow.async_show_form = lambda **kw: {"type": "form", **kw}
        flow.async_create_entry = lambda **kw: {"type": "create_entry", **kw}

        # 1. Zone settings: no input_gains/source_list/enable_eq; return_to_menu goes back to init
        form_zone = await flow.async_step_zone_settings()
        zone_keys = {k.schema for k in form_zone["data_schema"].schema}
        self.assertNotIn("input_gains", zone_keys)
        self.assertNotIn("source_list", zone_keys)
        self.assertNotIn("enable_eq", zone_keys)
        self.assertIn("return_to_menu", zone_keys)

        res = await flow.async_step_zone_settings(
            {
                "zone_custom_name": "Great Room",
                "on_volume": 25,
                "udp_timeout": 0.5,
                "copy_timeout_to_all": True,
                "return_to_menu": True,
            }
        )
        self.assertEqual(res["type"], "menu")
        self.assertEqual(res["step_id"], "init")
        self.assertEqual(entry1.data["on_volume"], 25)
        self.assertEqual(entry2.data["udp_timeout"], 0.5)

        # 2. Input links now owns source_list and copies to all zones on same host
        res_links = await flow.async_step_input_links(
            {
                "source_list": "WiiM\nTV\nServer\nBridge",
                "link_input_1": "media_player.wiim",
                CONF_AUTO_NAME_LINKED_INPUTS: True,
                CONF_FORWARD_LINKED_TRANSPORT: True,
                "copy_to_all": True,
                "return_to_menu": True,
            }
        )
        self.assertEqual(res_links["type"], "menu")
        self.assertEqual(entry2.data["source_list"], "WiiM\nTV\nServer\nBridge")
        self.assertEqual(entry2.data["link_input_1"], "media_player.wiim")

        # 3. Advanced features now owns enable_eq and closes when return_to_menu is False
        res_adv = await flow.async_step_advanced_features(
            {
                "enable_eq": True,
                CONF_POLL_EQ_STATE: True,
                "copy_to_all": True,
                "return_to_menu": False,
            }
        )
        self.assertEqual(res_adv["type"], "create_entry")
        self.assertTrue(entry1.data["enable_eq"])
        self.assertTrue(entry2.data["enable_eq"])

    def test_event_callbacks_marked_with_ha_callback(self):
        """State-change and push handlers must carry @callback so HA runs them on the event loop."""
        self.assertTrue(getattr(C4MediaPlayer._handle_linked_state_change, "_hass_callback", False))
        self.assertTrue(getattr(C4MediaPlayer._handle_push_frame, "_hass_callback", False))

    async def test_peq_and_shelf_caching_backoff_and_startup_no_write(self):
        """PEQ/shelf reads cache per zone, respect chassis backoff, and never push on PEQ restore."""
        host = "10.0.0.99"
        port = 8750
        mgr_mod._PEQ_CACHE.clear()
        mgr_mod._SHELF_CACHE.clear()
        mgr_mod._DEVICE_INFO_CACHE.clear()
        mgr_mod._STATUS_BACKOFF.pop((host, port), None)

        mgr = mgr_mod.Control4Manager(host, port, 0.05)
        peq_reply = f"0r1111 000 c4.amp.eq 01 {mgr_mod.encode_eq_bands(DEFAULT_PEQ_BANDS)}"
        mgr.async_query = AsyncMock(side_effect=[peq_reply])

        # Five band reads for zone 1 share a single UDP query via _PEQ_CACHE
        for _ in range(5):
            bands = await mgr.async_get_parametric_eq(1, respect_backoff=True)
            self.assertEqual(len(bands), 5)
        self.assertEqual(mgr.async_query.call_count, 1)

        # Shelf query short-circuits trebfreq when bassfreq times out, and caches the result
        mgr.async_query = AsyncMock(return_value=None)
        shelves = await mgr.async_get_shelf_freqs(1, respect_backoff=True)
        self.assertEqual(shelves, {"bass_freq": None, "treble_freq": None})
        self.assertEqual(mgr.async_query.call_count, 1)
        await mgr.async_get_shelf_freqs(1, respect_backoff=True)
        self.assertEqual(mgr.async_query.call_count, 1)

        # Active chassis backoff skips polling queries immediately without touching UDP
        mgr_mod._PEQ_CACHE.clear()
        mgr_mod._SHELF_CACHE.clear()
        mgr_mod._STATUS_BACKOFF[(host, port)] = (2, asyncio.get_running_loop().time() + 60.0)
        mgr.async_query = AsyncMock(return_value="should_not_be_called")
        self.assertIsNone(await mgr.async_get_parametric_eq(1, respect_backoff=True))
        self.assertEqual(
            await mgr.async_get_shelf_freqs(1, respect_backoff=True),
            {"bass_freq": None, "treble_freq": None},
        )
        self.assertIsNone(await mgr.async_get_power_save(respect_backoff=True))
        self.assertIsNone(await mgr.async_get_input_gain(1, respect_backoff=True))
        mgr.async_query.assert_not_called()
        mgr_mod._STATUS_BACKOFF.pop((host, port), None)

        # Concurrent async_device_info calls across zones share one c4.sy.info probe
        mgr.async_query = AsyncMock(
            side_effect=[
                "0r1111 000 c4.sy.info v1_8chanamp:c4-8AMP1-B:00:0f:ff:aa:bb:cc",
                '0r2222 000 c4.sy.fwv "03.24.45"',
            ]
        )
        r1, r2 = await asyncio.gather(mgr.async_device_info(), mgr.async_device_info())
        self.assertEqual(r1["model"], "C4-8AMP1-B")
        self.assertEqual(r1, r2)
        self.assertEqual(mgr.async_query.call_count, 2)

        # Restoring a PEQ band on startup must NOT write to hardware
        entry = MagicMock()
        entry.entry_id = "e99"
        entry.data = {"host": host, "port": port, "channel": 1, "name": "Amp", "zone_custom_name": "Z1"}
        hass = self._make_hass("e99", mgr)
        mgr.async_set_parametric_eq = AsyncMock()
        mgr.async_get_parametric_eq = AsyncMock()
        peq_ent = number_mod.C4PEQBandGainNumber(hass, entry, mgr, host, 1, {}, "Z1", 1)
        peq_ent.async_get_last_number_data = AsyncMock(return_value=SimpleNamespace(native_value=-2.0))
        await peq_ent.async_added_to_hass()
        self.assertEqual(peq_ent.native_value, -2.0)
        mgr.async_get_parametric_eq.assert_not_called()
        mgr.async_set_parametric_eq.assert_not_called()


if __name__ == "__main__":
    unittest.main()
