from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys

from .config import FAKE_GROUPS, Config, Instance, say
from .execproxy import serve_exec
from .procs import netns_members, netns_of, proc_start, run_tool, wait_for

# The launcher gates qemu_cli on cuttlefish-common's capability_query.py; this stands in for it.
CAPABILITY_QUERY = """#!%s
import sys
CAPS = {"capability_check", "qemu_cli", "vsock"}
if len(sys.argv) == 1:
    print("\\n".join(sorted(CAPS)))
else:
    sys.exit(len(set(sys.argv[1:]) - CAPS))
"""


def _setup_network(cfg: Config) -> None:
    run_tool("ip", "link", "set", "lo", "up")
    for name, addr in (("cvd-ebr", "192.168.98.1/24"), ("cvd-wbr", "192.168.96.1/24")):
        run_tool("ip", "link", "add", name, "type", "bridge")
        run_tool("ip", "link", "set", "dev", name, "type", "bridge", "forward_delay", "0", "stp_state", "0")
        run_tool("ip", "addr", "add", addr, "broadcast", "+", "dev", name)
        run_tool("ip", "link", "set", "dev", name, "up")
    with open("/proc/sys/net/ipv4/ip_forward", "w") as f:
        f.write("1")
    if shutil.which("nft"):
        p = run_tool("nft", "-f", "-", check=False, stdin=(
            "add table ip cvdnat\n"
            "add chain ip cvdnat post { type nat hook postrouting priority 100 ; }\n"
            'add rule ip cvdnat post oifname "tap0" masquerade\n'))
        if p.returncode != 0:
            say("warning: nft masquerade setup failed: %s" % p.stderr.strip())
    if shutil.which("dnsmasq"):
        for iface, addr, dhcp in (("cvd-ebr", "192.168.98.1", "192.168.98.10,192.168.98.200"),
                                  ("cvd-wbr", "192.168.96.1", "192.168.96.10,192.168.96.200")):
            # -d: setgroups is denied in this userns, so dnsmasq cannot drop privileges
            subprocess.Popen(
                ["dnsmasq", "-d", "--port=0", "--strict-order", "--except-interface=lo", "--interface=" + iface,
                 "--listen-address=" + addr, "--bind-interfaces", "--dhcp-range=" + dhcp,
                 "--dhcp-option=option:dns-server,8.8.8.8", "--conf-file=",
                 "--pid-file=%s/dnsmasq-%s.pid" % (cfg.run, iface),
                 "--dhcp-leasefile=%s/dnsmasq-%s.leases" % (cfg.run, iface), "--dhcp-no-override"],
                stdin=subprocess.DEVNULL, stdout=open("%s/dnsmasq-%s.log" % (cfg.logs, iface), "wb"),
                stderr=subprocess.STDOUT)


def _setup_mounts(cfg: Config) -> None:
    state_etc = os.path.join(cfg.state, "etc")
    os.makedirs(state_etc, exist_ok=True)
    # Map kvm/cvdnetwork/render to gid 0 (our only mapped gid) so cvd's InGroup() passes and
    # chown(..., "cvdnetwork") is a no-op; /dev/kvm still works through the kept real group.
    with open("/etc/group") as f:
        groups = [ln for ln in f.read().splitlines() if ln.split(":")[0] not in FAKE_GROUPS]
    groups += ["%s:x:0:root" % g for g in FAKE_GROUPS]
    with open("/etc/passwd") as f:
        passwd = []
        for ln in f.read().splitlines():
            parts = ln.split(":")
            if parts[0] == "root" and len(parts) >= 6:
                parts[5] = os.environ.get("HOME", parts[5])
            passwd.append(":".join(parts))
    for name, lines in (("group", groups), ("passwd", passwd)):
        path = os.path.join(state_etc, name)
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        run_tool("mount", "--bind", path, "/etc/" + name)
    resolv = os.path.realpath("/etc/resolv.conf")
    run_tool("mount", "-t", "tmpfs", "-o", "mode=755", "tmpfs", "/run")
    os.makedirs("/run/cuttlefish", exist_ok=True)
    os.makedirs("/run/lock", exist_ok=True)
    if resolv.startswith("/run/"):
        os.makedirs(os.path.dirname(resolv), exist_ok=True)
        with open(resolv, "w") as f:
            f.write("nameserver 10.0.2.3\n")
    run_tool("mount", "--bind", os.path.join(cfg.state, "tmp"), "/tmp")
    run_tool("mount", "--bind", os.path.join(cfg.state, "vartmp"), "/var/tmp")
    overlay = os.path.join(cfg.state, "overlay-usr-lib")
    query = os.path.join(overlay, "cuttlefish-common/bin/capability_query.py")
    os.makedirs(os.path.dirname(query), exist_ok=True)
    with open(query, "w") as f:
        f.write(CAPABILITY_QUERY % sys.executable)
    os.chmod(query, 0o755)
    run_tool("mount", "-t", "overlay", "overlay", "-o", "lowerdir=%s:/usr/lib" % overlay, "/usr/lib")


def run_holder(cfg: Config) -> None:
    os.makedirs(cfg.run, exist_ok=True)
    _setup_network(cfg)
    _setup_mounts(cfg)

    def has_tap0() -> bool:
        with open("/proc/net/dev") as f:
            return "tap0:" in f.read()

    if not wait_for(has_tap0, 20):
        say("warning: slirp4netns never attached tap0 (no outbound network)")
    with open(os.path.join(cfg.run, "holder.id"), "w") as f:
        f.write("%d %s\n" % (os.getpid(), proc_start(os.getpid())))
    open(os.path.join(cfg.run, "ready"), "w").close()
    serve_exec(os.path.join(cfg.run, "exec.sock"))


def setup_instance_net(inst: Instance) -> None:
    def exists(dev: str) -> bool:
        with open("/proc/net/dev") as f:
            return any(ln.split(":")[0].strip() == dev for ln in f if ":" in ln)

    def tap(dev: str, master: str = "", addr: str = "") -> None:
        if not exists(dev):
            run_tool("ip", "tuntap", "add", "dev", dev, "mode", "tap", "vnet_hdr")
        run_tool("ip", "link", "set", "dev", dev, "up")
        if master:
            run_tool("ip", "link", "set", dev, "master", master)
        if addr and addr.split("/")[0] + "/" not in run_tool("ip", "-4", "-o", "addr", "show", "dev", dev).stdout:
            run_tool("ip", "addr", "add", addr, "broadcast", "+", "dev", dev)

    gw = inst.gateway
    tap("cvd-etap-" + inst.tag, master="cvd-ebr")
    tap("cvd-wtap-" + inst.tag, master="cvd-wbr")
    tap("cvd-mtap-" + inst.tag, addr="192.168.97.%d/30" % gw)
    tap("cvd-wifiap-" + inst.tag, addr="192.168.94.%d/30" % gw)


def reap_sandbox(holder: int) -> int:
    ns = netns_of(holder)
    if ns is None:
        return 0
    skip = (os.getpid(), holder)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in netns_members(ns, skip):
            with contextlib.suppress(OSError):
                os.kill(pid, sig)
        wait_for(lambda: not netns_members(ns, skip), 3)
    return min(len(netns_members(ns, skip)), 100)
