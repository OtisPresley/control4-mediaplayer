"""Unit tests for configurable Control4 hardware volume ceiling and v01 handling."""

import unittest
from unittest.mock import AsyncMock, MagicMock

try:
    import homeassistant  # noqa: F401
except ModuleNotFoundError:
    import tests.test_advanced_features  # noqa: F401

from custom_components.control4_mediaplayer import manager as mgr_mod  # noqa: E402
from custom_components.control4_mediaplayer.config_flow import OptionsFlowHandler  # noqa: E402
from custom_components.control4_mediaplayer.const import (  # noqa: E402
    AMP_TYPE_CONTROL4_AMP,
    AMP_TYPE_CONTROL4_MATRIX,
    AMP_TYPE_EPISODE_AMP,
    CONF_AMP_TYPE,
    CONF_VOLUME_MAX_BYTE,
    CONTROL4_VOLUME_MAX_BYTE_D8,
    DOMAIN,
)
from custom_components.control4_mediaplayer.media_player import C4MediaPlayer  # noqa: E402
from custom_components.control4_mediaplayer.number import C4MaxVolumeNumber  # noqa: E402


class TestControl4VolumeScaleAndOptions(unittest.IsolatedAsyncioTestCase):
    async def test_media_player_d8_scaling_push_and_v01_rejection(self):
        hass = MagicMock()
        entry = MagicMock()
        entry.entry_id = "d8_entry"
        entry.data = {
            "host": "10.0.12.50",
            "port": 8750,
            "channel": 1,
            "zone_custom_name": "Living Room",
            "name": "C4-16AMP3-B",
            "source_list": "Input 1\nInput 2",
            "on_volume": 100,
            CONF_AMP_TYPE: AMP_TYPE_CONTROL4_AMP,
            CONF_VOLUME_MAX_BYTE: CONTROL4_VOLUME_MAX_BYTE_D8,
        }

        mgr = mgr_mod.create_amp_manager(entry.data)
        mgr.async_send_command = AsyncMock(return_value="0r2a10 000")
        mgr.async_status = AsyncMock(return_value={"ain": [1], "avol": [0xD8], "amut": [0]})
        hass.data = {DOMAIN: {"d8_entry": {"manager": mgr}}}

        mp = C4MediaPlayer("10.0.12.50", 8750, 1, "Living Room", entry, mgr)
        mp.hass = hass
        mp.entity_id = "media_player.living_room"
        mp.async_write_ha_state = MagicMock()
        hass.data[DOMAIN]["d8_entry"]["media_player"] = mp

        max_vol = C4MaxVolumeNumber(hass, entry, mgr, "10.0.12.50", 1, MagicMock(), "Living Room")
        max_vol.entity_id = "number.living_room_max_volume"
        hass.data[DOMAIN]["d8_entry"]["max_volume_entity"] = max_vol

        # 100% sends 0xd8
        await mp.async_set_volume_level(1.0)
        mgr.async_send_command.assert_called_with("c4.amp.chvol 01 d8")
        self.assertEqual(mp.volume_level, 1.0)

        # Polling avol=[0xd8] reads back 1.0
        mp._volume = 0.25
        await mp.async_update()
        self.assertEqual(mp.volume_level, 1.0)

        # Unsolicited push frame decodes with 0xd8 ceiling
        mp._volume = 0.1
        mp._handle_push_frame({"command": "c4.amp.chvol", "zone": 1, "values": [0xD8]})
        self.assertEqual(mp.volume_level, 1.0)

        # Turn-on at 100% capped by max_volume sends 0xd8 and never exceeds it
        mgr.async_send_command.reset_mock()
        await max_vol.async_set_native_value(100.0)
        await mp.async_turn_on()
        mgr.async_send_command.assert_any_call("c4.amp.chvol 01 d8")
        self.assertEqual(mp.volume_level, 1.0)

        # If the amp refuses a volume change with v01, keep prior volume unchanged
        mp._volume = 0.5
        mp._amp._volume = 0.5
        mgr.async_send_command = AsyncMock(return_value="0r2a59 v01")
        await mp.async_set_volume_level(0.8)
        self.assertEqual(mp.volume_level, 0.5)
        self.assertEqual(mp._amp._volume, 0.5)

    async def test_options_flow_volume_max_byte_gating_propagation_and_validation(self):
        def _make_flow(amp_type: str):
            e1 = MagicMock(
                entry_id="e1",
                data={
                    "host": "10.0.12.50",
                    "port": 8750 if amp_type != AMP_TYPE_EPISODE_AMP else 8080,
                    "channel": 1,
                    "zone_custom_name": "Zone 1",
                    CONF_AMP_TYPE: amp_type,
                },
            )
            e2 = MagicMock(
                entry_id="e2",
                data={**e1.data, "channel": 2, "zone_custom_name": "Zone 2"},
            )
            hass = MagicMock()
            hass.config_entries.async_entries.return_value = [e1, e2]
            hass.config_entries.async_update_entry.side_effect = lambda e, data=None, **kw: setattr(e, "data", data)
            flow = OptionsFlowHandler(e1)
            flow.hass = hass
            flow.async_show_menu = lambda **kw: {"type": "menu", **kw}
            flow.async_show_form = lambda **kw: {"type": "form", **kw}
            flow.async_create_entry = lambda **kw: {"type": "create_entry", **kw}
            return flow, e1, e2

        # Hidden on Episode amps
        ep_flow, _, _ = _make_flow(AMP_TYPE_EPISODE_AMP)
        ep_form = await ep_flow.async_step_advanced_features()
        ep_keys = {k.schema for k in ep_form["data_schema"].schema}
        self.assertNotIn(CONF_VOLUME_MAX_BYTE, ep_keys)

        # Shown on Control4 Matrix Switch
        mtx_flow, _, _ = _make_flow(AMP_TYPE_CONTROL4_MATRIX)
        mtx_form = await mtx_flow.async_step_advanced_features()
        mtx_keys = {k.schema for k in mtx_form["data_schema"].schema}
        self.assertIn(CONF_VOLUME_MAX_BYTE, mtx_keys)

        # Shown on Control4 Matrix Amp; invalid input rejected without modifying entries
        amp_flow, e1, e2 = _make_flow(AMP_TYPE_CONTROL4_AMP)
        amp_form = await amp_flow.async_step_advanced_features()
        amp_keys = {k.schema for k in amp_form["data_schema"].schema}
        self.assertIn(CONF_VOLUME_MAX_BYTE, amp_keys)

        for bad in ("155", "0x9b", "999", "bogus"):
            err_res = await amp_flow.async_step_advanced_features(
                {CONF_VOLUME_MAX_BYTE: bad, "copy_to_all": True, "return_to_menu": False}
            )
            self.assertEqual(err_res["type"], "form")
            self.assertEqual(err_res["errors"], {CONF_VOLUME_MAX_BYTE: "invalid_volume_max_byte"})
            self.assertNotIn(CONF_VOLUME_MAX_BYTE, e1.data)
            self.assertNotIn(CONF_VOLUME_MAX_BYTE, e2.data)

        # Valid hex input parses to int and copies to sibling entries
        ok_res = await amp_flow.async_step_advanced_features(
            {CONF_VOLUME_MAX_BYTE: "0xd8", "copy_to_all": True, "return_to_menu": False}
        )
        self.assertEqual(ok_res["type"], "create_entry")
        self.assertEqual(e1.data[CONF_VOLUME_MAX_BYTE], 216)
        self.assertEqual(e2.data[CONF_VOLUME_MAX_BYTE], 216)
