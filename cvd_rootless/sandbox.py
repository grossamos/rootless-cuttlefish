from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Sequence, Set

from .args import instance_names
from .config import SELF, Config, Fatal, Instance, say
from .execproxy import Unreachable, sandbox_run
from .procs import netns_of, port_busy, proc_start, require_tool, run_tool, wait_for


def slirp_call(sock_path: str, req: dict) -> dict:
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(sock_path)
        s.sendall(json.dumps(req).encode())
        buf = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                raise Fatal("slirp4netns closed its API socket without a complete reply")
            buf += chunk
            try:
                return json.loads(buf.decode())
            except ValueError:
                continue


class Sandbox:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.sock = cfg.exec_sock
        self.is_root = os.geteuid() == 0  # already (fake) root: no new userns needed, or possible

    def holder_pid(self) -> Optional[int]:
        try:
            with open(os.path.join(self.cfg.run, "holder.id")) as f:
                pid, start = f.read().split()
        except (OSError, ValueError):
            return None
        if proc_start(int(pid)) != start or not os.path.exists(os.path.join(self.cfg.run, "ready")):
            return None
        return int(pid)

    def _slirp_pid(self) -> Optional[int]:
        try:
            with open(os.path.join(self.cfg.run, "slirp.pid")) as f:
                pid = int(f.read())
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                return pid if self.cfg.slirp_sock.encode() in f.read() else None
        except (OSError, ValueError):
            return None

    def check_prereqs(self) -> None:
        cfg = self.cfg
        if not cfg.cfbase:
            raise Fatal("CVD_ROOTLESS_CFBASE is not set: point it at the extracted cuttlefish-base .deb "
                        "(the directory that contains usr/lib/cuttlefish-common/bin/cvd)")
        if not os.access(cfg.cvd, os.X_OK):
            raise Fatal("real cvd not found at %s (check CVD_ROOTLESS_CFBASE)" % cfg.cvd)
        for tool in ("unshare", "setsid", "mount", "ip", "slirp4netns"):
            require_tool(tool)
        if run_tool("unshare", *self._unshare_flags(), "true", check=False).returncode != 0:
            raise Fatal(
                "cannot create an unprivileged user+mount+net namespace. Check: "
                "sysctl kernel.unprivileged_userns_clone=1 (Debian/Ubuntu), user.max_user_namespaces > 0, "
                "kernel.apparmor_restrict_unprivileged_userns=0 (Ubuntu 23.10+), and that no seccomp "
                "filter (some containers) blocks unshare(2)."
            )
        if not os.access("/dev/kvm", os.R_OK | os.W_OK):
            say("warning: no read/write access to /dev/kvm (join the 'kvm' group): x86 guests will not "
                "work; arm64 guests run under qemu TCG, slowly")
        if not shutil.which("dnsmasq"):
            say("warning: dnsmasq not found: guests get no DHCP on the cvd-ebr/cvd-wbr bridges")
        if not shutil.which("nft"):
            say("warning: nft not found: guests have no outbound NAT")

    def _unshare_flags(self) -> List[str]:
        return ["-mn"] if self.is_root else ["-Urmn"]

    def ensure(self) -> None:
        if self.holder_pid() is not None:
            return
        self.check_prereqs()
        os.makedirs(self.cfg.logs, exist_ok=True)
        with open(self.cfg.lock, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.holder_pid() is None:
                self._start()
        if self.holder_pid() is None:
            raise Fatal("sandbox is not running")

    def _start(self) -> None:
        cfg = self.cfg
        stale = self._slirp_pid()
        if stale:
            with contextlib.suppress(OSError):
                os.kill(stale, signal.SIGTERM)
        for d in (cfg.run, cfg.tmp, cfg.etc):
            shutil.rmtree(d, ignore_errors=True)
        for d in (cfg.run, cfg.logs, cfg.tmp, cfg.vartmp):
            os.makedirs(d, exist_ok=True)
        say("starting rootless sandbox (state: %s)" % cfg.state)
        env = dict(os.environ, CVD_ROOTLESS_HOME=cfg.state)
        with open(os.path.join(cfg.logs, "holder.log"), "wb") as holder_log:
            holder = subprocess.Popen(
                ["unshare", *self._unshare_flags(), sys.executable, "-I", SELF, "__holder"],
                stdin=subprocess.DEVNULL, stdout=holder_log, stderr=subprocess.STDOUT,
                start_new_session=True, env=env, cwd=cfg.state,
            )
        host_ns = netns_of(os.getpid())
        wait_for(lambda: holder.poll() is not None or netns_of(holder.pid) not in (None, host_ns), 5)
        if holder.poll() is not None:
            raise Fatal("sandbox failed to start:\n%s" % self._log("holder.log"))
        slirp_cmd = ["slirp4netns", "--configure", "--mtu=65520", "--disable-host-loopback"]
        if not self.is_root:
            slirp_cmd.append("--userns-path=/proc/%d/ns/user" % holder.pid)
        slirp_cmd += ["--api-socket", cfg.slirp_sock, str(holder.pid), "tap0"]
        with open(os.path.join(cfg.logs, "slirp4netns.log"), "wb") as slirp_log:
            slirp = subprocess.Popen(
                slirp_cmd, stdin=subprocess.DEVNULL, start_new_session=True,
                stdout=slirp_log, stderr=subprocess.STDOUT,
            )
        with open(os.path.join(cfg.run, "slirp.pid"), "w") as f:
            f.write("%d\n" % slirp.pid)

        def up(path: str) -> bool:
            return os.path.exists(os.path.join(cfg.run, path))

        for what, name, timeout in (("setup", "ready", 30), ("exec server", "exec.sock", 10), ("slirp4netns", "slirp.sock", 10)):
            if not wait_for(lambda: up(name) or holder.poll() is not None or slirp.poll() is not None, timeout):
                raise Fatal("sandbox %s timed out (see %s)" % (what, cfg.logs))
            if not up(name):
                raise Fatal("sandbox died during %s:\n%s%s" % (
                    what, self._log("holder.log"), self._log("slirp4netns.log")))

    def _log(self, name: str) -> str:
        with contextlib.suppress(OSError):
            with open(os.path.join(self.cfg.logs, name)) as f:
                return f.read()
        return ""

    def teardown(self, purge: bool = False) -> bool:
        """Kill everything in the sandbox, then slirp4netns and the holder. True if nothing is left."""
        cfg = self.cfg
        hp = self.holder_pid()
        left = 0
        if hp:
            try:
                left = self.run([sys.executable, "-I", SELF, "__reap", str(hp)], timeout=30)
            except Unreachable:  # the holder is already dying
                left = 0
        slirp = self._slirp_pid()
        for pid in (slirp, hp):
            if pid:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL if pid == hp else signal.SIGTERM)
        wait_for(lambda: not any(p and proc_start(p) for p in (slirp, hp)), 3)
        for name in ("ready", "holder.id"):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(os.path.join(cfg.run, name))
        if purge:
            for d in (cfg.vartmp, cfg.tmp):
                shutil.rmtree(d, ignore_errors=True)
        problems = []
        if left:
            problems.append("%d process(es) still alive in the sandbox" % left)
        if self._slirp_pid():
            problems.append("slirp4netns still alive")
        if hp and proc_start(hp):
            problems.append("holder %d still alive" % hp)
        if not problems:
            shutil.rmtree(cfg.run, ignore_errors=True)
        say("; ".join(problems) if problems else "sandbox is down; nothing left running")
        return not problems

    def env(self, host_out: str = "", product_out: str = "") -> Dict[str, str]:
        cfg = self.cfg
        env = {k: v for k, v in os.environ.items() if k not in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")}
        env["PATH"] = cfg.cfbin + ":" + env.get("PATH", "")
        libs = [p for p in (cfg.qemu_libs, env.get("LD_LIBRARY_PATH", "")) if p]
        env["LD_LIBRARY_PATH"] = ":".join(libs)
        env["USER"] = env["LOGNAME"] = "root"
        if host_out:
            env["ANDROID_HOST_OUT"] = env["ANDROID_SOONG_HOST_OUT"] = host_out
        if product_out:
            env["ANDROID_PRODUCT_OUT"] = product_out
        return env

    def run(self, argv: Sequence[str], env: Optional[Dict[str, str]] = None,
            fds: Sequence[int] = (0, 1, 2), timeout: Optional[float] = None) -> int:
        return sandbox_run(self.sock, argv, env or self.env(), fds, timeout)

    def fleet(self) -> Optional[object]:
        """The `cvd fleet` JSON, or None when it cannot be read (never mistake that for "no groups")."""
        with tempfile.TemporaryFile() as out:
            rc = self.run([self.cfg.cvd, "fleet"], fds=(0, out.fileno(), 2), timeout=60)
            out.seek(0)
            try:
                return json.loads(out.read().decode() or "{}") if rc == 0 else None
            except ValueError:
                return None

    def fleet_instances(self) -> Optional[Set[int]]:
        fleet = self.fleet()
        return None if fleet is None else instance_names(fleet)

    def forward_adb(self, instances: Sequence[Instance]) -> None:
        sock = self.cfg.slirp_sock
        listing = slirp_call(sock, {"execute": "list_hostfwd"})
        entries = listing.get("return", listing).get("entries", [])
        have = {(e.get("host_port"), e.get("guest_port")) for e in entries}
        for inst in instances:
            hp = inst.host_port(self.cfg.port_offset)
            if (hp, inst.adb_port) in have:
                continue
            if port_busy(hp):
                raise Fatal("host port %d (adb forward for instance %d) is in use; choose another instance number"
                            % (hp, inst.num))
            out = slirp_call(sock, {"execute": "add_hostfwd", "arguments": {
                "proto": "tcp", "host_addr": "127.0.0.1", "host_port": hp, "guest_port": inst.adb_port}})
            if "error" in out:
                say("warning: adb port forward for instance %d: %s" % (inst.num, out["error"]))
