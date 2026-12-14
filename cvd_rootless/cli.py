from __future__ import annotations

import os
from typing import List

from .commands import cmd_create, cmd_rm, cmd_stop_reset
from .config import NIX_STORE, Config, Fatal, Instance, say
from .holder import reap_sandbox, run_holder, setup_instance_net
from .nixstore import build_nix_view, can_make_userns, enter_nix_view, leave_nix_chroot, uses_nix_store
from .sandbox import Sandbox

HELP_FLAGS = ("--help", "-help", "-h", "--helpfull", "--helpxml", "--helpshort")


def main(argv: List[str]) -> int:
    cfg = Config.from_env()
    sub, args = (argv[0] if argv else ""), argv[1:]

    if sub == "__nix-view":
        build_nix_view(args[0], args[1], args[2], args[3], args[4:])
    if sub == "__holder":
        run_holder(cfg)
        return 0
    if sub == "__inst-net":
        setup_instance_net(Instance(int(args[0])))
        return 0
    if sub == "__reap":
        return reap_sandbox(int(args[0]))

    if uses_nix_store(cfg):
        if not os.path.isdir(NIX_STORE):
            enter_nix_view(cfg, argv)
        elif os.geteuid() != 0 and not os.environ.get("CVD_ROOTLESS_ESCAPED") and not can_make_userns():
            leave_nix_chroot(cfg, argv)

    sb = Sandbox(cfg)
    if any(a in HELP_FLAGS for a in args):
        sb.ensure()
        return sb.run([cfg.cvd, *argv])
    if sub == "rootless-shell":
        sb.ensure()
        return sb.run(args or [os.environ.get("SHELL", "/bin/sh")])
    if sub in ("create", "start"):
        return cmd_create(sb, sub, args)
    if sub in ("stop", "reset"):
        return cmd_stop_reset(sb, sub, args)
    if sub in ("rm", "remove"):
        return cmd_rm(sb, argv)
    sb.ensure()
    return sb.run([cfg.cvd, *argv])


def run(argv: List[str]) -> int:
    try:
        return main(argv)
    except Fatal as e:
        say("error: %s" % e)
        return 1
