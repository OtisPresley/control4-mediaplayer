# Changelog
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [2.5.1] - 2027-01-01

### ✨ Added
- 🎚️ **Configurable Hardware Volume Ceiling (`volume_max_byte`)**: Added a per-chassis **Hardware Volume Ceiling (0x9B to Top Byte)** option in **Options → Hardware, EQ & Polling Features** for Control4 Matrix Amplifiers and Audio Matrix Switches (`#21`). Defaults to **Standard — `0xFF` / `255`** (`0x9B`–`0xFF`), includes a **C4-16AMP3-B Reduced — `0xD8` / `216`** (`0x9B`–`0xD8`) preset, and accepts custom decimal or hex values from `156` (`0x9C`) to `255` (`0xFF`). Both outbound commands (`chvol`, `chvolmax`, mute-fallback restore) and inbound readback (`avol` polling and `0t` push frames) scale linearly across `0x9B..volume_max_byte`, and the active ceiling is reported in diagnostics (`volume_max_byte` / `volume_max_hex`).

### 🐛 Fixed
- ⚠️ **Out-of-Range `v01` Volume Rejection Handling**: When a Control4 amplifier rejects a `chvol` command with `v01` (value out of range), the integration now logs an actionable one-time warning pointing to **Hardware Volume Ceiling** and avoids optimistically overwriting Home Assistant's volume level with the rejected value (`#21`). Thanks @Agilurso for reporting, UDP diagnostics, and verifying on `C4-16AMP3-B` hardware!

---

## [2.5.1-beta.1] - 2027-01-01

### ✨ Added
- 🎚️ **Configurable Hardware Volume Ceiling (`volume_max_byte`)**: Added a per-chassis **Hardware Volume Ceiling (0x9B to Top Byte)** option in **Options → Hardware, EQ & Polling Features** for Control4 Matrix Amplifiers and Audio Matrix Switches (`#21`). Defaults to **Standard — `0xFF` / `255`** (`0x9B`–`0xFF`), includes a **C4-16AMP3-B Reduced — `0xD8` / `216`** (`0x9B`–`0xD8`) preset, and accepts custom decimal or hex values from `156` (`0x9C`) to `255` (`0xFF`). Both outbound commands (`chvol`, `chvolmax`, mute-fallback restore) and inbound readback (`avol` polling and `0t` push frames) scale linearly across `0x9B..volume_max_byte`, and the active ceiling is reported in diagnostics (`volume_max_byte` / `volume_max_hex`).

### 🐛 Fixed
- ⚠️ **Out-of-Range `v01` Volume Rejection Handling**: When a Control4 amplifier rejects a `chvol` command with `v01` (value out of range), the integration now logs an actionable one-time warning pointing to **Hardware Volume Ceiling** and avoids optimistically overwriting Home Assistant's volume level with the rejected value (`#21`). Thanks @Agilurso!

---

## [2.5.0] - 2026-12-06

### ✨ Added
- 🎵 **Episode Response DSP Amplifier Support (`EA-RSP-2D / 8D / 12D / 16D`, `amp_type = "episode_amp"`)**:
  - Added `EpisodeAmpManager` with a shared per-chassis persistent locked TCP JSON client (default port `8080`), NULL-terminated (`\x00`) UTF-8 framing, and incremental balanced-brace JSON extraction so coalesced TCP replies and unsolicited push frames parse cleanly without losing request/response alignment.
  - Implemented per-connection `login` handshake (`username = "episode"` + `password`), automatic reconnect and re-authentication on socket EOF or `status: 402` (`"Log in first"`), and standby `status: 700` handling.
  - Added verified 3-step Zone Turn-On (`set_powerstatus: "1"` → `set_outputsource1` → `set_muteoutput: "0"` + `set_outputvol`), 2-step single-zone Turn-Off (`set_muteoutput: "1"` → `set_outputsource1: "-1"` without powering down active sibling zones), 5 s cached batch polling, dynamic `Episode` `DeviceInfo` via `get_ampname`, hardware-backed **Max Volume** (`get_maxvol` / `set_maxvol`), Power Save / Standby `switch` mapping, Output Mode (`set_bridgemode` + `get_stereomono`/`set_stereomono`), `0–100%` Input Volume sliders (`get_inputvol`/`set_inputvol`), per-zone **DSP Preset** (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz`), and automatic zone/input name prefill (`get_outputname`/`get_inputname`). Thanks @KirbyH for protocol verification and beta testing!
- 🔀 **Control4 Audio Matrix Switch Support (`C4-16ZAMSV3-B` / `C4-8ZAMS`, `amp_type = "control4_matrix"`)**:
  - Added `Control4MatrixSwitchManager` speaking `0s17<seq>` SET frames, `0g<seq>` GET frames, and the `c4.asw.*` command namespace while automatically gating amplifier-only `psave`, `chmode`, and 5-band PEQ. Thanks @bfranzen!
- 🔍 **Zero-IP LAN Broadcast, SDDP & Background DHCP Auto-Discovery**:
  - Added zero-IP LAN discovery (`UDP :8750` `c4.sy.info` subnet broadcast + `SDDP :1902` multicast) in Step 1 of the setup wizard plus concurrent IP Auto-Detect (`:8750` UDP + `:8080` TCP).
  - Added Home Assistant background DHCP discovery (`manifest.json` `000FFF*` OUI and `ea-rsp-*` hostname) with live hardware verification that silently ignores non-amp Control4 gear.
- 🎛️ **Control4 EQ / DSP Presets with `Custom` Preservation (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz`, `Custom`)**:
  - Added `C4EQPresetSelect` for Control4 Matrix Amps (curated 5-band PEQ curves, live PEQ matching on poll, instant sibling slider sync) and Control4 Audio Matrix Switches (Bass/Treble tone curves), preserving existing custom tuning via `ExtraStoredData`.
- 🎨 **Graphical 5-Band EQ & Lovelace Companion Card Enhancements**:
  - Upgraded the 5-band PEQ inside the **EQ & Audio Settings** drawer to a live SVG frequency-response curve with 5 vertical faders (`80 Hz`, `125 Hz`, `250 Hz`, `1 kHz`, `4 kHz`), compact 2-column dropdowns, glass card sections, a pill toggle for **Power Save / Standby**, and a collapsible **Input Gain** section using your source names.
  - Added a **Party Mode** button (`mdi:party-popper`) in the card header, automatic `linked_inputs` inheritance from Options Flow, an optional **Amplifier / Chassis Filter** (`device_id`) in the visual editor, and a compact scrollable **Linked Zones (Join)** chip grid for 16-zone matrices.

---

## [2.5.0b2] - 2026-12-06

### ✨ Added
- 🎛️ **Control4 EQ / DSP Presets with `Custom` Preservation (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz`, `Custom`)**:
  - Added `C4EQPresetSelect` for Control4 Matrix Amps (mapping to curated 5-band PEQ curves and matching live PEQ on poll) and Control4 Audio Matrix Switches (mapping to Bass/Treble tone curves), automatically surfaced in the Lovelace card's **EQ & Audio Settings** modal.
  - Preserves existing custom EQ / Bass-Treble settings as `Custom` via `ExtraStoredData` whenever switching to a named preset, and restores them when switching back to `Custom`.
- 🎉 **Lovelace Card Enhancements**:
  - Added a **Party Mode** header button (`mdi:party-popper`) calling `control4_mediaplayer.party_mode` with the card's current source and volume.
  - Exposed `linked_inputs` (`{source_name: entity_id}`) in `C4MediaPlayer.extra_state_attributes` so the card and visual editor automatically inherit all Options Flow input links with zero duplicate configuration.
  - Added an optional **Amplifier / Chassis Filter** (`device_id`) in the card visual editor for multi-amp setups.
  - Surfaced chassis-level **Power Save / Standby** and per-input **Input Gain** sliders inside the **EQ & Audio Settings** modal when enabled.
  - Added a compact, scrollable **Linked Zones (Join)** chip grid when more than 8 zones are present (ideal for 16-zone matrices).

### ⚡ Improved
- 🔊 **Episode Hardware Max Volume**: Wired the existing `Max Volume` entity (`C4MaxVolumeNumber`) to write `set_maxvol` and poll `get_maxvol` directly on Episode Response amplifiers (`supports_hardware_max_volume = True`) while keeping Control4 amps/matrices software-capped.

### 🐛 Fixed
- 🔇 **Episode Mute / Unmute Polarity**: Fixed reversed mute state/commands on Episode Response amplifiers (`set_muteoutput` / `get_muteoutput`, `"0"` = muted, `"1"` = unmuted). Thanks @KirbyH!

---

## [2.5.0b1] - 2026-12-01

### ✨ Added
- 🎵 **Episode Response DSP Amplifier Support (`EA-RSP-2D / 8D / 12D / 16D`, `amp_type = "episode_amp"`)**:
  - Added `EpisodeAmpManager` with a shared per-chassis persistent locked TCP JSON client (default port `8080`), NULL-terminated (`\x00`) UTF-8 framing, and incremental balanced-brace JSON extraction so coalesced TCP replies and unsolicited push frames parse cleanly without losing request/response alignment.
  - Implemented per-connection `login` handshake (`username = "episode"` + `password`), automatic reconnect and re-authentication on socket EOF or `status: 402` (`"Log in first"`), and standby `status: 700` handling.
  - Added verified 3-step Zone Turn-On (`set_powerstatus: "1"` → `set_outputsource1` → `set_muteoutput: "0"` + `set_outputvol`), 2-step single-zone Turn-Off (`set_muteoutput: "1"` → `set_outputsource1: "-1"` without powering down active sibling zones), 5 s cached batch polling (`get_powerstatus`, `get_outputsource1`, `get_outputvol`, `get_muteoutput`), dynamic `Episode` `DeviceInfo` via `get_ampname`, Power Save / Standby `switch` mapping, Output Mode (`set_bridgemode` + `get_stereomono`/`set_stereomono`), `0–100%` Input Volume sliders (`get_inputvol`/`set_inputvol`), and automatic zone/input name prefill (`get_outputname`/`get_inputname`). Thanks @KirbyH for protocol verification!
- 🎛️ **Per-Zone Episode DSP Preset Selector (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz`)**: Added `EpisodeDSPPresetSelect` (`get_dsppreset` / `set_dsppreset`) and surfaced **DSP Preset** directly inside the Lovelace Companion Card's **EQ & Audio Settings** modal.
- 🔀 **Control4 Audio Matrix Switch Support (`C4-16ZAMSV3-B` / `C4-8ZAMS`, `amp_type = "control4_matrix"`)**: Added `Control4MatrixSwitchManager` speaking `0s17<seq>` SET frames, `0g<seq>` GET frames, and the `c4.asw.*` command namespace (`out`, `chvol`, `mute`, `ain`, `avol`, `amut`, `bassgain`, `trebgain`, `bal`, `c4.sy.info`, `c4.sy.fwv`, plus `0t` `c4.asw.*` push frames) while automatically gating amplifier-only `psave`, `chmode`, and 5-band PEQ. Thanks @bfranzen!
- 🔍 **Zero-IP LAN Broadcast, SDDP & Background DHCP Auto-Discovery**:
  - Added zero-IP LAN discovery (`UDP :8750` `c4.sy.info` subnet broadcast + `SDDP :1902` multicast) in Step 1 of the setup wizard so unconfigured Control4 & Episode amplifiers/matrices appear in a pre-selected dropdown without typing an IP address.
  - Added Home Assistant background DHCP discovery (`manifest.json` `000FFF*` OUI and `ea-rsp-*` hostname) with live `async_detect_hardware` verification that silently ignores non-amp Control4 gear (Directors, touchscreens, switches).
  - Added concurrent IP Auto-Detect (`:8750` UDP + `:8080` TCP) to identify `amp_type`, port, exact model, zone count (`1/4/6/8/16`), and Episode zone/input names automatically, with manual hardware-type override.

### ⚡ Improved
- 🧭 **Capability-Gated Config & Options Flows (`config_flow.py`)**: Expanded `amp_size` to `1 / 4 / 6 / 8 / 16` zones, expanded linked-input slots up to 16 inputs (`link_input_1`–`link_input_16`), hid unsupported Options sub-menus/toggles per hardware family, and preserved Episode passwords safely across `[REDACTED]` Options Flow round-trips (syncing updated credentials across sibling zones).
- 🎉 **Multi-Hardware `party_mode` & Zone Cap Enforcement (`__init__.py`)**: Routed `party_mode` through `manager.async_turn_zone_on(...)` across all three hardware families while respecting per-zone software `max_volume` ceilings.

### 🐛 Fixed
- 🔒 **Diagnostics Secret Redaction & Multi-Chassis Card Isolation (`diagnostics.py`, `control4-mediaplayer-card.js`)**: Redacted `password` in diagnostics payloads, scoped the Lovelace card's EQ/Audio modal entity lookup strictly to the selected zone's exact `unique_id` prefix so multi-chassis setups never cross-match `_ch1_`, and HTML/URL-escaped all dynamic card & editor template values.

---

## [2.4.2] - 2026-12-01

### ⚡ Improved
- ⚡ **Per-Zone PEQ & Shelf Read Caching (`manager.py`, `number.py`, `select.py`, `switch.py`)**: Added locked per-zone TTL caches for `async_get_parametric_eq` (30 s) and `async_get_shelf_freqs` (60 s), invalidated on writes, so all 5 band sliders share a single `c4.amp.eq` query instead of firing 5× duplicate requests; raised `SCAN_INTERVAL` to 30 s (`number.py`) and 60 s (`select.py` / `switch.py`).
- 🔒 **Deduplicated Chassis Startup Probes (`manager.py`, `__init__.py`)**: Guarded `async_device_info()` with a per-chassis `asyncio.Lock` so concurrent zone startups send `c4.sy.info` once per chassis, and stopped Channel 1's startup `input_gains` sync loop on the first timeout instead of burning retries across all remaining inputs.

### 🐛 Fixed
- 🚀 **Eliminated PEQ Startup Write Storm & Blocking Setup (`number.py`)**: Skipped pushing restored values to hardware during `async_added_to_hass()` whenever `self._attr_should_poll` is enabled (preventing 40 bands × 2 UDP round-trips on startup), and passed `update_before_add=False` to `async_add_entities` so zones initialize without blocking Home Assistant setup.
- 🛡️ **Offline Chassis Backoff & Timeout Short-Circuiting (`manager.py`, `number.py`, `select.py`, `switch.py`)**: Added `respect_backoff=True` to polling getters (`async_get_parametric_eq`, `async_get_shelf_freqs`, `async_get_power_save`, `async_get_input_gain`) and short-circuited `c4.amp.trebfreq` when `c4.amp.bassfreq` times out so offline amps never queue serial timeouts behind chassis locks.

---

## [2.4.1] - 2026-12-01

### ✨ Added
- 🎛️ **Lovelace Card EQ & Audio Settings Modal**: Added a compact `mdi:tune-vertical` button in the card header (shown when the selected zone has EQ/audio entities and is online) that opens an opaque overlay panel for **Output Mode**, **Bass/Treble Shelf Frequency**, **Bass/Treble/Balance**, **EQ Bands 1–5**, and **Reset EQ to Defaults** without adding height or clutter to the card.
- 🔄 **Options Flow Menu Navigation**: Added a **Return to options menu after saving** (`return_to_menu`) toggle to all four Options Flow sub-menus (**Zone Settings**, **Inputs & Linked Media Players**, **Hardware, EQ & Polling Features**, and **5-Band Parametric EQ & Shelves**).

### ⚡ Improved
- 🗂️ **Reorganized Options Flow**: Moved `source_list` (Input Names) into **Inputs & Linked Media Players**, moved `enable_eq` into **Hardware, EQ & Polling Features**, removed the legacy `input_gains` text box (replaced by per-input Gain Trim `number` entities), and kept **Zone Settings** focused on zone name, power-on volume, and UDP timeout.
- 🎨 **Lovelace Companion Card**: Added automatic fallback to `attributes.linked_input_entity_id` when no manual card mapping is configured, and added an **Offline** badge with a disabled power button when a zone is `unavailable`.

### 🐛 Fixed
- 🧵 **Event Loop Thread-Safety (`async_write_ha_state`)**: Decorated `_handle_linked_state_change` and `_handle_push_frame` in `media_player.py` with `@callback` from `homeassistant.core` so Home Assistant executes them on the asyncio event loop instead of an executor thread, eliminating startup thread-safety warnings.
- ⏯️ **Card Active-Zone Detection & Dead Listeners**: Fixed `isZoneOn()` to recognize `paused`, `buffering`, and `idle` linked-player states, and removed dead `#eq-preset-select` / `#bass-slider` / `#treble-slider` handlers from `control4-mediaplayer-card.js`.

---

## [2.4.0] - 2026-12-01

### ✨ Added
- 🔗 **Linked Input Media Players (Opt-In)**: Link physical amp inputs (`link_input_1`–`link_input_8`) to Home Assistant `media_player` entities in Options → **Linked Input Media Players** to mirror `playing`/`paused`/`idle` state, now-playing metadata, artwork, and `seek` (plus opt-in `auto_name_linked_inputs` and `forward_linked_transport`, both default `False`).
- 🔊 **`SPEAKER` Device Class & Real Hardware `DeviceInfo`**: Zone media players now set `device_class = speaker`, and setup queries `c4.sy.info` / `c4.sy.fwv` (plus `c4.amp.digi` when supported) to populate actual model (`C4-16AMP3-B` / `C4-8AMP1-B`), firmware version, and MAC address without changing existing identifiers or names.
- 🩺 **Diagnostics & Opt-In Offline Availability**: Added `diagnostics.py` (redacted config, firmware/model, cache/backoff, push state, and live zone details) and opt-in `mark_unavailable_on_offline` (default `False` to preserve existing behavior on amps without GET support).
- 🎛️ **Live EQ/Balance Read-Back & Opt-In Hardware Entities**:
  - `poll_eq_state` (default `False`): polls live `c4.amp.abss`, `c4.amp.atrb`, and `c4.amp.abal` shared per chassis and skips overwriting hardware EQ on HA restarts.
  - `enable_output_mode` (default `False`): per-zone Output Mode `select` (`Stereo` / `Mono Summed` / `Bridged Mono` via `c4.amp.chmode`).
  - `enable_power_save_switch` (default `False`): chassis Power Save `switch` (`c4.amp.psave`).
  - `enable_input_gains` (default `False`) & `input_gain_protocol` (default `legacy_ingain`; optional verified `igain` with live read-back): per-input Gain Trim `number` entities.
  - `enable_parametric_eq` (default `False`) & Options → **5-Band Parametric EQ & Shelves**: full 5-band PEQ (`c4.amp.eq`), Bass/Treble shelf crossover `select`s (`c4.amp.bassfreq` / `c4.amp.trebfreq`), and per-zone **Reset EQ to Defaults** `button`.
  - `enable_push_events` (default `False`): experimental unsolicited `0t` UDP push listener via `c4.sy.sub` that checks for a free `"none"` slot first so it never displaces a Control4 Director.
- 🛠️ **New Services**: Added `turn_on_with_source`, `set_route`, `set_protocol_debug`, `set_parametric_eq`, and `reset_parametric_eq`. Thanks @bfranzen for the contribution!

---

## [2.3.9] - 2026-11-30

### 🐛 Fixed
- 🔒 **Chassis-Level UDP Serialization & Poll/Command Race**: Shared a per-chassis transport lock across all zone managers for the same `(host, port)` and added a status generation counter so an in-flight status read can no longer write stale pre-command state into the shared cache after another zone sends a command.
- ⏱️ **Short-Circuit & Backoff on Unreachable/Non-GET Amps**: `async_status()` now stops immediately if `c4.amp.ain` does not answer (instead of waiting out `avol` and `amut` timeouts) and applies exponential backoff (15 s up to 300 s), resetting immediately on any successful reply.
- 🔇 **Native Mute & Off-Zone Mute Preservation**: Tracked native vs. volume-fallback mute (`_volume_mute_fallback`, persisted in `C4ExtraStoredData`) so `async_set_volume_level` only clears `is_volume_muted` on volume-fallback amps, `async_turn_on` clears volume-fallback mute on non-zero power-on volume, and `async_update` preserves saved mute state across polls while a zone remains `off`.
- 🎛️ **Unmapped External Inputs**: Live status read-back now reports `Input <n>` instead of leaving a stale source name when the amplifier is routed externally to an input index beyond `source_list`.
- 🏷️ **Collision-Free Entity IDs & Device-Aware Card Prefix Stripping**: Set `_attr_suggested_object_id` (`<amp_label>_<zone_name>`) on zone and number entities so newly added zones keep namespaced entity IDs while displaying clean names, and updated the companion card to strip only the parent device name from HA's device registry rather than any leading words shared by 2+ zones (such as `"Master "`).
- 📋 **Manifest `iot_class`**: Updated `manifest.json` from `assumed_state` to `local_polling`. Thanks @bfranzen for the contribution!

---

## [2.3.8] - 2026-11-26

### ✨ Added
- 🔁 **Live State Read-Back**: Zones now show the amplifier's real routing (on/off and input), volume and mute. Each chassis is queried with `c4.amp.ain`, `c4.amp.avol` and `c4.amp.amut` every 15 seconds, one read shared by all of its zones, and re-read after any command. Changes made outside Home Assistant (keypads, Composer, power cuts) now show up, and `media_player.toggle` acts on the real state. An amp that does not answer keeps the last known state. Verified on two C4-16AMP3-B (firmware 03.26.52). Thanks @ronluna for the contribution!

### 🐛 Fixed
- 🔇 **Mute & Pre-Mute Volume Persistence Across HA Restarts**: Implemented `ExtraStoredData` (`extra_restore_state_data`) on `C4MediaPlayer` so `is_volume_muted`, pre-mute `volume_level`, and `source` are reliably persisted even when a zone is `off` (where Home Assistant's core `MediaPlayerEntity` strips `state_attributes`), and preserved volume-fallback mute states (`0x9b` / `0%` hardware volume with `amut=0`) across live hardware status polls.
- 🏷️ **Clean Zone Names (Removed Duplicate "Matrix Amp" Prefix)**: Set `_attr_has_entity_name = False` on zone entities so Home Assistant uses the configured zone name directly without prepending the parent device label (`"Matrix Amp "`), and updated the companion Lovelace card (`getShortName` and the Zone selector dropdown) to strip shared device prefixes even when only a subset of zones carry the prefix.

---

## [2.3.7] - 2026-10-04

### 🔧 Fixed
- 🔄 **UDP Sequence Number De-duplication & Retries**: Resolved silent command packet drops caused by consecutive duplicate UDP sequence numbers. Control4 matrix amplifiers silently drop any incoming frame whose sequence number matches the last accepted frame. Replaced random sequence number generation with a non-repeating counter (wrapping 10–99) and added a single retry on timeout for safe, idempotent setter commands (`psave`, `out`, `chvol`, `chvolmax`, `chmode`, `ingain`, `mute`, `trebgain`, `bassgain`, `bal`). Thanks @kevinclark for the contribution!

---

## [2.3.6] - 2026-09-14

### 🔧 Fixed
- 🛠️ **Device Registry Deprecations**: Resolved deprecated `device_registry` API calls by iterating `dev_reg.devices` directly and using `async_get_device_by_identifier` scoped to the configuration entry, eliminating deprecation warnings scheduled for removal in Home Assistant 2027.8.0/2027.9.0. Thanks @kevinclark for the contribution!

---

## [2.3.5] - 2026-07-03

### 🔧 Fixed
- 🎨 **Light Theme Compatibility**: Fixed rendering issues of the companion card and configuration editor under Light dashboard themes. Replaced hardcoded text/background colors with theme-adaptive Home Assistant CSS variables and dynamic overrides.

---

## [2.3.4] - 2026-07-02

### 🚀 Added
- 📦 **Embedded Lovelace Companion Card**: Bundled the `control4-mediaplayer-card` directly inside the integration repo, serving it on startup and automatically registering it as a Lovelace resource (for storage dashboards).

---

## [2.3.3] - 2026-06-09

### 🔧 Fixed
- 🔇 **Speaker Startup Volume Blast (eliminated)**: Switched to **software-only** volume capping. The hardware max-volume limit command (`c4.amp.chvolmax`) is no longer sent to the physical amplifier under any circumstances. Every time this command was dispatched — even while the zone was silent — the amplifier's internal playback register was being overwritten with the maximum limit, causing an audible blast on the next turn-on. All capping is now enforced purely in Home Assistant software via `chvol`, which is safe and reliable in all conditions.

---

## [2.3.3-beta.3] - 2026-06-08

### 🔧 Fixed
- 🔇 **Speaker Startup Volume Blast (eliminated)**: Switched to **software-only** volume capping. The hardware max-volume limit command (`c4.amp.chvolmax`) is no longer sent to the physical amplifier under any circumstances. Every time this command was dispatched — even while the zone was silent — the amplifier's internal playback register was being overwritten with the maximum limit, causing an audible blast on the next turn-on. All capping is now enforced purely in Home Assistant software via `chvol`, which is safe and reliable in all conditions.

---

## [2.3.3-beta.2] - 2026-06-07

### 🔧 Fixed
- 🔊 **Speaker Startup Volume Blast (sub-second)**: Corrected the command order in the zone turn-on sequence. The play volume (`chvol`) is now written to the amplifier's register *before* the power-save wake command (`psave`) is sent. This ensures the volume register is already at the correct level the instant the amp resumes routing audio, eliminating the remaining sub-second blast at startup.

---

## [2.3.3-beta.1] - 2026-06-05

### 🔧 Fixed
- 🔊 **Speaker Startup Volume Blast**: Restructured maximum volume synchronization logic (`chvolmax`). The limit is now only sent to the physical hardware during silent/inactive states (when the zone is powered off, or when adjusting the slider while the zone is off). This prevents the physical amplifier from forcing the playback register to the maximum during turn-on transitions.

---

## [2.3.2] - 2026-06-01

### 🚀 Added
- 🎛️ **Optional Per-Zone EQ Controls**: Treble, Bass, and Balance can now be exposed directly as `Number` entities in your Home Assistant dashboards. You can toggle this on or off in the Options Flow.
- 🧹 **Programmatic Orphan EQ Cleanup**: Toggling EQ controls to **OFF** now programmatically removes the entities from Home Assistant's Entity Registry instantly, preventing "unavailable" placeholders.
- 💾 **State Persistence (State & Settings)**: Switch from options-flow storage to Home Assistant's native state-restoration (`RestoreNumber` and `RestoreEntity`). Active player states (on/off, volume, active input source, mute) and configuration sliders are perfectly preserved across Home Assistant reboots.

### ⚡ Optimized
- ⚡ **Instant Command Execution**: Eliminated the legacy 2.0-second delay on network commands by matching UDP responses against the amplifier's response prefix. Commands now execute instantly in ~1–2ms.
- 🧹 **Full DRY Codebase Optimization**: Centralized all display name and unique ID formatting into unified, robust helpers (`PREFIX`, `get_unique_id`, `get_entity_name`), eliminating redundant class repetitions.
- 📦 **Consolidated EQ Architecture**: Replaced separate treble, bass, and balance subclasses with a single, highly maintainable generic `C4EQNumber` platform class.

### 🔧 Fixed
- 🔄 **Reload-Free Audio Adjustments**: Switched persistence off of `config_entries.data` modifications, completely resolving the bug where moving any audio slider (Max Volume, Treble, Bass, Balance) triggered integration reloads and turned active zones off.
- 🔊 **Glitch-Free Software Max Volume Capping**: Capped volumes in software during playback and synchronized hardware caps (`chvolmax`) only during silent transitions (turning on or off). This completely eliminates transient volume spikes/jumps to max when moving the ceiling slider.
- 🔄 **Uninterrupted Bootups**: Restoring media player states on HA reboot is now 100% passive, ensuring your background audio playback continues completely uninterrupted when Home Assistant restarts.
- 🔊 **Fallback-Enabled Native Muting**: Native mute commands are attempted first, falling back to volume-based mute if the physical hardware does not support it.

---

## [2.3.1] - 2026-05-25

### 🚀 Added
- 🔊 **UDP timeout setting**: Thanks @Hansen8601 for adding an option to adjust the UDP timeout.

---

## [2.3.1-beta.1] - 2026-05-25

### 🚀 Added
- 🔊 **UDP timeout setting**: Thanks @Hansen8601 for adding an option to adjust the UDP timeout.

---

## [2.3.0] - 2026-05-16

### 🚀 Added
- 🔊 **Max Volume Entities**: Added `C4MaxVolumeNumber` entities to set volume ceilings per zone.
- 🎛️ **Input Gain Configuration**: Added input gain trim configuration in the options flow to balance sources.
- 🛠️ **New Services**: Added `party_mode` (sync all zones) and `send_raw_command` (send hex strings directly) services!
- 🎨 **Companion Card**: Released the [Control4 Media Player Card](https://github.com/OtisPresley/control4-mediaplayer-card) for a gorgeous, source-centric UI!

### 🔄 Changed
- 🔒 **Safe Transport Protocol**: Re-engineered UDP communication to use random sequencers and active acknowledgement polling, ensuring commands are delivered and matched correctly!
- 🧹 **Codebase Clean-up**: Stripped out unsupported and dead code to ensure maximum reliability on legacy firmware.

---

## [2.0.1] - 2025-09-18
### 🚀 Added
- **Bulk Add**: Add multiple zones at once with a prefix and zone count.
- **Advanced Editor**: YAML/JSON source list editor with “Apply to all zones” option.
- **Friendly messages** in config flow for when channels/zones are already configured.
- Auto-suggest **first available channel** on re-renders.

### 🔄 Changed
- `unique_id` format standardized as `{host}:{port}:ch{channel}`.
- Source list auto-inherits from existing zones on same amp unless overridden.

### 🐛 Fixed
- Prevented form re-render unless amplifier size or bulk toggle changes.
- Correctly applies next available channel if chosen one is already configured.

---

## [2.0.1] - 2025-09-18
### 🚀 Added
- Preparation for branding support
- Ability to install the integrations through HACS

---

## [2.0.2] - 2025-09-18
### 🐛 Fixed
- Fixed version number in manifest to match version in [Releases](https://github.com/OtisPresley/control4-mediaplayer/releases)

---

## [2.0.3] - 2025-09-18
### 🐛 Fixed
- Updated README

---

## [2.0.4] - 2025-09-19
### 🔄 Changed
- Moved assets folder out of the integration directory structure
- Updated README to add badges and prepare for the official HACS repository

---

## [2.1.0] - 2025-09-19
### 🔄 Changed
- Updated for first release on HACS repo

---

## [2.1.1] - 2025-09-19
### 🔄 Changed
- Updated README badges

---

## [2.1.2] - 2025-09-20
### 🔄 Changed
- Updated README badges
- Deleted local icons and logos

---

## [2.1.3] - 2025-09-20
### 🐛 Fixed
- Fixed broken image links

---

## [2.1.4] - 2025-09-20
### 🐛 Fixed
- Added missing config flow to manifest

---

## [2.1.5] - 2025-09-21
### 🔄 Changed
- Updated README minor issues
- Added README acknowledgement

---

## [2.1.6 Beta 1] - 2025-09-22
### 🚀 Added
- Added build validation with python

### 🔄 Changed
- Updated README to adjust badges

### 🐛 Fixed
- Cleaned up code in config flow

---

## [2.1.6] - 2025-09-24
### 🚀 Added
- Added build validation with python

### 🔄 Changed
- Updated README to adjust badges
- Moved .pre-commit-config.yaml to tests
- Updated .gitignore with more strings
- Updated ci.yaml to point to new location of requirements

### 🐛 Fixed
- Cleaned up code in config flow

---

## [2.1.7] - 2026-01-10
### 🐛 Fixed
- Corrected power button behavior not reflecting state correctly in HA

---

## [2.1.8] - 2026-01-11
### 🐛 Fixed
- Corrected power button not maintaining state in HA

---

## [2.1.9-beta.1] - 2026-01-11
### 🚀 Added
- **External State Polling** per zone:
  - Creates additiona timer-based polling on a per-zone basis
  - Allows customization of the Polling interval between 1 and 300 seconds
  - Good for those who also control the Amp with a Control4 Controller

---

## [2.1.9-beta.4] - 2026-01-17
### 🐛 Fixed
- Polling was not actually firing

---

## [2.2.0] - 2026-05-05

### ⚠️ BREAKING CHANGES
* **Entity Naming & Registry Management**: Transitioned to a versioned registry to support consolidated device grouping. Existing entities from versions 2.1.8 and below will be purged from the registry to prevent "ghost" devices and naming conflicts.
* **Configuration Method**: Manual setup via `configuration.yaml` is no longer supported. All users must migrate to the UI-based configuration via **Settings > Devices & Services**.

### 🚀 Added
* **Power On Volume**: Added a per-zone configuration option to set a specific volume level (0-100%) when the zone is turned on.
* **Bulk Input Sync**: New "Copy input list to all zones" checkbox in the options menu allows users to synchronize source names across all zones instantly.
* **Options Update Listener**: Added a dynamic listener that reloads the integration immediately upon saving changes in the configuration dialog, ensuring names and inputs reflect instantly.
* **Enhanced UI Labels**: Updated `strings.json` and translations to provide clear descriptions for all new configuration fields.

### 🔄 Changed
* **Standalone Options Flow**: Refactored the configuration handler into a standalone `OptionsFlowHandler` class to resolve 500 Internal Server Errors and improve stability.
* **Unique ID Synchronization**: Standardized the unique ID format (`v27_{host}_ch{channel}`) across the entire integration for better reliability in the Home Assistant entity registry.
