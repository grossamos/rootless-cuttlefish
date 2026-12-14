from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
from typing import Dict, Optional, Sequence

from .config import Fatal, say

# Request: 8-byte LE length + fds 0,1,2 (SCM_RIGHTS), then JSON {argv, env, cwd}.
# Later bytes from the client are signal numbers to forward. Reply: "R<exit status>\n".


def _read_exact(c: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = c.recv(n - len(buf))
        if not chunk:
            raise EOFError("short read")
        buf += chunk
    return buf


def _serve_one(c: socket.socket, setsid: str) -> None:
    try:
        head, fds, _, _ = socket.recv_fds(c, 8, 3)
        head += _read_exact(c, 8 - len(head))
        req = json.loads(_read_exact(c, struct.unpack("<Q", head)[0]))
        argv = list(req["argv"])
        if len(fds) == 3 and os.isatty(fds[0]):
            argv = [setsid, "-c"] + argv  # tty becomes the controlling terminal
        try:
            proc = subprocess.Popen(
                argv, stdin=fds[0], stdout=fds[1], stderr=fds[2], cwd=req["cwd"], env=req["env"],
                start_new_session=not argv[0] == setsid,
            )
        except OSError as e:
            os.write(fds[2], ("cvd-rootless: cannot run %s: %s\n" % (req["argv"][0], e)).encode())
            c.sendall(b"R127\n")
            return
        finally:
            for fd in fds:
                os.close(fd)
        done = threading.Event()

        def forward() -> None:
            while not done.is_set():
                try:
                    data = c.recv(16)
                except OSError:
                    data = b""
                if not data:
                    if not done.is_set():
                        with contextlib.suppress(OSError):
                            os.killpg(proc.pid, signal.SIGHUP)
                    return
                for sig in data:
                    with contextlib.suppress(OSError):
                        os.killpg(proc.pid, sig)

        threading.Thread(target=forward, daemon=True).start()
        rc = proc.wait()
        done.set()
        with contextlib.suppress(OSError):
            c.sendall(b"R%d\n" % (rc if rc >= 0 else 128 - rc))
    except (EOFError, OSError, ValueError, KeyError) as e:
        say("exec request failed: %s" % e)
    finally:
        with contextlib.suppress(OSError):
            c.shutdown(socket.SHUT_RDWR)
        c.close()


def serve_exec(path: str) -> None:
    setsid = shutil.which("setsid")
    if not setsid:
        raise Fatal("required tool not found on PATH: setsid")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    os.chmod(path, 0o600)
    srv.listen(64)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=_serve_one, args=(conn, setsid), daemon=True).start()


def sandbox_run(
    sock_path: str, argv: Sequence[str], env: Dict[str, str],
    fds: Sequence[int] = (0, 1, 2), timeout: Optional[float] = None,
) -> int:
    """Run argv in the sandbox with our stdio and cwd; returns its exit status (125: unreachable)."""
    c = socket.socket(socket.AF_UNIX)
    try:
        c.connect(sock_path)
    except OSError as e:
        say("cannot reach the sandbox (%s): %s" % (sock_path, e))
        return 125
    payload = json.dumps({"argv": list(argv), "env": env, "cwd": os.getcwd()}).encode()
    socket.send_fds(c, [struct.pack("<Q", len(payload))], list(fds))
    c.sendall(payload)
    old = {
        s: signal.signal(s, lambda n, _f: c.send(bytes([n])))
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
    }
    deadline = None if timeout is None else time.monotonic() + timeout
    buf = b""
    try:
        while not buf.endswith(b"\n"):
            c.settimeout(None if deadline is None else max(0.0, deadline - time.monotonic()))
            try:
                data = c.recv(4096)
            except InterruptedError:
                continue
            except socket.timeout:
                c.send(bytes([signal.SIGKILL]))
                deadline = None
                continue
            if not data:
                break
            buf += data
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        c.close()
    return int(buf.strip()[1:]) if buf.startswith(b"R") and buf.strip()[1:].isdigit() else 125
