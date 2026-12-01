import asyncio
import logging
import random
import re
import socket

_LOGGER = logging.getLogger(__name__)

# The amp silently drops any frame whose sequence number equals the last one it
# accepted (from any sender), so a command can be lost with no reply at all.
SEQ_MIN = 10
SEQ_MAX = 99

# Commands that set an absolute value and are therefore safe to resend if the
# reply (rather than the command) was lost. Anything not listed here (for
# example a free-form send_raw_command) is sent once and never retried, since
# it could be a relative command (volume up/down, toggle).
_IDEMPOTENT_COMMANDS = frozenset(
    {
        "c4.amp.psave",
        "c4.amp.out",
        "c4.amp.chvol",
        "c4.amp.chvolmax",
        "c4.amp.chmode",
        "c4.amp.ingain",
        "c4.amp.igain",
        "c4.amp.mute",
        "c4.amp.trebgain",
        "c4.amp.bassgain",
        "c4.amp.bal",
        "c4.amp.eq",
        "c4.amp.bassfreq",
        "c4.amp.trebfreq",
    }
)


# ── reading the amp back ─────────────────────────────────────────────────────
# The amp answers GET frames ("0g<seq> <command>") with its live values:
#   c4.amp.ain   the input each zone is routed to (00 = off), one byte a zone
#   c4.amp.avol  each zone's volume, percent + 155
#   c4.amp.amut  each zone's mute flag
# Checked on two C4-16AMP3-B, firmware 03.26.52. One read serves every zone of
# a chassis (the zones are separate config entries with separate managers),
# so it is shared per host and kept for STATUS_MAX_AGE seconds.
STATUS_COMMANDS = ("c4.amp.ain", "c4.amp.avol", "c4.amp.amut")
EQ_STATUS_COMMANDS = ("c4.amp.abss", "c4.amp.atrb", "c4.amp.abal")
STATUS_MAX_AGE = 5.0
STATUS_BACKOFF_BASE = 15.0
STATUS_BACKOFF_MAX = 300.0
_STATUS_CACHE: dict = {}
_STATUS_LOCKS: dict = {}
_CHASSIS_LOCKS: dict = {}
_STATUS_GEN: dict = {}
_STATUS_BACKOFF: dict = {}
_EQ_STATUS_CACHE: dict = {}
_EQ_STATUS_LOCKS: dict = {}
_PEQ_CACHE: dict = {}
_PEQ_LOCKS: dict = {}
_SHELF_CACHE: dict = {}
_SHELF_LOCKS: dict = {}
_DEVICE_INFO_CACHE: dict = {}
_DEVICE_INFO_LOCKS: dict = {}
_PUSH_LISTENERS: dict = {}
_PROTOCOL_DEBUG: bool = False
PEQ_CACHE_TTL = 30.0
SHELF_CACHE_TTL = 60.0

# Composer default 5-band PEQ (gain_db, freq_idx, q_idx)
_DEFAULT_PEQ_BANDS = (
    (0, 0x06, 0x05),
    (0, 0x08, 0x05),
    (0, 0x0B, 0x05),
    (0, 0x11, 0x05),
    (0, 0x17, 0x05),
)
_DEFAULT_BASS_SHELF = 0x08
_DEFAULT_TREBLE_SHELF = 0x18

_MAC_RE = re.compile(r"([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})")


def set_protocol_debug(enabled: bool) -> None:
    """Toggle verbose UDP protocol TX/RX logging at runtime."""
    global _PROTOCOL_DEBUG
    _PROTOCOL_DEBUG = bool(enabled)
    _LOGGER.info("Control4 protocol debug logging %s", "enabled" if _PROTOCOL_DEBUG else "disabled")


def is_protocol_debug() -> bool:
    """Return whether verbose UDP protocol logging is enabled."""
    return _PROTOCOL_DEBUG


def hex_to_signed_int(tok: str) -> int:
    """Decode an 8-bit two's-complement hex byte into a signed integer (-128..127)."""
    val = int(tok, 16)
    return val - 256 if val >= 128 else val


def signed_int_to_hex(val: int) -> str:
    """Encode a signed integer (-128..127) as an 8-bit two's-complement hex byte."""
    clamped = max(-128, min(127, int(val)))
    if clamped < 0:
        return f"{256 + clamped:02x}"
    return f"{clamped:02x}"


def parse_list_reply(reply, command):
    """The hex bytes after `command` in a GET reply, as ints; None unless OK.

    "0r4e03 000 c4.amp.ain 01 02 03 04 05 06 08 08" -> [1, 2, 3, 4, 5, 6, 8, 8]
    """
    if not reply:
        return None
    parts = reply.split()
    if len(parts) < 3 or parts[1] != "000" or command not in parts:
        return None
    out = []
    for tok in parts[parts.index(command) + 1:]:
        try:
            out.append(int(tok, 16))
        except ValueError:
            return None
    return out or None


def parse_signed_list_reply(reply, command):
    """The signed 8-bit hex bytes after `command` in a GET reply; None unless OK."""
    raw = parse_list_reply(reply, command)
    if raw is None:
        return None
    return [v - 256 if v >= 128 else v for v in raw]


def parse_single_zone_byte(reply, command):
    """Parse `<prefix> 000 <command> <idx_hex> <val_hex>` -> (idx, unsigned_val) or None."""
    vals = parse_list_reply(reply, command)
    if not vals or len(vals) < 2:
        return None
    return vals[0], vals[1]


def parse_eq_reply(reply):
    """Parse `0r... 000 c4.amp.eq <zone> <GGFFQQ> x 5` -> list of 5 (gain_db, freq_idx, q_idx)."""
    if not reply:
        return None
    parts = reply.split()
    if len(parts) < 4 or parts[1] != "000" or "c4.amp.eq" not in parts:
        return None
    tokens = parts[parts.index("c4.amp.eq") + 2:]  # skip command and zone byte
    if len(tokens) < 5:
        return None
    bands = []
    for tok in tokens[:5]:
        if len(tok) != 6:
            return None
        try:
            gain = hex_to_signed_int(tok[0:2])
            freq = int(tok[2:4], 16)
            q_val = int(tok[4:6], 16)
        except ValueError:
            return None
        bands.append((gain, freq, q_val))
    return bands


def encode_eq_bands(bands) -> str:
    """Encode 5 `(gain_db, freq_idx, q_idx)` tuples into five `GGFFQQ` hex groups."""
    if len(bands) != 5:
        raise ValueError("Parametric EQ requires exactly 5 bands")
    groups = []
    for gain, freq, q_val in bands:
        g_hex = signed_int_to_hex(max(-24, min(6, int(gain))))
        f_hex = f"{max(0, min(30, int(freq))):02x}"
        q_hex = f"{max(0, min(14, int(q_val))):02x}"
        groups.append(f"{g_hex}{f_hex}{q_hex}")
    return " ".join(groups)


def parse_device_info(info_reply, fwv_reply) -> dict:
    """Extract model, MAC address, and firmware version from `c4.sy.info` / `c4.sy.fwv`."""
    result: dict = {}
    if info_reply:
        parts = info_reply.split()
        if len(parts) >= 4 and parts[1] == "000" and "c4.sy.info" in parts:
            raw = " ".join(parts[parts.index("c4.sy.info") + 1:]).strip().strip('"')
            result["raw_info"] = raw
            mac_match = _MAC_RE.search(raw)
            if mac_match:
                result["mac"] = mac_match.group(1).lower()
            # Format example: "v1_8chanamp:c4-8AMP1-B:00:0f:ff:..."
            colon_parts = raw.split(":")
            if len(colon_parts) >= 2 and colon_parts[1]:
                result["model"] = colon_parts[1].upper() if colon_parts[1].lower().startswith("c4-") else colon_parts[1]
    if fwv_reply:
        parts = fwv_reply.split()
        if len(parts) >= 4 and parts[1] == "000" and "c4.sy.fwv" in parts:
            fw = " ".join(parts[parts.index("c4.sy.fwv") + 1:]).strip().strip('"')
            if fw:
                result["sw_version"] = fw
    return result


def has_free_sub_slot(sub_reply, local_target: str | None = None) -> bool:
    """Return True if `GET c4.sy.sub` has an open `"none"` slot (or already lists local_target).

    Ensures HA never evicts an existing Control4 Director subscriber slot.
    """
    if not sub_reply:
        return False
    parts = sub_reply.split()
    if len(parts) < 4 or parts[1] != "000" or "c4.sy.sub" not in parts:
        return False
    quoted = re.findall(r'"([^"]*)"', sub_reply)
    if not quoted:
        return False
    for slot in quoted:
        norm = slot.strip().lower()
        if norm == "none" or norm == "":
            return True
        if local_target and local_target.lower() in norm:
            return True
    return False


def parse_push_frame(frame: str) -> dict | None:
    """Parse an unsolicited `0t<seq> sa c4.amp.<cmd> ...` status frame."""
    if not frame:
        return None
    parts = frame.strip().split()
    if len(parts) < 4 or not parts[0].startswith("0t") or parts[1] != "sa":
        return None
    cmd = parts[2]
    if not cmd.startswith("c4.amp."):
        return None
    args = parts[3:]
    try:
        vals = [int(a, 16) for a in args]
    except ValueError:
        return None
    if not vals:
        return None
    return {"command": cmd, "zone": vals[0], "values": vals[1:]}


def zone_state(status, channel, source_list):
    """One zone's live state from a chassis status, or None when unknown.

    {"on", "source_index" (1-based input), "source" (its name or None),
     "volume" (0-1), "muted"}
    """
    if not status:
        return None
    i = int(channel) - 1
    ain, avol, amut = status.get("ain"), status.get("avol"), status.get("amut")
    if not ain or i < 0 or i >= len(ain):
        return None
    out = {"on": ain[i] != 0, "source_index": ain[i] or None, "source": None, "volume": None, "muted": None}
    if ain[i] and source_list and ain[i] <= len(source_list):
        out["source"] = source_list[ain[i] - 1]
    if avol and i < len(avol):
        out["volume"] = max(0.0, min(1.0, (avol[i] - 155) / 100.0))
    if amut and i < len(amut):
        out["muted"] = amut[i] == 1
    return out


class _PushUDPProtocol(asyncio.DatagramProtocol):
    """Asyncio DatagramProtocol receiving unsolicited `0t` frames from an amp."""

    def __init__(self, listener: "Control4PushListener") -> None:
        self._listener = listener

    def datagram_received(self, data: bytes, addr) -> None:
        text = data.decode("utf-8", "replace").strip()
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 PUSH RX from %s: %r", addr, text)
        self._listener.handle_frame(text)


class Control4PushListener:
    """Optional chassis-shared UDP listener for unsolicited `0t` amp status frames."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self._transport = None
        self._callbacks: set = set()
        self._subscribed = False
        self._refcount = 0

    @property
    def active(self) -> bool:
        return self._transport is not None and self._subscribed

    def add_callback(self, cb) -> None:
        self._callbacks.add(cb)

    def remove_callback(self, cb) -> None:
        self._callbacks.discard(cb)

    def handle_frame(self, text: str) -> None:
        parsed = parse_push_frame(text)
        if not parsed:
            return
        key = (self.host, self.port)
        _STATUS_CACHE.pop(key, None)
        _EQ_STATUS_CACHE.pop(key, None)
        for cb in list(self._callbacks):
            try:
                cb(parsed)
            except Exception as err:
                _LOGGER.debug("Push callback error on %s:%s: %s", self.host, self.port, err)

    async def async_start(self, manager: "Control4Manager") -> bool:
        """Start listening and subscribe via `c4.sy.sub` only if a free slot exists."""
        self._refcount += 1
        if self._transport is not None:
            return self._subscribed

        sub_reply = await manager.async_query("c4.sy.sub")
        if not has_free_sub_slot(sub_reply):
            _LOGGER.warning(
                "Control4 %s:%s has no free c4.sy.sub slot (reply: %r); "
                "leaving push events disabled to avoid disrupting Control4 Director",
                self.host, self.port, sub_reply,
            )
            return False

        loop = asyncio.get_running_loop()
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _PushUDPProtocol(self),
                local_addr=("0.0.0.0", 0),
            )
        except OSError as err:
            _LOGGER.warning("Could not open UDP push listener for %s:%s: %s", self.host, self.port, err)
            return False

        self._transport = transport
        # Subscribe from the listening socket so the amp registers this port
        seq = f"{random.randint(0x1000, 0xfff0):04x}"
        payload = f'0s{seq} c4.sy.sub "ethernet"\r\n'.encode()
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 PUSH TX to %s:%s: %r", self.host, self.port, payload.decode("utf-8").strip())
        transport.sendto(payload, (self.host, self.port))
        self._subscribed = True
        _LOGGER.info("Control4 push listener started for %s:%s", self.host, self.port)
        return True

    async def async_stop(self) -> None:
        """Decrement refcount and close transport when last zone unloads."""
        self._refcount = max(0, self._refcount - 1)
        if self._refcount > 0:
            return
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        self._subscribed = False
        _PUSH_LISTENERS.pop((self.host, self.port), None)


class Control4Manager:
    """Centralized manager for Control4 Matrix Amp UDP communication."""

    def __init__(self, host: str, port: int, udp_timeout: float = 2.0):
        self.host = host
        self.port = port
        self.udp_timeout = udp_timeout
        self._lock = asyncio.Lock()
        # Random start so a restart does not predictably reuse the last number.
        self._seq = random.randint(SEQ_MIN, SEQ_MAX)

    def _next_counter(self) -> str:
        """Return the next sequence prefix, never equal to the previous one."""
        self._seq = SEQ_MIN + (self._seq - SEQ_MIN + 1) % (SEQ_MAX - SEQ_MIN + 1)
        return f"0s2a{self._seq}"

    def is_offline(self, threshold: int = 3) -> bool:
        """Return True if this chassis has reached `threshold` consecutive poll failures."""
        backoff = _STATUS_BACKOFF.get((self.host, self.port))
        return bool(backoff and backoff[0] >= threshold)

    def get_diagnostics(self) -> dict:
        """Return sanitized runtime diagnostics for this chassis."""
        key = (self.host, self.port)
        hit = _STATUS_CACHE.get(key)
        backoff = _STATUS_BACKOFF.get(key)
        push = _PUSH_LISTENERS.get(key)
        return {
            "port": self.port,
            "udp_timeout": self.udp_timeout,
            "protocol_debug": _PROTOCOL_DEBUG,
            "status_generation": _STATUS_GEN.get(key, 0),
            "cached_status": hit[1] if hit else None,
            "backoff_failures": backoff[0] if backoff else 0,
            "device_info": _DEVICE_INFO_CACHE.get(key),
            "push_active": bool(push and push.active),
        }

    async def async_send_command(self, command: str):
        """Send a UDP command to the amplifier using Safe Transport logic."""
        key = (self.host, self.port)
        lock = _CHASSIS_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            can_retry = command.split(" ", 1)[0] in _IDEMPOTENT_COMMANDS
            res, timed_out = await self._async_send_once(command)

            if res is None and timed_out and can_retry:
                _LOGGER.debug(
                    "No reply from %s:%s to %r; retrying once with a new sequence number",
                    self.host, self.port, command,
                )
                res, timed_out = await self._async_send_once(command)
                if res is None and timed_out:
                    _LOGGER.warning(
                        "No reply from %s:%s to %r after retry", self.host, self.port, command
                    )
            self.forget_status(reset_backoff=res is not None)
            if command.split(" ", 1)[0] in ("c4.amp.bassgain", "c4.amp.trebgain", "c4.amp.bal", "c4.amp.eq"):
                self.forget_eq_status()
            return res

    async def _async_send_once(self, command: str):
        """Send one frame; return (reply or None, whether it timed out)."""
        counter = self._next_counter()
        payload = f"{counter} {command} \r\n"
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 TX %s:%s -> %r", self.host, self.port, payload.strip())

        loop = asyncio.get_running_loop()

        def _send_and_wait():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(self.udp_timeout)

            try:
                sock.sendto(payload.encode('utf-8'), (self.host, self.port))
                while True:
                    data, _ = sock.recvfrom(1024)
                    received = data.decode('utf-8').strip()
                    # Ensure we are capturing the response to our specific command
                    expected_prefix = counter.replace("s", "r", 1)
                    if received.startswith(expected_prefix):
                        return received, False
            except TimeoutError:
                # Timeout is an expected fallback condition for the amp if it doesn't ack
                return None, True
            except Exception as e:
                _LOGGER.error("Error sending UDP to %s:%s - %s", self.host, self.port, e)
                return None, False
            finally:
                sock.close()

        res = await loop.run_in_executor(None, _send_and_wait)
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 RX %s:%s <- %r (timeout=%s)", self.host, self.port, res[0], res[1])

        # 10ms hardware guard delay to prevent packet drops on legacy network cards
        await asyncio.sleep(0.01)
        return res

    async def async_set_max_volume(self, zone: int, volume: float):
        """Set max volume (0 to 100)."""
        zone_hex = f"{int(zone):02x}"
        vol_hex = f"{int(volume + 155):02x}"
        await self.async_send_command(f"c4.amp.chvolmax {zone_hex} {vol_hex}")

    async def async_set_mode(self, zone: int, mode_str: str):
        """Set output topology mode."""
        zone_hex = f"{int(zone):02x}"
        modes = {"stereo": "00", "mono_summed": "01", "bridged_mono": "02"}
        mode_hex = modes.get(mode_str.lower(), "00")
        await self.async_send_command(f"c4.amp.chmode {zone_hex} {mode_hex}")

    # Phase 2 Commands
    async def async_set_power_save(self, active: bool):
        """Set system power save mode."""
        val = "01 00" if active else "00 00"
        await self.async_send_command(f"c4.amp.psave {val}")

    def _is_in_backoff(self) -> bool:
        """Return True while the chassis offline backoff window is active."""
        backoff = _STATUS_BACKOFF.get((self.host, self.port))
        if not backoff:
            return False
        return asyncio.get_running_loop().time() < backoff[1]

    async def async_get_power_save(self, *, respect_backoff: bool = False) -> bool | None:
        """Query power save flag (`GET c4.amp.psave`). Returns None if unsupported."""
        if respect_backoff and self._is_in_backoff():
            return None
        vals = parse_list_reply(await self.async_query("c4.amp.psave"), "c4.amp.psave")
        if not vals:
            return None
        return vals[0] != 0

    async def async_set_input_gain(self, input_num: int, level: float, protocol: str = "legacy_ingain"):
        """Set input gain trim.

        `legacy_ingain` (default): `c4.amp.ingain {in} {128 + level}` (-6..+6 dB, 0x80 = 0 dB).
        `igain`: verified `c4.amp.igain {in} {signed_2s_comp}` (0x00 = 0 dB, 0xff = -1 dB).
        """
        input_hex = f"{int(input_num):02x}"
        if protocol == "igain":
            gain_hex = signed_int_to_hex(int(round(level)))
            return await self.async_send_command(f"c4.amp.igain {input_hex} {gain_hex}")
        gain_hex = f"{int(128 + level):02x}"
        return await self.async_send_command(f"c4.amp.ingain {input_hex} {gain_hex}")

    async def async_get_input_gain(self, input_num: int, *, respect_backoff: bool = False) -> int | None:
        """Read input gain trim via `GET c4.amp.igain {in}` (signed dB, or None)."""
        if respect_backoff and self._is_in_backoff():
            return None
        input_hex = f"{int(input_num):02x}"
        reply = await self.async_query(f"c4.amp.igain {input_hex}")
        parsed = parse_single_zone_byte(reply, "c4.amp.igain")
        if parsed is None:
            return None
        raw = parsed[1]
        return raw - 256 if raw >= 128 else raw

    async def async_set_route(self, output_zone: int, input_num: int):
        """Route a physical input (1-based) to an output zone (0 = disconnect/off)."""
        zone_hex = f"{int(output_zone):02x}"
        input_hex = f"{int(input_num):02x}"
        return await self.async_send_command(f"c4.amp.out {zone_hex} {input_hex}")

    async def async_get_parametric_eq(
        self,
        zone: int,
        *,
        max_age: float = PEQ_CACHE_TTL,
        respect_backoff: bool = False,
    ):
        """Read the 5-band parametric EQ for a zone (cached per zone so all 5 bands share one query)."""
        zkey = (self.host, self.port, int(zone))
        lock = _PEQ_LOCKS.setdefault(zkey, asyncio.Lock())
        async with lock:
            now = asyncio.get_running_loop().time()
            hit = _PEQ_CACHE.get(zkey)
            if max_age > 0 and hit and now - hit[0] < max_age:
                return hit[1]
            if respect_backoff and self._is_in_backoff():
                return None
            zone_hex = f"{int(zone):02x}"
            parsed = parse_eq_reply(await self.async_query(f"c4.amp.eq {zone_hex}"))
            _PEQ_CACHE[zkey] = (asyncio.get_running_loop().time(), parsed)
            return parsed

    async def async_set_parametric_eq(self, zone: int, bands):
        """Write all 5 parametric EQ bands `(gain_db, freq_idx, q_idx)` to a zone."""
        zone_hex = f"{int(zone):02x}"
        encoded = encode_eq_bands(bands)
        res = await self.async_send_command(f"c4.amp.eq {zone_hex} {encoded}")
        _PEQ_CACHE.pop((self.host, self.port, int(zone)), None)
        return res

    async def async_get_shelf_freqs(
        self,
        zone: int,
        *,
        max_age: float = SHELF_CACHE_TTL,
        respect_backoff: bool = False,
    ) -> dict:
        """Read bass and treble shelf frequency indices for a zone (cached per zone)."""
        zkey = (self.host, self.port, int(zone))
        lock = _SHELF_LOCKS.setdefault(zkey, asyncio.Lock())
        async with lock:
            now = asyncio.get_running_loop().time()
            hit = _SHELF_CACHE.get(zkey)
            if max_age > 0 and hit and now - hit[0] < max_age:
                return hit[1]
            if respect_backoff and self._is_in_backoff():
                return {"bass_freq": None, "treble_freq": None}
            zone_hex = f"{int(zone):02x}"
            bass_reply = await self.async_query(f"c4.amp.bassfreq {zone_hex}")
            bass = parse_single_zone_byte(bass_reply, "c4.amp.bassfreq")
            # Short-circuit if the amp did not answer bassfreq rather than burning a second timeout
            treble = (
                parse_single_zone_byte(await self.async_query(f"c4.amp.trebfreq {zone_hex}"), "c4.amp.trebfreq")
                if bass_reply
                else None
            )
            out = {
                "bass_freq": bass[1] if bass else None,
                "treble_freq": treble[1] if treble else None,
            }
            _SHELF_CACHE[zkey] = (asyncio.get_running_loop().time(), out)
            return out

    async def async_set_bass_freq(self, zone: int, freq_idx: int):
        """Set bass shelf frequency index (`0x03`..`0x0d`, 40..400 Hz)."""
        res = await self.async_send_command(f"c4.amp.bassfreq {int(zone):02x} {int(freq_idx):02x}")
        _SHELF_CACHE.pop((self.host, self.port, int(zone)), None)
        return res

    async def async_set_treble_freq(self, zone: int, freq_idx: int):
        """Set treble shelf frequency index (`0x14`..`0x1d`, 2..16 kHz)."""
        res = await self.async_send_command(f"c4.amp.trebfreq {int(zone):02x} {int(freq_idx):02x}")
        _SHELF_CACHE.pop((self.host, self.port, int(zone)), None)
        return res

    async def async_reset_parametric_eq(self, zone: int):
        """Reset a zone's 5-band PEQ, bass/treble gains, and shelf frequencies to Composer defaults."""
        zone_hex = f"{int(zone):02x}"
        await self.async_set_parametric_eq(zone, _DEFAULT_PEQ_BANDS)
        await self.async_send_command(f"c4.amp.bassgain {zone_hex} 00")
        await self.async_send_command(f"c4.amp.trebgain {zone_hex} 00")
        await self.async_set_bass_freq(zone, _DEFAULT_BASS_SHELF)
        await self.async_set_treble_freq(zone, _DEFAULT_TREBLE_SHELF)

    async def async_device_info(self) -> dict:
        """Query `c4.sy.info` and `c4.sy.fwv` once per chassis, locked and cached for this process."""
        key = (self.host, self.port)
        if key in _DEVICE_INFO_CACHE:
            return _DEVICE_INFO_CACHE[key]
        lock = _DEVICE_INFO_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            if key in _DEVICE_INFO_CACHE:
                return _DEVICE_INFO_CACHE[key]
            info_reply = await self.async_query("c4.sy.info")
            fwv_reply = await self.async_query("c4.sy.fwv") if info_reply else None
            parsed = parse_device_info(info_reply, fwv_reply)
            _DEVICE_INFO_CACHE[key] = parsed
            return parsed

    async def async_get_digital_inputs(self, input_count: int = 8) -> dict[int, bool]:
        """Probe `c4.amp.digi` per input; stops immediately if model answers n01."""
        flags: dict[int, bool] = {}
        for idx in range(1, input_count + 1):
            reply = await self.async_query(f"c4.amp.digi {idx:02x}")
            if not reply or "n01" in reply:
                break
            parsed = parse_single_zone_byte(reply, "c4.amp.digi")
            if parsed is None:
                break
            flags[idx] = parsed[1] != 0
        return flags

    async def async_query(self, command: str):
        """Send one GET frame; the reply line, or None.

        GETs use their own random 4-hex sequence ("0g1a2b"): the amp drops a
        frame whose number equals the last one it accepted, and the SET
        counter ("0s2aNN") never takes this shape.
        """
        seq = f"{random.randint(0x1000, 0xfff0):04x}"
        payload = f"0g{seq} {command}\r\n"
        want = f"0r{seq}"
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 GET TX %s:%s -> %r", self.host, self.port, payload.strip())
        loop = asyncio.get_running_loop()

        def _ask():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(self.udp_timeout)
            try:
                sock.sendto(payload.encode("utf-8"), (self.host, self.port))
                while True:
                    data, _ = sock.recvfrom(1024)
                    text = data.decode("utf-8", "replace").strip()
                    if text.startswith(want):
                        return text
            except (TimeoutError, OSError):
                return None
            finally:
                sock.close()

        key = (self.host, self.port)
        lock = _CHASSIS_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            res = await loop.run_in_executor(None, _ask)
            if _PROTOCOL_DEBUG:
                _LOGGER.debug("Control4 GET RX %s:%s <- %r", self.host, self.port, res)
            await asyncio.sleep(0.01)
            return res

    async def async_status(self, max_age: float = STATUS_MAX_AGE):
        """The chassis' live routing, volumes and mutes, read at most once
        per `max_age` seconds for all its zones: {"ain", "avol", "amut"} as
        lists of ints, or None when the amp did not answer."""
        key = (self.host, self.port)
        lock = _STATUS_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            hit = _STATUS_CACHE.get(key)
            if hit and now - hit[0] < max_age:
                return hit[1]
            backoff = _STATUS_BACKOFF.get(key)
            if backoff and now < backoff[1]:
                return None

            gen = _STATUS_GEN.get(key, 0)

            # Query routing (ain) first; if the amp does not answer GET frames,
            # short-circuit instead of burning timeouts on avol and amut.
            ain = parse_list_reply(await self.async_query("c4.amp.ain"), "c4.amp.ain")
            if _STATUS_GEN.get(key, 0) != gen:
                return None
            if not ain:
                done = loop.time()
                failures = (backoff[0] if backoff else 0) + 1
                delay = min(STATUS_BACKOFF_MAX, STATUS_BACKOFF_BASE * (2 ** (failures - 1)))
                _STATUS_BACKOFF[key] = (failures, done + delay)
                _STATUS_CACHE[key] = (done, None)
                _LOGGER.debug(
                    "No status from %s:%s (failure %d, backing off %.0fs)",
                    self.host, self.port, failures, delay,
                )
                return None

            out = {"ain": ain}
            for command in STATUS_COMMANDS[1:]:
                values = parse_list_reply(await self.async_query(command), command)
                if _STATUS_GEN.get(key, 0) != gen:
                    return None
                out[command.rsplit(".", 1)[1]] = values

            _STATUS_BACKOFF.pop(key, None)
            _STATUS_CACHE[key] = (loop.time(), out)
            return out

    async def async_eq_status(self, max_age: float = STATUS_MAX_AGE):
        """The chassis' live bass, treble, and balance per zone, cached per host."""
        key = (self.host, self.port)
        lock = _EQ_STATUS_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            hit = _EQ_STATUS_CACHE.get(key)
            if hit and now - hit[0] < max_age:
                return hit[1]
            backoff = _STATUS_BACKOFF.get(key)
            if backoff and now < backoff[1]:
                return None

            abss = parse_signed_list_reply(await self.async_query("c4.amp.abss"), "c4.amp.abss")
            if abss is None:
                _EQ_STATUS_CACHE[key] = (loop.time(), None)
                return None
            atrb = parse_signed_list_reply(await self.async_query("c4.amp.atrb"), "c4.amp.atrb")
            abal = parse_signed_list_reply(await self.async_query("c4.amp.abal"), "c4.amp.abal")
            out = {"bass": abss, "treble": atrb, "balance": abal}
            _EQ_STATUS_CACHE[key] = (loop.time(), out)
            return out

    def forget_status(self, reset_backoff: bool = True):
        """Drop the shared read after a command, so the next poll reads anew."""
        key = (self.host, self.port)
        _STATUS_GEN[key] = _STATUS_GEN.get(key, 0) + 1
        _STATUS_CACHE.pop(key, None)
        if reset_backoff:
            _STATUS_BACKOFF.pop(key, None)

    def forget_eq_status(self):
        """Drop shared EQ, PEQ, and shelf caches for this chassis after a tone/EQ command."""
        key = (self.host, self.port)
        _EQ_STATUS_CACHE.pop(key, None)
        for zkey in [k for k in _PEQ_CACHE if k[:2] == key]:
            _PEQ_CACHE.pop(zkey, None)
        for zkey in [k for k in _SHELF_CACHE if k[:2] == key]:
            _SHELF_CACHE.pop(zkey, None)

    def get_or_create_push_listener(self) -> Control4PushListener:
        """Return the shared Control4PushListener for this chassis."""
        key = (self.host, self.port)
        listener = _PUSH_LISTENERS.get(key)
        if listener is None:
            listener = Control4PushListener(self.host, self.port)
            _PUSH_LISTENERS[key] = listener
        return listener
