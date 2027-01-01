import asyncio
import codecs
import json
import logging
import random
import re
import select
import socket
from collections.abc import Mapping
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Hardware family identifiers (kept in sync with const.py; manager.py stays stdlib-only
# so standalone protocol tests can load it directly via importlib.util.spec_from_file_location).
AMP_TYPE_AUTO = "auto"
AMP_TYPE_CONTROL4_AMP = "control4_amp"
AMP_TYPE_CONTROL4_MATRIX = "control4_matrix"
AMP_TYPE_EPISODE_AMP = "episode_amp"

CONTROL4_VOLUME_MIN_BYTE = 0x9B  # 155 (0%)
CONTROL4_VOLUME_MAX_BYTE_MIN = 0x9C  # 156
CONTROL4_VOLUME_MAX_BYTE_DEFAULT = 0xFF  # 255 (100% on standard 0x9B..0xFF scale)
CONTROL4_VOLUME_MAX_BYTE_D8 = 0xD8  # 216 (100% on C4-16AMP3-B 0x9B..0xD8 scale)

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
        "c4.asw.out",
        "c4.asw.chvol",
        "c4.asw.chvolmax",
        "c4.asw.ingain",
        "c4.asw.igain",
        "c4.asw.mute",
        "c4.asw.trebgain",
        "c4.asw.bassgain",
        "c4.asw.bal",
    }
)

# ── reading the chassis back ─────────────────────────────────────────────────
# Control4 amps answer GET frames ("0g<seq> <command>") with live values:
#   c4.amp.ain / c4.asw.ain   input each zone is routed to (00 = off), one byte a zone
#   c4.amp.avol / c4.asw.avol each zone's volume, percent + 155
#   c4.amp.amut / c4.asw.amut each zone's mute flag
STATUS_COMMANDS = ("c4.amp.ain", "c4.amp.avol", "c4.amp.amut")
MATRIX_STATUS_COMMANDS = ("c4.asw.ain", "c4.asw.avol", "c4.asw.amut")
EQ_STATUS_COMMANDS = ("c4.amp.abss", "c4.amp.atrb", "c4.amp.abal")
MATRIX_EQ_STATUS_COMMANDS = ("c4.asw.abss", "c4.asw.atrb", "c4.asw.abal")

STATUS_MAX_AGE = 5.0
STATUS_BACKOFF_BASE = 15.0
STATUS_BACKOFF_MAX = 300.0
PEQ_CACHE_TTL = 30.0
SHELF_CACHE_TTL = 60.0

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
_EPISODE_CLIENTS: dict[tuple[str, int], "_EpisodeTCPClient"] = {}
_EPISODE_AUX_CACHE: dict = {}
_EPISODE_AUX_LOCKS: dict = {}
_EPISODE_ZONE_COUNTS: dict[tuple[str, int], int] = {}
_PROTOCOL_DEBUG: bool = False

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

_TONE_CMD_SUFFIX = {
    "bass": "bassgain",
    "treble": "trebgain",
    "balance": "bal",
}

_MAC_RE = re.compile(r"([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})")
# Python 3.10 compatibility: asyncio.TimeoutError became an alias of TimeoutError in 3.11
_TIMEOUT_ERRORS = (TimeoutError, asyncio.TimeoutError)


def _get_lock(lock_dict: dict, key) -> asyncio.Lock:
    """Return an asyncio.Lock bound to the active running event loop (Python 3.10 safe)."""
    loop = asyncio.get_running_loop()
    entry = lock_dict.get(key)
    if not isinstance(entry, tuple) or len(entry) != 2 or entry[0] is not loop:
        entry = (loop, asyncio.Lock())
        lock_dict[key] = entry
    return entry[1]


def _record_backoff(key: tuple[str, int], now: float, host: str, port: int) -> None:
    """Increment consecutive chassis poll failure count and compute exponential backoff."""
    backoff = _STATUS_BACKOFF.get(key)
    failures = (backoff[0] if backoff else 0) + 1
    delay = min(STATUS_BACKOFF_MAX, STATUS_BACKOFF_BASE * (2 ** (failures - 1)))
    _STATUS_BACKOFF[key] = (failures, now + delay)
    _STATUS_CACHE[key] = (now, None)
    _LOGGER.debug(
        "No status from %s:%s (failure %d, backing off %.0fs)",
        host,
        port,
        failures,
        delay,
    )


def set_protocol_debug(enabled: bool) -> None:
    """Toggle verbose UDP/TCP protocol TX/RX logging at runtime."""
    global _PROTOCOL_DEBUG
    _PROTOCOL_DEBUG = bool(enabled)
    _LOGGER.info("Protocol debug logging %s", "enabled" if _PROTOCOL_DEBUG else "disabled")


def is_protocol_debug() -> bool:
    """Return whether verbose protocol logging is enabled."""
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
    for tok in parts[parts.index(command) + 1 :]:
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
    tokens = parts[parts.index("c4.amp.eq") + 2 :]  # skip command and zone byte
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
            raw = " ".join(parts[parts.index("c4.sy.info") + 1 :]).strip().strip('"')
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
            fw = " ".join(parts[parts.index("c4.sy.fwv") + 1 :]).strip().strip('"')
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
    """Parse an unsolicited `0t<seq> sa c4.{amp|asw}.<cmd> ...` status frame."""
    if not frame:
        return None
    parts = frame.strip().split()
    if len(parts) < 4 or not parts[0].startswith("0t") or parts[1] != "sa":
        return None
    cmd = parts[2]
    if not cmd.startswith(("c4.amp.", "c4.asw.")):
        return None
    args = parts[3:]
    try:
        vals = [int(a, 16) for a in args]
    except ValueError:
        return None
    if not vals:
        return None
    return {"command": cmd, "zone": vals[0], "values": vals[1:]}


def parse_volume_max_byte(value: Any) -> int:
    """Parse a Control4 top volume byte (decimal or hex) within 156..255 (0x9C..0xFF)."""
    if isinstance(value, bool):
        raise ValueError("Volume ceiling cannot be a boolean")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"Volume ceiling must be an integer, got {value!r}")
        parsed = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("Volume ceiling cannot be empty")
        if text.lower().startswith("0x"):
            parsed = int(text, 16)
        elif text.isdigit():
            parsed = int(text, 10)
        elif re.fullmatch(r"[0-9a-fA-F]{2}", text) and any(ch in "abcdefABCDEF" for ch in text):
            parsed = int(text, 16)
        else:
            raise ValueError(f"Invalid volume ceiling value: {value!r}")
    else:
        raise ValueError(f"Invalid volume ceiling type: {type(value).__name__}")

    if not (CONTROL4_VOLUME_MAX_BYTE_MIN <= parsed <= CONTROL4_VOLUME_MAX_BYTE_DEFAULT):
        raise ValueError(
            f"Volume ceiling {parsed} (0x{parsed:02x}) out of range "
            f"{CONTROL4_VOLUME_MAX_BYTE_MIN}..{CONTROL4_VOLUME_MAX_BYTE_DEFAULT} "
            f"(0x{CONTROL4_VOLUME_MAX_BYTE_MIN:02x}..0x{CONTROL4_VOLUME_MAX_BYTE_DEFAULT:02x})"
        )
    return parsed


def normalize_volume_max_byte(value: Any) -> int:
    """Normalize a stored volume ceiling into 156..255, defaulting to 255 (0xFF)."""
    if value is None or value == "":
        return CONTROL4_VOLUME_MAX_BYTE_DEFAULT
    try:
        return parse_volume_max_byte(value)
    except ValueError:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return max(CONTROL4_VOLUME_MAX_BYTE_MIN, min(CONTROL4_VOLUME_MAX_BYTE_DEFAULT, int(round(value))))
        return CONTROL4_VOLUME_MAX_BYTE_DEFAULT


def encode_control4_volume(
    volume_pct: float | int,
    max_byte: int = CONTROL4_VOLUME_MAX_BYTE_DEFAULT,
) -> int:
    """Map a 0..100% volume onto 0x9B..max_byte (inclusive)."""
    clamped = max(0.0, min(100.0, float(volume_pct)))
    top = normalize_volume_max_byte(max_byte)
    span = top - CONTROL4_VOLUME_MIN_BYTE
    return CONTROL4_VOLUME_MIN_BYTE + int(round((clamped / 100.0) * span))


def decode_control4_volume(
    raw_byte: int,
    max_byte: int = CONTROL4_VOLUME_MAX_BYTE_DEFAULT,
) -> float:
    """Map a hardware volume byte in 0x9B..max_byte onto 0.0..1.0."""
    top = normalize_volume_max_byte(max_byte)
    span = float(top - CONTROL4_VOLUME_MIN_BYTE)
    return max(0.0, min(1.0, (int(raw_byte) - CONTROL4_VOLUME_MIN_BYTE) / span))


def is_control4_reply_code(reply: Any, code: str) -> bool:
    """Return True if a Control4 UDP reply frame carries status token `code` (e.g. 'v01')."""
    if not isinstance(reply, str):
        return False
    parts = reply.split()
    return len(parts) >= 2 and parts[1] == code


def zone_state(
    status,
    channel,
    source_list,
    volume_max_byte: int = CONTROL4_VOLUME_MAX_BYTE_DEFAULT,
):
    """One zone's live state from a chassis status, or None when unknown.

    {"on", "source_index" (1-based input), "source" (its name or None),
     "volume" (0-1), "muted"}
    """
    if not status:
        return None
    i = int(channel) - 1
    ain, avol, avol_pct, amut = (
        status.get("ain"),
        status.get("avol"),
        status.get("avol_pct"),
        status.get("amut"),
    )
    if not ain or i < 0 or i >= len(ain):
        return None
    out = {"on": ain[i] != 0, "source_index": ain[i] or None, "source": None, "volume": None, "muted": None}
    if ain[i] and source_list and ain[i] <= len(source_list):
        out["source"] = source_list[ain[i] - 1]
    if avol_pct and i < len(avol_pct):
        out["volume"] = max(0.0, min(1.0, float(avol_pct[i]) / 100.0))
    elif avol and i < len(avol):
        out["volume"] = decode_control4_volume(avol[i], volume_max_byte)
    if amut and i < len(amut):
        out["muted"] = amut[i] == 1
    return out


# ── Episode JSON framing & parsing helpers ───────────────────────────────────


def pop_next_episode_json_object(buffer: str) -> tuple[dict | None, str]:
    """Pop the first complete balanced-brace JSON dict from `buffer`, stripping `\\x00`.

    Returns `(parsed_dict, remaining_buffer)` or `(None, incomplete_tail)`.
    Handles coalesced back-to-back JSON objects and braces/escaped quotes inside strings.
    """
    cleaned = buffer.replace("\x00", "")
    while True:
        start = cleaned.find("{")
        if start == -1:
            return None, ""

        depth = 0
        in_string = False
        escape = False
        matched_end = -1

        for idx in range(start, len(cleaned)):
            ch = cleaned[idx]
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        matched_end = idx
                        break

        if matched_end == -1:
            # Incomplete JSON object awaiting the next TCP chunk
            return None, cleaned[start:]

        candidate = cleaned[start : matched_end + 1]
        rest = cleaned[matched_end + 1 :]
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            _LOGGER.debug("Skipping malformed Episode JSON fragment: %r", candidate[:120])
            cleaned = cleaned[start + 1 :]
            continue

        if isinstance(parsed, dict):
            return parsed, rest
        cleaned = rest


def extract_episode_json_objects(buffer: str) -> tuple[list[dict], str]:
    """Extract all complete JSON dicts from a TCP buffer, returning `(objects, remainder)`."""
    objects: list[dict] = []
    rest = buffer.replace("\x00", "")
    while True:
        obj, rest = pop_next_episode_json_object(rest)
        if obj is None:
            return objects, rest
        objects.append(obj)


def _parse_episode_indexed_values(
    reply: dict | None,
    *,
    primary_key: str = "value",
    fallback_key: str | None = None,
) -> list[Any] | None:
    """Extract 0-based indexed items `[{'index': 0, ...}, ...]` into a dense Python list."""
    if not isinstance(reply, dict) or reply.get("status") != 200:
        return None
    items = reply.get("value")
    if not isinstance(items, list) or not items:
        return None
    parsed_pairs: list[tuple[int, Any]] = []
    for item in items:
        if not isinstance(item, dict) or "index" not in item:
            continue
        try:
            idx = int(item["index"])
        except (TypeError, ValueError):
            continue
        if idx < 0:
            continue
        if primary_key in item:
            val = item[primary_key]
        elif fallback_key and fallback_key in item:
            val = item[fallback_key]
        else:
            val = None
        parsed_pairs.append((idx, val))
    if not parsed_pairs:
        return None
    size = max(idx for idx, _ in parsed_pairs) + 1
    out: list[Any] = [None] * size
    for idx, val in parsed_pairs:
        out[idx] = val
    return out


def _extract_episode_scalar_str(reply: dict | None) -> str | None:
    """Extract a scalar string value from an Episode reply (handles scalar or 1-item list)."""
    if not isinstance(reply, dict):
        return None
    for key in ("value", "ampname", "name"):
        if key in reply and reply[key] is not None:
            val = reply[key]
            if isinstance(val, list):
                if not val:
                    continue
                first = val[0]
                val = first.get("value") if isinstance(first, dict) else first
            if val is not None:
                return str(val).strip()
    return None


async def _open_tcp_connection(host: str, port: int):
    """Open an asyncio TCP stream connection (isolated for clean mocking in tests)."""
    return await asyncio.open_connection(host, port)


# ── Control4 UDP push listener ───────────────────────────────────────────────


class _PushUDPProtocol(asyncio.DatagramProtocol):
    """Asyncio DatagramProtocol receiving unsolicited `0t` frames from a Control4 chassis."""

    def __init__(self, listener: "Control4PushListener") -> None:
        self._listener = listener

    def datagram_received(self, data: bytes, addr) -> None:
        text = data.decode("utf-8", "replace").strip()
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 PUSH RX from %s: %r", addr, text)
        self._listener.handle_frame(text)


class Control4PushListener:
    """Optional chassis-shared UDP listener for unsolicited `0t` status frames."""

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

    async def async_start(self, manager: "Control4UDPManager") -> bool:
        """Start listening and subscribe via `c4.sy.sub` only if a free slot exists."""
        self._refcount += 1
        if self._transport is not None:
            return self._subscribed

        sub_reply = await manager.async_query("c4.sy.sub")
        if not has_free_sub_slot(sub_reply):
            _LOGGER.warning(
                "Control4 %s:%s has no free c4.sy.sub slot (reply: %r); "
                "leaving push events disabled to avoid disrupting Control4 Director",
                self.host,
                self.port,
                sub_reply,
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
        # Subscribe from the listening socket so the chassis registers this port
        seq = f"{random.randint(0x1000, 0xFFF0):04x}"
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


# ── Base manager interface & capability flags ────────────────────────────────


class BaseAmpManager:
    """Common interface and capability descriptor across all supported amp/matrix families."""

    amp_type: str = AMP_TYPE_CONTROL4_AMP
    manufacturer: str = "Control4"
    default_model: str = "Matrix Amplifier"

    supports_tone_eq: bool = False
    supports_parametric_eq: bool = False
    supports_power_save: bool = False
    supports_output_mode: bool = False
    supports_input_gains: bool = False
    supports_push_events: bool = False
    supports_dsp_preset: bool = False
    supports_volume_mute_fallback: bool = False
    supports_volume_scale: bool = False
    volume_max_byte: int = CONTROL4_VOLUME_MAX_BYTE_DEFAULT

    def __init__(self, host: str, port: int, timeout: float = 2.0) -> None:
        self.host = host
        self.port = int(port)
        self.udp_timeout = float(timeout)
        self.timeout = float(timeout)

    def is_offline(self, threshold: int = 3) -> bool:
        """Return True if this chassis has reached `threshold` consecutive poll failures."""
        backoff = _STATUS_BACKOFF.get((self.host, self.port))
        return bool(backoff and backoff[0] >= threshold)

    def _is_in_backoff(self) -> bool:
        """Return True while the chassis offline backoff window is active."""
        backoff = _STATUS_BACKOFF.get((self.host, self.port))
        if not backoff:
            return False
        return asyncio.get_running_loop().time() < backoff[1]

    def forget_status(self, reset_backoff: bool = True) -> None:
        """Drop the shared read after a command, so the next poll reads anew."""
        key = (self.host, self.port)
        _STATUS_GEN[key] = _STATUS_GEN.get(key, 0) + 1
        _STATUS_CACHE.pop(key, None)
        if reset_backoff:
            _STATUS_BACKOFF.pop(key, None)

    def forget_eq_status(self) -> None:
        """Drop shared EQ, PEQ, shelf, and DSP preset caches for this chassis."""
        key = (self.host, self.port)
        _EQ_STATUS_CACHE.pop(key, None)
        for zkey in [k for k in _PEQ_CACHE if k[:2] == key]:
            _PEQ_CACHE.pop(zkey, None)
        for zkey in [k for k in _SHELF_CACHE if k[:2] == key]:
            _SHELF_CACHE.pop(zkey, None)
        for akey in [k for k in _EPISODE_AUX_CACHE if k[:2] == key]:
            _EPISODE_AUX_CACHE.pop(akey, None)

    def get_diagnostics(self) -> dict:
        """Return sanitized runtime diagnostics for this chassis."""
        key = (self.host, self.port)
        hit = _STATUS_CACHE.get(key)
        backoff = _STATUS_BACKOFF.get(key)
        push = _PUSH_LISTENERS.get(key)
        return {
            "amp_type": self.amp_type,
            "port": self.port,
            "udp_timeout": self.udp_timeout,
            "protocol_debug": _PROTOCOL_DEBUG,
            "status_generation": _STATUS_GEN.get(key, 0),
            "cached_status": hit[1] if hit else None,
            "backoff_failures": backoff[0] if backoff else 0,
            "device_info": _DEVICE_INFO_CACHE.get(key),
            "push_active": bool(push and push.active),
        }

    # Default safe no-ops for capability-gated methods
    async def async_device_info(self) -> dict:
        return {}

    async def async_get_digital_inputs(self, input_count: int = 8) -> dict[int, bool]:
        return {}

    async def async_status(self, max_age: float = STATUS_MAX_AGE):
        return None

    async def async_eq_status(self, max_age: float = STATUS_MAX_AGE):
        return None

    async def async_send_command(self, command: str):
        return None

    async def async_set_route(self, output_zone: int, input_num: int):
        return None

    async def async_set_zone_volume(self, zone: int, volume_pct: float | int):
        return None

    async def async_set_zone_mute(self, zone: int, mute: bool):
        return None

    async def async_turn_zone_on(self, zone: int, source: int, volume_pct: float | int | None = None):
        return None

    async def async_turn_zone_off(self, zone: int):
        return None

    async def async_set_max_volume(self, zone: int, volume: float):
        return None

    async def async_get_max_volume(self, zone: int, *, respect_backoff: bool = False) -> int | None:
        return None

    async def async_set_mode(self, zone: int, mode_str: str):
        return None

    async def async_get_mode(self, zone: int, *, respect_backoff: bool = False) -> str | None:
        return None

    async def async_set_power_save(self, active: bool):
        return None

    async def async_get_power_save(self, *, respect_backoff: bool = False) -> bool | None:
        return None

    async def async_set_input_gain(self, input_num: int, level: float, protocol: str = "legacy_ingain"):
        return None

    async def async_get_input_gain(self, input_num: int, *, respect_backoff: bool = False) -> int | None:
        return None

    async def async_set_tone(self, zone: int, kind: str, value: float | int):
        return None

    async def async_get_parametric_eq(
        self,
        zone: int,
        *,
        max_age: float = PEQ_CACHE_TTL,
        respect_backoff: bool = False,
    ):
        return None

    async def async_set_parametric_eq(self, zone: int, bands):
        return None

    async def async_get_shelf_freqs(
        self,
        zone: int,
        *,
        max_age: float = SHELF_CACHE_TTL,
        respect_backoff: bool = False,
    ) -> dict:
        return {"bass_freq": None, "treble_freq": None}

    async def async_set_bass_freq(self, zone: int, freq_idx: int):
        return None

    async def async_set_treble_freq(self, zone: int, freq_idx: int):
        return None

    async def async_reset_parametric_eq(self, zone: int):
        return None

    async def async_get_dsp_preset(
        self,
        zone: int,
        *,
        max_age: float = PEQ_CACHE_TTL,
        respect_backoff: bool = False,
    ) -> int | None:
        return None

    async def async_set_dsp_preset(self, zone: int, preset_idx: int):
        return None

    async def async_get_input_names(self) -> list[str]:
        return []

    async def async_get_zone_names(self) -> list[str]:
        return []

    async def async_close(self) -> None:
        return None


# ── Control4 UDP managers (Matrix Amplifier & Audio Matrix Switch) ───────────


class Control4UDPManager(BaseAmpManager):
    """Shared UDP protocol manager for Control4 Matrix Amplifiers and Audio Matrix Switches."""

    manufacturer = "Control4"
    _set_prefix: str = "0s2a"
    _cmd_ns: str = "c4.amp"
    _status_commands: tuple[str, ...] = STATUS_COMMANDS
    _eq_status_commands: tuple[str, ...] = EQ_STATUS_COMMANDS

    supports_tone_eq = True
    supports_input_gains = True
    supports_push_events = True
    supports_volume_mute_fallback = True
    supports_volume_scale = True

    def __init__(
        self,
        host: str,
        port: int = 8750,
        udp_timeout: float = 2.0,
        volume_max_byte: int = CONTROL4_VOLUME_MAX_BYTE_DEFAULT,
    ) -> None:
        super().__init__(host, port, udp_timeout)
        self.volume_max_byte = normalize_volume_max_byte(volume_max_byte)
        self._logged_v01_volume_hint = False
        # Random start so a restart does not predictably reuse the last number.
        self._seq = random.randint(SEQ_MIN, SEQ_MAX)

    def get_diagnostics(self) -> dict:
        """Return sanitized runtime diagnostics including the configured volume ceiling."""
        diag = super().get_diagnostics()
        diag["volume_max_byte"] = self.volume_max_byte
        diag["volume_max_hex"] = f"0x{self.volume_max_byte:02x}"
        return diag

    def _next_counter(self) -> str:
        """Return the next sequence prefix, never equal to the previous one."""
        self._seq = SEQ_MIN + (self._seq - SEQ_MIN + 1) % (SEQ_MAX - SEQ_MIN + 1)
        return f"{self._set_prefix}{self._seq}"

    async def async_send_command(self, command: str):
        """Send a UDP command to the chassis using Safe Transport logic."""
        key = (self.host, self.port)
        lock = _get_lock(_CHASSIS_LOCKS, key)
        async with lock:
            cmd_head = command.split(" ", 1)[0]
            can_retry = cmd_head in _IDEMPOTENT_COMMANDS
            res, timed_out = await self._async_send_once(command)

            if res is None and timed_out and can_retry:
                _LOGGER.debug(
                    "No reply from %s:%s to %r; retrying once with a new sequence number",
                    self.host,
                    self.port,
                    command,
                )
                res, timed_out = await self._async_send_once(command)
                if res is None and timed_out:
                    _LOGGER.warning("No reply from %s:%s to %r after retry", self.host, self.port, command)
            self.forget_status(reset_backoff=res is not None)
            if cmd_head.endswith((".bassgain", ".trebgain", ".bal", ".eq")):
                self.forget_eq_status()
            return res

    async def _async_send_once(self, command: str):
        """Send one frame; return `(reply or None, whether it timed out)`."""
        counter = self._next_counter()
        payload = f"{counter} {command} \r\n"
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 TX %s:%s -> %r", self.host, self.port, payload.strip())

        loop = asyncio.get_running_loop()

        def _send_and_wait():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(self.udp_timeout)

            try:
                sock.sendto(payload.encode("utf-8"), (self.host, self.port))
                while True:
                    data, _ = sock.recvfrom(1024)
                    received = data.decode("utf-8", "replace").strip()
                    expected_prefix = counter.replace("s", "r", 1)
                    if received.startswith(expected_prefix):
                        return received, False
            except TimeoutError:
                return None, True
            except Exception as err:
                _LOGGER.error("Error sending UDP to %s:%s - %s", self.host, self.port, err)
                return None, False
            finally:
                sock.close()

        res = await loop.run_in_executor(None, _send_and_wait)
        if _PROTOCOL_DEBUG:
            _LOGGER.debug("Control4 RX %s:%s <- %r (timeout=%s)", self.host, self.port, res[0], res[1])

        # 10ms hardware guard delay to prevent packet drops on legacy network cards
        await asyncio.sleep(0.01)
        return res

    async def async_query(self, command: str):
        """Send one GET frame (`0g<4hex> <command>`); return reply line or None."""
        seq = f"{random.randint(0x1000, 0xFFF0):04x}"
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
        lock = _get_lock(_CHASSIS_LOCKS, key)
        async with lock:
            res = await loop.run_in_executor(None, _ask)
            if _PROTOCOL_DEBUG:
                _LOGGER.debug("Control4 GET RX %s:%s <- %r", self.host, self.port, res)
            await asyncio.sleep(0.01)
            return res

    # ── Unified channel / zone methods ───────────────────────────────────────

    async def async_set_route(self, output_zone: int, input_num: int):
        """Route a physical input (1-based) to an output zone (0 = disconnect/off)."""
        zone_hex = f"{int(output_zone):02x}"
        input_hex = f"{max(0, int(input_num)):02x}"
        return await self.async_send_command(f"{self._cmd_ns}.out {zone_hex} {input_hex}")

    async def async_set_zone_volume(self, zone: int, volume_pct: float | int):
        """Set zone volume (`0..100` percent mapped onto `0x9B..volume_max_byte`)."""
        zone_hex = f"{int(zone):02x}"
        vol_byte = encode_control4_volume(volume_pct, self.volume_max_byte)
        res = await self.async_send_command(f"{self._cmd_ns}.chvol {zone_hex} {vol_byte:02x}")
        if is_control4_reply_code(res, "v01"):
            if not self._logged_v01_volume_hint:
                self._logged_v01_volume_hint = True
                _LOGGER.warning(
                    "Control4 %s:%s rejected volume byte 0x%02x for zone %s with v01 "
                    "(configured ceiling is 0x%02x / %d). If your unit caps below 0xFF "
                    "(for example some C4-16AMP3-B amplifiers cap at 0xD8 / 216), "
                    "lower 'Hardware Volume Ceiling' in Options -> Hardware, EQ & Polling Features.",
                    self.host,
                    self.port,
                    vol_byte,
                    zone,
                    self.volume_max_byte,
                    self.volume_max_byte,
                )
            else:
                _LOGGER.debug(
                    "Control4 %s:%s rejected volume byte 0x%02x for zone %s with v01 (ceiling 0x%02x)",
                    self.host,
                    self.port,
                    vol_byte,
                    zone,
                    self.volume_max_byte,
                )
        return res

    async def async_set_zone_mute(self, zone: int, mute: bool):
        """Set native zone mute (`01` = muted, `00` = unmuted)."""
        zone_hex = f"{int(zone):02x}"
        val = "01" if mute else "00"
        return await self.async_send_command(f"{self._cmd_ns}.mute {zone_hex} {val}")

    async def async_turn_zone_on(self, zone: int, source: int, volume_pct: float | int | None = None):
        """Preload play volume (if supplied), wake chassis power save (if supported), and route source."""
        if volume_pct is not None:
            await self.async_set_zone_volume(zone, volume_pct)
        if self.supports_power_save:
            await self.async_set_power_save(False)
        return await self.async_set_route(zone, source)

    async def async_turn_zone_off(self, zone: int):
        """Turn off a single zone by routing input `00`."""
        return await self.async_set_route(zone, 0)

    async def async_set_max_volume(self, zone: int, volume: float):
        """Set hardware max volume (`0..100` mapped onto `0x9B..volume_max_byte`)."""
        zone_hex = f"{int(zone):02x}"
        vol_byte = encode_control4_volume(volume, self.volume_max_byte)
        return await self.async_send_command(f"{self._cmd_ns}.chvolmax {zone_hex} {vol_byte:02x}")

    async def async_set_mode(self, zone: int, mode_str: str):
        """Set output topology mode (Control4 Matrix Amplifier only)."""
        if not self.supports_output_mode:
            return None
        zone_hex = f"{int(zone):02x}"
        modes = {"stereo": "00", "mono_summed": "01", "bridged_mono": "02"}
        mode_hex = modes.get(mode_str.lower(), "00")
        return await self.async_send_command(f"{self._cmd_ns}.chmode {zone_hex} {mode_hex}")

    async def async_set_power_save(self, active: bool):
        """Set system power save mode (Control4 Matrix Amplifier only)."""
        if not self.supports_power_save:
            return None
        val = "01 00" if active else "00 00"
        return await self.async_send_command(f"{self._cmd_ns}.psave {val}")

    async def async_get_power_save(self, *, respect_backoff: bool = False) -> bool | None:
        """Query power save flag (`GET c4.amp.psave`). Returns None if unsupported."""
        if not self.supports_power_save:
            return None
        if respect_backoff and self._is_in_backoff():
            return None
        cmd = f"{self._cmd_ns}.psave"
        vals = parse_list_reply(await self.async_query(cmd), cmd)
        if not vals:
            return None
        return vals[0] != 0

    async def async_set_input_gain(self, input_num: int, level: float, protocol: str = "legacy_ingain"):
        """Set input gain trim (`legacy_ingain` `-6..+6 dB` or verified `igain` signed 2's comp)."""
        if not self.supports_input_gains:
            return None
        input_hex = f"{int(input_num):02x}"
        if protocol == "igain":
            gain_hex = signed_int_to_hex(int(round(level)))
            return await self.async_send_command(f"{self._cmd_ns}.igain {input_hex} {gain_hex}")
        gain_hex = f"{int(128 + level):02x}"
        return await self.async_send_command(f"{self._cmd_ns}.ingain {input_hex} {gain_hex}")

    async def async_get_input_gain(self, input_num: int, *, respect_backoff: bool = False) -> int | None:
        """Read input gain trim via `GET <ns>.igain {in}` (signed dB, or None)."""
        if not self.supports_input_gains:
            return None
        if respect_backoff and self._is_in_backoff():
            return None
        input_hex = f"{int(input_num):02x}"
        cmd = f"{self._cmd_ns}.igain"
        reply = await self.async_query(f"{cmd} {input_hex}")
        parsed = parse_single_zone_byte(reply, cmd)
        if parsed is None:
            return None
        raw = parsed[1]
        return raw - 256 if raw >= 128 else raw

    async def async_set_tone(self, zone: int, kind: str, value: float | int):
        """Set per-zone Bass, Treble, or Balance (`kind` in `'bass'`, `'treble'`, `'balance'`)."""
        if not self.supports_tone_eq:
            return None
        suffix = _TONE_CMD_SUFFIX.get(kind)
        if not suffix:
            raise ValueError(f"Unsupported tone control kind: {kind}")
        zone_hex = f"{int(zone):02x}"
        val_hex = signed_int_to_hex(int(round(float(value))))
        return await self.async_send_command(f"{self._cmd_ns}.{suffix} {zone_hex} {val_hex}")

    async def async_device_info(self) -> dict:
        """Query `c4.sy.info` and `c4.sy.fwv` once per chassis, locked and cached for this process."""
        key = (self.host, self.port)
        if key in _DEVICE_INFO_CACHE:
            return _DEVICE_INFO_CACHE[key]
        lock = _get_lock(_DEVICE_INFO_LOCKS, key)
        async with lock:
            if key in _DEVICE_INFO_CACHE:
                return _DEVICE_INFO_CACHE[key]
            info_reply = await self.async_query("c4.sy.info")
            fwv_reply = await self.async_query("c4.sy.fwv") if info_reply else None
            parsed = parse_device_info(info_reply, fwv_reply)
            _DEVICE_INFO_CACHE[key] = parsed
            return parsed

    async def async_get_digital_inputs(self, input_count: int = 8) -> dict[int, bool]:
        """Probe `<ns>.digi` per input; stops immediately if model answers n01."""
        flags: dict[int, bool] = {}
        cmd = f"{self._cmd_ns}.digi"
        for idx in range(1, input_count + 1):
            reply = await self.async_query(f"{cmd} {idx:02x}")
            if not reply or "n01" in reply:
                break
            parsed = parse_single_zone_byte(reply, cmd)
            if parsed is None:
                break
            flags[idx] = parsed[1] != 0
        return flags

    async def async_status(self, max_age: float = STATUS_MAX_AGE):
        """Live chassis routing, volumes, and mutes (`{"ain", "avol", "amut"}`), cached per host."""
        key = (self.host, self.port)
        lock = _get_lock(_STATUS_LOCKS, key)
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

            # Query routing (ain) first; if the chassis does not answer GET frames,
            # short-circuit instead of burning timeouts on avol and amut.
            first_cmd = self._status_commands[0]
            ain = parse_list_reply(await self.async_query(first_cmd), first_cmd)
            if _STATUS_GEN.get(key, 0) != gen:
                return None
            if not ain:
                _record_backoff(key, loop.time(), self.host, self.port)
                return None

            out = {"ain": ain}
            for command in self._status_commands[1:]:
                values = parse_list_reply(await self.async_query(command), command)
                if _STATUS_GEN.get(key, 0) != gen:
                    return None
                out[command.rsplit(".", 1)[1]] = values

            _STATUS_BACKOFF.pop(key, None)
            _STATUS_CACHE[key] = (loop.time(), out)
            return out

    async def async_eq_status(self, max_age: float = STATUS_MAX_AGE):
        """Live chassis bass, treble, and balance per zone, cached per host."""
        if not self.supports_tone_eq:
            return None
        key = (self.host, self.port)
        lock = _get_lock(_EQ_STATUS_LOCKS, key)
        async with lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            hit = _EQ_STATUS_CACHE.get(key)
            if hit and now - hit[0] < max_age:
                return hit[1]
            backoff = _STATUS_BACKOFF.get(key)
            if backoff and now < backoff[1]:
                return None

            bss_cmd, trb_cmd, bal_cmd = self._eq_status_commands
            abss = parse_signed_list_reply(await self.async_query(bss_cmd), bss_cmd)
            if abss is None:
                _EQ_STATUS_CACHE[key] = (loop.time(), None)
                return None
            atrb = parse_signed_list_reply(await self.async_query(trb_cmd), trb_cmd)
            abal = parse_signed_list_reply(await self.async_query(bal_cmd), bal_cmd)
            out = {"bass": abss, "treble": atrb, "balance": abal}
            _EQ_STATUS_CACHE[key] = (loop.time(), out)
            return out

    def get_or_create_push_listener(self) -> Control4PushListener:
        """Return the shared Control4PushListener for this chassis."""
        key = (self.host, self.port)
        listener = _PUSH_LISTENERS.get(key)
        if listener is None:
            listener = Control4PushListener(self.host, self.port)
            _PUSH_LISTENERS[key] = listener
        return listener


class Control4AmpManager(Control4UDPManager):
    """Manager for Control4 Matrix Amplifiers (`C4-8AMP1-B`, `C4-16AMP3-B`, `c4.amp.*`)."""

    amp_type = AMP_TYPE_CONTROL4_AMP
    default_model = "Matrix Amplifier"
    _set_prefix = "0s2a"
    _cmd_ns = "c4.amp"
    _status_commands = STATUS_COMMANDS
    _eq_status_commands = EQ_STATUS_COMMANDS

    supports_parametric_eq = True
    supports_power_save = True
    supports_output_mode = True

    async def async_get_parametric_eq(
        self,
        zone: int,
        *,
        max_age: float = PEQ_CACHE_TTL,
        respect_backoff: bool = False,
    ):
        """Read the 5-band parametric EQ for a zone (cached per zone so all 5 bands share one query)."""
        zkey = (self.host, self.port, int(zone))
        lock = _get_lock(_PEQ_LOCKS, zkey)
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
        lock = _get_lock(_SHELF_LOCKS, zkey)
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


# Preserve backwards-compatible export name for existing imports and tests
Control4Manager = Control4AmpManager


class Control4MatrixSwitchManager(Control4UDPManager):
    """Manager for Control4 Audio Matrix Switches (`C4-16ZAMSV3-B`, `0s17<seq>`, `c4.asw.*`).

    Gates amplifier-only `psave`, `chmode`, and 5-band PEQ commands.
    """

    amp_type = AMP_TYPE_CONTROL4_MATRIX
    default_model = "Audio Matrix Switch"
    _set_prefix = "0s17"
    _cmd_ns = "c4.asw"
    _status_commands = MATRIX_STATUS_COMMANDS
    _eq_status_commands = MATRIX_EQ_STATUS_COMMANDS

    supports_parametric_eq = False
    supports_power_save = False
    supports_output_mode = False


# ── Episode Response DSP Amplifier TCP JSON client & manager ─────────────────


class _EpisodeTCPClient:
    """Shared per-chassis persistent TCP JSON client for Episode Response DSP amplifiers."""

    def __init__(self, host: str, port: int, username: str, password: str, timeout: float) -> None:
        self.host = host
        self.port = int(port)
        self.username = username
        self.password = password
        self.timeout = float(timeout)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._authenticated = False
        self._rx_buffer = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.last_error: str | None = None

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    @property
    def authenticated(self) -> bool:
        return self.connected and self._authenticated

    def update_credentials(self, username: str, password: str, timeout: float) -> None:
        """Sync credentials/timeout across zone managers; invalidate auth if changed."""
        self.timeout = float(timeout)
        new_user = username or "episode"
        cred_changed = False
        if new_user != self.username:
            self.username = new_user
            cred_changed = True
        if password and password != "[REDACTED]" and password != self.password:
            self.password = password
            cred_changed = True
        if cred_changed:
            self._authenticated = False

    def _ensure_loop(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._loop is not loop or self._lock is None:
            self._loop = loop
            self._lock = asyncio.Lock()
            self._reader = None
            self._writer = None
            self._authenticated = False
            self._rx_buffer = ""
            self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        return self._lock

    async def _async_disconnect(self) -> None:
        writer = self._writer
        self._reader = None
        self._writer = None
        self._authenticated = False
        self._rx_buffer = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        if writer is not None:
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=0.5)
            except Exception:
                pass

    async def async_close(self) -> None:
        """Close the persistent TCP socket cleanly."""
        lock = self._ensure_loop()
        async with lock:
            await self._async_disconnect()

    async def _async_send_and_recv(self, payload: dict) -> dict:
        """Write NULL-terminated JSON and read balanced-brace JSON until matching reply arrives."""
        if self._reader is None or self._writer is None:
            raise ConnectionError("Episode TCP socket is not connected")

        raw_json = json.dumps(payload, separators=(",", ":"))
        wire = (raw_json + "\x00").encode("utf-8")
        if _PROTOCOL_DEBUG:
            redacted = {**payload, "password": "[REDACTED]"} if "password" in payload else payload
            _LOGGER.debug("Episode TX %s:%s -> %s", self.host, self.port, redacted)

        self._writer.write(wire)
        await asyncio.wait_for(self._writer.drain(), timeout=self.timeout)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout
        req_type = payload.get("type")

        while True:
            while True:
                obj, self._rx_buffer = pop_next_episode_json_object(self._rx_buffer)
                if obj is None:
                    break
                if _PROTOCOL_DEBUG:
                    _LOGGER.debug("Episode RX %s:%s <- %s", self.host, self.port, obj)
                msg_type = obj.get("type")
                if msg_type == req_type or (msg_type in (None, "error") and "status" in obj):
                    return obj
                # Unsolicited push frame on the TCP stream: invalidate cached status and continue reading
                _STATUS_CACHE.pop((self.host, self.port), None)

            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for Episode reply to {req_type!r}")

            chunk = await asyncio.wait_for(self._reader.read(4096), timeout=remaining)
            if not chunk:
                raise EOFError("Episode TCP socket closed by peer")
            self._rx_buffer += self._decoder.decode(chunk).replace("\x00", "")

    async def _async_login(self) -> bool:
        """Run the Episode per-connection JSON login handshake."""
        reply = await self._async_send_and_recv(
            {
                "type": "login",
                "username": self.username,
                "password": self.password,
            }
        )
        if reply.get("status") == 200:
            self._authenticated = True
            self.last_error = None
            return True
        self._authenticated = False
        self.last_error = "invalid_auth"
        _LOGGER.warning(
            "Episode login failed on %s:%s (status=%s)",
            self.host,
            self.port,
            reply.get("status"),
        )
        return False

    async def _async_ensure_connected(self) -> bool:
        """Connect TCP socket and authenticate if not already ready."""
        if self.connected and self._authenticated:
            return True
        if not self.connected:
            await self._async_disconnect()
            try:
                reader, writer = await asyncio.wait_for(
                    _open_tcp_connection(self.host, self.port),
                    timeout=self.timeout,
                )
            except (*_TIMEOUT_ERRORS, OSError) as err:
                self.last_error = "cannot_connect"
                _LOGGER.debug("Episode TCP connect failed for %s:%s: %s", self.host, self.port, err)
                return False
            self._reader = reader
            self._writer = writer
            self._rx_buffer = ""
            self._decoder = codecs.getincrementaldecoder("utf-8")("replace")

        try:
            ok = await self._async_login()
        except (*_TIMEOUT_ERRORS, EOFError, OSError) as err:
            self.last_error = "cannot_connect"
            _LOGGER.debug("Episode login handshake error on %s:%s: %s", self.host, self.port, err)
            await self._async_disconnect()
            return False

        if not ok:
            await self._async_disconnect()
            return False
        return True

    async def async_validate_connection(self) -> tuple[bool, str | None]:
        """Connect and verify Episode login credentials; returns `(ok, error_key)`."""
        lock = self._ensure_loop()
        async with lock:
            ok = await self._async_ensure_connected()
            return ok, (None if ok else (self.last_error or "cannot_connect"))

    async def async_request(self, payload: dict) -> dict | None:
        """Send one JSON command over the persistent locked TCP client.

        Automatically reconnects and re-authenticates once on socket EOF/reset or `status: 402`.
        """
        lock = self._ensure_loop()
        async with lock:
            had_existing_conn = self.connected and self._authenticated
            if not await self._async_ensure_connected():
                return None

            try:
                reply = await self._async_send_and_recv(payload)
            except (EOFError, ConnectionError, OSError) as err:
                _LOGGER.debug(
                    "Episode %s:%s disconnected on %r (%s); reconnecting once",
                    self.host,
                    self.port,
                    payload.get("type"),
                    err,
                )
                await self._async_disconnect()
                if not await self._async_ensure_connected():
                    return None
                try:
                    reply = await self._async_send_and_recv(payload)
                except (*_TIMEOUT_ERRORS, EOFError, OSError) as retry_err:
                    self.last_error = "cannot_connect"
                    _LOGGER.debug("Episode %s:%s retry failed: %s", self.host, self.port, retry_err)
                    await self._async_disconnect()
                    return None
            except _TIMEOUT_ERRORS as err:
                self.last_error = "timeout"
                _LOGGER.debug("Episode %s:%s timed out on %r: %s", self.host, self.port, payload.get("type"), err)
                await self._async_disconnect()
                # Only retry if the timeout happened on a previously idle socket that may have gone half-open
                if had_existing_conn and await self._async_ensure_connected():
                    try:
                        return await self._async_send_and_recv(payload)
                    except (*_TIMEOUT_ERRORS, EOFError, OSError):
                        await self._async_disconnect()
                return None

            if reply.get("status") == 402:
                _LOGGER.debug("Episode %s:%s returned 402 (Log in first); re-authenticating", self.host, self.port)
                self._authenticated = False
                reauthed = False
                try:
                    reauthed = await self._async_login()
                except (*_TIMEOUT_ERRORS, EOFError, OSError):
                    reauthed = False
                if not reauthed:
                    await self._async_disconnect()
                    reauthed = await self._async_ensure_connected()
                if not reauthed:
                    return None
                try:
                    reply = await self._async_send_and_recv(payload)
                except (*_TIMEOUT_ERRORS, EOFError, OSError):
                    await self._async_disconnect()
                    return None

            return reply


class EpisodeAmpManager(BaseAmpManager):
    """Manager for Episode Response DSP Amplifiers (`EA-RSP-2D/8D/12D/16D`, TCP JSON port 8080)."""

    amp_type = AMP_TYPE_EPISODE_AMP
    manufacturer = "Episode"
    default_model = "Response Matrix Amplifier"

    supports_tone_eq = False
    supports_parametric_eq = False
    supports_power_save = True
    supports_output_mode = True
    supports_input_gains = True
    supports_push_events = False
    supports_dsp_preset = True
    supports_volume_mute_fallback = False
    supports_hardware_max_volume = True

    def __init__(
        self,
        host: str,
        port: int = 8080,
        username: str = "episode",
        password: str = "",
        timeout: float = 2.0,
    ) -> None:
        super().__init__(host, port, timeout)
        self.username = username or "episode"
        self.password = password or ""
        key = (self.host, self.port)
        client = _EPISODE_CLIENTS.get(key)
        if client is None:
            client = _EpisodeTCPClient(self.host, self.port, self.username, self.password, self.timeout)
            _EPISODE_CLIENTS[key] = client
        else:
            client.update_credentials(self.username, self.password, self.timeout)
        self._client = client

    def get_diagnostics(self) -> dict:
        """Return sanitized runtime diagnostics (never includes password)."""
        diag = super().get_diagnostics()
        diag["username"] = self.username
        diag["tcp_connected"] = self._client.connected
        diag["tcp_authenticated"] = self._client.authenticated
        return diag

    async def async_validate_connection(self) -> tuple[bool, str | None]:
        """Validate TCP connectivity and Episode credentials."""
        return await self._client.async_validate_connection()

    async def async_close(self) -> None:
        """Close the shared persistent TCP connection for this chassis."""
        await self._client.async_close()

    async def async_query_json(self, cmd_type: str, value: Any = None) -> dict | None:
        """Send an Episode `get_*` JSON request without invalidating status cache."""
        payload: dict[str, Any] = {"type": cmd_type}
        if value is not None:
            payload["value"] = value
        return await self._client.async_request(payload)

    async def async_command_json(self, cmd_type: str, value: Any = None) -> dict | None:
        """Send an Episode `set_*` JSON command and invalidate cached chassis state."""
        payload: dict[str, Any] = {"type": cmd_type}
        if value is not None:
            payload["value"] = value
        reply = await self._client.async_request(payload)
        ok = isinstance(reply, dict) and reply.get("status") in (200, 700)
        self.forget_status(reset_backoff=ok)
        if cmd_type == "set_dsppreset":
            _EPISODE_AUX_CACHE.pop((self.host, self.port, "dsppreset"), None)
        elif cmd_type == "set_inputvol":
            _EPISODE_AUX_CACHE.pop((self.host, self.port, "inputvol"), None)
        elif cmd_type == "set_maxvol":
            _EPISODE_AUX_CACHE.pop((self.host, self.port, "maxvol"), None)
        elif cmd_type in ("set_bridgemode", "set_stereomono"):
            _EPISODE_AUX_CACHE.pop((self.host, self.port, "mode"), None)
        return reply

    async def async_send_command(self, command: str):
        """Send a raw JSON payload (or bare Episode command type) via `send_raw_command`."""
        if not command or not command.strip():
            return None
        text = command.strip()
        if text.startswith("{"):
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as err:
                _LOGGER.warning("Invalid JSON passed to Episode send_raw_command: %s", err)
                return None
            if not isinstance(payload, dict) or "type" not in payload:
                return None
        else:
            payload = {"type": text}

        reply = await self._client.async_request(payload)
        self.forget_status(reset_backoff=reply is not None)
        return json.dumps(reply, separators=(",", ":")) if reply is not None else None

    # ── Device info & discovery helpers ──────────────────────────────────────

    async def async_device_info(self) -> dict:
        """Query `get_ampname` once per chassis, locked and cached."""
        key = (self.host, self.port)
        if key in _DEVICE_INFO_CACHE:
            return _DEVICE_INFO_CACHE[key]
        lock = _get_lock(_DEVICE_INFO_LOCKS, key)
        async with lock:
            if key in _DEVICE_INFO_CACHE:
                return _DEVICE_INFO_CACHE[key]
            reply = await self.async_query_json("get_ampname")
            if reply is None:
                return {}
            model_name = _extract_episode_scalar_str(reply) if reply.get("status") == 200 else None
            parsed = {
                "manufacturer": self.manufacturer,
                "model": model_name or self.default_model,
            }
            if model_name or reply.get("status") in (200, 700):
                _DEVICE_INFO_CACHE[key] = parsed
            return parsed

    async def async_get_input_names(self) -> list[str]:
        """Read physical input names via `get_inputname` (`[{'index':0,'name':'...'}]`)."""
        reply = await self.async_query_json("get_inputname")
        vals = _parse_episode_indexed_values(reply, primary_key="name", fallback_key="value")
        if not vals:
            return []
        return [
            str(v).strip() if v is not None and str(v).strip() else f"Input {idx + 1}"
            for idx, v in enumerate(vals)
        ]

    async def async_get_zone_names(self) -> list[str]:
        """Read physical zone names via `get_outputname` (`[{'index':0,'value':'...'}]`)."""
        reply = await self.async_query_json("get_outputname")
        vals = _parse_episode_indexed_values(reply, primary_key="value", fallback_key="name")
        if not vals:
            return []
        return [
            str(v).strip() if v is not None and str(v).strip() else f"Zone {idx + 1}"
            for idx, v in enumerate(vals)
        ]

    # ── Batch status readback & keepalive ────────────────────────────────────

    async def async_status(self, max_age: float = STATUS_MAX_AGE):
        """Read chassis power, routing, volumes, and mutes (`5.0s` cache + backoff).

        Naturally satisfies Episode's ~45s `get_powerstatus` keepalive via 15s media_player polling.
        """
        key = (self.host, self.port)
        lock = _get_lock(_STATUS_LOCKS, key)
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

            pwr_reply = await self.async_query_json("get_powerstatus")
            if _STATUS_GEN.get(key, 0) != gen:
                return None
            if pwr_reply is None:
                _record_backoff(key, loop.time(), self.host, self.port)
                return None

            status_code = pwr_reply.get("status")
            if status_code == 700:
                power_on = False
            elif status_code == 200:
                pwr_str = _extract_episode_scalar_str(pwr_reply)
                power_on = pwr_str not in ("0", "false", "False", None)
            else:
                _record_backoff(key, loop.time(), self.host, self.port)
                return None

            known_zones = _EPISODE_ZONE_COUNTS.get(key, 16)

            # If get_powerstatus itself answered 700 (standby), every zone is off; skip 3 redundant 700 round-trips.
            if status_code == 700:
                out = {
                    "powerstatus": 0,
                    "ain": [0] * known_zones,
                    "avol": None,
                    "avol_pct": None,
                    "amut": None,
                }
                _STATUS_BACKOFF.pop(key, None)
                _STATUS_CACHE[key] = (loop.time(), out)
                return out

            src_reply = await self.async_query_json("get_outputsource1")
            if _STATUS_GEN.get(key, 0) != gen:
                return None

            if src_reply is not None and src_reply.get("status") == 700:
                out = {
                    "powerstatus": 0,
                    "ain": [0] * known_zones,
                    "avol": None,
                    "avol_pct": None,
                    "amut": None,
                }
                _STATUS_BACKOFF.pop(key, None)
                _STATUS_CACHE[key] = (loop.time(), out)
                return out

            raw_sources = _parse_episode_indexed_values(src_reply)
            if raw_sources is None:
                if not power_on:
                    out = {
                        "powerstatus": 0,
                        "ain": [0] * known_zones,
                        "avol": None,
                        "avol_pct": None,
                        "amut": None,
                    }
                    _STATUS_BACKOFF.pop(key, None)
                    _STATUS_CACHE[key] = (loop.time(), out)
                    return out
                _record_backoff(key, loop.time(), self.host, self.port)
                return None

            _EPISODE_ZONE_COUNTS[key] = len(raw_sources)
            ain: list[int] = []
            for item in raw_sources:
                try:
                    src_idx = int(str(item).strip())
                except (TypeError, ValueError):
                    src_idx = -1
                if not power_on or src_idx < 0:
                    ain.append(0)
                else:
                    ain.append(src_idx + 1)

            vol_reply = await self.async_query_json("get_outputvol")
            if _STATUS_GEN.get(key, 0) != gen:
                return None
            mute_reply = await self.async_query_json("get_muteoutput")
            if _STATUS_GEN.get(key, 0) != gen:
                return None

            raw_vols = _parse_episode_indexed_values(vol_reply)
            avol_pct: list[int] | None = None
            avol: list[int] | None = None
            if raw_vols is not None:
                avol_pct = []
                for item in raw_vols:
                    try:
                        pct = max(0, min(100, int(round(float(str(item).strip())))))
                    except (TypeError, ValueError):
                        pct = 0
                    avol_pct.append(pct)
                avol = [pct + 155 for pct in avol_pct]

            raw_mutes = _parse_episode_indexed_values(mute_reply)
            amut: list[int] | None = None
            if raw_mutes is not None:
                amut = [1 if str(item).strip() == "1" else 0 for item in raw_mutes]

            out = {
                "powerstatus": 1 if power_on else 0,
                "ain": ain,
                "avol": avol,
                "avol_pct": avol_pct,
                "amut": amut,
            }
            _STATUS_BACKOFF.pop(key, None)
            _STATUS_CACHE[key] = (loop.time(), out)
            return out

    # ── Unified channel / zone & hardware feature methods ────────────────────

    async def async_turn_zone_on(self, zone: int, source: int, volume_pct: float | int | None = None):
        """Turn an Episode zone on:
        1) `set_powerstatus: "1"` (wake from standby `700`)
        2) `set_outputsource1` (`0..N-1`)
        3) `set_muteoutput: "0"`
        4) `set_outputvol` (if `volume_pct` supplied)
        """
        z = int(zone) - 1
        src_idx = max(0, int(source) - 1)
        await self.async_command_json("set_powerstatus", "1")
        await self.async_command_json("set_outputsource1", [{"index": z, "value": str(src_idx)}])
        res = await self.async_command_json("set_muteoutput", [{"index": z, "value": "0"}])
        if volume_pct is not None:
            pct = max(0, min(100, int(round(float(volume_pct)))))
            res = await self.async_command_json("set_outputvol", [{"index": z, "value": str(pct)}])
        return res

    async def async_turn_zone_off(self, zone: int):
        """Turn a single Episode zone off without powering down other active zones:
        1) `set_muteoutput: "1"`
        2) `set_outputsource1: "-1"`
        """
        z = int(zone) - 1
        await self.async_command_json("set_muteoutput", [{"index": z, "value": "1"}])
        return await self.async_command_json("set_outputsource1", [{"index": z, "value": "-1"}])

    async def async_set_route(self, output_zone: int, input_num: int):
        """Route 1-based physical input (`input_num`) to `output_zone` (`0` -> `"-1"` off)."""
        z = int(output_zone) - 1
        if int(input_num) <= 0:
            return await self.async_command_json("set_outputsource1", [{"index": z, "value": "-1"}])
        src_idx = int(input_num) - 1
        res = await self.async_command_json("set_outputsource1", [{"index": z, "value": str(src_idx)}])
        if isinstance(res, dict) and res.get("status") == 700:
            await self.async_command_json("set_powerstatus", "1")
            res = await self.async_command_json("set_outputsource1", [{"index": z, "value": str(src_idx)}])
        return res

    async def async_set_zone_volume(self, zone: int, volume_pct: float | int):
        """Set Episode zone volume (`0..100`)."""
        z = int(zone) - 1
        pct = max(0, min(100, int(round(float(volume_pct)))))
        return await self.async_command_json("set_outputvol", [{"index": z, "value": str(pct)}])

    async def async_set_zone_mute(self, zone: int, mute: bool):
        """Set Episode zone mute (`"1"` = muted, `"0"` = unmuted)."""
        z = int(zone) - 1
        return await self.async_command_json("set_muteoutput", [{"index": z, "value": "1" if mute else "0"}])

    async def async_set_power_save(self, active: bool):
        """Map Power Save switch to Episode Standby (`active=True` -> `"0"`, `active=False` -> `"1"`)."""
        return await self.async_command_json("set_powerstatus", "0" if active else "1")

    async def async_get_power_save(self, *, respect_backoff: bool = False) -> bool | None:
        """Return True when Episode amplifier is in Standby (`powerstatus == "0"` or `status == 700`)."""
        key = (self.host, self.port)
        hit = _STATUS_CACHE.get(key)
        if hit and hit[1] is not None and asyncio.get_running_loop().time() - hit[0] < STATUS_MAX_AGE:
            if "powerstatus" in hit[1]:
                return hit[1]["powerstatus"] == 0
        if respect_backoff and self._is_in_backoff():
            return None
        reply = await self.async_query_json("get_powerstatus")
        if reply is None:
            return None
        if reply.get("status") == 700:
            return True
        if reply.get("status") != 200:
            return None
        val = _extract_episode_scalar_str(reply)
        if val is None:
            return None
        return val in ("0", "false", "False")

    async def _async_cached_aux_list(
        self,
        cache_name: str,
        cmd_type: str,
        *,
        max_age: float = PEQ_CACHE_TTL,
        respect_backoff: bool = False,
    ) -> list[Any] | None:
        """Read and cache a chassis-wide Episode `get_*` indexed list across zones/inputs."""
        akey = (self.host, self.port, cache_name)
        lock = _get_lock(_EPISODE_AUX_LOCKS, akey)
        async with lock:
            now = asyncio.get_running_loop().time()
            hit = _EPISODE_AUX_CACHE.get(akey)
            if max_age > 0 and hit and now - hit[0] < max_age:
                return hit[1]
            if respect_backoff and self._is_in_backoff():
                return None
            reply = await self.async_query_json(cmd_type)
            if reply is not None and reply.get("status") == 700:
                return None
            parsed = _parse_episode_indexed_values(reply)
            _EPISODE_AUX_CACHE[akey] = (asyncio.get_running_loop().time(), parsed)
            return parsed

    async def async_set_max_volume(self, zone: int, volume: float):
        """Set Episode hardware zone max volume (`0..100`)."""
        z = int(zone) - 1
        pct = max(0, min(100, int(round(float(volume)))))
        return await self.async_command_json("set_maxvol", [{"index": z, "value": str(pct)}])

    async def async_get_max_volume(self, zone: int, *, respect_backoff: bool = False) -> int | None:
        """Read Episode hardware zone max volume (`0..100`)."""
        vals = await self._async_cached_aux_list("maxvol", "get_maxvol", respect_backoff=respect_backoff)
        z = int(zone) - 1
        if not vals or z < 0 or z >= len(vals) or vals[z] is None:
            return None
        try:
            return max(0, min(100, int(round(float(str(vals[z]).strip())))))
        except (TypeError, ValueError):
            return None

    async def async_set_mode(self, zone: int, mode_str: str):
        """Set Episode Output Mode via `set_bridgemode` (`"0"`/`"1"`) + `set_stereomono` (`"0"`/`"1"`)."""
        z = int(zone) - 1
        key = mode_str.lower()
        if key == "bridged_mono":
            bridge_val, mono_val = "1", "1"
        elif key == "mono_summed":
            bridge_val, mono_val = "0", "1"
        else:
            bridge_val, mono_val = "0", "0"
        await self.async_command_json("set_bridgemode", [{"index": z, "value": bridge_val}])
        return await self.async_command_json("set_stereomono", [{"index": z, "value": mono_val}])

    async def async_get_mode(self, zone: int, *, respect_backoff: bool = False) -> str | None:
        """Read Episode Output Mode via `get_bridgemode` and `get_stereomono`."""
        akey = (self.host, self.port, "mode")
        lock = _get_lock(_EPISODE_AUX_LOCKS, akey)
        async with lock:
            now = asyncio.get_running_loop().time()
            hit = _EPISODE_AUX_CACHE.get(akey)
            if hit and now - hit[0] < PEQ_CACHE_TTL:
                modes = hit[1]
            elif respect_backoff and self._is_in_backoff():
                return None
            else:
                bridge_reply = await self.async_query_json("get_bridgemode")
                bridge_vals = _parse_episode_indexed_values(bridge_reply)
                mono_vals = (
                    _parse_episode_indexed_values(await self.async_query_json("get_stereomono"))
                    if bridge_vals is not None
                    else None
                )
                modes = (bridge_vals, mono_vals) if bridge_vals is not None else None
                _EPISODE_AUX_CACHE[akey] = (asyncio.get_running_loop().time(), modes)

        if not modes:
            return None
        bridge_vals, mono_vals = modes
        z = int(zone) - 1
        if z < 0 or z >= len(bridge_vals):
            return None
        if str(bridge_vals[z]).strip() == "1":
            return "bridged_mono"
        if mono_vals and z < len(mono_vals) and str(mono_vals[z]).strip() == "1":
            return "mono_summed"
        return "stereo"

    async def async_set_input_gain(self, input_num: int, level: float, protocol: str = "episode"):
        """Set Episode physical input volume/trim (`set_inputvol`, 0-based input index)."""
        idx = max(0, int(input_num) - 1)
        val = int(round(float(level)))
        return await self.async_command_json("set_inputvol", [{"index": idx, "value": str(val)}])

    async def async_get_input_gain(self, input_num: int, *, respect_backoff: bool = False) -> int | None:
        """Read Episode physical input volume/trim (`get_inputvol`, 0-based input index)."""
        vals = await self._async_cached_aux_list("inputvol", "get_inputvol", respect_backoff=respect_backoff)
        idx = int(input_num) - 1
        if not vals or idx < 0 or idx >= len(vals) or vals[idx] is None:
            return None
        try:
            return int(round(float(str(vals[idx]).strip())))
        except (TypeError, ValueError):
            return None

    async def async_get_dsp_preset(
        self,
        zone: int,
        *,
        max_age: float = PEQ_CACHE_TTL,
        respect_backoff: bool = False,
    ) -> int | None:
        """Read Episode per-zone DSP preset (`0 = Flat`, `1 = Classic`, `2 = Pop`, `3 = Rock`, `4 = Jazz`)."""
        vals = await self._async_cached_aux_list(
            "dsppreset",
            "get_dsppreset",
            max_age=max_age,
            respect_backoff=respect_backoff,
        )
        z = int(zone) - 1
        if not vals or z < 0 or z >= len(vals) or vals[z] is None:
            return None
        try:
            preset = int(str(vals[z]).strip())
        except (TypeError, ValueError):
            return None
        return preset if 0 <= preset <= 4 else None

    async def async_set_dsp_preset(self, zone: int, preset_idx: int):
        """Set Episode per-zone DSP preset (`0..4`)."""
        z = int(zone) - 1
        clamped = max(0, min(4, int(preset_idx)))
        return await self.async_command_json("set_dsppreset", [{"index": z, "value": str(clamped)}])


# ── Manager factory ──────────────────────────────────────────────────────────


def create_amp_manager(entry_data: Mapping[str, Any]) -> BaseAmpManager:
    """Instantiate the appropriate chassis manager from a config entry's data dict.

    Defaults to `Control4AmpManager` (`control4_amp`, port `8750`) for all existing entries.
    """
    amp_type = str(entry_data.get("amp_type") or AMP_TYPE_CONTROL4_AMP)
    host = str(entry_data.get("host") or "")
    timeout = float(entry_data.get("udp_timeout", 2.0))

    if amp_type == AMP_TYPE_EPISODE_AMP:
        port = int(entry_data.get("port") or 8080)
        username = str(entry_data.get("username") or "episode")
        password = str(entry_data.get("password") or "")
        return EpisodeAmpManager(
            host=host,
            port=port,
            username=username,
            password=password,
            timeout=timeout,
        )

    port = int(entry_data.get("port") or 8750)
    volume_max_byte = normalize_volume_max_byte(entry_data.get("volume_max_byte"))
    if amp_type == AMP_TYPE_CONTROL4_MATRIX:
        return Control4MatrixSwitchManager(
            host=host,
            port=port,
            udp_timeout=timeout,
            volume_max_byte=volume_max_byte,
        )
    return Control4AmpManager(
        host=host,
        port=port,
        udp_timeout=timeout,
        volume_max_byte=volume_max_byte,
    )


def get_manager_class(amp_type: str | None) -> type[BaseAmpManager]:
    """Return the manager subclass for `amp_type` without instantiating network state."""
    if amp_type == AMP_TYPE_EPISODE_AMP:
        return EpisodeAmpManager
    if amp_type == AMP_TYPE_CONTROL4_MATRIX:
        return Control4MatrixSwitchManager
    return Control4AmpManager


def _infer_zone_count_from_model(model: str | None, amp_type: str) -> int | None:
    """Infer stereo zone count from a Control4 or Episode model string when live zone list is absent."""
    if not model:
        return None
    upper = model.upper()
    if amp_type == AMP_TYPE_EPISODE_AMP:
        for tag, zones in (("16D", 8), ("12D", 6), ("8D", 4), ("2D", 1)):
            if tag in upper:
                return zones
        return None
    if "16ZAMS" in upper:
        return 16
    if "8ZAMS" in upper or "16AMP" in upper:
        return 8
    if "8AMP" in upper:
        return 4
    if "4AMP" in upper:
        return 2
    return None


async def _probe_control4_host(host: str, port: int, timeout: float, amp_type_hint: str | None = None) -> dict | None:
    """Probe `host:port` over UDP for a Control4 Matrix Amplifier or Audio Matrix Switch."""
    probe = Control4UDPManager(host, port, udp_timeout=min(timeout, 1.25))
    info_reply = await probe.async_query("c4.sy.info")
    info = parse_device_info(info_reply, None)
    model = info.get("model")
    raw_info = (info.get("raw_info") or "").lower()
    model_lower = (model or "").lower()

    detected_type: str | None = None
    if amp_type_hint in (AMP_TYPE_CONTROL4_AMP, AMP_TYPE_CONTROL4_MATRIX):
        detected_type = amp_type_hint
    elif "zams" in model_lower or "audiomatrix" in raw_info or "asw" in raw_info:
        detected_type = AMP_TYPE_CONTROL4_MATRIX
    elif "amp" in model_lower or "chanamp" in raw_info:
        detected_type = AMP_TYPE_CONTROL4_AMP

    zone_count: int | None = None
    if detected_type == AMP_TYPE_CONTROL4_MATRIX:
        ain = parse_list_reply(await probe.async_query("c4.asw.ain"), "c4.asw.ain")
        if ain:
            zone_count = len(ain)
        elif not info:
            return None
    elif detected_type == AMP_TYPE_CONTROL4_AMP:
        ain = parse_list_reply(await probe.async_query("c4.amp.ain"), "c4.amp.ain")
        if ain:
            zone_count = len(ain)
        elif not info:
            return None
    else:
        # Fallback when c4.sy.info was unanswered or generic: probe ain namespaces directly
        amp_ain = parse_list_reply(await probe.async_query("c4.amp.ain"), "c4.amp.ain")
        if amp_ain:
            detected_type = AMP_TYPE_CONTROL4_AMP
            zone_count = len(amp_ain)
        else:
            asw_ain = parse_list_reply(await probe.async_query("c4.asw.ain"), "c4.asw.ain")
            if asw_ain:
                detected_type = AMP_TYPE_CONTROL4_MATRIX
                zone_count = len(asw_ain)
            elif info:
                detected_type = AMP_TYPE_CONTROL4_AMP
            else:
                return None

    if zone_count is None:
        zone_count = _infer_zone_count_from_model(model, detected_type)

    fallback_model = "Audio Matrix Switch" if detected_type == AMP_TYPE_CONTROL4_MATRIX else "Matrix Amplifier"
    return {
        "amp_type": detected_type,
        "port": port,
        "model": model or fallback_model,
        "zone_count": zone_count,
        "input_count": zone_count,
        "zone_names": [],
        "input_names": [],
        "auth_required": False,
    }


async def _probe_episode_host(
    host: str,
    port: int,
    username: str,
    password: str,
    timeout: float,
) -> dict | None:
    """Probe `host:port` over TCP for an Episode Response DSP Amplifier."""
    probe_pw = password or "episode"
    client = _EpisodeTCPClient(host, port, username or "episode", probe_pw, min(timeout, 1.5))
    try:
        try:
            reader, writer = await asyncio.wait_for(_open_tcp_connection(host, port), timeout=client.timeout)
        except (*_TIMEOUT_ERRORS, OSError):
            return None

        client._ensure_loop()
        client._reader = reader
        client._writer = writer

        try:
            login_reply = await client._async_send_and_recv(
                {"type": "login", "username": client.username, "password": client.password}
            )
        except (*_TIMEOUT_ERRORS, EOFError, OSError):
            return None

        status = login_reply.get("status")
        if status != 200:
            # Valid Episode JSON login challenge/rejection proves this is an Episode amplifier
            if login_reply.get("type") == "login" or isinstance(status, int):
                return {
                    "amp_type": AMP_TYPE_EPISODE_AMP,
                    "port": port,
                    "model": "Response Matrix Amplifier",
                    "zone_count": None,
                    "input_count": None,
                    "zone_names": [],
                    "input_names": [],
                    "auth_required": True,
                }
            return None

        # Login succeeded: read model, zone names, and input names on the same open socket
        model: str | None = None
        zone_names: list[str] = []
        input_names: list[str] = []
        try:
            amp_reply = await client._async_send_and_recv({"type": "get_ampname"})
            if amp_reply.get("status") == 200:
                model = _extract_episode_scalar_str(amp_reply)
            out_reply = await client._async_send_and_recv({"type": "get_outputname"})
            out_vals = _parse_episode_indexed_values(out_reply, primary_key="value", fallback_key="name")
            if out_vals:
                zone_names = [
                    str(v).strip() if v is not None and str(v).strip() else f"Zone {idx + 1}"
                    for idx, v in enumerate(out_vals)
                ]
            in_reply = await client._async_send_and_recv({"type": "get_inputname"})
            in_vals = _parse_episode_indexed_values(in_reply, primary_key="name", fallback_key="value")
            if in_vals:
                input_names = [
                    str(v).strip() if v is not None and str(v).strip() else f"Input {idx + 1}"
                    for idx, v in enumerate(in_vals)
                ]
        except (*_TIMEOUT_ERRORS, EOFError, OSError):
            pass

        zone_count = len(zone_names) if zone_names else _infer_zone_count_from_model(model, AMP_TYPE_EPISODE_AMP)
        input_count = len(input_names) if input_names else zone_count
        return {
            "amp_type": AMP_TYPE_EPISODE_AMP,
            "port": port,
            "model": model or "Response Matrix Amplifier",
            "zone_count": zone_count,
            "input_count": input_count,
            "zone_names": zone_names,
            "input_names": input_names,
            "auth_required": False,
            "password_used": probe_pw,
        }
    finally:
        await client._async_disconnect()


async def async_detect_hardware(
    host: str,
    *,
    amp_type_hint: str = AMP_TYPE_AUTO,
    port_override: int | None = None,
    username: str = "episode",
    password: str = "",
    timeout: float = 1.5,
) -> dict | None:
    """Auto-detect hardware family, port, model, zone count, and Episode names from `host`."""
    clean_host = (host or "").strip()
    if not clean_host:
        return None

    if amp_type_hint == AMP_TYPE_EPISODE_AMP:
        return await _probe_episode_host(clean_host, port_override or 8080, username, password, timeout)

    if amp_type_hint in (AMP_TYPE_CONTROL4_AMP, AMP_TYPE_CONTROL4_MATRIX):
        return await _probe_control4_host(clean_host, port_override or 8750, timeout, amp_type_hint=amp_type_hint)

    # Auto-detect: race Episode TCP (:8080) and Control4 UDP (:8750) in parallel;
    # return immediately as soon as either protocol responds positively.
    ep_task = asyncio.create_task(
        _probe_episode_host(clean_host, port_override or 8080, username, password, timeout)
    )
    c4_task = asyncio.create_task(
        _probe_control4_host(clean_host, port_override or 8750, timeout)
    )
    pending: set[asyncio.Task] = {ep_task, c4_task}
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for finished in done:
                res = finished.result()
                if res is not None:
                    for other in pending:
                        other.cancel()
                    return res
        return None
    finally:
        for task in pending:
            task.cancel()


def parse_sddp_response(text: str, sender_ip: str) -> dict | None:
    """Parse a Control4/Episode SDDP (`239.255.255.250:1902`) response for supported audio hardware."""
    if not text or "SDDP/1.0" not in text:
        return None
    headers: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        headers[k.strip().lower()] = v.strip().strip('"')

    combined = " ".join(
        headers.get(k, "") for k in ("model", "type", "primary-proxy", "host", "manufacturer")
    ).lower()
    model = headers.get("model") or headers.get("host") or ""

    if "ea-rsp" in combined or ("episode" in combined and ("amp" in combined or "matrix" in combined)):
        return {
            "host": sender_ip,
            "port": 8080,
            "amp_type": AMP_TYPE_EPISODE_AMP,
            "model": model or "Episode Response DSP Amplifier",
        }
    if "zams" in combined:
        return {
            "host": sender_ip,
            "port": 8750,
            "amp_type": AMP_TYPE_CONTROL4_MATRIX,
            "model": model.upper() if model.lower().startswith("c4-") else (model or "Audio Matrix Switch"),
        }
    if "c4-" in combined and "amp" in combined:
        return {
            "host": sender_ip,
            "port": 8750,
            "amp_type": AMP_TYPE_CONTROL4_AMP,
            "model": model.upper() if model.lower().startswith("c4-") else (model or "Matrix Amplifier"),
        }
    return None


async def async_discover_lan_devices(timeout: float = 0.6) -> list[dict]:
    """Zero-IP LAN discovery via UDP `:8750` `c4.sy.info` broadcast and SDDP `:1902` multicast."""
    import time

    seq = f"{random.randint(0x1000, 0xFFF0):04x}"
    c4_probe = f"0g{seq} c4.sy.info\r\n".encode()
    c4_want = f"0r{seq}"
    sddp_probe = (
        b'SEARCH * SDDP/1.0\r\nHost: "239.255.255.250:1902"\r\n'
        b'Man: "ssdp:discover"\r\nST: "c4:all"\r\n\r\n'
    )

    def _scan() -> list[dict]:
        found: dict[str, dict] = {}
        sockets: list[socket.socket] = []
        bsock: socket.socket | None = None
        msock: socket.socket | None = None

        try:
            targets = {"255.255.255.255"}
            try:
                probe_ip_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    probe_ip_sock.connect(("10.255.255.255", 1))
                    local_ip = probe_ip_sock.getsockname()[0]
                    parts = local_ip.split(".")
                    if len(parts) == 4 and parts[0] != "127":
                        targets.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
                finally:
                    probe_ip_sock.close()
            except Exception:
                pass

            try:
                bsock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                bsock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                bsock.setblocking(False)
                for bcast in targets:
                    try:
                        bsock.sendto(c4_probe, (bcast, 8750))
                    except OSError:
                        pass
                sockets.append(bsock)
            except Exception:
                if bsock is not None:
                    bsock.close()
                    bsock = None

            try:
                msock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                msock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
                msock.setblocking(False)
                msock.sendto(sddp_probe, ("239.255.255.250", 1902))
                sockets.append(msock)
            except Exception:
                if msock is not None:
                    msock.close()
                    msock = None

            if not sockets:
                return []

            deadline = time.monotonic() + max(0.1, timeout)
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                try:
                    readable, _, _ = select.select(sockets, [], [], rem)
                except Exception:
                    break
                if not readable:
                    break
                for r_sock in readable:
                    try:
                        data, addr = r_sock.recvfrom(2048)
                    except OSError:
                        continue
                    sender_ip = addr[0]
                    text = data.decode("utf-8", "replace").strip()
                    if r_sock is bsock and text.startswith(c4_want):
                        info = parse_device_info(text, None)
                        if info:
                            model = info.get("model") or "Matrix Amplifier"
                            raw_lower = (info.get("raw_info") or "").lower()
                            is_matrix = "zams" in model.lower() or "audiomatrix" in raw_lower or "asw" in raw_lower
                            found[sender_ip] = {
                                "host": sender_ip,
                                "port": 8750,
                                "amp_type": AMP_TYPE_CONTROL4_MATRIX if is_matrix else AMP_TYPE_CONTROL4_AMP,
                                "model": model,
                                "mac": info.get("mac"),
                            }
                    elif r_sock is msock:
                        sddp_hit = parse_sddp_response(text, sender_ip)
                        if sddp_hit and sender_ip not in found:
                            found[sender_ip] = sddp_hit
        finally:
            for s in sockets:
                try:
                    s.close()
                except Exception:
                    pass

        return [found[ip] for ip in sorted(found)]

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _scan)
