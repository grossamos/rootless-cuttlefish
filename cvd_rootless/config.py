from __future__ import annotations

import contextlib
import dataclasses
import os
import sys
from typing import Dict, Optional

SELF = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "cvd-rootless")
ADB_BASE_PORT = 6520
MAX_INSTANCE = 63  # the per-instance /30 tap networks (gateway 4N-3) only fit in 192.168.9x.0/24 up to N=63
SANDBOX_GATEWAY_BASE = 4
FAKE_GROUPS = ("kvm", "cvdnetwork", "render")


class Fatal(Exception):
    pass


def say(msg: str) -> None:
    print("cvd-rootless: %s" % msg, file=sys.stderr)


def _env_int(env: Dict[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        raise Fatal("%s must be an integer, got %r" % (name, raw))


def host_uid() -> int:
    # Inside a fake-root user namespace os.getuid() is 0.
    uid = os.getuid()
    with contextlib.suppress(OSError, ValueError):
        with open("/proc/self/uid_map") as f:
            for line in f:
                inside, outside, count = (int(x) for x in line.split())
                if inside <= uid < inside + count:
                    return outside + uid - inside
    return uid


@dataclasses.dataclass(frozen=True)
class Config:
    cfbase: str
    qemu_libs: str
    state: str
    base_instance: int
    cpus: int
    memory_mb: int
    port_offset: int
    defaults: bool

    @classmethod
    def from_env(cls, env: Optional[Dict[str, str]] = None) -> "Config":
        env = dict(os.environ if env is None else env)
        state = env.get("CVD_ROOTLESS_HOME")
        if not state:
            base = env.get("XDG_STATE_HOME") or (
                os.path.join(env["HOME"], ".local", "state") if env.get("HOME") else ""
            )
            if not base:
                raise Fatal("HOME is not set; set CVD_ROOTLESS_HOME to the sandbox state directory")
            state = os.path.join(base, "cvd-rootless")
        uid = host_uid()
        return cls(
            cfbase=env.get("CVD_ROOTLESS_CFBASE", ""),
            qemu_libs=env.get("CVD_ROOTLESS_QEMU_LIBS", ""),
            state=os.path.abspath(state),
            base_instance=_env_int(env, "CVD_ROOTLESS_BASE_INSTANCE", (29 + uid % 1000) % MAX_INSTANCE + 1),
            cpus=_env_int(env, "CVD_ROOTLESS_CPUS", 4),
            memory_mb=_env_int(env, "CVD_ROOTLESS_MEMORY_MB", 4096),
            port_offset=_env_int(env, "CVD_ROOTLESS_HOST_PORT_OFFSET", 10000),
            defaults=env.get("CVD_ROOTLESS_NO_DEFAULTS", "0") != "1",
        )

    @property
    def run(self) -> str:
        return os.path.join(self.state, "run")

    @property
    def logs(self) -> str:
        return os.path.join(self.state, "logs")

    @property
    def exec_sock(self) -> str:
        return os.path.join(self.run, "exec.sock")

    @property
    def slirp_sock(self) -> str:
        return os.path.join(self.run, "slirp.sock")

    @property
    def tmp(self) -> str:
        return os.path.join(self.state, "tmp")

    @property
    def vartmp(self) -> str:
        return os.path.join(self.state, "vartmp")

    @property
    def etc(self) -> str:
        return os.path.join(self.state, "etc")

    @property
    def lock(self) -> str:
        return os.path.join(self.state, "lock")

    @property
    def cfbin(self) -> str:
        return os.path.join(self.cfbase, "usr/lib/cuttlefish-common/bin")

    @property
    def cvd(self) -> str:
        return os.path.join(self.cfbin, "cvd")


@dataclasses.dataclass(frozen=True)
class Instance:
    num: int

    @property
    def cid(self) -> int:
        return self.num + 2

    @property
    def adb_port(self) -> int:
        return ADB_BASE_PORT + self.num - 1

    def host_port(self, offset: int) -> int:
        return self.adb_port + offset

    @property
    def tag(self) -> str:
        return "%02d" % self.num

    @property
    def gateway(self) -> int:
        # last octet of the host side of the per-instance /30 tap networks
        return SANDBOX_GATEWAY_BASE * self.num - 3
