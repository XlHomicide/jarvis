#!/usr/bin/env python3
"""Report free disk space and CPU load with one-sentence operational advice."""

from __future__ import annotations

import argparse
import os
import shutil
from dataclasses import dataclass

DEFAULT_ADVICE = (
    "Disk space is critically low; recover space first by clearing regenerable user "
    "caches such as pip, npm, thumbnails, and shader caches, then re-check CPU I/O wait."
)


@dataclass(frozen=True)
class DiskReport:
    path: str
    total: int
    used: int
    free: int

    @property
    def percent_used(self) -> float:
        return (self.used / self.total * 100.0) if self.total else 0.0


@dataclass(frozen=True)
class LoadReport:
    one_minute: float
    five_minutes: float
    fifteen_minutes: float
    cpu_count: int

    @property
    def one_minute_per_cpu(self) -> float:
        return self.one_minute / self.cpu_count if self.cpu_count else 0.0


def format_bytes(value: int) -> str:
    """Return a compact binary-size string."""
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    amount = float(value)
    for unit in units:
        if amount < 1024.0 or unit == units[-1]:
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} {unit}"
        amount /= 1024.0
    return f"{amount:.1f} PiB"


def get_disk_report(path: str) -> DiskReport:
    usage = shutil.disk_usage(path)
    return DiskReport(path=path, total=usage.total, used=usage.used, free=usage.free)


def get_load_report() -> LoadReport:
    one, five, fifteen = os.getloadavg()
    return LoadReport(
        one_minute=one,
        five_minutes=five,
        fifteen_minutes=fifteen,
        cpu_count=os.cpu_count() or 1,
    )


def build_report(path: str, advice: str) -> str:
    disk = get_disk_report(path)
    load = get_load_report()
    return "\n".join(
        (
            "System resource report",
            f"Disk path: {disk.path}",
            f"Disk free: {format_bytes(disk.free)} of {format_bytes(disk.total)} "
            f"({disk.percent_used:.1f}% used)",
            f"CPU load average: {load.one_minute:.2f}, {load.five_minutes:.2f}, "
            f"{load.fifteen_minutes:.2f} on {load.cpu_count} cores "
            f"({load.one_minute_per_cpu:.2f} load/core, 1-minute)",
            f"Advice: {advice}",
        )
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Report free disk space, CPU load, and one-sentence advice."
    )
    parser.add_argument(
        "--path",
        default="/",
        help="Filesystem path to check for disk usage (default: /).",
    )
    parser.add_argument(
        "--advice",
        default=DEFAULT_ADVICE,
        help="One-sentence advice to print with the report.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    print(build_report(args.path, args.advice))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
