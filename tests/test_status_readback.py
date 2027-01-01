"""Reading the amp back: routing, volume and mute from GET frames.

The amp answers "0g<seq> c4.amp.ain|avol|amut" with one hex byte per zone
(checked on two C4-16AMP3-B, firmware 03.26.52):

    0r4e03 000 c4.amp.ain 01 02 03 04 05 06 08 08     input per zone, 00 = off
    0r8d72 000 c4.amp.avol cd cd cd e1 cd cd cd cd    percent + 155
    0r2bea 000 c4.amp.amut 00 00 00 00 00 00 00 00    1 = muted

No real sockets (the HA test plugin disables them): manager.py's `socket` is
replaced with a fake amp that answers GETs from its own state. Only the stdlib
and pytest are needed. Set C4_MANAGER_PATH to run against another manager.py.
"""
import asyncio
import importlib.util
import os
import socket
import types
from pathlib import Path

import pytest

DEFAULT_MANAGER = (
    Path(__file__).resolve().parent.parent
    / "custom_components" / "control4_mediaplayer" / "manager.py"
)


def _load():
    path = Path(os.environ.get("C4_MANAGER_PATH", DEFAULT_MANAGER))
    spec = importlib.util.spec_from_file_location("c4_manager_readback", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = _load()


class FakeAmp:
    def __init__(self):
        self.state = {"ain": [1, 2, 3, 4, 5, 6, 8, 8], "avol": [0xCD] * 8, "amut": [0] * 8}
        self.asked = []
        self.silent = False

    def socket_module(self):
        amp = self

        class FakeSocket:
            def __init__(self, *a):
                self._reply = None

            def settimeout(self, t):
                pass

            def sendto(self, data, addr):
                head, _, cmd = data.decode().strip().partition(" ")
                amp.asked.append(cmd)
                key = cmd.rsplit(".", 1)[-1]
                if amp.silent or not head.startswith("0g") or key not in amp.state:
                    self._reply = None
                    return
                body = " ".join(f"{v:02x}" for v in amp.state[key])
                self._reply = f"0r{head[2:]} 000 {cmd} {body}\r\n".encode()

            def recvfrom(self, n):
                if self._reply is None:
                    raise TimeoutError("timed out")
                r, self._reply = self._reply, None
                return r, ("amp", 8750)

            def close(self):
                pass

        return types.SimpleNamespace(socket=FakeSocket, AF_INET=socket.AF_INET, SOCK_DGRAM=socket.SOCK_DGRAM)


@pytest.fixture
def amp(monkeypatch):
    a = FakeAmp()
    monkeypatch.setattr(M, "socket", a.socket_module())
    M._STATUS_CACHE.clear()
    M._STATUS_LOCKS.clear()
    M._CHASSIS_LOCKS.clear()
    M._STATUS_GEN.clear()
    M._STATUS_BACKOFF.clear()
    return a


def test_parse_list_reply():
    assert M.parse_list_reply("0r4e03 000 c4.amp.ain 01 02 03 04 05 06 08 08", "c4.amp.ain") == [1, 2, 3, 4, 5, 6, 8, 8]
    assert M.parse_list_reply("0r8b4f n01", "c4.amp.psave") is None
    assert M.parse_list_reply(None, "c4.amp.ain") is None


def test_zone_state():
    st = {"ain": [0, 2, 8], "avol": [0xCD, 0xE1, 0x9B], "amut": [0, 1, 0]}
    assert M.zone_state(st, 1, ["A", "B"])["on"] is False
    assert M.zone_state(st, 2, ["A", "B"]) == {
        "on": True,
        "source_index": 2,
        "source": "B",
        "volume": 0.7,
        "muted": True,
    }
    third = M.zone_state(st, 3, ["A", "B"])
    assert third["on"] and third["source"] is None and third["volume"] == 0.0
    assert M.zone_state(None, 1, []) is None


def test_one_read_per_chassis(amp):
    """Every zone is its own config entry with its own manager; one read
    serves them all."""
    async def run():
        mgrs = [M.Control4Manager("10.0.0.5", 8750, 0.1) for _ in range(8)]
        return await asyncio.gather(*(m.async_status() for m in mgrs))

    got = asyncio.run(run())
    assert all(g == got[0] for g in got)
    assert got[0]["ain"] == [1, 2, 3, 4, 5, 6, 8, 8] and got[0]["avol"][3] == 0xCD
    assert sorted(amp.asked) == sorted(M.STATUS_COMMANDS)


def test_command_forgets_the_read(amp):
    async def run():
        m = M.Control4Manager("10.0.0.5", 8750, 0.1)
        first = await m.async_status()
        amp.state["ain"][1] = 0
        cached = await m.async_status()
        m.forget_status()
        fresh = await m.async_status()
        return first, cached, fresh

    first, cached, fresh = asyncio.run(run())
    assert first["ain"][1] == 2 and cached["ain"][1] == 2 and fresh["ain"][1] == 0


def test_silent_amp_gives_none(amp):
    amp.silent = True

    async def run():
        return await M.Control4Manager("10.0.0.5", 8750, 0.05).async_status()

    assert asyncio.run(run()) is None


def test_silent_amp_short_circuits_and_backs_off(amp):
    amp.silent = True

    async def run():
        m = M.Control4Manager("10.0.0.5", 8750, 0.05)
        first = await m.async_status()
        asked_after_first = list(amp.asked)
        # Even with max_age=0, backoff skips hitting the network again.
        second = await m.async_status(max_age=0)
        asked_after_second = list(amp.asked)
        # Once the amp recovers and backoff is cleared (e.g. via forget_status),
        # the next poll reads live state immediately.
        amp.silent = False
        m.forget_status()
        third = await m.async_status()
        return first, second, third, asked_after_first, asked_after_second

    first, second, third, asked1, asked2 = asyncio.run(run())
    assert first is None and second is None
    assert asked1 == ["c4.amp.ain"]  # short-circuited; did not query avol/amut
    assert asked2 == ["c4.amp.ain"]  # backoff skipped network
    assert third is not None and third["ain"] == amp.state["ain"]


def test_inflight_poll_does_not_cache_stale_state_after_command(amp):
    """If another zone sends a command while a chassis status poll is mid-flight,
    the stale poll must not overwrite _STATUS_CACHE."""

    async def run():
        z1 = M.Control4Manager("10.0.0.5", 8750, 0.05)
        z2 = M.Control4Manager("10.0.0.5", 8750, 0.05)

        orig_query = z1.async_query

        async def interleaved_query(cmd):
            res = await orig_query(cmd)
            if cmd == "c4.amp.ain":
                # Simulate z2 changing the amp and invalidating status mid-poll.
                amp.state["ain"][1] = 0
                z2.forget_status()
            return res

        z1.async_query = interleaved_query
        stale = await z1.async_status()
        cached_after = M._STATUS_CACHE.get(("10.0.0.5", 8750))
        fresh = await z2.async_status()
        return stale, cached_after, fresh

    stale, cached_after, fresh = asyncio.run(run())
    assert stale is None
    assert cached_after is None
    assert fresh is not None and fresh["ain"][1] == 0


def test_cross_zone_commands_share_chassis_lock(monkeypatch):
    """Two zone managers targeting the same chassis must serialize UDP frames."""
    active = 0
    max_active = 0

    class TrackingSocket:
        def __init__(self, *a):
            self._reply = None

        def settimeout(self, t):
            pass

        def sendto(self, data, addr):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            head = data.decode().split()[0]
            self._reply = f"{head.replace('s', 'r', 1)} 000\r\n".encode()

        def recvfrom(self, n):
            nonlocal active
            active -= 1
            return self._reply, ("10.0.0.5", 8750)

        def close(self):
            pass

    monkeypatch.setattr(
        M,
        "socket",
        types.SimpleNamespace(
            socket=TrackingSocket,
            AF_INET=socket.AF_INET,
            SOCK_DGRAM=socket.SOCK_DGRAM,
        ),
    )
    M._CHASSIS_LOCKS.clear()

    async def run():
        mgrs = [M.Control4Manager("10.0.0.5", 8750, 0.05) for _ in range(4)]
        await asyncio.gather(*(m.async_send_command(f"c4.amp.chvol 0{i + 1} b9") for i, m in enumerate(mgrs)))

    asyncio.run(run())
    assert max_active == 1


def test_parse_and_normalize_volume_max_byte():
    assert M.parse_volume_max_byte(255) == 255
    assert M.parse_volume_max_byte(216) == 216
    assert M.parse_volume_max_byte(216.0) == 216
    assert M.parse_volume_max_byte("216") == 216
    assert M.parse_volume_max_byte("0xD8") == 0xD8
    assert M.parse_volume_max_byte("0xd8") == 0xD8
    assert M.parse_volume_max_byte("d8") == 0xD8
    assert M.parse_volume_max_byte("9c") == 0x9C
    assert M.parse_volume_max_byte("ff") == 0xFF

    for bad in (155, "0x9b", 256, "0x100", 216.5, True, False, "", "abc", "zz"):
        with pytest.raises(ValueError):
            M.parse_volume_max_byte(bad)

    assert M.normalize_volume_max_byte(None) == 0xFF
    assert M.normalize_volume_max_byte("") == 0xFF
    assert M.normalize_volume_max_byte("d8") == 0xD8
    assert M.normalize_volume_max_byte(100) == 0x9C
    assert M.normalize_volume_max_byte(999) == 0xFF
    assert M.normalize_volume_max_byte("bogus") == 0xFF


def test_encode_decode_control4_volume():
    # Default 0xFF scale matches legacy pct + 155 exactly
    for pct in range(0, 101):
        encoded = M.encode_control4_volume(pct, 0xFF)
        assert encoded == pct + 155
        assert round(M.decode_control4_volume(encoded, 0xFF) * 100) == pct

    # C4-16AMP3-B 0xD8 scale: 0% -> 0x9b, 100% -> 0xd8, every raw byte round-trips
    assert M.encode_control4_volume(0, 0xD8) == 0x9B
    assert M.encode_control4_volume(100, 0xD8) == 0xD8
    assert M.decode_control4_volume(0x9B, 0xD8) == 0.0
    assert M.decode_control4_volume(0xD8, 0xD8) == 1.0
    for raw in range(0x9B, 0xD9):
        pct = M.decode_control4_volume(raw, 0xD8) * 100.0
        assert M.encode_control4_volume(pct, 0xD8) == raw


def test_zone_state_respects_volume_max_byte_and_episode_avol_pct():
    st = {"ain": [1, 2, 3], "avol": [0x9B, 0xC8, 0xD8], "amut": [0, 0, 0]}
    assert M.zone_state(st, 1, ["A", "B", "C"], volume_max_byte=0xD8)["volume"] == 0.0
    assert M.zone_state(st, 2, ["A", "B", "C"], volume_max_byte=0xD8)["volume"] == pytest.approx(45 / 61)
    assert M.zone_state(st, 3, ["A", "B", "C"], volume_max_byte=0xD8)["volume"] == 1.0

    # Episode status carries avol_pct which ignores Control4 volume_max_byte
    ep_st = {"ain": [1], "avol": [0xC8], "avol_pct": [45], "amut": [0]}
    assert M.zone_state(ep_st, 1, ["A"], volume_max_byte=0xD8)["volume"] == 0.45


def test_managers_apply_volume_max_byte_and_diagnostics():
    async def run():
        amp = M.create_amp_manager(
            {"host": "10.0.0.5", "amp_type": M.AMP_TYPE_CONTROL4_AMP, "volume_max_byte": 0xD8}
        )
        mtx = M.create_amp_manager(
            {"host": "10.0.0.6", "amp_type": M.AMP_TYPE_CONTROL4_MATRIX, "volume_max_byte": "0xd8"}
        )
        sent = []

        async def fake_send(cmd):
            sent.append(cmd)
            return "0r2a10 000"

        amp.async_send_command = fake_send
        mtx.async_send_command = fake_send

        await amp.async_set_zone_volume(1, 100)
        await amp.async_set_max_volume(1, 100)
        await mtx.async_set_zone_volume(2, 100)
        await mtx.async_set_max_volume(2, 100)
        return sent, amp.get_diagnostics(), mtx.get_diagnostics()

    sent, amp_diag, mtx_diag = asyncio.run(run())
    assert sent == [
        "c4.amp.chvol 01 d8",
        "c4.amp.chvolmax 01 d8",
        "c4.asw.chvol 02 d8",
        "c4.asw.chvolmax 02 d8",
    ]
    assert amp_diag["volume_max_byte"] == 216
    assert amp_diag["volume_max_hex"] == "0xd8"
    assert mtx_diag["volume_max_byte"] == 216
    assert mtx_diag["volume_max_hex"] == "0xd8"


def test_v01_volume_rejection_logs_warning_once(caplog):
    async def run():
        amp = M.Control4AmpManager("10.0.0.5", 8750, 0.1)

        async def reject_v01(_cmd):
            return "0r2a59 v01"

        amp.async_send_command = reject_v01
        with caplog.at_level("WARNING"):
            r1 = await amp.async_set_zone_volume(4, 80)
            r2 = await amp.async_set_zone_volume(4, 100)
        return r1, r2

    r1, r2 = asyncio.run(run())
    assert M.is_control4_reply_code(r1, "v01")
    assert M.is_control4_reply_code(r2, "v01")
    warnings = [rec for rec in caplog.records if rec.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "0xD8" in warnings[0].message
    assert "Hardware Volume Ceiling" in warnings[0].message
