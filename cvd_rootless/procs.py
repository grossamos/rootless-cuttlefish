from __future__ import annotations

import contextlib
import os
import re
import shutil
import socket
import subprocess
import time
from typing import Callable, Iterable, Iterator, List, Optional, Set

from .config import Fatal


def proc_start(pid: int) -> Optional[str]:
    try:
        with open("/proc/%d/stat" % pid) as f:
            rest = f.read().rsplit(")", 1)[1].split()
    except (OSError, IndexError):
        return None
    return None if rest[0] in ("Z", "X") else rest[19]


def netns_of(pid: int) -> Optional[str]:
    try:
        return os.readlink("/proc/%d/ns/net" % pid)
    except OSError:
        return None


def iter_pids() -> Iterator[int]:
    return (int(n) for n in os.listdir("/proc") if n.isdigit())


def netns_members(ns: str, exclude: Iterable[int]) -> List[int]:
    skip = set(exclude)
    return [pid for pid in iter_pids() if pid not in skip and netns_of(pid) == ns]


def iface_exists(dev: str) -> bool:
    # /sys/class/net shows the netns sysfs was mounted in, so ask the kernel for the current one
    try:
        socket.if_nametoindex(dev)
    except OSError:
        return False
    return True


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise Fatal("required tool not found on PATH: %s" % name)
    return path


def wait_for(cond: Callable[[], object], timeout: float, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if cond():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def used_cids() -> Set[int]:
    # vsock CIDs are host-global, so look at every process, not just our sandbox.
    cids: Set[int] = set()
    for pid in iter_pids():
        with contextlib.suppress(OSError):
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                cids.update(int(c) for c in re.findall(rb"guest-cid=(\d+)", f.read()))
    return cids


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def run_tool(*argv: str, check: bool = True, stdin: Optional[str] = None) -> "subprocess.CompletedProcess[str]":
    try:
        p = subprocess.run(list(argv), input=stdin, capture_output=True, text=True)
    except FileNotFoundError:
        require_tool(argv[0])
        raise
    if check and p.returncode != 0:
        raise Fatal("%s failed: %s" % (" ".join(argv), (p.stderr or p.stdout).strip()))
    return p
