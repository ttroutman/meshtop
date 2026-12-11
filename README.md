# MeshTop for MeshCore repeaters

[![Tests](https://github.com/ttroutman/meshtop/actions/workflows/ci.yml/badge.svg)](https://github.com/ttroutman/meshtop/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

MeshTop is a read-only terminal dashboard for [MeshCore](https://github.com/meshcore-dev/MeshCore) repeaters running [openHop Repeater](https://github.com/openhop-dev/openhop_repeater) on Linux. Open it over SSH to see what the radio hears, check forwarding and airtime, and find out which channels and senders are active.

MeshTop was written and tested on the **[BQ Voyage Station G3](https://wiki.bqvoy.com/devkits/station-g3)** with a **[Radxa Cubie A7Z](https://docs.radxa.com/en/cubie/a7z)** single-board computer. Other Linux boards running openHop may work. Available sensors and service names vary by installation.

![MeshTop demo showing a station's CPU, temperature, Wi-Fi, analyzer updates, packet groups and traffic history](docs/top.svg)

## What you need

- **Live repeater monitoring** requires a Linux station running openHop Repeater. Install MeshTop on that station with read access to the openHop stats API, SQLite database or both. MeshTop reads existing telemetry. It cannot connect directly to a standalone microcontroller repeater.
- **Channel history, sender rankings and incoming hop counts** also need a compatible G3 [MeshCore GUI](https://github.com/pe1hvh/meshcore-gui) archive and an explicit [channel list](docs/setup.md#add-channel-history).
- **The offline demo** shown above runs on Linux or macOS without openHop, radio hardware or a network connection.

All modes use **Python 3.11 or newer** with SQLite support. The interactive dashboard also needs curses. There are no third-party Python runtime dependencies.

## Try it without a radio

```sh
git clone https://github.com/ttroutman/meshtop.git
cd meshtop
./bin/meshtop --demo --view reach
```

Press **Enter** on a channel, then a sender, then a post. You'll see the incoming relay count and any saved path. **Esc** takes you back one step. Press **?** for shortcuts, **h** for the [operator guide](src/meshtop/GUIDE.md) or **q** to quit.

The demo ignores station profiles and makes no network requests. Use an 80×24 terminal or larger for charts. The smallest supported size is 66×15.

## Install on a station

Download [meshtop.pyz](https://github.com/ttroutman/meshtop/releases/latest/download/meshtop.pyz) and [SHA256SUMS](https://github.com/ttroutman/meshtop/releases/latest/download/SHA256SUMS) from the [latest release](https://github.com/ttroutman/meshtop/releases/latest). In the download directory on Linux, run `sha256sum -c SHA256SUMS`. On macOS, use `shasum -a 256 -c SHA256SUMS`.

Run `python3 meshtop.pyz --demo` to try the download. To install the command, run the following in the same directory.

```sh
mkdir -p "$HOME/.local/bin"
install -m 755 meshtop.pyz "$HOME/.local/bin/meshtop"
export PATH="$HOME/.local/bin:$PATH"
meshtop --check
meshtop
```

You can also run `make bundle` from a checkout and copy `dist/meshtop.pyz` to the station as `~/.local/bin/meshtop`. Python is still required on the station. For a Python environment, run `python3 -m pip install .` inside an activated virtual environment. That installation includes the original `mesh-tui` command as an alias.

```sh
ssh -t operator@station '~/.local/bin/meshtop'
```

Replace `operator@station` with your SSH login. Use the account that can read the intended sources. MeshTop never opens the serial port, transmits over the mesh or restarts services.

## Choose a view

Start with `meshtop`, jump straight to `meshtop --view senders` or `meshtop --view reach`, or switch screens with a number key.

| Key | `--view` | Operator question |
| --- | --- | --- |
| 1 | `top` | What is busy? Compare receptions, duplicates, forwarding, Wi-Fi and MQTT analyzer activity. |
| 2 | `packets` | Which packets arrived, with what signal and path? |
| 3 | `neighbors` | Which repeaters have advertised? Inspect names, short IDs and direct reception history. |
| 4 | `channels` | What did the GUI save on the channels I selected? |
| 5 | `contacts` | Which companions and other node roles appear in the inventory? |
| 6 | `g3` | How are the host, temperature, memory, radio counters and data sources doing? |
| 7 | `senders` | Who is active on each channel, and how many relays did their posts traverse? |
| 8 | `reach` | What have other stations heard from this repeater? How do incoming channels compare? |

In **Senders** and **Reach**, press **m** for most messages, **p** for maximum hops, **a** for recent activity or **w** to change the time span. Use **/** to filter, **Space** to freeze and **f** to follow the first row again.

A sender row groups one claimed name on one channel. Names can repeat. Hop counts describe saved incoming copies. A long path alone cannot tell you a coverage radius, recipient count or delivery outcome. Reach keeps each analyzer's observations separate because their data can overlap.

## Connect live data

Without a profile, MeshTop checks the local host, the openHop database and the loopback stats endpoint. Channels and external analyzer requests start **off**. Missing sources are reported independently, so you can use the working views while investigating a gap.

- Copy [config.example.toml](config.example.toml) to `~/.config/meshtop/config.toml` or pass `--config PATH`. The [setup guide](docs/setup.md) covers permissions, the optional G3 helper and upgrading from Mesh TUI.
- To populate **Channels**, **Senders** and the local part of **Reach**, select exact channel names, for example `channels = ["Public", "#local"]`. MeshTop reads up to 250 recent inbound posts and excludes direct messages.
- To enable external delivery and reach checks, set `mqtt_observer_id` to the station's **public** observer ID. MeshTop sends that ID to MeshTexas and Comchan over HTTPS. Message content, sender names and paths stay local.
- Run `meshtop --check` to see reader status and counts without message text. In the dashboard, give rates two samples to appear. A double dash means unavailable. A live `--snapshot` can contain station details or message text.

## Project

Created by [ttroutman](https://github.com/ttroutman). MeshTop is an independent project distributed under the [MIT License](LICENSE). If you build on it, a link back to this repository is appreciated.

[Contributing and tests](CONTRIBUTING.md) · [Report a bug](https://github.com/ttroutman/meshtop/issues/new/choose) · [Report a security issue privately](SECURITY.md)
