"""Read-only OS gauges. Missing metrics stay absent, including the first rate sample."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

Gauge = int | float | str
SYSTEM_UNITS = ("openhop-repeater", "g3-meshcore-gui", "g3-companion-serial", "mesh-edge",
                "mesh-edge-command-boot")
USER_UNITS = ("g3-llm",)


def _text(path: Path) -> str:
    try:
        with path.open(encoding="ascii", errors="replace") as stream:
            return stream.read(65536).strip("\0 \n\t")
    except OSError:
        return ""


def _key(name: str) -> str:
    return re.sub("[^a-z0-9]+", "_", name.lower()).strip("_")[:48]


def _uint(value: str) -> int | None:
    if value.isascii() and value.isdigit() and len(value) <= 20:
        return int(value)
    return None


def _wifi_command(tool: str, *args: str) -> str:
    program = shutil.which(tool, path="/usr/sbin:/usr/bin:/sbin:/bin")
    if not program:
        return ""
    try:
        result = subprocess.run(
            [program, *args], timeout=0.4, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout[:4096] if result.returncode == 0 else ""


def _wifi_details(interface: str) -> dict[str, Gauge]:
    """Read only the current association. No network scans or connectivity probes."""
    output = _wifi_command("iw", "dev", interface, "link")
    result: dict[str, Gauge] = {}
    if output.startswith("Not connected"):
        return {"wifi_link": "disconnected"}
    if output.startswith("Connected to "):
        result["wifi_link"] = "associated"
        for line in output.split("\n"):
            label, _, value = line.lstrip().partition(":")
            value = value.removeprefix(" ")
            if label == "SSID" and value and value.isprintable():
                result["wifi_ssid"] = value[:128]
            elif label == "freq" and _uint(value) and int(value) < 100000:
                result["wifi_frequency_mhz"] = int(value)
            elif label == "signal" and re.fullmatch(r"-[0-9]{1,3} dBm", value):
                dbm = int(value.split()[0])
                if -127 <= dbm < 0:
                    result["wifi_signal_dbm"] = dbm
            elif label in ("rx bitrate", "tx bitrate"):
                rate = re.match(r"([0-9]{1,6}(?:\.[0-9]+)?) MBit/s\b", value)
                if rate:
                    result[f"wifi_{label[:2]}_mbps"] = float(rate[1])
    else:
        # Ask NetworkManager for just the SSID of this device's active profile.
        uuid = _wifi_command("nmcli", "-g", "GENERAL.CON-UUID", "device", "show", interface).strip()
        if re.fullmatch(r"[0-9a-fA-F-]{36}", uuid):
            ssid = _wifi_command("nmcli", "-e", "no", "-g", "802-11-wireless.ssid",
                                 "connection", "show", "uuid", uuid).rstrip("\n")
            if ssid and ssid.isprintable():
                result["wifi_ssid"] = ssid[:128]
    return result


def _systemd(units: tuple[str, ...], *, user: bool) -> dict[str, Gauge]:
    """Ask only for counters and state. Never query command lines or environment."""
    properties = "Id,ActiveState,LoadState,NRestarts,MemoryCurrent,CPUUsageNSec,ActiveEnterTimestampMonotonic"
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", *(["--user"] if user else []), "show", "--no-pager",
             "--property=" + properties, *(unit + ".service" for unit in units)],
            capture_output=True, encoding="ascii", errors="replace", timeout=0.6,
            stdin=subprocess.DEVNULL, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}

    gauges: dict[str, Gauge] = {}
    # systemctl can exit nonzero when one unit is missing. Keep the other units.
    for block in result.stdout.split("\n\n"):
        fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        unit = fields.get("Id", "").removesuffix(".service")
        if unit not in units:
            continue
        key = "service_" + _key(unit)
        if fields.get("LoadState") == "not-found":
            gauges[key] = "not installed"
            continue
        state = fields.get("ActiveState", "")
        if not re.fullmatch("[a-z-]{1,32}", state):
            continue
        details = [state]
        restarts = _uint(fields.get("NRestarts", ""))
        if restarts is not None:
            details.append(f"{restarts} restarts")
        if state == "active":
            memory = _uint(fields.get("MemoryCurrent", ""))
            cpu = _uint(fields.get("CPUUsageNSec", ""))
            entered = _uint(fields.get("ActiveEnterTimestampMonotonic", ""))
            if memory is not None and memory < 2**63:
                details.append(f"{memory / 2**20:.1f} MiB")
            if cpu is not None and cpu < 2**63:
                details.append(f"{cpu / 1e9:.1f} CPU s")
            if entered and entered <= time.monotonic() * 1e6:
                details.append(f"up {int((time.monotonic() - entered / 1e6) / 60)}m")
        gauges[key] = " / ".join(details)
    return gauges


class Host:
    """One instance per local host. Rates span successful consecutive observations."""

    def __init__(self, root: Path = Path("/")):
        self.root = root
        self.proc = root / "proc"
        self.sys = root / "sys"
        self._last: dict[str, tuple[int, ...]] = {}
        self._sampled: float | None = None
        self._services: dict[str, Gauge] = {}
        self._service_due = 0.0
        self._wifi_key = None
        self._wifi_due = 0.0
        self._wifi_cache: dict[str, Gauge] = {}

    def read(self) -> dict[str, Gauge]:
        gauges: dict[str, Gauge] = {}
        try:
            for minutes, load in zip((1, 5, 15), os.getloadavg()):
                gauges[f"load_{minutes}m"] = round(load, 2)
        except (AttributeError, OSError):
            pass
        try:
            disk = os.statvfs(self.root)
            gauges["disk_free_mib"] = disk.f_bavail * disk.f_frsize // 2**20
            gauges["disk_total_mib"] = disk.f_blocks * disk.f_frsize // 2**20
        except (AttributeError, OSError):
            pass

        now = time.monotonic()
        self._memory(gauges)
        self._rates(gauges, now)
        self._wifi(gauges, now)
        self._sensors(gauges)
        if (self.root / "run/systemd/system").is_dir():
            if now >= self._service_due:
                self._services = _systemd(SYSTEM_UNITS, user=False)
                self._services.update(_systemd(USER_UNITS, user=True))
                self._service_due = now + 10
            gauges.update(self._services)
        return gauges

    def _memory(self, gauges: dict[str, Gauge]) -> None:
        memory = {}
        for line in _text(self.proc / "meminfo").splitlines():
            match = re.fullmatch(r"(\w+):\s+([0-9]{1,15})\s+kB", line)
            if match:
                memory[match[1]] = int(match[2])
        for field, label in (("MemAvailable", "mem_available"), ("MemTotal", "mem_total"),
                             ("SwapTotal", "swap_total")):
            if field in memory:
                gauges[label + "_mib"] = round(memory[field] / 1024, 1)
        if "SwapFree" in memory and memory["SwapFree"] <= memory.get("SwapTotal", -1):
            gauges["swap_used_mib"] = round((memory["SwapTotal"] - memory["SwapFree"]) / 1024, 1)
        for resource in ("cpu", "memory", "io"):
            pressure = _text(self.proc / "pressure" / resource)
            match = re.match(r"some\s+avg10=([0-9]+(?:\.[0-9]+)?)\b", pressure)
            if match and 0 <= float(match[1]) <= 100:
                gauges[f"{resource}_psi_some_10s_pct"] = float(match[1])

    def _rates(self, gauges: dict[str, Gauge], now: float) -> None:
        current: dict[str, tuple[int, ...]] = {}
        elapsed = now - self._sampled if self._sampled is not None else 0

        def delta(key: str, fields: list[str]) -> tuple[int, ...]:
            if any(_uint(value) is None for value in fields):
                return ()
            values = current[key] = tuple(map(int, fields))
            previous = self._last.get(key)
            if not previous or len(previous) != len(values) or elapsed <= 0:
                return ()
            diff = tuple(a - b for a, b in zip(values, previous))
            return diff if min(diff) >= 0 else ()

        for line in _text(self.proc / "stat").splitlines():
            row = line.split()
            if len(row) < 6 or not re.fullmatch(r"cpu[0-9]*", row[0]):
                continue
            # Skip guest and guest_nice which already contribute to user and nice.
            ticks = delta(row[0], row[1:9])
            total = sum(ticks)
            if total:
                gauges[row[0] + "_busy_pct"] = round(100 * (total - ticks[3] - ticks[4]) / total, 1)
                if row[0] == "cpu":
                    gauges["cpu_iowait_pct"] = round(100 * ticks[4] / total, 1)

        for line in _text(self.proc / "net/dev").splitlines():
            name, _, data = line.partition(":")
            interface = _key(name)
            row = data.split()
            if not interface or interface == "lo" or len(row) < 11:
                continue
            key = "net_" + interface
            diff = delta(key, [row[0], row[2], row[8], row[10]])
            if diff:
                gauges[key + "_rx_kib_s"] = round(diff[0] / elapsed / 1024, 1)
                gauges[key + "_tx_kib_s"] = round(diff[2] / elapsed / 1024, 1)
                gauges[key + "_errors_interval"] = diff[1] + diff[3]
            if len(row) >= 12:
                drops = delta(key + "_drops", [row[3], row[11]])
                if drops:
                    gauges[key + "_drops_interval"] = sum(drops)

        for line in _text(self.proc / "vmstat").splitlines():
            row = line.split()
            if len(row) == 2 and row[0] in ("pswpin", "pswpout"):
                diff = delta(row[0], row[1:])
                if diff:
                    key = "swap_in_pages_s" if row[0] == "pswpin" else "swap_out_pages_s"
                    gauges[key] = round(diff[0] / elapsed, 1)

        for line in _text(self.proc / "diskstats").splitlines():
            row = line.split()
            if len(row) < 13 or not re.fullmatch(r"mmcblk[0-9]+|sd[a-z]+|nvme[0-9]+n[0-9]+", row[2]):
                continue
            key = "disk_" + row[2]
            diff = delta(key, [row[5], row[9], row[12]])
            if diff:
                # Linux diskstats counts sectors in 512-byte units.
                gauges[key + "_read_kib_s"] = round(diff[0] / 2 / elapsed, 1)
                gauges[key + "_write_kib_s"] = round(diff[1] / 2 / elapsed, 1)
                gauges[key + "_io_ms_interval"] = diff[2]
        self._last = current
        self._sampled = now

    def _wifi(self, gauges: dict[str, Gauge], now: float) -> None:
        network = self.sys / "class/net"
        interfaces = {path.name for path in network.glob("*")
                      if (path / "wireless").is_dir() or (path / "phy80211").exists()}
        quality = {}
        for line in _text(self.proc / "net/wireless").splitlines():
            name, _, data = line.partition(":")
            name = name.strip()
            fields = data.split()
            if len(fields) < 3:
                continue
            interfaces.add(name)
            # The WEXT quality scale is driver-specific. Never call it a percent.
            if re.fullmatch(r"[0-9]{1,3}\.?", fields[1]):
                quality[name] = int(fields[1].rstrip("."))
            # Drivers may publish a positive arbitrary scale instead of dBm.
            if re.fullmatch(r"-[0-9]{1,3}\.?", fields[2]):
                level = int(fields[2].rstrip("."))
                if -127 <= level < 0:
                    gauges[f"net_{_key(name)}_signal_dbm"] = level

        candidates = []
        for name in interfaces:
            if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", name):
                continue
            state = _text(network / name / "operstate")
            carrier = _text(network / name / "carrier")
            if carrier == "0" or state in ("down", "lowerlayerdown", "notpresent"):
                link = "down"
            elif state == "up" or carrier == "1":
                link = "up"
            else:
                link = "unknown"
            candidates.append((link != "up", link == "down",
                               f"net_{_key(name)}_signal_dbm" not in gauges, name, link))
        if not candidates:
            self._wifi_key = None
            return
        # Prefer a link with carrier. Keep the choice stable when signals fluctuate.
        _, _, _, name, link = min(candidates)
        if self._wifi_key != (name, link) or now >= self._wifi_due:
            self._wifi_key = (name, link)
            self._wifi_cache = {} if link == "down" else _wifi_details(name)
            self._wifi_due = now + 5
        gauges.update(wifi_interface=name, wifi_link=link)
        gauges.update(self._wifi_cache)
        prefix = "net_" + _key(name) + "_"
        for field in ("rx_kib_s", "tx_kib_s", "errors_interval", "drops_interval"):
            if prefix + field in gauges:
                gauges["wifi_" + field] = gauges[prefix + field]
        if gauges["wifi_link"] not in ("down", "disconnected"):
            if prefix + "signal_dbm" in gauges:
                gauges["wifi_signal_dbm"] = gauges[prefix + "signal_dbm"]
            if name in quality:
                gauges["wifi_quality_raw"] = quality[name]

    def _sensors(self, gauges: dict[str, Gauge]) -> None:
        model = _text(self.sys / "firmware/devicetree/base/model")
        if model and model.isprintable():
            gauges["board_model"] = model[:80]
        uptime = _text(self.proc / "uptime").partition(".")[0]
        if (seconds := _uint(uptime)) is not None:
            gauges["uptime_s"] = seconds
        thermal = self.sys / "class/thermal"
        cpu_temps = []
        for zone in sorted(thermal.glob("thermal_zone*")):
            label = _key(_text(zone / "type")) or _key(zone.name)
            raw = _text(zone / "temp")
            if re.fullmatch("-?[0-9]{1,6}", raw) and -40000 <= int(raw) <= 150000:
                temp = round(int(raw) / 1000, 1)
                gauges[f"thermal_{label}_c"] = temp
                if label.startswith("cpu"):
                    cpu_temps.append(temp)
        if cpu_temps:
            gauges["cpu_temp_c"] = max(cpu_temps)
        for device in thermal.glob("cooling_device*"):
            label = _key(_text(device / "type"))
            if label.startswith("cpufreq_cpu"):
                state = _uint(_text(device / "cur_state"))
                limit = _uint(_text(device / "max_state"))
                if state is not None and limit is not None and state <= limit:
                    gauges[f"{label}_cooling"] = f"{state}/{limit}"
        for policy in (self.sys / "devices/system/cpu/cpufreq").glob("policy*"):
            khz = _uint(_text(policy / "scaling_cur_freq"))
            if khz:
                gauges[f"cpu_{_key(policy.name)}_mhz"] = round(khz / 1000, 1)
