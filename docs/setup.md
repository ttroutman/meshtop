# Set up MeshTop

Run MeshTop on the station for access to local radio history, channel files and board metrics. If you run it on a laptop, host readings describe the laptop.

## Choose a profile

For a new install, run these commands from the checkout. The copy command preserves any existing profile.

```sh
mkdir -p ~/.config/meshtop
cp -n config.example.toml ~/.config/meshtop/config.toml
meshtop --check
```

An explicit `--config PATH` wins. Otherwise MeshTop looks for `meshtop/config.toml` under an absolute `XDG_CONFIG_HOME` or the default `~/.config`. If that file is absent it tries `~/.config/mesh-tui/config.toml`, then built-in defaults. Invalid profiles produce an error. `--demo` and `--guide` skip profile discovery.

All settings are top-level TOML keys. Relative paths start at the profile's directory. A leading `~` refers to the account running the viewer. Only enable sources you have permission to read.

### Monitor the host alone

```toml
station = "Hilltop"
host = true
stats = "off"
archive = ""
```

The host reader samples every two seconds. Linux has the most metrics. Some sensors, Wi-Fi details and service counters depend on the board and available tools. Wi-Fi readings describe the current link. MeshTop never requests a scan.

### Monitor openHop

```toml
station = "Hilltop"
stats = "standard"
port = 8000
archive = "/var/lib/openhop_repeater/repeater.db"
# token_file = "~/.config/meshtop/openhop.token"
```

- Standard mode reads `GET /api/stats` at 127.0.0.1 every five seconds. The optional token file contains a bearer token. Keep it private, preferably mode 0600. Keep credentials out of command arguments, checked-in files and issue reports.
- `stats = "pilot"` is for stations that already supply `GET /api/companion/pilot_stats`. It requires an API key in `token_file` and can supply queue and timing counters. This endpoint is optional and specific to compatible deployments.
- The SQLite archive opens read-only every two seconds. Set `archive = ""` to disable it. The smaller stats ring can provide partial packet history. The two sources are never added together. If the database is restricted, use an authorized account or an existing helper. Keep database and WAL permissions intact.
- For an existing SSH tunnel to the stats endpoint, use the local forwarded port, `archive = ""` and `host = false`. The tunnel provides only the HTTP source.

### Add channel history

```toml
channels = ["Public", "#local"]
messages = "~/.meshcore-gui/archive/_run_g3-companion_serial_messages.json"
```

This reader supports the MeshCore GUI v1 JSON archive with device address `/run/g3-companion/serial`. It expects Public in slot zero or an exact hashtag name in another numeric slot. Public and #public are separate. The input must be a regular file up to 8 MiB. Changing the path alone cannot adapt a different archive schema.

Every five seconds, the reader checks for updates. The source archive may include private messages. MeshTop parses it locally and keeps only the permitted inbound channel projection. An empty channel list disables this reader. Count-only records cannot identify individual relays.

If a recent radio packet coincides with a receive log idle for at least five minutes, check the GUI's connection to the companion bridge. A successful archive read can return old data. The [operator guide](../src/meshtop/GUIDE.md) explains all three timestamps.

### Add MQTT delivery and station reach

Set `mqtt_observer_id` to the station's public 64-digit hexadecimal observer ID. An empty string disables both external checks. Enabling them requests delivery data every minute and 24-hour reach every ten minutes from the following analyzers.

| Analyzer | Broker label | HTTPS host |
| --- | --- | --- |
| MeshTexas | `mqtt.meshtexas.org:443` | `analyzer.meshtexas.org` |
| Comchan | `obs.comchan.net:443` | `analyzer.comchan.net` |

MeshTop requests `/api/observers/{id}` and `/api/nodes/{id}/reach?days=1`. It sends the public station ID. It does not connect to the MQTT brokers, supply broker credentials or upload channel text. Broker labels identify the supported targets. Confirm the station is configured for those destinations before interpreting them. A fresh analyzer receipt is evidence of a recent packet and cannot establish that a broker session remains connected.

## Optional G3 helper

Most installations can skip this section. Stations that already separate the operator from the radio service account can use `stats = "helper"`. This setting replaces both direct radio readers. It ignores `port`, `token_file` and `archive`.

The [deployment examples](../deploy/) assume a Linux host with systemd, the `g3radio` service account, a `radxa` operator, the standard database path and an existing pilot endpoint and systemd credential. They are examples for an administrator to review and adapt. The normal install never enables them.

- The [socket](../deploy/meshtop.socket) is local and mode 0600. The [service template](../deploy/meshtop@.service) starts one process per connection. The viewer uses two connections for independent archive and stats polling.
- The [reader](../deploy/reader.py) and `meshtop.pyz` must be installed under `/opt/meshtop` and owned by root, with no write access by the viewer. The service loads its existing credential using systemd. Never place a live token in the unit, this repository or the viewer profile for helper mode.
- The helper accepts fixed archive and stats requests. It returns filtered packet metadata and numeric telemetry. It does not expose the credential, raw packet payloads or a general HTTP proxy.
- Check the socket with `systemctl status meshtop.socket`. Existing installations can keep `/run/mesh-tui.sock`. MeshTop tries that socket only if `/run/meshtop.sock` is absent.

## Upgrade from Mesh TUI

Install the new command beside the old one and run `meshtop --check` before creating a new profile. MeshTop can reuse the old profile and socket. If you move a profile, check any relative paths. The checkout and Python package include the older `mesh-tui` command. A standalone zipapp has the name you give it when installing it.

## Check the installation

```sh
meshtop --version
meshtop --check
meshtop --view packets --window 900
meshtop --guide | less
```

A nonzero check status means an enabled reader failed, no reader was enabled, or the GUI receive log may be stalled. The interactive dashboard still opens with partial data. In a fresh process, `--snapshot` cannot measure rates that require two polls. Use the demo for screenshots you plan to share.
