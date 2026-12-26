"""Machine stats: CPU, RAM, network, disks and the heaviest processes."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field

import psutil

from .windows import read_disk_counters, read_processes

HISTORY = 60


@dataclass
class Disk:
    label: str
    percent: float
    free: int
    total: int


@dataclass
class SystemStats:
    cpu: float = 0.0
    ram_percent: float = 0.0
    ram_used: int = 0
    ram_total: int = 0
    down: float = 0.0
    up: float = 0.0
    cpu_history: list[float] = field(default_factory=list)
    ram_history: list[float] = field(default_factory=list)
    down_history: list[float] = field(default_factory=list)
    up_history: list[float] = field(default_factory=list)
    cores: list[float] = field(default_factory=list)  # percent per core
    disk_active: float | None = None  # percent of time the Windows drive was busy, None if unknown
    disk_read: float = 0.0            # bytes per second
    disk_write: float = 0.0
    disk_history: list[float] = field(default_factory=list)


@dataclass
class TopProcesses:
    cpu: list[tuple[str, float]] = field(default_factory=list)
    ram: list[tuple[str, int]] = field(default_factory=list)


def busiest_rate(old: dict, new: dict, seconds: float) -> tuple[float, float]:
    """(download, upload) rate of the busiest network adapter.

    Adapters are not added up: with a VPN or Hyper-V the same data passes through
    both the virtual and the physical adapter and would be counted twice.
    """
    down = up = 0.0
    for name, now in new.items():
        before = old.get(name)
        if before is None or "loopback" in name.lower():
            continue
        down = max(down, (now.bytes_recv - before.bytes_recv) / seconds)
        up = max(up, (now.bytes_sent - before.bytes_sent) / seconds)
    return down, up


def disk_activity(old: tuple, new: tuple) -> tuple[float, float, float]:
    """(active percent, read rate, write rate) between two `read_disk_counters` results."""
    read, written, idle, clock = (b - a for a, b in zip(old, new))
    if clock < 1_000_000:  # under 0.1 s is too short to measure
        return 0.0, 0.0, 0.0
    return min(100.0, max(0.0, 100 - 100 * idle / clock)), max(0, read) * 1e7 / clock, max(0, written) * 1e7 / clock


class SystemSampler:
    """The quick stats, sampled every second."""

    def __init__(self):
        self._net = psutil.net_io_counters(pernic=True)
        self._at = time.monotonic()
        self._hist = {k: deque(maxlen=HISTORY) for k in ("cpu", "ram", "down", "up", "disk")}
        self._disk = read_disk_counters()
        psutil.cpu_percent(percpu=True)  # the first call always returns 0

    def sample(self) -> SystemStats:
        now, net = time.monotonic(), psutil.net_io_counters(pernic=True)
        down, up = busiest_rate(self._net, net, max(now - self._at, 1e-3))
        self._net, self._at = net, now
        mem, cores = psutil.virtual_memory(), psutil.cpu_percent(percpu=True)
        cpu = sum(cores) / max(1, len(cores))
        before, self._disk = self._disk, read_disk_counters()
        active, read, write = disk_activity(before, self._disk) if before and self._disk else (None, 0.0, 0.0)
        for key, value in (("cpu", cpu), ("ram", mem.percent), ("down", down), ("up", up), ("disk", active or 0.0)):
            self._hist[key].append(value)
        return SystemStats(
            cpu=cpu, cores=cores, ram_percent=mem.percent, ram_used=mem.total - mem.available,
            ram_total=mem.total, down=down, up=up, disk_active=active, disk_read=read, disk_write=write,
            **{f"{k}_history": list(v) for k, v in self._hist.items()},
        )


def list_disks() -> list[Disk]:
    """Fixed disks in this machine (no network drives, optical drives or empty card readers)."""
    disks = []
    for part in psutil.disk_partitions(all=False):
        if "fixed" not in part.opts:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append(Disk(part.mountpoint.rstrip("\\"), usage.percent, usage.free, usage.total))
    return disks


class ProcessSampler:
    """Top processes, grouped by name."""

    def __init__(self):
        self._cores = psutil.cpu_count() or 1
        self._cpu: dict[tuple[int, int], float] = {}
        self._at = time.monotonic()

    def sample(self, count: int = 8) -> TopProcesses:
        now = time.monotonic()
        elapsed = max(now - self._at, 1e-3)
        seen: dict[tuple[int, int], float] = {}
        cpu: dict[str, float] = defaultdict(float)
        ram: dict[str, int] = defaultdict(int)
        for pid, created, name, seconds, private in read_processes():
            if pid == 0 or not name:
                continue
            name = name.removesuffix(".exe")
            ram[name] += private
            seen[pid, created] = seconds
            if (pid, created) in self._cpu:
                cpu[name] += (seconds - self._cpu[pid, created]) / elapsed / self._cores * 100
        self._cpu, self._at = seen, now
        return TopProcesses(
            cpu=sorted(cpu.items(), key=lambda x: -x[1])[:count],
            ram=sorted(ram.items(), key=lambda x: -x[1])[:count],
        )
