DOMAIN = "control4_mediaplayer"
INTEGRATION_VERSION = "2.5.1-beta.1"

CONF_ON_VOLUME = "on_volume"
CONF_HOST = "host"
CONF_PORT = "port"
CONF_CHANNEL = "channel"
CONF_SOURCE_LIST = "source_list"
CONF_AMP_TYPE = "amp_type"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"

AMP_TYPE_AUTO = "auto"
AMP_TYPE_CONTROL4_AMP = "control4_amp"
AMP_TYPE_CONTROL4_MATRIX = "control4_matrix"
AMP_TYPE_EPISODE_AMP = "episode_amp"
DEFAULT_AMP_TYPE = AMP_TYPE_CONTROL4_AMP

AMP_TYPE_OPTIONS: dict[str, str] = {
    AMP_TYPE_CONTROL4_AMP: "Control4 Matrix Amplifier",
    AMP_TYPE_CONTROL4_MATRIX: "Control4 Audio Matrix Switch",
    AMP_TYPE_EPISODE_AMP: "Episode Response DSP Amplifier",
}

AMP_TYPE_SETUP_OPTIONS: dict[str, str] = {
    AMP_TYPE_AUTO: "Auto-Detect from IP (Recommended)",
    **AMP_TYPE_OPTIONS,
}

AMP_SIZE_OPTIONS: tuple[str, ...] = ("1", "4", "6", "8", "16")

# Optional feature flags (all default to non-breaking v2.3.9 behavior)
CONF_MARK_UNAVAILABLE = "mark_unavailable_on_offline"
CONF_POLL_EQ_STATE = "poll_eq_state"
CONF_ENABLE_OUTPUT_MODE = "enable_output_mode"
CONF_ENABLE_POWER_SAVE_SWITCH = "enable_power_save_switch"
CONF_ENABLE_INPUT_GAINS = "enable_input_gains"
CONF_INPUT_GAIN_PROTOCOL = "input_gain_protocol"
CONF_ENABLE_PARAMETRIC_EQ = "enable_parametric_eq"
CONF_ENABLE_DSP_PRESET = "enable_dsp_preset"
CONF_ENABLE_PUSH_EVENTS = "enable_push_events"
CONF_AUTO_NAME_LINKED_INPUTS = "auto_name_linked_inputs"
CONF_FORWARD_LINKED_TRANSPORT = "forward_linked_transport"
CONF_INPUT_LINKS = "input_links"
CONF_VOLUME_MAX_BYTE = "volume_max_byte"

CONTROL4_VOLUME_MIN_BYTE = 0x9B  # 155 (0%)
CONTROL4_VOLUME_MAX_BYTE_MIN = 0x9C  # 156
CONTROL4_VOLUME_MAX_BYTE_DEFAULT = 0xFF  # 255 (100% on standard 0x9B..0xFF scale)
CONTROL4_VOLUME_MAX_BYTE_D8 = 0xD8  # 216 (100% on C4-16AMP3-B 0x9B..0xD8 scale)

INPUT_GAIN_PROTOCOL_LEGACY = "legacy_ingain"
INPUT_GAIN_PROTOCOL_IGAIN = "igain"

DEFAULT_PORT = 8750
DEFAULT_EPISODE_PORT = 8080
DEFAULT_EPISODE_USERNAME = "episode"
REDACTED_PASSWORD = "[REDACTED]"
DEFAULT_VOLUME = 5                 # percent
DEFAULT_SOURCE_LIST = ["1", "2", "3", "4"]
DEFAULT_UDP_TIMEOUT = 2.0
OFFLINE_FAILURE_THRESHOLD = 3

PREFIX = "v27"

# Output topology options for c4.amp.chmode and Episode bridge/stereo-mono modes
OUTPUT_MODE_OPTIONS = {
    "stereo": "Stereo",
    "mono_summed": "Mono Summed",
    "bridged_mono": "Bridged Mono",
}

# Verified Episode Response DSP presets (0..4)
EPISODE_DSP_PRESETS: dict[int, str] = {
    0: "Flat",
    1: "Classic",
    2: "Pop",
    3: "Rock",
    4: "Jazz",
}
EPISODE_DSP_PRESET_BY_LABEL: dict[str, int] = {
    label: idx for idx, label in EPISODE_DSP_PRESETS.items()
}

# Verified 1/3-octave frequency series (indices 0x00 .. 0x1e) from Control4 amp protocol
PEQ_FREQUENCIES: tuple[str, ...] = (
    "20 Hz", "25 Hz", "31.5 Hz", "40 Hz", "50 Hz", "63 Hz", "80 Hz", "100 Hz",
    "125 Hz", "160 Hz", "200 Hz", "250 Hz", "315 Hz", "400 Hz", "500 Hz", "630 Hz",
    "800 Hz", "1 kHz", "1.25 kHz", "1.6 kHz", "2 kHz", "2.5 kHz", "3.15 kHz", "4 kHz",
    "5 kHz", "6.3 kHz", "8 kHz", "10 kHz", "12.5 kHz", "16 kHz", "20 kHz",
)

# Verified Q-factor table (indices 0x00 .. 0x0e)
PEQ_Q_VALUES: tuple[str, ...] = (
    "0.5", "0.6", "0.7", "0.8", "0.9", "1.0", "2.0", "3.0",
    "4.0", "5.0", "6.0", "7.0", "8.0", "9.0", "10.0",
)

# Composer "Reset to Defaults" 5-band PEQ (gain_db, freq_index, q_index)
DEFAULT_PEQ_BANDS: tuple[tuple[int, int, int], ...] = (
    (0, 0x06, 0x05),  # Band 1: 0 dB, 80 Hz, Q 1.0
    (0, 0x08, 0x05),  # Band 2: 0 dB, 125 Hz, Q 1.0
    (0, 0x0B, 0x05),  # Band 3: 0 dB, 250 Hz, Q 1.0
    (0, 0x11, 0x05),  # Band 4: 0 dB, 1 kHz, Q 1.0
    (0, 0x17, 0x05),  # Band 5: 0 dB, 4 kHz, Q 1.0
)

# Software-mapped EQ / DSP presets for Control4 Matrix Amps (5-band PEQ) and
# Control4 Audio Matrix Switches (Bass/Treble tone), mirroring Episode DSP presets.
CONTROL4_EQ_PRESET_CUSTOM = "Custom"
CONTROL4_PEQ_PRESETS: dict[str, tuple[tuple[int, int, int], ...]] = {
    "Flat": DEFAULT_PEQ_BANDS,
    "Classic": (
        (3, 0x06, 0x05),
        (2, 0x08, 0x05),
        (0, 0x0B, 0x05),
        (1, 0x11, 0x05),
        (3, 0x17, 0x05),
    ),
    "Pop": (
        (-1, 0x06, 0x05),
        (2, 0x08, 0x05),
        (3, 0x0B, 0x05),
        (2, 0x11, 0x05),
        (-1, 0x17, 0x05),
    ),
    "Rock": (
        (4, 0x06, 0x05),
        (2, 0x08, 0x05),
        (-2, 0x0B, 0x05),
        (2, 0x11, 0x05),
        (4, 0x17, 0x05),
    ),
    "Jazz": (
        (2, 0x06, 0x05),
        (1, 0x08, 0x05),
        (-1, 0x0B, 0x05),
        (2, 0x11, 0x05),
        (3, 0x17, 0x05),
    ),
}
CONTROL4_TONE_PRESETS: dict[str, tuple[int, int]] = {
    "Flat": (0, 0),
    "Classic": (3, 3),
    "Pop": (-1, 2),
    "Rock": (4, 4),
    "Jazz": (2, 3),
}

# Bass shelf frequencies: 40 Hz .. 400 Hz (indices 0x03 .. 0x0d), default 125 Hz (0x08)
BASS_SHELF_INDICES: tuple[int, ...] = tuple(range(0x03, 0x0E))
DEFAULT_BASS_SHELF_INDEX = 0x08

# Treble shelf frequencies: 2 kHz .. 16 kHz (indices 0x14 .. 0x1d), default 5 kHz (0x18)
TREBLE_SHELF_INDICES: tuple[int, ...] = tuple(range(0x14, 0x1E))
DEFAULT_TREBLE_SHELF_INDEX = 0x18


def get_unique_id(host: str, channel: int, suffix: str = None) -> str:
    """Generate a consistent standardized unique ID across platforms."""
    if suffix:
        return f"{PREFIX}_{host}_ch{channel}_{suffix}"
    return f"{PREFIX}_{host}_ch{channel}"


def get_chassis_unique_id(host: str, suffix: str) -> str:
    """Generate a chassis-wide unique ID (e.g., power save switch, input gains)."""
    return f"{PREFIX}_{host}_{suffix}"


def get_entity_name(zone_custom_name: str, name_suffix: str = None) -> str:
    """Generate a consistent standardized entity display name across platforms."""
    if name_suffix:
        return f"{zone_custom_name} {name_suffix}"
    return zone_custom_name


def parse_input_links(entry_data: dict) -> dict[int, str]:
    """Extract 1-based input_index -> linked media_player entity_id mapping."""
    links: dict[int, str] = {}
    raw_dict = entry_data.get(CONF_INPUT_LINKS)
    if isinstance(raw_dict, dict):
        for k, v in raw_dict.items():
            if isinstance(v, str) and v.strip():
                try:
                    idx = int(k)
                    if idx >= 1:
                        links[idx] = v.strip()
                except (TypeError, ValueError):
                    pass
    for idx in range(1, 17):
        val = entry_data.get(f"link_input_{idx}")
        if isinstance(val, str) and val.strip():
            links[idx] = val.strip()
    return links
