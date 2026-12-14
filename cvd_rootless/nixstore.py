from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
from typing import Optional, Sequence

from .config import NIX_STORE, SELF, Config, Fatal, say
from .procs import run_tool


def uses_nix_store(cfg: Config) -> bool:
    return cfg.cfbase.startswith(NIX_STORE + "/") or sys.executable.startswith(NIX_STORE + "/")


def parse_nix_conf_root(text: str) -> Optional[str]:
    m = re.search(r"^\s*store\s*=\s*[^\n]*?root=([^&;\s]+)", text, re.M)
    return m.group(1) if m else None


def physical_nix_root(cfg: Config) -> Optional[str]:
    if cfg.nix_root:
        return cfg.nix_root
    if NIX_STORE + "/" in SELF and not SELF.startswith(NIX_STORE + "/"):
        return SELF.split(NIX_STORE + "/")[0].rstrip("/")
    sources = [os.environ.get("NIX_CONFIG", "")]
    conf_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.environ.get("HOME", "/nonexistent"), ".config")
    for path in (os.path.join(conf_home, "nix/nix.conf"), "/etc/nix/nix.conf"):
        with contextlib.suppress(OSError):
            with open(path) as f:
                sources.append(f.read())
    for text in sources:
        root = parse_nix_conf_root(text)
        if root:
            return root
    return None


def can_make_userns() -> bool:
    return run_tool("unshare", "-Ur", "true", check=False).returncode == 0


def leave_nix_chroot(cfg: Config, argv: Sequence[str]) -> None:
    # `nix run` runs us in a userns chroot where creating another userns fails, so
    # re-run through the user's systemd manager, which sits outside that chroot.
    root = physical_nix_root(cfg)
    if not (root and os.path.isdir(os.path.join(root, "nix/store")) and shutil.which("systemd-run")):
        return
    env = {
        k: v for k, v in os.environ.items()
        if k.startswith(("CVD_ROOTLESS_", "ANDROID_", "XDG_")) or k in ("HOME", "USER", "TERM", "LANG", "LC_ALL")
    }
    env["PATH"] = os.environ.get("PATH", "") + ":/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    env.update(CVD_ROOTLESS_ESCAPED="1", CVD_ROOTLESS_NIX_ROOT=root, CVD_ROOTLESS_PYTHON=sys.executable)
    cmd = [
        "systemd-run", "--user", "--pty" if os.isatty(0) else "--pipe", "--wait", "--collect", "--quiet",
        "-p", "WorkingDirectory=" + os.getcwd(), "-p", "KillMode=process", "-p", "SendSIGKILL=no",
    ]
    cmd += ["--setenv=%s=%s" % kv for kv in env.items()]
    cmd += ["--", "/usr/bin/env", "python3", root + SELF, *argv]
    os.execvp(cmd[0], cmd)


def enter_nix_view(cfg: Config, argv: Sequence[str]) -> None:
    root = physical_nix_root(cfg)
    if not (root and os.path.isdir(os.path.join(root, "nix/store"))):
        raise Fatal(
            "%s is not visible and the physical store root was not found; "
            "set CVD_ROOTLESS_NIX_ROOT=<dir containing nix/store>" % NIX_STORE
        )
    if not SELF.startswith(os.path.join(root, "nix/store") + "/"):
        raise Fatal("%s is not inside %s/nix/store" % (SELF, root))
    view = os.path.join(cfg.state, "nixroot")
    os.makedirs(view, exist_ok=True)
    python = os.environ.get("CVD_ROOTLESS_PYTHON") or sys.executable
    os.environ["CVD_ROOTLESS_OLDPWD"] = os.getcwd()
    cmd = ["unshare", "-Urm", sys.executable, "-I", SELF, "__nix-view", root, os.path.realpath(view),
           python, SELF[len(root):], *argv]
    try:
        os.execvp(cmd[0], cmd)
    except FileNotFoundError:
        raise Fatal("required tool not found on PATH: unshare")


def build_nix_view(root: str, view: str, python: str, script: str, argv: Sequence[str]) -> None:
    # Runs as fake root in the namespaces made by enter_nix_view.
    run_tool("mount", "--bind", view, view)  # the new root must be a mount point (unshare -m later)
    for name in sorted(os.listdir("/")):
        src, dst = "/" + name, view + "/" + name
        if os.path.islink(src):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(dst)
            os.symlink(os.readlink(src), dst)
        elif os.path.isdir(src):
            os.makedirs(dst, exist_ok=True)
            if run_tool("mount", "--rbind", src, dst, check=False).returncode != 0 and \
                    run_tool("mount", "--bind", src, dst, check=False).returncode != 0:
                say("warning: cannot bind %s" % src)
    os.makedirs(view + "/nix", exist_ok=True)
    run_tool("mount", "--rbind", root + "/nix", view + "/nix")
    cwd = os.environ.pop("CVD_ROOTLESS_OLDPWD", "/")
    os.chroot(view)
    os.chdir(cwd)
    os.execv(python, [python, "-I", script, *argv])
