from __future__ import annotations

import contextlib
import os
import re
import socket
import subprocess
import time
from typing import Callable, Iterable, List, Optional

from .config import Fatal, Instance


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


def netns_members(ns: str, exclude: Iterable[int]) -> List[int]:
    skip = set(exclude)
    return [int(n) for n in os.listdir("/proc")
            if n.isdigit() and int(n) not in skip and netns_of(int(n)) == ns]


def wait_for(cond: Callable[[], object], timeout: float, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if cond():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def cid_in_use(inst: Instance) -> bool:
    # vsock CIDs are host-global, so look at every process, not just our sandbox.
    pat = re.compile(rb"guest-cid=%d(\x00|,|$)" % inst.cid)
    for name in os.listdir("/proc"):
        if name.isdigit():
            with contextlib.suppress(OSError):
                with open("/proc/%s/cmdline" % name, "rb") as f:
                    if pat.search(f.read()):
                        return True
    return False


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
        raise Fatal("required tool not found on PATH: %s" % argv[0])
    if check and p.returncode != 0:
        raise Fatal("%s failed: %s" % (" ".join(argv), (p.stderr or p.stdout).strip()))
    return p
