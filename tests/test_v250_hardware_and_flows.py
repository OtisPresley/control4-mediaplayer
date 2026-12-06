"""Unit tests for v2.5.0 multi-hardware managers, auto-discovery, config/options flows, and card UI."""

import asyncio
import json
import re
import socket
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Ensure HA stubs exist when running outside pytest-homeassistant-custom-component
try:
    import homeassistant  # noqa: F401
except ModuleNotFoundError:
    import tests.test_advanced_features  # noqa: F401

from custom_components.control4_mediaplayer import (  # noqa: E402
    button as button_mod,
)
from custom_components.control4_mediaplayer import (  # noqa: E402
    diagnostics as diag_mod,
)
from custom_components.control4_mediaplayer import (  # noqa: E402
    manager as mgr_mod,
)
from custom_components.control4_mediaplayer import (  # noqa: E402
    number as number_mod,
)
from custom_components.control4_mediaplayer import (  # noqa: E402
    select as select_mod,
)
from custom_components.control4_mediaplayer import (  # noqa: E402
    switch as switch_mod,
)
from custom_components.control4_mediaplayer.config_flow import (  # noqa: E402
    Control4ConfigFlow,
    OptionsFlowHandler,
)
from custom_components.control4_mediaplayer.const import (  # noqa: E402
    AMP_TYPE_CONTROL4_AMP,
    AMP_TYPE_CONTROL4_MATRIX,
    AMP_TYPE_EPISODE_AMP,
    CONF_AMP_TYPE,
    CONF_ENABLE_DSP_PRESET,
    CONF_ENABLE_INPUT_GAINS,
    CONF_ENABLE_OUTPUT_MODE,
    CONF_ENABLE_PARAMETRIC_EQ,
    CONF_ENABLE_POWER_SAVE_SWITCH,
    CONF_ENABLE_PUSH_EVENTS,
    CONF_PASSWORD,
    CONF_USERNAME,
    DOMAIN,
    INTEGRATION_VERSION,
    REDACTED_PASSWORD,
)
from custom_components.control4_mediaplayer.control4Amp import AmpChannel  # noqa: E402
from custom_components.control4_mediaplayer.media_player import (  # noqa: E402
    C4MediaPlayer,
    build_device_info,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class FakeEpisodeServer:
    """In-memory fake Episode Response DSP Amplifier TCP JSON peer (no real sockets)."""

    def __init__(self, password: str = "secret123") -> None:
        self.password = password
        self.powerstatus = "1"
        self.standby_700 = False
        self.force_402_once = False
        self.force_eof_once = False
        self.ampname = "EA-RSP-12D-100"
        self.sources = ["1", "-1", "0", "-1", "-1", "-1"]
        self.vols = ["45", "20", "30", "25", "25", "25"]
        self.mutes = ["1", "0", "1", "1", "1", "1"]
        self.maxvols = ["90"] * 6
        self.bridges = ["0", "1", "0", "0", "0", "0"]
        self.monos = ["0", "1", "1", "0", "0", "0"]
        self.dsppresets = ["0", "2", "4", "0", "0", "0"]
        self.inputvols = ["50", "65", "50", "50", "50", "50"]
        self.zone_names = ["Kitchen", "Patio", "Den", "Office", "Gym", "Loft"]
        self.input_names = ["WiiM", "Apple TV", "Turntable", "Sonos", "TV", "Aux"]
        self.received: list[dict] = []
        self.connections_opened = 0

    async def open_connection(self, host: str, port: int):
        self.connections_opened += 1
        reader = asyncio.StreamReader()
        logged_in = False
        server = self

        class FakeWriter:
            def __init__(self) -> None:
                self._closed = False

            def is_closing(self) -> bool:
                return self._closed

            def write(self, data: bytes) -> None:
                nonlocal logged_in
                assert data.endswith(b"\x00"), "Outbound Episode JSON frame must end with NULL byte"
                text = data[:-1].decode("utf-8")
                req = json.loads(text)
                server.received.append(req)
                t = req["type"]

                if server.force_eof_once and t != "login":
                    server.force_eof_once = False
                    reader.feed_eof()
                    return

                if t == "login":
                    if req.get("username") == "episode" and req.get("password") == server.password:
                        logged_in = True
                        server._reply(reader, {"type": "login", "status": 200})
                    else:
                        server._reply(reader, {"type": "login", "status": 401})
                    return

                if not logged_in or server.force_402_once:
                    server.force_402_once = False
                    logged_in = False
                    server._reply(reader, {"type": t, "status": 402})
                    return

                if server.standby_700 and t not in ("set_powerstatus", "get_ampname"):
                    server._reply(reader, {"type": t, "status": 700})
                    return

                if t == "get_ampname":
                    server._reply(reader, {"type": t, "status": 200, "value": server.ampname})
                elif t == "get_powerstatus":
                    # Coalesce an unsolicited push adjacent to get_powerstatus without \x00 between them
                    push = json.dumps({"type": "push_heartbeat", "status": 200})
                    body = json.dumps({"type": t, "status": 200, "value": server.powerstatus})
                    reader.feed_data((push + body + "\x00").encode("utf-8"))
                elif t == "set_powerstatus":
                    server.powerstatus = str(req["value"])
                    if server.powerstatus == "1":
                        server.standby_700 = False
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_outputsource1":
                    server._reply(reader, server._indexed(t, server.sources))
                elif t == "set_outputsource1":
                    for item in req["value"]:
                        server.sources[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_outputvol":
                    server._reply(reader, server._indexed(t, server.vols))
                elif t == "set_outputvol":
                    for item in req["value"]:
                        server.vols[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_muteoutput":
                    server._reply(reader, server._indexed(t, server.mutes))
                elif t == "set_muteoutput":
                    for item in req["value"]:
                        server.mutes[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_maxvol":
                    server._reply(reader, server._indexed(t, server.maxvols))
                elif t == "set_maxvol":
                    for item in req["value"]:
                        server.maxvols[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_bridgemode":
                    server._reply(reader, server._indexed(t, server.bridges))
                elif t == "set_bridgemode":
                    for item in req["value"]:
                        server.bridges[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_stereomono":
                    server._reply(reader, server._indexed(t, server.monos))
                elif t == "set_stereomono":
                    for item in req["value"]:
                        server.monos[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_stereomode":
                    # Real Episode hardware returns 401 for get_stereomode
                    server._reply(reader, {"type": t, "status": 401})
                elif t == "get_dsppreset":
                    server._reply(reader, server._indexed(t, server.dsppresets))
                elif t == "set_dsppreset":
                    for item in req["value"]:
                        server.dsppresets[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_inputvol":
                    server._reply(reader, server._indexed(t, server.inputvols))
                elif t == "set_inputvol":
                    for item in req["value"]:
                        server.inputvols[int(item["index"])] = str(item["value"])
                    server._reply(reader, {"type": t, "status": 200})
                elif t == "get_outputname":
                    server._reply(reader, server._indexed(t, server.zone_names))
                elif t == "get_inputname":
                    server._reply(
                        reader,
                        {
                            "type": t,
                            "status": 200,
                            "value": [{"index": i, "name": n} for i, n in enumerate(server.input_names)],
                        },
                    )
                else:
                    server._reply(reader, {"type": t, "status": 401})

            async def drain(self) -> None:
                return None

            def close(self) -> None:
                self._closed = True

            async def wait_closed(self) -> None:
                return None

        return reader, FakeWriter()

    @staticmethod
    def _indexed(cmd_type: str, values: list[str]) -> dict:
        return {
            "type": cmd_type,
            "status": 200,
            "value": [{"index": idx, "value": val} for idx, val in enumerate(values)],
        }

    @staticmethod
    def _reply(reader: asyncio.StreamReader, obj: dict) -> None:
        raw = (json.dumps(obj, separators=(",", ":")) + "\x00").encode("utf-8")
        # Split mid-frame into two chunks to exercise incremental balanced-brace streaming
        mid = max(1, len(raw) // 2)
        reader.feed_data(raw[:mid])
        reader.feed_data(raw[mid:])


class TestEpisodeProtocolAndManager(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mgr_mod._STATUS_CACHE.clear()
        mgr_mod._STATUS_BACKOFF.clear()
        mgr_mod._DEVICE_INFO_CACHE.clear()
        mgr_mod._EPISODE_CLIENTS.clear()
        mgr_mod._EPISODE_AUX_CACHE.clear()

    def test_balanced_brace_json_extraction(self):
        stream = (
            '{"type":"login","status":200}\x00'
            '{"type":"get_outputname","status":200,"value":[{"index":0,"value":"Den \\"A\\" {Left}"}]}'
            '{"type":"partial","val'
        )
        objs, tail = mgr_mod.extract_episode_json_objects(stream)
        self.assertEqual(len(objs), 2)
        self.assertEqual(objs[0], {"type": "login", "status": 200})
        self.assertEqual(objs[1]["value"][0]["value"], 'Den "A" {Left}')
        self.assertEqual(tail, '{"type":"partial","val')

        # Completing the partial tail parses cleanly
        objs2, tail2 = mgr_mod.extract_episode_json_objects(tail + 'ue":"ok"}\x00')
        self.assertEqual(objs2, [{"type": "partial", "value": "ok"}])
        self.assertEqual(tail2, "")

    async def test_episode_full_lifecycle_auth_reconnect_standby_and_commands(self):
        fake = FakeEpisodeServer(password="ep_pass")
        with patch.object(mgr_mod, "_open_tcp_connection", side_effect=fake.open_connection):
            mgr = mgr_mod.create_amp_manager(
                {
                    "host": "10.0.12.90",
                    "amp_type": AMP_TYPE_EPISODE_AMP,
                    "password": "ep_pass",
                    "udp_timeout": 0.5,
                }
            )
            self.assertIsInstance(mgr, mgr_mod.EpisodeAmpManager)
            self.assertEqual(mgr.port, 8080)
            self.assertTrue(mgr.supports_dsp_preset)
            self.assertTrue(mgr.supports_power_save)
            self.assertTrue(mgr.supports_output_mode)
            self.assertFalse(mgr.supports_tone_eq)
            self.assertFalse(mgr.supports_parametric_eq)
            self.assertFalse(mgr.supports_push_events)

            # 1. Device info + zone/input names
            info = await mgr.async_device_info()
            self.assertEqual(info, {"manufacturer": "Episode", "model": "EA-RSP-12D-100"})
            self.assertEqual(await mgr.async_get_zone_names(), fake.zone_names)
            self.assertEqual(await mgr.async_get_input_names(), fake.input_names)
            self.assertEqual(fake.connections_opened, 1)  # Single persistent TCP session reused!

            # 2. Batch status readback (0-based -> 1-based source_index, "-1" -> off)
            st = await mgr.async_status()
            z1 = mgr_mod.zone_state(st, 1, fake.input_names)
            z2 = mgr_mod.zone_state(st, 2, fake.input_names)
            self.assertEqual(
                z1,
                {"on": True, "source_index": 2, "source": "Apple TV", "volume": 0.45, "muted": False},
            )
            self.assertFalse(z2["on"])
            self.assertTrue(z2["muted"])

            # 3. Auto re-auth on 402 and auto-reconnect on socket EOF
            fake.force_402_once = True
            self.assertEqual(await mgr.async_get_dsp_preset(2), 2)  # Pop
            fake.force_eof_once = True
            await mgr.async_set_dsp_preset(2, 4)  # Jazz
            self.assertEqual(await mgr.async_get_dsp_preset(2, max_age=0), 4)
            self.assertEqual(fake.connections_opened, 2)

            # 4. Output Mode (uses get_bridgemode + get_stereomono, never get_stereomode)
            self.assertEqual(await mgr.async_get_mode(1), "stereo")
            self.assertEqual(await mgr.async_get_mode(2), "bridged_mono")
            self.assertEqual(await mgr.async_get_mode(3), "mono_summed")
            await mgr.async_set_mode(1, "mono_summed")
            self.assertEqual(await mgr.async_get_mode(1), "mono_summed")
            self.assertFalse(any(r["type"] == "get_stereomode" for r in fake.received))

            # 5. Input gain / volume (0-based index) & maxvol
            self.assertEqual(await mgr.async_get_input_gain(2), 65)
            await mgr.async_set_input_gain(2, 80)
            self.assertEqual(await mgr.async_get_input_gain(2), 80)
            await mgr.async_set_max_volume(1, 75)
            self.assertEqual(await mgr.async_get_max_volume(1), 75)

            # 6. Standby 700 handling & Power Save switch mapping
            await mgr.async_set_power_save(True)  # Power Save ON -> set_powerstatus "0"
            self.assertEqual(fake.powerstatus, "0")
            fake.standby_700 = True
            self.assertTrue(await mgr.async_get_power_save())
            st_standby = await mgr.async_status(max_age=0)
            self.assertFalse(mgr_mod.zone_state(st_standby, 1, fake.input_names)["on"])
            self.assertFalse(mgr.is_offline())

            # 7. Zone Turn On wakes from standby 700 -> routes -> unmutes -> sets volume;
            #    Zone Turn Off mutes -> routes "-1" WITHOUT powering off chassis!
            fake.received.clear()
            ch2 = AmpChannel(mgr, 2)
            ch2._source = 3  # 1-based input 3 -> 0-based "2"
            await ch2.async_turn_on(volume=0.35)
            await ch2.async_turn_off()

            wire_ops = [(r["type"], r.get("value")) for r in fake.received]
            self.assertEqual(
                wire_ops,
                [
                    ("set_powerstatus", "1"),
                    ("set_outputsource1", [{"index": 1, "value": "2"}]),
                    ("set_muteoutput", [{"index": 1, "value": "1"}]),
                    ("set_outputvol", [{"index": 1, "value": "35"}]),
                    ("set_muteoutput", [{"index": 1, "value": "0"}]),
                    ("set_outputsource1", [{"index": 1, "value": "-1"}]),
                ],
            )
            self.assertEqual(fake.powerstatus, "1")  # Other active zones stay powered!

            # 8. Existing C4MaxVolumeNumber writes hardware set_maxvol and polls get_maxvol on Episode
            from custom_components.control4_mediaplayer.number import C4MaxVolumeNumber

            hass_mock = MagicMock()
            entry_mock = MagicMock()
            entry_mock.entry_id = "ep_maxvol_entry"
            entry_mock.data = {"name": "Episode Amp"}
            hass_mock.data = {DOMAIN: {"ep_maxvol_entry": {}}}
            max_vol_ent = C4MaxVolumeNumber(
                hass_mock, entry_mock, mgr, "10.0.12.90", 1, MagicMock(), "Living Room"
            )
            max_vol_ent.entity_id = "number.episode_amp_living_room_max_volume"
            self.assertTrue(max_vol_ent._attr_should_poll)
            await max_vol_ent.async_set_native_value(65.0)
            self.assertEqual(fake.maxvols[0], "65")
            fake.maxvols[0] = "72"
            mgr_mod._EPISODE_AUX_CACHE.clear()
            await max_vol_ent.async_update()
            self.assertEqual(max_vol_ent.native_value, 72.0)

            await mgr.async_close()


class TestControl4MatrixSwitchManager(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mgr_mod._STATUS_CACHE.clear()
        mgr_mod._STATUS_BACKOFF.clear()
        mgr_mod._EQ_STATUS_CACHE.clear()
        mgr_mod._DEVICE_INFO_CACHE.clear()
        mgr_mod._CHASSIS_LOCKS.clear()

    async def test_matrix_switch_0s17_prefix_asw_namespace_and_capability_gates(self):
        sent_frames: list[str] = []

        class FakeMatrixSocket:
            def __init__(self, *args, **kwargs):
                self._reply: bytes | None = None

            def settimeout(self, timeout):
                pass

            def sendto(self, data: bytes, addr):
                line = data.decode("utf-8").strip()
                sent_frames.append(line)
                head, _, cmd = line.partition(" ")
                if head.startswith("0s17"):
                    self._reply = f"{head.replace('s', 'r', 1)} 000\r\n".encode()
                elif head.startswith("0g"):
                    if cmd == "c4.sy.info":
                        self._reply = (
                            f'0r{head[2:]} 000 c4.sy.info "v3_16zaudiomatrix:c4-16zamsv3-b:00:0f:ff:aa:bb:11"\r\n'
                        ).encode()
                    elif cmd == "c4.sy.fwv":
                        self._reply = f'0r{head[2:]} 000 c4.sy.fwv "02.10.00"\r\n'.encode()
                    elif cmd == "c4.asw.ain":
                        self._reply = f"0r{head[2:]} 000 c4.asw.ain " + ("01 " * 16).strip().encode() if False else (
                            f"0r{head[2:]} 000 c4.asw.ain {' '.join(['02'] + ['00'] * 15)}\r\n"
                        ).encode()
                    elif cmd == "c4.asw.avol":
                        self._reply = (
                            f"0r{head[2:]} 000 c4.asw.avol {' '.join(['c3'] + ['9b'] * 15)}\r\n"
                        ).encode()
                    elif cmd == "c4.asw.amut":
                        self._reply = (
                            f"0r{head[2:]} 000 c4.asw.amut {' '.join(['00'] * 16)}\r\n"
                        ).encode()

            def recvfrom(self, bufsize):
                if self._reply is None:
                    raise TimeoutError("timed out")
                r, self._reply = self._reply, None
                return r, ("10.0.12.91", 8750)

            def close(self):
                pass

        fake_sock_mod = types.SimpleNamespace(
            socket=FakeMatrixSocket,
            AF_INET=socket.AF_INET,
            SOCK_DGRAM=socket.SOCK_DGRAM,
        )
        with patch.object(mgr_mod, "socket", fake_sock_mod):
            mgr = mgr_mod.create_amp_manager({"host": "10.0.12.91", "amp_type": AMP_TYPE_CONTROL4_MATRIX})
            self.assertIsInstance(mgr, mgr_mod.Control4MatrixSwitchManager)
            self.assertFalse(mgr.supports_power_save)
            self.assertFalse(mgr.supports_output_mode)
            self.assertFalse(mgr.supports_parametric_eq)
            self.assertTrue(mgr.supports_tone_eq)

            info = await mgr.async_device_info()
            self.assertEqual(info["model"], "C4-16ZAMSV3-B")

            st = await mgr.async_status()
            z1 = mgr_mod.zone_state(st, 1, ["Sonos", "Apple TV"])
            self.assertEqual(z1["source"], "Apple TV")
            self.assertEqual(z1["volume"], 0.4)

            sent_frames.clear()
            ch1 = AmpChannel(mgr, 1)
            ch1._source = 2
            await ch1.async_turn_on(volume=0.3)
            await mgr.async_set_power_save(True)  # gated no-op
            await mgr.async_set_mode(1, "bridged_mono")  # gated no-op
            await mgr.async_set_parametric_eq(1, [(0, 6, 5)] * 5)  # gated no-op

            # Only 2 frames sent: 0s17<seq> c4.asw.chvol and 0s17<seq> c4.asw.out (never psave/chmode/eq!)
            self.assertEqual(len(sent_frames), 2)
            self.assertTrue(all(re.match(r"^0s17\d{2} c4\.asw\.", f) for f in sent_frames))
            self.assertTrue(sent_frames[0].endswith("c4.asw.chvol 01 b9"))
            self.assertTrue(sent_frames[1].endswith("c4.asw.out 01 02"))

        # Push frame parser accepts c4.asw.* and C4MediaPlayer applies it
        parsed_push = mgr_mod.parse_push_frame("0t0099 sa c4.asw.out 01 02")
        self.assertEqual(parsed_push, {"command": "c4.asw.out", "zone": 1, "values": [2]})


class TestAutoDiscoveryFlowsAndDiagnostics(unittest.IsolatedAsyncioTestCase):
    def _make_hass(self):
        hass = MagicMock()
        ent_reg = MagicMock()
        ent_reg.async_get_entity_id.return_value = None
        hass.data = {DOMAIN: {}, "entity_registry": ent_reg}
        hass.config_entries.async_entries.return_value = []
        return hass

    def test_sddp_filter_matches_episode_and_c4_amps_only(self):
        yamaha = 'SDDP/1.0 200 OK\r\nHost: "CX-A5100"\r\nFrom: "10.0.12.243:1902"\r\n'
        self.assertIsNone(mgr_mod.parse_sddp_response(yamaha, "10.0.12.243"))

        episode = (
            'SDDP/1.0 200 OK\r\nManufacturer: "Episode"\r\nModel: "EA-RSP-12D-100"\r\nFrom: "10.0.12.90:1902"\r\n'
        )
        self.assertEqual(
            mgr_mod.parse_sddp_response(episode, "10.0.12.90"),
            {
                "host": "10.0.12.90",
                "port": 8080,
                "amp_type": AMP_TYPE_EPISODE_AMP,
                "model": "EA-RSP-12D-100",
            },
        )

    async def test_config_flow_lan_discovery_episode_auth_and_dhcp_filtering(self):
        flow = Control4ConfigFlow()
        flow.hass = self._make_hass()
        imported: list[dict] = []
        flow.hass.config_entries.flow.async_init = AsyncMock(
            side_effect=lambda dom, context, data: imported.append(data)
        )
        flow.async_show_form = lambda **kw: {"type": "form", **kw}
        flow.async_abort = lambda **kw: {"type": "abort", **kw}
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = MagicMock()

        # 1. DHCP discovery silently ignores non-amp Control4 devices (e.g., Director)
        with patch(
            "custom_components.control4_mediaplayer.config_flow.async_detect_hardware",
            AsyncMock(return_value=None),
        ):
            abort_res = await flow.async_step_dhcp(types.SimpleNamespace(ip="10.0.12.10"))
            self.assertEqual(abort_res, {"type": "abort", "reason": "not_supported"})

        # 2. DHCP discovery advances straight to details for a real C4-16AMP3-B
        with patch(
            "custom_components.control4_mediaplayer.config_flow.async_detect_hardware",
            AsyncMock(
                return_value={
                    "amp_type": AMP_TYPE_CONTROL4_AMP,
                    "port": 8750,
                    "model": "C4-16AMP3-B",
                    "zone_count": 8,
                    "input_count": 8,
                    "zone_names": [],
                    "input_names": [],
                    "auth_required": False,
                }
            ),
        ):
            dhcp_step = await flow.async_step_dhcp(types.SimpleNamespace(ip="10.0.12.95"))
            self.assertEqual(dhcp_step["step_id"], "details")
            self.assertEqual(flow.init_info["host"], "10.0.12.95")
            self.assertEqual(flow.init_info[CONF_AMP_TYPE], AMP_TYPE_CONTROL4_AMP)
            flow.async_set_unique_id.assert_called_with("v27_10.0.12.95_chassis")

        # 3. User step with Episode custom-password challenge -> details enriches zone & input names
        flow2 = Control4ConfigFlow()
        flow2.hass = flow.hass
        flow2.async_show_form = flow.async_show_form
        flow2.async_abort = flow.async_abort

        with (
            patch(
                "custom_components.control4_mediaplayer.config_flow.async_discover_lan_devices",
                AsyncMock(return_value=[]),
            ),
            patch(
                "custom_components.control4_mediaplayer.config_flow.async_detect_hardware",
                AsyncMock(
                    return_value={
                        "amp_type": AMP_TYPE_EPISODE_AMP,
                        "port": 8080,
                        "model": "Response Matrix Amplifier",
                        "zone_count": None,
                        "input_count": None,
                        "zone_names": [],
                        "input_names": [],
                        "auth_required": True,
                    }
                ),
            ),
        ):
            await flow2.async_step_user()
            details_form = await flow2.async_step_user({"host": "10.0.12.90", CONF_AMP_TYPE: "auto"})
            self.assertEqual(details_form["step_id"], "details")

        with patch("custom_components.control4_mediaplayer.config_flow.EpisodeAmpManager") as ep_cls:
            inst = ep_cls.return_value
            inst.async_validate_connection = AsyncMock(side_effect=[(False, "invalid_auth"), (True, None)])
            inst.async_device_info = AsyncMock(
                return_value={"manufacturer": "Episode", "model": "EA-RSP-12D-100"}
            )
            inst.async_get_zone_names = AsyncMock(
                return_value=["Kitchen", "Patio", "Den", "Office", "Gym", "Loft"]
            )
            inst.async_get_input_names = AsyncMock(
                return_value=["WiiM", "Apple TV", "Turntable", "Sonos", "TV", "Aux"]
            )

            bad = await flow2.async_step_details(
                {
                    "port": 8080,
                    CONF_USERNAME: "episode",
                    CONF_PASSWORD: "wrong",
                    "name": "Episode Amp",
                    "amp_size": "8",
                    "source_list": "\n".join(f"Input {i}" for i in range(1, 9)),
                    CONF_ENABLE_DSP_PRESET: True,
                    "udp_timeout": 2.0,
                }
            )
            self.assertEqual(bad["errors"], {"base": "invalid_auth"})

            zones_form = await flow2.async_step_details(
                {
                    "port": 8080,
                    CONF_USERNAME: "episode",
                    CONF_PASSWORD: "good_password",
                    "name": "Episode Amp",
                    "amp_size": "8",
                    "source_list": "\n".join(f"Input {i}" for i in range(1, 9)),
                    CONF_ENABLE_DSP_PRESET: True,
                    "udp_timeout": 2.0,
                }
            )
            self.assertEqual(zones_form["step_id"], "zones")
            self.assertEqual(flow2.init_info["amp_size"], "6")
            self.assertEqual(flow2.init_info["name"], "EA-RSP-12D-100")
            self.assertTrue(flow2.init_info["source_list"].startswith("WiiM\nApple TV"))

            done = await flow2.async_step_zones(
                {"zone1": "Kitchen", "zone2": "Patio", "zone3": "", "zone4": "", "zone5": "", "zone6": ""}
            )
            self.assertEqual(done["reason"], "bulk_add_success")
            self.assertEqual(len(imported), 2)
            self.assertEqual(imported[0][CONF_PASSWORD], "good_password")

    async def test_options_flow_redacted_password_and_capability_gating_and_diagnostics(self):
        hass = self._make_hass()
        ep1 = MagicMock(
            entry_id="ep1",
            title="Kitchen",
            data={
                "host": "10.0.12.90",
                "port": 8080,
                "channel": 1,
                "name": "EA-RSP-12D-100",
                "zone_custom_name": "Kitchen",
                "source_list": "WiiM\nApple TV",
                CONF_AMP_TYPE: AMP_TYPE_EPISODE_AMP,
                CONF_USERNAME: "episode",
                CONF_PASSWORD: "real_secret_password",
                CONF_ENABLE_DSP_PRESET: True,
                CONF_ENABLE_OUTPUT_MODE: True,
                CONF_ENABLE_POWER_SAVE_SWITCH: True,
                CONF_ENABLE_PARAMETRIC_EQ: True,
                CONF_ENABLE_INPUT_GAINS: True,
                "enable_eq": True,
            },
        )
        ep2 = MagicMock(
            entry_id="ep2",
            title="Patio",
            data={**ep1.data, "channel": 2, "zone_custom_name": "Patio"},
        )
        hass.config_entries.async_entries.return_value = [ep1, ep2]
        hass.config_entries.async_update_entry.side_effect = lambda e, data=None, **kw: setattr(e, "data", data)

        opt = OptionsFlowHandler(ep1)
        opt.hass = hass
        opt.async_show_menu = lambda **kw: {"type": "menu", **kw}
        opt.async_show_form = lambda **kw: {"type": "form", **kw}
        opt.async_create_entry = lambda **kw: {"type": "create_entry", **kw}

        # PEQ sub-menu gated off on Episode
        menu = await opt.async_step_init()
        self.assertNotIn("parametric_eq", menu["menu_options"])

        # Round-tripping [REDACTED] preserves stored password across sibling entries
        await opt.async_step_zone_settings(
            {
                "zone_custom_name": "Kitchen",
                "on_volume": 40,
                CONF_USERNAME: "episode",
                CONF_PASSWORD: REDACTED_PASSWORD,
                "udp_timeout": 2.0,
                "copy_timeout_to_all": False,
                "return_to_menu": False,
            }
        )
        self.assertEqual(ep1.data[CONF_PASSWORD], "real_secret_password")
        self.assertEqual(ep2.data[CONF_PASSWORD], "real_secret_password")

        adv_form = await opt.async_step_advanced_features()
        adv_keys = {k.schema for k in adv_form["data_schema"].schema}
        self.assertIn(CONF_ENABLE_DSP_PRESET, adv_keys)
        self.assertNotIn(CONF_ENABLE_PARAMETRIC_EQ, adv_keys)
        self.assertNotIn(CONF_ENABLE_PUSH_EVENTS, adv_keys)
        self.assertNotIn("enable_eq", adv_keys)

        # Platform setup for Episode registers DSP Preset + Output Mode + 0..100% Input Gains,
        # and redacts password in diagnostics
        ep_mgr = MagicMock(spec=mgr_mod.EpisodeAmpManager)
        ep_mgr.amp_type = AMP_TYPE_EPISODE_AMP
        ep_mgr.manufacturer = "Episode"
        ep_mgr.default_model = "Response Matrix Amplifier"
        ep_mgr.supports_tone_eq = False
        ep_mgr.supports_parametric_eq = False
        ep_mgr.supports_power_save = True
        ep_mgr.supports_output_mode = True
        ep_mgr.supports_input_gains = True
        ep_mgr.supports_push_events = False
        ep_mgr.supports_dsp_preset = True
        ep_mgr.async_get_dsp_preset = AsyncMock(return_value=3)
        ep_mgr.async_set_dsp_preset = AsyncMock()
        ep_mgr.async_get_mode = AsyncMock(return_value="mono_summed")
        ep_mgr.async_get_input_gain = AsyncMock(return_value=60)
        ep_mgr.get_diagnostics = MagicMock(return_value={"amp_type": AMP_TYPE_EPISODE_AMP, "port": 8080})

        hass.data[DOMAIN]["ep1"] = {
            "manager": ep_mgr,
            "device_info": {"manufacturer": "Episode", "model": "EA-RSP-12D-100"},
        }
        selects, switches, buttons, numbers = [], [], [], []
        await select_mod.async_setup_entry(hass, ep1, selects.extend)
        await switch_mod.async_setup_entry(hass, ep1, switches.extend)
        await button_mod.async_setup_entry(hass, ep1, buttons.extend)
        await number_mod.async_setup_entry(hass, ep1, lambda ents, update_before_add=False: numbers.extend(ents))

        self.assertEqual([type(s).__name__ for s in selects], ["C4OutputModeSelect", "EpisodeDSPPresetSelect"])
        self.assertEqual(len(switches), 1)
        self.assertEqual(buttons, [])
        self.assertEqual(len(numbers), 3)  # Max Volume + 2 Input Gains (0..100%)
        self.assertEqual(numbers[1]._attr_native_max_value, 100)

        dsp_sel = selects[1]
        dsp_sel.hass = hass
        dsp_sel.entity_id = "select.kitchen_dsp_preset"
        await dsp_sel.async_update()
        self.assertEqual(dsp_sel.current_option, "Rock")
        await dsp_sel.async_select_option("Classic")
        ep_mgr.async_set_dsp_preset.assert_called_with(1, 1)

        diag = await diag_mod.async_get_config_entry_diagnostics(hass, ep1)
        self.assertEqual(diag["entry"]["data"]["password"], "**REDACTED**")
        self.assertNotIn("real_secret_password", json.dumps(diag))

        # Verify dynamic DeviceInfo manufacturer/model helper
        dev_info = build_device_info("10.0.12.90", "EA-RSP-12D-100", {"model": "EA-RSP-12D-100"}, ep_mgr)
        if isinstance(dev_info, dict):
            self.assertEqual(dev_info["manufacturer"], "Episode")
            self.assertEqual(dev_info["model"], "EA-RSP-12D-100")

        # Verify Matrix Switch push frame updates C4MediaPlayer
        mtx_mgr = MagicMock(spec=mgr_mod.Control4MatrixSwitchManager)
        mtx_mgr.manufacturer = "Control4"
        mtx_mgr.default_model = "Audio Matrix Switch"
        mtx_mgr.supports_push_events = True
        mtx_mgr.supports_volume_mute_fallback = True
        mp = C4MediaPlayer("10.0.12.91", 8750, 1, "Lobby", ep1, mtx_mgr)
        mp._handle_push_frame({"command": "c4.asw.out", "zone": 1, "values": [2]})
        self.assertEqual(mp._state, "on")
        self.assertEqual(mp.source, "Apple TV")


def test_version_sync_across_manifest_const_and_card():
    manifest = json.loads((REPO_ROOT / "custom_components/control4_mediaplayer/manifest.json").read_text("utf-8"))
    card_js = (REPO_ROOT / "custom_components/control4_mediaplayer/frontend/control4-mediaplayer-card.js").read_text(
        "utf-8"
    )
    assert manifest["version"] == INTEGRATION_VERSION
    assert f'const CARD_VERSION = "{INTEGRATION_VERSION}";' in card_js


def test_lovelace_card_quickjs_dsp_preset_and_escaping():
    quickjs = pytest.importorskip("quickjs")
    card_js = (REPO_ROOT / "custom_components/control4_mediaplayer/frontend/control4-mediaplayer-card.js").read_text(
        "utf-8"
    )
    ctx = quickjs.Context()
    raw = ctx.eval(
        """
        class HTMLElement {}
        let CardCls;
        const customElements = { define(n, c) { if (n === "control4-mediaplayer-card") CardCls = c; } };
        const window = {};
        const document = { createElement() { return {}; } };
        const localStorage = { getItem() { return null; } };
        """
        + card_js
        + """
        const card = new CardCls();
        card.selectedZoneId = "media_player.ep_kitchen";
        card._entityReg = [
          {
            entity_id: "media_player.ep_kitchen",
            unique_id: "v27_10.0.12.90_ch1",
            platform: "control4_mediaplayer"
          },
          {
            entity_id: "select.ep_kitchen_dsp_preset",
            unique_id: "v27_10.0.12.90_ch1_dsp_preset",
            platform: "control4_mediaplayer"
          },
          {
            entity_id: "switch.ep_power_save",
            unique_id: "v27_10.0.12.90_power_save",
            platform: "control4_mediaplayer"
          },
          {
            entity_id: "number.ep_input_gain_1",
            unique_id: "v27_10.0.12.90_input_gain_1",
            platform: "control4_mediaplayer"
          },
          {
            entity_id: "select.other_amp_mode",
            unique_id: "v27_10.0.12.95_ch1_output_mode",
            platform: "control4_mediaplayer"
          }
        ];
        card._hass = {
          states: {
            "media_player.ep_kitchen": {
              state: "on",
              attributes: {
                friendly_name: "Kitchen",
                linked_inputs: { "WiiM Pro": "media_player.wiim_pro" }
              }
            },
            "select.ep_kitchen_dsp_preset": {
              state: "Jazz",
              attributes: { options: ["Flat", "Classic", "Pop", "Rock", "Jazz"] }
            },
            "switch.ep_power_save": { state: "off", attributes: { friendly_name: "Power Save" } },
            "number.ep_input_gain_1": {
              state: "50",
              attributes: { friendly_name: "Input 1 Gain", min: 0, max: 100, step: 1 }
            },
            "select.other_amp_mode": { state: "Stereo", attributes: { options: ["Stereo"] } }
          }
        };
        JSON.stringify({
          version: CARD_VERSION,
          controls: card.getZoneEqControls(),
          mapped: card.getMappedPlayerId("WiiM Pro"),
          escaped: card.escapeHtml('<script>alert("xss")</script>'),
          badUrl: sanitizeArtworkUrl("javascript:alert(1)"),
          goodUrl: sanitizeArtworkUrl("/api/media_player_proxy/media_player.wiim")
        });
        """
    )
    parsed = json.loads(raw)
    assert parsed["version"] == INTEGRATION_VERSION
    assert parsed["controls"]["selects"] == [{"id": "select.ep_kitchen_dsp_preset", "label": "DSP Preset"}]
    assert parsed["controls"]["powerSave"] == "switch.ep_power_save"
    assert parsed["controls"]["inputGains"] == [{"id": "number.ep_input_gain_1", "label": "Input 1 Gain"}]
    assert parsed["mapped"] == "media_player.wiim_pro"
    assert "<script>" not in parsed["escaped"]
    assert parsed["badUrl"] == ""
    assert parsed["goodUrl"] == "/api/media_player_proxy/media_player.wiim"


async def test_control4_eq_preset_select_peq_and_tone():
    from custom_components.control4_mediaplayer.const import CONTROL4_PEQ_PRESETS
    from custom_components.control4_mediaplayer.select import C4EQPresetSelect

    # 1. Control4 Matrix Amp (5-band PEQ) with Custom snapshot preservation
    custom_curve = [(5, 0x06, 0x05), (1, 0x08, 0x05), (-3, 0x0B, 0x05), (2, 0x11, 0x05), (6, 0x17, 0x05)]
    amp_mgr = MagicMock()
    amp_mgr.supports_parametric_eq = True
    amp_mgr.supports_tone_eq = True
    amp_mgr.async_get_parametric_eq = AsyncMock(return_value=list(custom_curve))
    amp_mgr.async_set_parametric_eq = AsyncMock()

    entry = MagicMock()
    entry.data = {"name": "Matrix Amp"}
    sel = C4EQPresetSelect(entry, amp_mgr, "10.0.12.10", 1, MagicMock(), "Matrix Amp", "Living Room")
    sel.hass = MagicMock()
    sel.entity_id = "select.matrix_amp_living_room_dsp_preset"
    sel.async_write_ha_state = MagicMock()

    # Poll detects custom PEQ and snapshots it
    await sel.async_update()
    assert sel.current_option == "Custom"
    assert sel._custom_peq == [[5, 0x06, 0x05], [1, 0x08, 0x05], [-3, 0x0B, 0x05], [2, 0x11, 0x05], [6, 0x17, 0x05]]

    # Switch to Rock -> writes Rock 5-band PEQ
    await sel.async_select_option("Rock")
    amp_mgr.async_set_parametric_eq.assert_awaited_with(1, list(CONTROL4_PEQ_PRESETS["Rock"]))
    assert sel.current_option == "Rock"

    # Switch back to Custom -> restores exact snapshotted 5-band PEQ
    await sel.async_select_option("Custom")
    amp_mgr.async_set_parametric_eq.assert_awaited_with(1, custom_curve)
    assert sel.current_option == "Custom"

    # 2. Control4 Audio Matrix Switch (Tone-only)
    sw_mgr = MagicMock()
    sw_mgr.supports_parametric_eq = False
    sw_mgr.supports_tone_eq = True
    sw_mgr.async_set_tone = AsyncMock()

    sw_sel = C4EQPresetSelect(entry, sw_mgr, "10.0.12.11", 2, MagicMock(), "Audio Switch", "Kitchen")
    sw_sel.hass = MagicMock()
    sw_sel.entity_id = "select.audio_switch_kitchen_dsp_preset"
    sw_sel.async_write_ha_state = MagicMock()
    await sw_sel.async_select_option("Jazz")
    sw_mgr.async_set_tone.assert_any_await(2, "bass", 2)
    sw_mgr.async_set_tone.assert_any_await(2, "treble", 3)
    assert sw_sel.current_option == "Jazz"
