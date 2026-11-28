import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def command_output(command):
    try:
        return subprocess.check_output(command, text=True, stderr=subprocess.STDOUT).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def total_memory_bytes():
    if sys.platform == "darwin":
        value = command_output(["sysctl", "-n", "hw.memsize"])
        return int(value) if value.isdigit() else None
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("memory_load", ctypes.c_ulong),
                ("total_physical", ctypes.c_ulonglong),
                ("available_physical", ctypes.c_ulonglong),
                ("total_page_file", ctypes.c_ulonglong),
                ("available_page_file", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong),
                ("available_virtual", ctypes.c_ulonglong),
                ("available_extended_virtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.total_physical
        return None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def gpu_info():
    if sys.platform == "darwin":
        output = command_output(["system_profiler", "SPDisplaysDataType"])
        return [
            line.strip().removeprefix("Chipset Model:").strip()
            for line in output.splitlines()
            if "Chipset Model:" in line
        ]
    if shutil.which("nvidia-smi"):
        output = command_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader",
            ]
        )
        return [line.strip() for line in output.splitlines() if line.strip()]
    return []


def gib(value):
    return round(value / 1024**3, 2) if value is not None else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    report = {
        "platform": platform.platform(),
        "system": platform.system(),
        "machine": platform.machine(),
        "python": sys.version,
        "logical_cpu_count": os.cpu_count(),
        "memory_gib": gib(total_memory_bytes()),
        "disk_free_gib": gib(shutil.disk_usage(root).free),
        "gpus": gpu_info(),
        "available_commands": {
            name: bool(shutil.which(name))
            for name in ["git", "ffmpeg", "nvidia-smi", "uv"]
        },
        "note": "Hardware detection is not a throughput estimate. Run a real batch before choosing workers or predicting completion time.",
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
