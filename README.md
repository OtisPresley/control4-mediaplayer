# Control4 Media Player: Home Assistant Custom Integration

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-41BDF5?logo=home-assistant&logoColor=white&style=flat)](https://www.home-assistant.io/)
[![HACS Badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz)
[![HA installs](https://img.shields.io/badge/dynamic/json?url=https://analytics.home-assistant.io/custom_integrations.json&query=$.control4_mediaplayer.total&label=Installs&color=41BDF5)](https://analytics.home-assistant.io/custom_integrations.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-e0b416.svg)](https://github.com/OtisPresley/control4-mediaplayer/blob/main/LICENSE)
[![CI / HACS / hassfest](https://img.shields.io/github/actions/workflow/status/OtisPresley/control4-mediaplayer/ci.yaml?branch=main&label=CI%20%2F%20HACS%20%2F%20hassfest)](https://github.com/OtisPresley/control4-mediaplayer/actions/workflows/ci.yaml)

Control4 & Episode Multi-Zone Audio custom integration for [Home Assistant](https://www.home-assistant.io/).  
Control **Control4 Matrix Amplifiers** (`C4-8AMP1-B`, `C4-16AMP3-B`), **Control4 Audio Matrix Switches** (`C4-16ZAMSV3-B`, `C4-8ZAMS`), and **Episode Response DSP Amplifiers** (`EA-RSP-2D`, `EA-RSP-8D`, `EA-RSP-12D`, `EA-RSP-16D`) locally without a Control4 Controller, turning every physical audio zone into a native Home Assistant `media_player` entity.

---

## 📖 Table of Contents

- [✨ Core Highlights](#-core-highlights)
- [🛠️ Requirements](#️-requirements)
- [📦 Installation](#-installation)
  - [HACS (Recommended)](#hacs-recommended)
  - [Manual Install](#manual-install)
- [📘 Documentation](#-documentation)
- [🎛️ Companion Lovelace Card](#️-companion-lovelace-card)
- [🏷️ Services](#️-services)
- [🔧 Troubleshooting & Support](#-troubleshooting--support)
- [💬 Community & Project Links](#-community--project-links)

---

## ✨ Core Highlights

- 🔍 **Zero-IP Auto-Discovery**: Automatically discovers Control4 & Episode amplifiers via DHCP (`00:0F:FF` OUI / `ea-rsp-*`), UDP `:8750` `c4.sy.info` broadcast, and SDDP `:1902`—probing any entered IP to detect hardware family, model, firmware, zone count, and Episode zone/input names automatically.
- 🚀 **Instant UDP & Persistent TCP Engines**: Sub-5ms matched UDP responses for Control4 hardware and a shared per-chassis persistent TCP JSON client for Episode Response DSP amplifiers.
- 🎛️ **Per-Zone EQ, 5-Band PEQ & DSP Presets**: Control Bass/Treble/Balance and 5-band Parametric EQ on Control4 hardware, or select EQ/DSP Presets (`Flat`, `Classic`, `Pop`, `Rock`, `Jazz`, plus `Custom` preservation on Control4) directly from Home Assistant or the bundled Lovelace card.
- 💾 **Bulletproof State Persistence**: Native `RestoreEntity` and `RestoreNumber` support restores states passively across Home Assistant restarts without interrupting active audio playback.
- 🔊 **Glitch-Free Volume Capping**: Software-enforced max volume capping during playback eliminates Control4 firmware volume spikes.
- 🧹 **Capability-Aware Registry Cleaner**: Automatically gates unsupported entities per hardware family and purges disabled optional entities from the entity registry.

---

## 🛠️ Requirements

- **Home Assistant**: version `2024.1` or newer.
- **Network Access**: Local LAN reachability to **UDP `8750`** (Control4) or **TCP `8080`** (Episode).

| Hardware Family | Example Models | Protocol & Default Port | Key Capabilities |
|---|---|---|---|
| **Control4 Matrix Amplifier** (`control4_amp`) | `C4-8AMP1-B`, `C4-16AMP3-B` | UDP `:8750` (`0s2a<seq>`, `c4.amp.*`) | Routing, Volume, Mute, Bass/Treble/Balance, 5-Band PEQ & Shelves, Output Mode, Power Save, Input Gains, `0t` Push Events |
| **Control4 Audio Matrix Switch** (`control4_matrix`) | `C4-16ZAMSV3-B`, `C4-8ZAMS` | UDP `:8750` (`0s17<seq>`, `c4.asw.*`) | 8/16-Zone Routing, Volume, Mute, Bass/Treble/Balance, Input Gains, `0t` Push Events |
| **Episode Response DSP Amplifier** (`episode_amp`) | `EA-RSP-2D`, `8D`, `12D`, `16D` | Persistent TCP JSON `:8080` (`\x00`-framed) | 1/4/6/8/16-Zone Routing, Volume, Mute, DSP Presets, Output Mode, Standby/Power Save, Input Volume, Live Name Prefill |

---

## 📦 Installation

### HACS (Recommended)

[![Open your Home Assistant instance and show the repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=OtisPresley&repository=control4-mediaplayer)

[![Open your Home Assistant instance and add this integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=control4_mediaplayer)

1. In Home Assistant, open **HACS → Integrations**.
2. Search for **Control4 Media Player** in the default catalog and click **Download**.
3. **Restart Home Assistant**.
4. Go to **Settings → Devices & Services → Add Integration → Control4 Media Player** (or click **Configure** on an auto-discovered device card).

---

### Manual Install

1. Copy the `custom_components/control4_mediaplayer` folder to your Home Assistant config directory under `/config/custom_components/control4_mediaplayer`.
2. **Restart Home Assistant**.
3. Go to **Settings → Devices & Services → Add Integration** and search for **Control4 Media Player**.

> [!WARNING]
> Manual setup in `configuration.yaml` is not supported. All configuration must be completed through the Home Assistant UI.

---

## 📘 Documentation

Comprehensive, step-by-step guides are hosted in the **[GitHub Wiki](https://github.com/OtisPresley/control4-mediaplayer/wiki)**:

- 🏠 **[Wiki Home](https://github.com/OtisPresley/control4-mediaplayer/wiki/Home)** – Overview, supported hardware families, and acknowledgements.
- 📦 **[Installation](https://github.com/OtisPresley/control4-mediaplayer/wiki/Installation)** – HACS and manual installation steps.
- ⚙️ **[Integration Configuration](https://github.com/OtisPresley/control4-mediaplayer/wiki/Integration-Configuration)** – Auto-discovery, zone setup, options flow menus, and all 7 services.
- 🏗️ **[Architecture](https://github.com/OtisPresley/control4-mediaplayer/wiki/Architecture)** – UDP/TCP command engines, passive boot restore, volume capping, muting fallback, and DSP/PEQ details.
- 🎛️ **[Lovelace Card](https://github.com/OtisPresley/control4-mediaplayer/wiki/Lovelace-Card)** – Control4 Glass Source Card options, Graphical 5-Band EQ drawer, favorites, and zone linking.
- 🔧 **[Troubleshooting](https://github.com/OtisPresley/control4-mediaplayer/wiki/Troubleshooting)** – Offline zones, command timeouts, debug logging, and card cache refresh.
- ❓ **[FAQ](https://github.com/OtisPresley/control4-mediaplayer/wiki/FAQ)** – Hardware support, polling interval, separate zone entries, and admin permissions.

---

## 🎛️ Companion Lovelace Card

The integration automatically registers the bundled **Custom: Control4 Glass Source Card** (`control4-mediaplayer-card.js`) — no manual resource setup is required. It features source-centric playback control, a **Graphical 5-Band EQ & Audio Drawer**, one-tap **Party Mode**, **Favorites**, multi-room **Zone Linking**, and an **Amplifier / Chassis Filter** for multi-amp homes.

<p align="center">
  <img width="32%" alt="Control4 Glass Source Card" src="https://github.com/user-attachments/assets/5bb373a9-de7a-4310-bd27-4356ad52330e" />
  <img width="32%" alt="Control4 Glass Source Card EQ Drawer" src="https://github.com/user-attachments/assets/c6709698-3234-470b-8600-a00d8d488685" />
  <img width="32%" alt="Control4 Glass Source Card Zones" src="https://github.com/user-attachments/assets/b904325e-602a-49d1-9723-17d3d9770549" />
</p>

See the **[Lovelace Card Wiki Guide](https://github.com/OtisPresley/control4-mediaplayer/wiki/Lovelace-Card)** for visual editor options, favorites, and zone linking setup.

---

## 🏷️ Services

The integration exposes 7 services (see the full table in **[Integration Configuration](https://github.com/OtisPresley/control4-mediaplayer/wiki/Integration-Configuration#services)**). Two common examples:

### `control4_mediaplayer.party_mode`
Synchronize all active zones on your amplifier to a single target input source and volume level.
```yaml
service: control4_mediaplayer.party_mode
data:
  source: "Spotify"
  volume: 50 # Optional (0-100)
```

### `control4_mediaplayer.send_raw_command`
*(Admin only)* Send a raw protocol command string directly to the target amplifier manager.
```yaml
service: control4_mediaplayer.send_raw_command
data:
  entity_id: media_player.living_room_zone
  command: "c4.amp.trebgain 01 03"
```

---

## 🔧 Troubleshooting & Support

### Common Issues Quick Guide

- **Entities showing `unavailable`**: Disabled optional EQ/DSP entities are removed automatically; if **Mark unavailable on offline** is enabled, verify the amplifier is reachable on the LAN.
- **Command latency or timeouts**: Confirm Home Assistant can reach **UDP `8750`** (Control4) or **TCP `8080`** (Episode) and raise **Command Timeout** slightly in **Zone Settings** if needed.
- **Card not updating after upgrade**: Restart Home Assistant and hard-refresh your browser cache.

For runtime protocol debug logging and full troubleshooting steps, see the **[Troubleshooting Wiki](https://github.com/OtisPresley/control4-mediaplayer/wiki/Troubleshooting)**.

---

## 💬 Community & Project Links

- 💬 **[GitHub Discussions](https://github.com/OtisPresley/control4-mediaplayer/discussions)**: Ask questions, share ideas, and join community discussions.
- 🐞 **[GitHub Issues](https://github.com/OtisPresley/control4-mediaplayer/issues)**: Report bugs or request features.
- 📦 **[Changelog](https://github.com/OtisPresley/control4-mediaplayer/blob/main/CHANGELOG.md)**: Full release notes and version history.
- 📘 **[GitHub Wiki](https://github.com/OtisPresley/control4-mediaplayer/wiki)**: Complete documentation and architecture guides.
- 📄 **[License](LICENSE)**: MIT License — originally forked from [@Hansen8601](https://github.com/Hansen8601)'s [control4-mediaplayer](https://github.com/Hansen8601/control4-mediaplayer) with foundational work by [@kmakar89](https://github.com/kmakar89).

---

If you find this integration useful and want to support its ongoing development:

[![GitHub Sponsors](https://img.shields.io/badge/Sponsor-GitHub-ea4aaa?logo=githubsponsors)](https://github.com/sponsors/OtisPresley)
[![Buy Me a Coffee](https://img.shields.io/badge/Support-Buy%20Me%20a%20Coffee-orange)](https://www.buymeacoffee.com/OtisPresley)
[![Donate via PayPal](https://img.shields.io/badge/Donate-PayPal-blue.svg)](https://paypal.me/OtisPresley)
