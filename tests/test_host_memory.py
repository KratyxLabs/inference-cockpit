"""Tests for host_memory.snapshot(). Stdlib unittest, fake data only."""
import importlib
import json
import subprocess
import unittest
from unittest import mock

import host_memory


# --- Fake command output fixtures -----------------------------------------

VM_STAT_16K = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                              1048576.
Pages active:                           12582912.
Pages inactive:                           524288.
Pages speculative:                              0.
Pages wired down:                         4194304.
Pages purgeable:                           131072.
Pages stored in compressor:               262144.
Pages occupied by compressor:             262144.
"""

# Same free/inactive/compressor counts, but active+wired are huge: if the
# implementation double-counted active/wired pages, available would drift.
VM_STAT_16K_INFLATED = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                              1048576.
Pages active:                          99999999.
Pages inactive:                           524288.
Pages wired down:                      88888888.
Pages occupied by compressor:             262144.
"""

VM_STAT_4K = """Mach Virtual Memory Statistics: (page size of 4096 bytes)
Pages free:                                262144.
Pages active:                             1572864.
Pages inactive:                             131072.
Pages wired down:                          524288.
Pages occupied by compressor:               65536.
"""

MEMINFO = """MemTotal:       33554432 kB
MemFree:         2097152 kB
MemAvailable:   16777216 kB
Buffers:          524288 kB
Cached:         8388608 kB
SwapTotal:             0 kB
"""

MEMINFO_NO_AVAILABLE = """MemTotal:       33554432 kB
MemFree:         2097152 kB
Buffers:          524288 kB
"""

CPUINFO = """processor\t: 0
model name\t: AMD Ryzen 9 5950X 16-Core Processor
cpu MHz\t\t: 1600.000
"""


def make_fake_run(outputs, errors=None):
    """Return (fake_run, calls). fake_run dispatches on substring of the command."""
    errors = errors or {}
    calls = []

    def run(cmd, **kwargs):
        calls.append((tuple(cmd), kwargs))
        joined = " ".join(str(c) for c in cmd)
        for err_key, exc in errors.items():
            if err_key in joined:
                raise exc
        for out_key, text in outputs.items():
            if out_key in joined:
                return subprocess.CompletedProcess(cmd, 0, stdout=text, stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not found")

    return run, calls


class HostMemoryTests(unittest.TestCase):
    def _patch(self, platform, run=None, files=None):
        """Patch platform, subprocess.run and file reads for one test."""
        files = files or {}
        patches = [
            mock.patch.object(host_memory, "_platform_name", lambda: platform),
            mock.patch.object(host_memory, "_read_text",
                              lambda path: files.get(path)),
        ]
        if run is not None:
            patches.append(mock.patch.object(host_memory.subprocess, "run", run))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # --- Darwin ------------------------------------------------------------

    def test_darwin_snapshot_exact_values(self):
        run, _ = make_fake_run({
            "machdep.cpu.brand_string": "Apple M2 Pro\n",
            "hw.memsize": "68719476736\n",  # 64 GiB
            "vm_stat": VM_STAT_16K,
            "nvidia-smi": "",
        }, errors={"nvidia-smi": FileNotFoundError(2, "No such file")})
        self._patch("darwin", run=run)
        snap = host_memory.snapshot()
        # available = (free + inactive) * 16384 bytes
        # = (1048576 + 524288) * 16384 = 24 GiB
        self.assertEqual(snap, {
            "platform": "darwin",
            "cpu": "Apple M2 Pro",
            "gpu": None,
            "total_gb": 64.0,
            "used_gb": 40.0,
            "free_gb": 16.0,
            "available_gb": 24.0,
            "scope": "dashboard host",
        })
        json.dumps(snap)  # must be JSON-safe

    def test_darwin_does_not_double_count_active_or_wired(self):
        run, _ = make_fake_run({
            "machdep.cpu.brand_string": "Apple M1\n",
            "hw.memsize": "68719476736\n",
            "vm_stat": VM_STAT_16K_INFLATED,
        }, errors={"nvidia-smi": FileNotFoundError(2, "x")})
        self._patch("darwin", run=run)
        snap = host_memory.snapshot()
        # Active/wired inflation must not change the estimate.
        self.assertEqual(snap["available_gb"], 24.0)
        self.assertEqual(snap["free_gb"], 16.0)
        self.assertEqual(snap["used_gb"], 40.0)

    def test_darwin_page_size_parsed_from_header(self):
        run, _ = make_fake_run({
            "machdep.cpu.brand_string": "Intel Core i9\n",
            "hw.memsize": "8589934592\n",  # 8 GiB
            "vm_stat": VM_STAT_4K,
        }, errors={"nvidia-smi": FileNotFoundError(2, "x")})
        self._patch("darwin", run=run)
        snap = host_memory.snapshot()
        # (262144 + 131072) * 4096 = 1.5 GiB available
        self.assertEqual(snap["available_gb"], 1.5)
        self.assertEqual(snap["free_gb"], 1.0)
        self.assertEqual(snap["total_gb"], 8.0)
        self.assertEqual(snap["used_gb"], 6.5)

    def test_darwin_nvidia_gpu_name(self):
        run, calls = make_fake_run({
            "machdep.cpu.brand_string": "Apple M2\n",
            "hw.memsize": "68719476736\n",
            "vm_stat": VM_STAT_16K,
            "nvidia-smi": "NVIDIA GeForce RTX 4090\n",
        })
        self._patch("darwin", run=run)
        snap = host_memory.snapshot()
        self.assertEqual(snap["gpu"], "NVIDIA GeForce RTX 4090")
        smi_calls = [c for c in calls if "nvidia-smi" in " ".join(c[0])]
        self.assertTrue(smi_calls)
        self.assertTrue(all(c[1].get("timeout") for c in smi_calls),
                        "nvidia-smi must be invoked with a timeout")

    # --- Linux ---------------------------------------------------------------

    def test_linux_snapshot_exact_values(self):
        self._patch("linux", files={"/proc/meminfo": MEMINFO,
                                    "/proc/cpuinfo": CPUINFO})
        snap = host_memory.snapshot()
        self.assertEqual(snap, {
            "platform": "linux",
            "cpu": "AMD Ryzen 9 5950X 16-Core Processor",
            "gpu": None,
            "total_gb": 32.0,
            "used_gb": 16.0,   # total - available, per contract
            "free_gb": 2.0,    # literal MemFree, not MemAvailable
            "available_gb": 16.0,
            "scope": "dashboard host",
        })

    def test_linux_missing_memavailable_is_safe(self):
        self._patch("linux", files={"/proc/meminfo": MEMINFO_NO_AVAILABLE,
                                    "/proc/cpuinfo": CPUINFO})
        snap = host_memory.snapshot()
        self.assertEqual(snap["total_gb"], 32.0)
        self.assertEqual(snap["free_gb"], 2.0)
        self.assertIsNone(snap["available_gb"])
        self.assertIsNone(snap["used_gb"])

    # --- Failure safety / portability ----------------------------------------

    def test_total_failure_returns_nones_not_invented_values(self):
        err = FileNotFoundError(2, "No such file")
        run, _ = make_fake_run({}, errors={
            "sysctl": err, "vm_stat": err, "nvidia-smi": err,
        })
        self._patch("darwin", run=run)
        snap = host_memory.snapshot()
        self.assertEqual(snap["platform"], "darwin")
        self.assertEqual(snap["scope"], "dashboard host")
        for key in ("cpu", "gpu", "total_gb", "used_gb", "free_gb", "available_gb"):
            self.assertIsNone(snap[key], key)
        json.dumps(snap)

    def test_timeout_is_not_fatal(self):
        run, _ = make_fake_run({
            "machdep.cpu.brand_string": "Apple M2\n",
            "hw.memsize": "68719476736\n",
        }, errors={
            "vm_stat": subprocess.TimeoutExpired(cmd="vm_stat", timeout=2),
            "nvidia-smi": subprocess.TimeoutExpired(cmd="nvidia-smi", timeout=2),
        })
        self._patch("darwin", run=run)
        snap = host_memory.snapshot()
        self.assertEqual(snap["total_gb"], 64.0)
        self.assertIsNone(snap["available_gb"])
        self.assertIsNone(snap["used_gb"])

    def test_unknown_platform_uses_processor_fallback(self):
        fake_platform = mock.Mock()
        fake_platform.system.return_value = "Windows"
        fake_platform.processor.return_value = "Intel64 Family 6 Model 158"
        with mock.patch.object(host_memory, "_platform_module", fake_platform):
            snap = host_memory.snapshot()
        self.assertEqual(snap["platform"], "windows")
        self.assertEqual(snap["cpu"], "Intel64 Family 6 Model 158")
        for key in ("total_gb", "used_gb", "free_gb", "available_gb"):
            self.assertIsNone(snap[key])

    def test_import_has_no_side_effects(self):
        def boom(*args, **kwargs):
            raise AssertionError("subprocess used at import time")
        with mock.patch.object(host_memory.subprocess, "run", boom):
            importlib.reload(host_memory)
        self.assertTrue(callable(host_memory.snapshot))


if __name__ == "__main__":
    unittest.main()
