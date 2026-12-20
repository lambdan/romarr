"""Memory use as Linux reports it, for the log: romArr itself, the tools it runs, and the
container's cgroup (whose total includes the page cache, which the kernel gives back)."""

import os
from pathlib import Path

PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:.0f} MB"


def _rss(status: str) -> int | None:
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) * 1024
    return None


def _children() -> list[tuple[str, int]]:
    """(name, RSS) of the processes romArr started, eg chdman."""
    me = str(os.getpid())
    out = []
    for stat in PROC.glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)
            if fields[1].split()[1] != me:  # the parent pid
                continue
            name = fields[0].split("(", 1)[1]
            rss = _rss((stat.parent / "status").read_text())
        except (OSError, IndexError):
            continue
        if rss is not None:
            out.append((name, rss))
    return out


def _cgroup() -> str | None:
    try:
        total = int((CGROUP / "memory.current").read_text())
        stat = dict(
            (k, int(v))
            for k, v in (line.split() for line in (CGROUP / "memory.stat").read_text().splitlines())
        )
    except (OSError, ValueError):
        return None
    limit = (
        (CGROUP / "memory.max").read_text().strip() if (CGROUP / "memory.max").exists() else "max"
    )
    shown_limit = "no limit" if limit == "max" else f"limit {_mb(int(limit))}"
    return (
        f"container {_mb(total)} ({shown_limit}; programs {_mb(stat.get('anon', 0))},"
        f" file cache {_mb(stat.get('file', 0))})"
    )


def summary() -> str | None:
    """eg "romarr 310 MB, chdman 820 MB, container 9 GB (...)"; None where /proc is missing."""
    try:
        own = _rss((PROC / "self" / "status").read_text())
    except OSError:
        return None
    parts = [f"romarr {_mb(own or 0)}"]
    parts += [f"{name} {_mb(rss)}" for name, rss in _children()]
    if cgroup := _cgroup():
        parts.append(cgroup)
    return ", ".join(parts)
