"""Synthetic procfs/sysfs and systemd observations. No real station needed."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meshtop.host import Host


class HostTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.host = Host(self.root)

    def write(self, target, data):
        path = self.root / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="ascii")

    def test_missing_sources_and_malformed_values(self):
        self.write("proc/stat", "cpu ? ? ? ? ?\n")
        self.write("proc/meminfo", "MemAvailable: error\nSwapFree: 42 kB\n")
        self.write("proc/pressure/memory", "some avg10=999.0 avg60=0\n")
        self.write("sys/class/thermal/thermal_zone1/type", "cpub_thermal_zone")
        self.write("sys/class/thermal/thermal_zone1/temp", "-273000")
        with patch("meshtop.host.subprocess.run") as run:
            metrics = self.host.read()
        run.assert_not_called()
        for missing in ("cpu_temp_c", "cpu_busy_pct", "mem_available_mib",
                        "swap_used_mib", "memory_psi_some_10s_pct"):
            self.assertNotIn(missing, metrics)
        self.assertGreaterEqual(metrics["disk_free_mib"], 0)

    def test_board_sensors(self):
        self.write("proc/uptime", "1234.01 12.0\n")
        self.write("proc/meminfo", "MemAvailable: 1024 kB\nMemTotal: 4096 kB\n"
                   "SwapTotal: 2048 kB\nSwapFree: 512 kB\n")
        self.write("proc/pressure/memory", "some avg10=1.23 avg60=0.12 total=2000\n")
        self.write("proc/net/wireless", "wlan0: 0000 62. -52. -256\nwlan1: 0000 43 90 0\n")
        self.write("sys/firmware/devicetree/base/model", "Radxa Cubie A7Z\0")
        for index, label in enumerate(("cpul_thermal_zone", "cpub_thermal_zone", "gpu")):
            self.write(f"sys/class/thermal/thermal_zone{index}/type", label)
            self.write(f"sys/class/thermal/thermal_zone{index}/temp", str(45000 + index * 1000))
        self.write("sys/class/thermal/cooling_device0/type", "cpufreq-cpu0")
        self.write("sys/class/thermal/cooling_device0/max_state", "4")
        self.write("sys/class/thermal/cooling_device0/cur_state", "2")
        self.write("sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq", "1512000")
        with patch("meshtop.host._wifi_command", return_value=""):
            metrics = self.host.read()
        self.assertEqual(metrics["board_model"], "Radxa Cubie A7Z")
        self.assertEqual(metrics["uptime_s"], 1234)
        self.assertEqual(metrics["mem_available_mib"], 1.0)
        self.assertEqual(metrics["mem_total_mib"], 4.0)
        self.assertEqual(metrics["swap_used_mib"], 1.5)
        self.assertEqual(metrics["memory_psi_some_10s_pct"], 1.23)
        self.assertEqual(metrics["net_wlan0_signal_dbm"], -52)
        self.assertEqual(metrics["wifi_interface"], "wlan0")
        self.assertEqual(metrics["wifi_quality_raw"], 62)
        self.assertEqual(metrics["wifi_signal_dbm"], -52)
        self.assertEqual(metrics["wifi_link"], "unknown")
        self.assertNotIn("net_wlan1_signal_dbm", metrics)
        self.assertEqual(metrics["cpu_temp_c"], 46.0)
        self.assertEqual(metrics["thermal_gpu_c"], 47.0)
        self.assertEqual(metrics["cpufreq_cpu0_cooling"], "2/4")
        self.assertEqual(metrics["cpu_policy0_mhz"], 1512)

    def test_wifi_iw_association_and_disconnect(self):
        self.write("sys/class/net/wlan0/wireless/status", "0")
        self.write("sys/class/net/wlan0/operstate", "down")
        self.write("sys/class/net/wlan1/phy80211/index", "1")
        self.write("sys/class/net/wlan1/operstate", "up")
        self.write("proc/net/dev", "wlan1: 1024 1 1 0 0 0 0 0 2048 3 2 1\n")
        iw = ("Connected to 00:00:00:00:00:01 (on wlan1)\n"
              "\tSSID: Test: network\n\tfreq: 2412\n\tsignal: -63 dBm\n"
              "\trx bitrate: 72.2 MBit/s MCS 7\n\ttx bitrate: 48 MBit/s\n")
        with patch("meshtop.host.time.monotonic", side_effect=(0, 2, 4)), \
             patch("meshtop.host._wifi_command", return_value=iw) as command:
            first = self.host.read()
            self.assertEqual(first["wifi_interface"], "wlan1")
            self.assertEqual(first["wifi_link"], "associated")
            self.assertEqual(first["wifi_ssid"], "Test: network")
            self.assertEqual(first["wifi_signal_dbm"], -63)
            self.assertEqual(first["wifi_frequency_mhz"], 2412)
            self.assertEqual(first["wifi_rx_mbps"], 72.2)
            self.assertEqual(first["wifi_tx_mbps"], 48)
            self.assertNotIn("wifi_drops_interval", first)
            self.assertNotIn("00:00:00:00:00:01", str(first))
            self.write("proc/net/dev", "wlan1: 5120 4 4 5 0 0 0 0 4096 8 3 2\n")
            second = self.host.read()
            self.assertEqual(second["wifi_rx_kib_s"], 2)
            self.assertEqual(second["wifi_tx_kib_s"], 1)
            self.assertEqual(second["wifi_errors_interval"], 4)
            self.assertEqual(second["wifi_drops_interval"], 6)
            self.write("sys/class/net/wlan1/carrier", "0")
            self.write("proc/net/wireless", "wlan1: 0000 40. -52. -256\n")
            third = self.host.read()
            self.assertEqual(third["wifi_link"], "down")
            self.assertNotIn("wifi_ssid", third)
            self.assertNotIn("wifi_signal_dbm", third)
            command.assert_called_once_with("iw", "dev", "wlan1", "link")

    def test_wifi_networkmanager_fallback_and_bad_association_data(self):
        self.write("proc/net/wireless", "wlan0: 0000 31. 88. -256\n")
        self.write("sys/class/net/wlan0/operstate", "up")
        uuid = "00000000-0000-0000-0000-000000000000"
        with patch("meshtop.host.time.monotonic", side_effect=(0, 6, 12)), \
             patch("meshtop.host._wifi_command", side_effect=[
                 "", uuid + "\n", "Lab: 2.4\n",
                 "Connected to ap\n\tSSID: bad\x1b[4m\n\tsignal: -999 dBm\n",
                 "Not connected.\n",
             ]) as command:
            first = self.host.read()
            self.assertEqual(first["wifi_ssid"], "Lab: 2.4")
            self.assertEqual(first["wifi_link"], "up")
            self.assertNotIn("wifi_signal_dbm", first)
            command.assert_called_with("nmcli", "-e", "no", "-g", "802-11-wireless.ssid",
                                       "connection", "show", "uuid", uuid)
            second = self.host.read()
            self.assertNotIn("wifi_ssid", second)
            self.assertNotIn("wifi_signal_dbm", second)
            third = self.host.read()
            self.assertEqual(third["wifi_link"], "disconnected")
            self.assertNotIn("wifi_quality_raw", third)

    def test_wifi_query_timeout(self):
        self.write("proc/net/wireless", "wlan0: 0000 31. -65. -256\n")
        with patch("meshtop.host.shutil.which", return_value="/usr/sbin/iw"), \
             patch("meshtop.host.subprocess.run", side_effect=subprocess.TimeoutExpired("iw", 1)):
            metrics = self.host.read()
            self.assertEqual(metrics["wifi_signal_dbm"], -65)
            self.assertNotIn("wifi_ssid", metrics)

    def test_counter_deltas_reset_and_missing_sample(self):
        def write_sample(n):
            self.write("proc/stat", f"cpu {n} 0 0 {n * 2} {n} 0 0 0 {n} 0\n"
                       f"cpu0 {n} 0 0 {n} 0 0 0 0\n")
            self.write("proc/net/dev", f" wlan0: {n * 1024} 1 0 0 0 0 0 0 {n * 2048} 1 {n} 0\n")
            self.write("proc/vmstat", f"pswpin {n * 2}\npswpout {n * 3}\n")
            self.write("proc/diskstats", f"179 0 mmcblk0 0 0 {n * 4} 0 0 0 {n * 8} 0 0 {n} 0\n")

        with patch("meshtop.host.time.monotonic", side_effect=(0, 2, 4, 6, 8)):
            write_sample(1)
            self.assertNotIn("cpu_busy_pct", self.host.read())
            write_sample(3)
            metrics = self.host.read()
            self.assertEqual(metrics["cpu_busy_pct"], 25)
            self.assertEqual(metrics["cpu_iowait_pct"], 25)
            self.assertEqual(metrics["cpu0_busy_pct"], 50)
            self.assertEqual(metrics["net_wlan0_rx_kib_s"], 1)
            self.assertEqual(metrics["net_wlan0_tx_kib_s"], 2)
            self.assertEqual(metrics["net_wlan0_errors_interval"], 2)
            self.assertEqual(metrics["swap_in_pages_s"], 2)
            self.assertEqual(metrics["swap_out_pages_s"], 3)
            self.assertEqual(metrics["disk_mmcblk0_read_kib_s"], 2)
            self.assertEqual(metrics["disk_mmcblk0_write_kib_s"], 4)
            write_sample(1)
            self.assertNotIn("cpu_busy_pct", self.host.read())
            self.write("proc/stat", "")
            self.host.read()
            write_sample(4)
            self.assertNotIn("cpu_busy_pct", self.host.read())

    def test_systemd_status_cache_and_timeout(self):
        (self.root / "run/systemd/system").mkdir(parents=True)
        status = ("Id=openhop-repeater.service\nLoadState=loaded\nActiveState=active\n"
                  "NRestarts=3\nMemoryCurrent=2097152\nCPUUsageNSec=1000000000\n"
                  "ActiveEnterTimestampMonotonic=1000000\n\n"
                  "Id=mesh-edge.service\nLoadState=not-found\nActiveState=inactive\n")
        result = subprocess.CompletedProcess([], 1, stdout=status)
        with patch("meshtop.host.subprocess.run", side_effect=[
                result, OSError(), subprocess.TimeoutExpired("systemctl", 1), OSError()
        ]) as run, patch("meshtop.host.time.monotonic", return_value=121) as clock:
            metrics = self.host.read()
            self.assertEqual(metrics["service_openhop_repeater"],
                             "active / 3 restarts / 2.0 MiB / 1.0 CPU s / up 2m")
            self.assertEqual(metrics["service_mesh_edge"], "not installed")
            self.assertNotIn("service_g3_llm", metrics)
            self.host.read()
            self.assertEqual(run.call_count, 2)
            self.assertIn("--user", run.call_args.args[0])
            clock.return_value = 135
            self.assertNotIn("service_openhop_repeater", self.host.read())
