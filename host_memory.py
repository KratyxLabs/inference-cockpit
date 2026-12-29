"""Dashboard host memory snapshot.

snapshot() returns a JSON-safe dict describing the machine running the
dashboard: platform, CPU model, optional NVIDIA GPU name, and memory in
binary GiB (total / used / free / available). Values are None when they
cannot be determined safely — nothing is ever invented.

Darwin: vm_stat page size is parsed from the header; available is
estimated as (free + inactive) pages, avoiding double
counting of active/wired pages. Linux: MemAvailable from /proc/meminfo.
Free is always the literal free count, never the available estimate.

Stdlib only, no import side effects.
"""

import platform as _platform_module
import subprocess

SCOPE = "dashboard host"
_GIB = 1024.0 ** 3
_CMD_TIMEOUT = 2.0


def _platform_name():
    try:
        return _platform_module.system().lower()
    except Exception:
        return None


def _run(cmd, timeout=_CMD_TIMEOUT):
    """Run a read-only command; return stdout or None on any failure."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    return proc.stdout


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _first_int(text):
    """Leading integer of a string, or None."""
    if not text:
        return None
    digits = ""
    for ch in text:
        if ch.isdigit():
            digits += ch
        elif digits:
            break
    return int(digits) if digits else None


def _cpu_model(plat):
    if plat == "darwin":
        out = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        return out.strip() if out and out.strip() else None
    if plat == "linux":
        text = _read_text("/proc/cpuinfo")
        if text:
            for line in text.splitlines():
                if line.lower().startswith("model name"):
                    model = line.partition(":")[2].strip()
                    if model:
                        return model
        return None
    try:
        proc = (_platform_module.processor() or "").strip()
    except Exception:
        proc = ""
    return proc or None


def _gpu_name():
    """NVIDIA GPU name via nvidia-smi (bounded by timeout), else None."""
    out = _run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
    if not out:
        return None
    for line in out.splitlines():
        name = line.strip()
        if name:
            return name
    return None


def _darwin_memory():
    """Return (total_bytes, free_bytes, available_bytes), each possibly None.

    Available estimate: free + inactive pages,
    clamped at zero. Active/wired pages are deliberately excluded so
    reclaimable memory is not double counted.
    """
    total = None
    out = _run(["sysctl", "-n", "hw.memsize"])
    if out:
        value = _first_int(out)
        if value is not None:
            total = value

    free = available = None
    stats = _parse_vm_stat(_run(["vm_stat"]))
    if stats and stats.get("page_size"):
        page_size = stats["page_size"]
        if "free" in stats:
            free = stats["free"] * page_size
        if "free" in stats and "inactive" in stats:
            pages = stats["free"] + stats["inactive"]
            available = max(0, pages) * page_size
    return total, free, available


def _parse_vm_stat(text):
    """Parse vm_stat output into {page_size, free, inactive, compressor} pages."""
    if not text:
        return None
    result = {}
    needles = {
        "free": "pages free",
        "inactive": "pages inactive",
        "compressor": "pages occupied by compressor",
    }
    for line in text.splitlines():
        low = line.lower()
        if "page size of" in low and "page_size" not in result:
            value = _first_int(low.split("page size of", 1)[1])
            if value:
                result["page_size"] = value
            continue
        for field, needle in needles.items():
            if low.startswith(needle):
                value = _first_int(line.partition(":")[2])
                if value is not None:
                    result[field] = value
    return result or None


def _linux_memory():
    """Return (total_bytes, free_bytes, available_bytes) from /proc/meminfo."""
    text = _read_text("/proc/meminfo")
    if not text:
        return None, None, None
    wanted = {"MemTotal": "total", "MemFree": "free", "MemAvailable": "available"}
    values = {"total": None, "free": None, "available": None}
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        if not sep:
            continue
        field = wanted.get(key.strip())
        if field is None:
            continue
        kb = _first_int(rest)
        if kb is not None:
            values[field] = kb * 1024
    return values["total"], values["free"], values["available"]


def _gib(bytes_value):
    if bytes_value is None:
        return None
    return round(bytes_value / _GIB, 2)


def snapshot():
    """Return a JSON-safe dict describing this dashboard host. Never raises."""
    plat = _platform_name()
    total = free = available = None
    cpu = gpu = None
    try:
        cpu = _cpu_model(plat)
        gpu = _gpu_name()
        if plat == "darwin":
            total, free, available = _darwin_memory()
        elif plat == "linux":
            total, free, available = _linux_memory()
    except Exception:
        # Safe failure: report what we have, invent nothing.
        pass

    if total is not None and (total <= 0 or (available is not None and available > total)):
        available = None
    used = None
    if total is not None and available is not None:
        used = total - available

    return {
        "platform": plat,
        "cpu": cpu,
        "gpu": gpu,
        "total_gb": _gib(total),
        "used_gb": _gib(used),
        "free_gb": _gib(free),
        "available_gb": _gib(available),
        "scope": SCOPE,
    }
