#!/usr/bin/env python3
# Nix-only: on a chroot-style store (store = local?root=...) there is no /nix on the host, and
# `nix run` happens in a userns chroot where creating another userns fails. Plain /nix: just exec the core.
import os
import re
import shutil
import subprocess
import sys

STORE = "/nix/store"
ME = os.path.realpath(__file__)
CORE = os.environ.get("CVD_LAUNCHER_CORE", "")
PYTHON = os.environ.get("CVD_LAUNCHER_PYTHON") or sys.executable
FORWARD = ("CVD_ROOTLESS_", "ANDROID_", "XDG_")


def physical_root():
    if os.environ.get("CVD_ROOTLESS_NIX_ROOT"):
        return os.environ["CVD_ROOTLESS_NIX_ROOT"]
    if STORE + "/" in ME and not ME.startswith(STORE + "/"):
        return ME.split(STORE + "/")[0].rstrip("/")
    conf_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.environ.get("HOME", "/nonexistent"), ".config")
    texts = [os.environ.get("NIX_CONFIG", "")]
    for path in (os.path.join(conf_home, "nix/nix.conf"), "/etc/nix/nix.conf"):
        try:
            with open(path) as f:
                texts.append(f.read())
        except OSError:
            pass
    for text in texts:
        m = re.search(r"^\s*store\s*=\s*[^\n]*?root=([^&;\s]+)", text, re.M)
        if m:
            return m.group(1)
    return None


def state_dir():
    if os.environ.get("CVD_ROOTLESS_HOME"):
        return os.environ["CVD_ROOTLESS_HOME"]
    home = os.environ.get("HOME")
    base = os.environ.get("XDG_STATE_HOME") or (os.path.join(home, ".local", "state") if home else "")
    if not base:
        sys.exit("cvd-launcher: HOME is not set; set CVD_ROOTLESS_HOME to the sandbox state directory")
    return os.path.join(base, "cvd-rootless")


def run_core(argv):
    os.execv(PYTHON, [PYTHON, "-I", CORE, *argv])


def leave_chroot(root, argv):
    # the user's systemd manager sits outside nix's chroot
    env = {k: v for k, v in os.environ.items()
           if k.startswith(FORWARD) or k in ("HOME", "USER", "TERM", "LANG", "LC_ALL")}
    env["PATH"] = os.environ.get("PATH", "") + ":/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    env["CVD_LAUNCHER_PYTHON"] = PYTHON
    env["CVD_LAUNCHER_CORE"] = CORE
    env["CVD_ROOTLESS_NIX_ROOT"] = root
    cmd = ["systemd-run", "--user", "--pty" if os.isatty(0) else "--pipe", "--wait", "--collect", "--quiet",
           "-p", "WorkingDirectory=" + os.getcwd(), "-p", "KillMode=process", "-p", "SendSIGKILL=no"]
    cmd += ["--setenv=%s=%s" % kv for kv in env.items()]
    cmd += ["--", "/usr/bin/env", "python3", root + ME, *argv]
    os.execvp(cmd[0], cmd)


def enter_view(root, argv):
    view = os.path.realpath(os.path.join(state_dir(), "nixroot"))
    os.makedirs(view, exist_ok=True)
    os.environ["CVD_LAUNCHER_OLDPWD"] = os.getcwd()
    os.execvp("unshare", ["unshare", "-Urm", sys.executable, "-I", ME, "__view", root, view, *argv])


def build_view(root, view, argv):
    def sh(*cmd):
        return subprocess.run(cmd).returncode == 0

    if not sh("mount", "--bind", view, view):  # the new root must be a mount point
        sys.exit("cvd-launcher: cannot bind-mount %s onto itself" % view)
    for name in sorted(os.listdir("/")):
        src, dst = "/" + name, view + "/" + name
        if os.path.islink(src):
            if os.path.lexists(dst):
                os.unlink(dst)
            os.symlink(os.readlink(src), dst)
        elif os.path.isdir(src):
            os.makedirs(dst, exist_ok=True)
            if not (sh("mount", "--rbind", src, dst) or sh("mount", "--bind", src, dst)):
                print("cvd-launcher: warning: cannot bind %s into the view; it will be empty" % src, file=sys.stderr)
    os.makedirs(view + "/nix", exist_ok=True)
    if not sh("mount", "--rbind", root + "/nix", view + "/nix"):
        sys.exit("cvd-launcher: cannot bind %s/nix" % root)
    cwd = os.environ.pop("CVD_LAUNCHER_OLDPWD", "/")
    os.chroot(view)
    os.chdir(cwd)
    run_core(argv)


def main(argv):
    if argv[:1] == ["__view"]:
        build_view(argv[1], argv[2], argv[3:])
    if not os.path.isdir(STORE):
        root = physical_root()
        if not (root and os.path.isdir(root + "/nix/store")):
            sys.exit("cvd-launcher: %s is not visible; set CVD_ROOTLESS_NIX_ROOT=<dir containing nix/store>" % STORE)
        enter_view(root, argv)
    if os.geteuid() != 0 and \
            subprocess.run(["unshare", "-Ur", "true"], stderr=subprocess.DEVNULL).returncode != 0:
        root = physical_root()
        if root and os.path.isdir(root + "/nix/store") and shutil.which("systemd-run"):
            leave_chroot(root, argv)
    run_core(argv)


if __name__ == "__main__":
    main(sys.argv[1:])
