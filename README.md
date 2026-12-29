# Control4 Media Player: Home Assistant Custom Integration

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-41BDF5?logo=home-assistant&logoColor=white&style=flat)](https://www.home-assistant.io/)
[![HACS Badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz)
[![HA installs](https://img.shields.io/badge/dynamic/json?url=https://analytics.home-assistant.io/custom_integrations.json&query=$.control4_mediaplayer.total&label=Installs&color=41BDF5)](https://analytics.home-assistant.io/custom_integrations.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-e0b416.svg)](https://github.com/OtisPresley/control4-mediaplayer/blob/main/LICENSE)
[![CI / HACS / hassfest](https://img.shields.io/github/actions/workflow/status/OtisPresley/control4-mediaplayer/ci.yaml?branch=main&label=CI%20%2F%20HACS%20%2F%20hassfest)](https://github.com/OtisPresley/control4-mediaplayer/actions/workflows/ci.yaml)

Control4 & Episode Multi-Zone Audio custom integration for [Home Assistant](https://www.home-assistant.io/).  
Control **Control4 Matrix Amplifiers** (`C4-8AMP1-B`, `C4-16AMP3-B`), **Control4 Audio Matrix Switches** (`C4-16ZAMSV3-B`), and **Episode Response DSP Amplifiers** (`EA-RSP-2D`, `EA-RSP-8D`, `EA-RSP-12D`, `EA-RSP-16D`) locally without a Control4 Controller, turning every physical audio zone into a native Home Assistant `media_player` entity.

---

## 📖 Table of Contents
- [Supported Hardware](#supported-hardware)
- [Core Highlights](#-core-highlights)
- [Installation](#-installation)
  - [HACS (Recommended)](#hacs-recommended)
  - [Manual Install](#manual-install)
- [Documentation & Wiki](#-documentation--wiki)
- [How It Works (Under the Hood)](#how-it-works-under-the-hood)
  - [Instant UDP & Persistent TCP Command Engines](#1-instant-udp--persistent-tcp-command-engines)
  - [Passive State & Volume Restoration](#2-passive-state--volume-restoration)
  - [Glitch-Free Software Max Volume Capping](#3-glitch-free-software-max-volume-capping)
  - [Hardware-Fallback Native Muting](#4-hardware-fallback-native-muting)
  - [Dynamic EQ, 5-Band PEQ & Episode DSP Presets](#5-dynamic-eq-5-band-peq--episode-dsp-presets)
- [Configuration & Usage](#configuration--usage)
  - [Zero-IP Auto-Discovery & Initial Setup](#initial-setup)
  - [Managing Zone Options](#managing-zone-options-options-flow)
- [Custom Lovelace Companion Card](#custom-lovelace-companion-card)
- [Services](#services)
  - [`party_mode`](#party_mode)
  - [`send_raw_command`](#send_raw_command)
- [Troubleshooting & Support](#-troubleshooting--support)
- [Known Limitations](#known-limitations)
- [Acknowledgements](#acknowledgements)
- [License](#license)
- [Community & Project Links](#-community--project-links)

---

## Supported Hardware

| Hardware Family | Example Models | Protocol & Default Port | Key Capabilities |
|---|---|---|---|
| **Control4 Matrix Amplifier** (`control4_amp`) | `C4-8AMP1-B`, `C4-16AMP3-B` | UDP `:8750` (`0s2a<seq>`, `c4.amp.*`) | Routing, Volume, Mute, Bass/Treble/Balance, 5-Band PEQ & Shelves, Output Mode, Power Save, Input Gains, `0t` Push Events |
| **Control4 Audio Matrix Switch** (`control4_matrix`) | `C4-16ZAMSV3-B`, `C4-8ZAMS` | UDP `:8750` (`0s17<seq>`, `c4.asw.*`) | 8/16-Zone Routing, Volume, Mute, Bass/Treble/Balance, Input Gains, `0t` Push Events (amp-only `psave`/`chmode`/PEQ gated) |
| **Episode Response DSP Amplifier** (`episode_amp`) | `EA-RSP-2D`, `8D`, `12D`, `16D` | Persistent TCP JSON `:8080` (`\x00`-framed) | 1/4/6/8/16-Zone Routing, Volume, Mute, DSP Presets (`Flat`/`Classic`/`Pop`/`Rock`/`Jazz`), Output Mode (`Stereo`/`Mono`/`Bridged`), Standby/Power Save, Input Volume, Live Zone & Input Name Prefill |

---

## ✨ Core Highlights

* 🔍 **Zero-IP Auto-Discovery**: Automatically discovers Control4 & Episode amplifiers via Home Assistant DHCP (`00:0F:FF` OUI / `ea-rsp-*`), UDP `:8750` `c4.sy.info` broadcast, and SDDP `:1902`—and probes any entered IP to detect hardware family, model, firmware, zone count (`1/4/6/8/16`), and Episode zone/input names automatically!
* 🚀 **Instant UDP & Persistent TCP Engines**: Sub-5ms matched UDP responses for Control4 hardware and a shared per-chassis locked persistent TCP JSON client with balanced-brace streaming for Episode Response DSP amplifiers.
* 🎛️ **Per-Zone EQ, Graphical 5-Band PEQ & DSP Presets**: Control Bass/Treble/Balance and 5-band Parametric EQ on Control4 hardware, or select EQ/DSP Presets (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz`, plus `Custom` preservation on Control4) directly from Home Assistant or the bundled Lovelace card's Graphical EQ drawer.
* 💾 **Bulletproof State Persistence**: Full support for Home Assistant's `RestoreEntity` and `RestoreNumber` engines. All configuration sliders and player states are perfectly preserved across HA reboots without active playback interruptions.
* 🔊 **Glitch-Free Volume Capping**: Software-enforced volume capping during playback completely eliminates transient spikes to max volume.
* 🧹 **Capability-Aware Registry Cleaner**: Automatically gates unsupported menus/entities per hardware family and purges disabled entities from Home Assistant's entity registry.

---

## 📦 Installation

### HACS (recommended)
You can install this integration directly from HACS:

[![Open your Home Assistant instance and show the repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=OtisPresley&repository=control4-mediaplayer)

After installation, restart Home Assistant and add the integration:

[![Open your Home Assistant instance and add this integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=control4_mediaplayer)

#### Manual HACS steps:
1. In Home Assistant, open **HACS → Integrations**.  
2. Click **Explore & Download Repositories**, search for **Control4 Media Player**, then click **Download**.  
3. **Restart Home Assistant**.  
4. Go to **Settings → Devices & Services → Add Integration → Control4 Media Player**.  

### Manual install
1. Copy the `custom_components/control4_mediaplayer` folder to your config `custom_components` directory.
2. **Restart Home Assistant**.
3. Navigate to **Settings > Devices & Services > Add Integration** and search for "Control4 Media Player".
> [!WARNING]
> Manual setup in `configuration.yaml` is not supported. All configuration must be completed through the Home Assistant dashboard.

---

## 📘 Documentation & Wiki

Full guides and reference documentation are available in the companion **[Control4 Media Player Wiki](https://github.com/OtisPresley/control4-mediaplayer/wiki)**:

- 🏠 **[Wiki Home](https://github.com/OtisPresley/control4-mediaplayer/wiki/Home)**: Overview, supported hardware families, and architecture.
- 📦 **[Installation](https://github.com/OtisPresley/control4-mediaplayer/wiki/Installation)**: HACS and manual installation steps.
- ⚙️ **[Integration Configuration](https://github.com/OtisPresley/control4-mediaplayer/wiki/Integration-Configuration)**: Auto-discovery, zone setup, options flow menus, and services.
- 🎛️ **[Lovelace Card](https://github.com/OtisPresley/control4-mediaplayer/wiki/Lovelace-Card)**: Source-centric Glass Card setup, Graphical 5-Band EQ drawer, favorites, and zone linking.
- 🔧 **[Troubleshooting](https://github.com/OtisPresley/control4-mediaplayer/wiki/Troubleshooting)**: Offline zones, timeouts, EQ entities, and protocol debug logging.
- ❓ **[FAQ](https://github.com/OtisPresley/control4-mediaplayer/wiki/FAQ)**: Common questions about hardware support, polling, and upgrades.

---

## How It Works (Under the Hood)

This integration is engineered specifically to extract maximum performance from the Control4 Matrix Amplifier's serial-over-UDP protocol.

### 1. Instant UDP & Persistent TCP Command Engines
Legacy integrations suffered from a mandatory 2.0-second delay per network command due to active socket polling:
* **Control4 UDP (`8750`)**: Uses non-repeating sequence numbers (`0s2a<seq>` for Matrix Amps, `0s17<seq>` for Audio Matrix Switches) with instant `0r...` prefix matching (`1–2ms` per command).
* **Episode Response TCP (`8080`)**: Uses a shared per-chassis locked persistent TCP client with `\x00`-terminated UTF-8 JSON framing, balanced-brace stream extraction (handling coalesced frames and unsolicited pushes), automatic reconnect/re-login on EOF or `status: 402`, and standby `status: 700` handling.

### 2. Passive State & Volume Restoration
Rebooting Home Assistant can often disrupt active audio playback. We resolved this by inheriting from Home Assistant's native **`RestoreEntity`** and **`RestoreNumber`** engines.
* **Passive Boot**: During startup, the integration performs a completely silent restoration of player states, source selections, volume levels, mute states, and ceilings in memory. 
* **Zero Command Boot**: No physical power, volume, or routing commands are sent to the hardware during startup. If you restart Home Assistant while the physical amplifier is actively playing in the background, your audio plays **completely uninterrupted** and the HA UI gracefully loads to reflect correct states.

### 3. Glitch-Free Software Max Volume Capping
The Control4 Matrix Amplifier's hardware-level limit command `c4.amp.chvolmax` has a firmware bug: receiving the command instantly sets the zone's active playback volume to that ceiling value.
* **Enforced in Software**: To prevent this volume spike, adjusting the **Max Volume** slider now strictly and silently updates the limit inside Home Assistant's software memory. If the current playback volume exceeds the new cap, it immediately sends a smooth, capped volume update (`chvol`) to lower the active playback volume. No hardware `chvolmax` command is ever sent during slider adjustments.
* **Silent Transition Syncing**: The hardware limit `chvolmax` is safely and silently synchronized to the physical amplifier only when the zone is quiet (during `async_turn_on()` and `async_turn_off()` transitions), ensuring the hardware and software limits remain perfectly aligned.

### 4. Hardware-Fallback Native Muting
To offer the cleanest audio cut, the integration uses a two-tiered muting system:
1. **Native Muting**: Sends `c4.amp.mute {channel} 01` (mute) or `00` (unmute).
2. **Software Fallback**: If the physical amplifier returns an unsupported error (`n01`) or times out, the integration automatically falls back to volume-based muting, instantly setting the hardware channel volume to 0% (hex value `9b`) and restoring it to the previous active level upon unmuting.

### 5. Dynamic EQ, 5-Band PEQ & Episode DSP Presets
* **Control4 Matrix Amps & Switches**: Optional per-zone **Treble** (`-12` to `+12 dB`), **Bass** (`-12` to `+12 dB`), and **Balance** (`-10` to `+10`) sliders encoded as 8-bit two's-complement hex bytes, plus full **5-Band Parametric EQ & Bass/Treble Shelf Crossovers** on Control4 Matrix Amplifiers.
* **Control4 Matrix Amps & Audio Matrix Switches**: Software-mapped per-zone **DSP Preset** `select` entity (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz`, `Custom`) that writes curated 5-band PEQ curves (or Bass/Treble tone curves on Matrix Switches), preserves your existing custom tuning via `ExtraStoredData`, and updates sibling EQ sliders immediately.
* **Episode Response DSP Amplifiers**: Per-zone **DSP Preset** `select` entity (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz` via `get_dsppreset` / `set_dsppreset`), hardware-backed **Max Volume** (`get_maxvol` / `set_maxvol`), and live-polled **Output Mode** (`Stereo` / `Mono Summed` / `Bridged Mono` via `bridgemode` + `stereomono`).

If any optional audio entities are toggled **OFF** (or unsupported by the hardware family), the integration automatically removes them from Home Assistant's `entity_registry` so ghost `unavailable` entities never clutter your dashboard.

---

## Configuration & Usage

### Initial Setup
1. Navigate to **Settings > Devices & Services** (if discovered automatically via DHCP on your LAN, simply click **Configure** on the discovered device card!).
2. Otherwise, click **Add Integration** and search for **Control4 Media Player**.
3. Pick a **Discovered Device on LAN** from the dropdown (populated automatically via UDP `:8750` broadcast & SDDP `:1902`), or enter its **IP Address** (across VLANs) with **Hardware Type** left on **Auto-Detect from IP (Recommended)**.
4. Verify the pre-filled **Port** (`8750` for Control4, `8080` for Episode), **Model / Zone Count** (`1`, `4`, `6`, `8`, or `16` zones), **Input Names** (auto-populated from `get_inputname` on Episode), and **Episode Username/Password** (default username `episode`, Episode amps only).
5. Name your zones (auto-populated from `get_outputname` on Episode; leave any unused zone blank to skip it).

> [!NOTE]
> Each physical zone/channel on the amplifier is configured as an individual config entry in Home Assistant. This is a design requirement that allows Home Assistant to display a dedicated **Configure** button per zone.

### Managing Zone Options (Options Flow)
Click the **Configure** button on any of your zone cards to open the capability-gated options menu (each sub-menu includes a **Return to options menu after saving** toggle):

| Menu Section | Key Settings |
|---|---|
| **Zone Settings** | **Zone Name**, **Power On Volume (0–100)**, **Episode Username / Password** (`[REDACTED]` secret-safe editing, synced across sibling zones), **Command Timeout**, and **Copy timeout to all zones**. |
| **Inputs & Linked Media Players** | **Input Names (`source_list`)**, optional **Refresh input names from Episode amplifier**, per-input **Linked Media Player** (`link_input_1`–`link_input_16`), **Use linked player friendly names**, **Forward transport controls**, and **Copy to all zones**. |
| **Hardware, EQ & Polling Features** | Capability-gated toggles for **Treble/Bass/Balance EQ**, **Read live EQ (`poll_eq_state`)**, **5-Band Parametric EQ & Shelves** (C4 Amp), **Episode DSP Preset selector** (Episode Amp), **Output Mode**, **Power Save / Standby switch**, **Per-input Gain / Volume sliders**, **Mark unavailable on offline**, **Experimental UDP push events**, and **Copy to all zones**. |
| **5-Band Parametric EQ & Shelves** | *(Control4 Matrix Amplifier only)* Live tuning of **Band 1–5** (Gain, Frequency, Q-Factor), **Bass/Treble Shelf Frequencies**, **Reset EQ to Defaults**, and **Apply to all zones**. |

---

## Custom Lovelace Companion Card

This integration includes a gorgeous, **Source-Centric** custom Lovelace Card featuring a Glassmorphism design, built exclusively for it. 

### 🚫 No Manual Resource Configuration Required
The card is bundled directly inside the integration and is automatically registered as a dashboard resource during setup. 

After installing the integration and restarting Home Assistant, reload your browser cache. The card will then be available in your card picker as:

**Custom: Control4 Glass Source Card**

### Card Features

- 🎯 **Source-Centric Design**: Tie a Home Assistant media player (e.g., Spotify) directly to a Control4 Amplifier Input—either in card mappings or automatically via the zone's `linked_input_entity_id` attribute.
- 🎛️ **Graphical 5-Band EQ & Audio Drawer**: Click the `mdi:tune-vertical` icon in the card header to open a glassmorphic drawer with a live SVG frequency-response curve and 5 vertical faders (`80 Hz`–`4 kHz`), compact 2-column dropdowns (**DSP Preset**, **Output Mode**, **Bass/Treble Shelf Frequencies**), a pill toggle for **Power Save / Standby**, **Bass/Treble/Balance**, collapsible **Input Gain** sliders, and **Reset EQ to Defaults**.
- 🎉 **Party Mode, Automatic Input Links & Multi-Amp Support**: One-tap **Party Mode** (`mdi:party-popper`) in the card header, automatic inheritance of Options Flow `linked_inputs` with zero duplicate config, an optional **Amplifier / Chassis Filter** (`device_id`) in the visual editor, and a compact scrollable **Linked Zones (Join)** grid for 16-zone matrices.
- 🔊 **Dynamic Active Zones**: Automatically detects and displays volume controls for zones currently listening to the selected source, and shows an **Offline** badge with a disabled power button if a zone is `unavailable`.
- 🪟 **Glassmorphism UI**: Sleek, modern design with background blur and frosted glass aesthetics that matches artwork colors!
- 🎨 **Visual Editor**: Full support for the native Home Assistant UI editor—no YAML required!

<p align="center">
  <img width="32%" alt="image" src="https://github.com/user-attachments/assets/5bb373a9-de7a-4310-bd27-4356ad52330e" />
  <img width="32%" alt="image" src="https://github.com/user-attachments/assets/c6709698-3234-470b-8600-a00d8d488685" />
  <img width="32%" alt="image" src="https://github.com/user-attachments/assets/b904325e-602a-49d1-9723-17d3d9770549" />
</p>

### ⚙️ Configuration & Usage

#### Card Options
When you add the card to your dashboard, you can configure it using the visual editor:
- **Title**: The title displayed at the top of the card (e.g., "Command Center").
- **Default Zone**: Select the zone that should be active by default when the card loads.
- **Unjoin Default Input**: Specify the input that a zone should switch back to when you "Unjoin" or unlink it from a group (defaults to the first available input if not set).
- **Mappings**: Map your **Amplifier Input Names** to your **Home Assistant Media Players** (e.g., mapping Input `Spotify` to `media_player.spotify`). This allows the card to fetch artwork and control playback!

#### ⭐ Managing Favorites
Save your favorite inputs or specific media commands for quick recall:
- **Save a Favorite**: Click the ⭐ icon next to the media info.
- **Add Manual Favorite**: Click the `+` icon in the Favorites section to manually define a name, target input, and command (e.g., "Play NPR").
- **Recall**: Click a favorite chip to instantly switch the zone to that input and send the command to the mapped player!
- **Delete**: Click the `x` on a favorite chip to remove it.

#### 🔗 Linking & Unlinking Zones (Multi-Room Audio)
Since the legacy amplifier firmware does not support native hardware linking, this card simulates multi-room audio by grouping zones to the same source:
- **Link a Zone**: Click on a grayed-out zone chip in the "Linked Zones (Join)" section. This will switch that zone to the *same input* as your current active zone, and it will now show up with its own volume slider!
- **Unlink a Zone**: Click on a highlighted blue zone chip. This will switch that zone back to its default input (or the first available input), removing it from the group.

---

## Services

This integration exposes two highly powerful services to handle system-wide syncs and raw custom integrations.

### `party_mode`
Synchronizes all active zones on your amplifier to a single target input source and volume level instantly.
* **Service ID**: `control4_mediaplayer.party_mode`
* **Parameters**:
  * `source` *(Required)*: The exact source name to route (e.g., `Spotify`).
  * `volume` *(Optional)*: The master volume level (0-100%, default `50`).

### `send_raw_command`
Sends custom hex strings directly over UDP to target zones or the system. This is a bulletproof developer tool to integrate raw custom serial commands.
* **Service ID**: `control4_mediaplayer.send_raw_command`
* **Parameters**:
  * `command` *(Required)*: The exact UDP raw string command (e.g., `c4.amp.trebgain 01 03`).
  * `entity_id` *(Required)*: The target `media_player` or `number` entity ID to identify the correct manager.

---

## 🔧 Troubleshooting & Support

### Entities are Showing "Unavailable"
* If you recently upgraded from an older version (v26 or below), the versioned registry janitor will clean up outdated entities to prevent database corruption. Simply re-add the integration via the integrations dashboard.
* If you disabled **EQ Controls** in the Options flow, they are programmatically removed from the registry. This is expected behavior to keep your dashboard clean.

### Command Latency or Physical Device Not Responding
* Double-check that your Home Assistant host can reach your amplifier's IP address on Port `8750`.
* Check the Home Assistant logs under **Settings > System > Logs** (search for `control4_mediaplayer`). The prefix acknowledgement system will log any timed out packets.
* Verify the **UDP Timeout** setting in the Options Flow. A congested local network may require raising the timeout slightly (e.g., to `3.0` seconds).

---

## Known Limitations

* **State Read Back Every 15 Seconds**: The amplifier does not push changes, but it answers queries for every zone's routing, volume and mute (`c4.amp.ain`, `c4.amp.avol`, `c4.amp.amut`). The integration reads each chassis once every 15 seconds (one read shared by all its zones), so a change made from a Control4 keypad, Composer or another controller shows in Home Assistant within that time. An amp that does not answer keeps the last known state.
* **UI Config Only**: Setup via `configuration.yaml` is not supported.

---

## Acknowledgements
This integration is a fork of the original [control4-mediaplayer](https://github.com/Hansen8601/control4-mediaplayer) by [@Hansen8601](https://github.com/Hansen8601) and is built upon the foundational work of [@kmakar89](https://github.com/kmakar89).  
Special thanks to their initial work creating the network communications base that made this project possible.

---

## License
This project is licensed under the terms of the [MIT license](LICENSE).

---

## 💬 Community & Project Links

- 📘 **[Wiki Documentation](https://github.com/OtisPresley/control4-mediaplayer/wiki)**: Full user guides and configuration reference.
- 💬 **[GitHub Discussions](https://github.com/OtisPresley/control4-mediaplayer/discussions)**: Ask questions, share ideas, and join community discussions.
- 🐞 **[GitHub Issues](https://github.com/OtisPresley/control4-mediaplayer/issues)**: Report bugs or request features.
- 📦 **[Changelog](https://github.com/OtisPresley/control4-mediaplayer/blob/main/CHANGELOG.md)**: Full release notes and version history.

---

If you find this integration useful and want to support its ongoing development:

[![GitHub Sponsors](https://img.shields.io/badge/Sponsor-GitHub-ea4aaa?logo=githubsponsors)](https://github.com/sponsors/OtisPresley)
[![Buy Me a Coffee](https://img.shields.io/badge/Support-Buy%20Me%20a%20Coffee-orange)](https://www.buymeacoffee.com/OtisPresley)
[![Donate via PayPal](https://img.shields.io/badge/Donate-PayPal-blue.svg)](https://paypal.me/OtisPresley)
