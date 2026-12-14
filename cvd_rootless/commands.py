from __future__ import annotations

import os
import shutil
import sys
from typing import List

from .args import (check_instance_range, default_flags, flag_value, group_instances, instance_names, pick_base,
                   requested_instances)
from .config import SELF, Fatal, Instance, say
from .procs import port_busy, run_tool, used_cids
from .sandbox import Sandbox


def known_fleet(sb: Sandbox) -> object:
    fleet = sb.fleet()
    if fleet is None:
        raise Fatal("cannot read `cvd fleet`; refusing to guess which instances exist (see the cvd log output above)")
    return fleet


def fleet_empty(sb: Sandbox) -> bool:
    """True only when the fleet was read and has no instances; an unreadable fleet is never empty."""
    instances = sb.fleet_instances()
    return instances is not None and not instances


def cmd_create(sb: Sandbox, sub: str, args: List[str]) -> int:
    cfg = sb.cfg
    host_out = flag_value("host_path", args) or os.environ.get("ANDROID_HOST_OUT", "")
    product_out = flag_value("product_path", args) or os.environ.get("ANDROID_PRODUCT_OUT", "")
    sb.ensure()
    nums, base, count = requested_instances(args)
    extra: List[str] = []
    if nums is None and base is None and sub == "start":
        # `start` revives an existing group: keep its numbers.
        nums = group_instances(known_fleet(sb), flag_value("group_name", args))
    if nums is None:
        used = used_cids()
        if base is None:
            base = pick_base(count, cfg.base_instance, instance_names(known_fleet(sb)),
                             lambda i: i.cid not in used and not port_busy(i.host_port(cfg.port_offset)))
            say("using instance number(s) starting at %d (override with --base_instance_num or "
                "CVD_ROOTLESS_BASE_INSTANCE)" % base)
            extra.append("--base_instance_num=%d" % base)
        else:
            for n in range(base, base + count):
                if Instance(n).cid in used:
                    raise Fatal("instance %d: vsock CID %d is already in use on this host (CIDs are "
                                "host-global); pick another --base_instance_num" % (n, n + 2))
        nums = list(range(base, base + count))
    check_instance_range(nums)
    instances = [Instance(n) for n in nums]
    sb.run([sys.executable, "-I", SELF, "__inst-net", *(str(i.num) for i in instances)])
    sb.forward_adb(instances)
    extra += default_flags(sub, args, cfg, host_out, product_out)
    rc = sb.run([cfg.cvd, sub, *extra, *args], sb.env(host_out, product_out))
    if rc == 0:
        adb = shutil.which("adb")
        for inst in instances:
            serial = "127.0.0.1:%d" % inst.host_port(cfg.port_offset)
            if adb and run_tool(adb, "connect", serial, check=False).returncode == 0:
                say("instance %d: adb serial %s (connected)" % (inst.num, serial))
            else:
                say("instance %d: adb serial %s (not connected: run `adb connect %s` yourself)"
                    % (inst.num, serial, serial))
    return rc


def cmd_stop_reset(sb: Sandbox, sub: str, args: List[str]) -> int:
    if sb.holder_pid() is None:
        say("sandbox is not running; nothing to %s" % sub)
        return 0
    rc = sb.run([sb.cfg.cvd, sub, *args])
    # `stop` with arguments targets a subset: keep the sandbox for the rest.
    if (sub == "reset" or not args) and (rc == 0 or fleet_empty(sb)):
        sb.teardown()
    return rc


def cmd_rm(sb: Sandbox, args: List[str]) -> int:
    if sb.holder_pid() is None:
        # `stop` leaves the groups' files in the sandbox's /var/tmp: bring it back to remove them.
        if not os.path.exists(os.path.join(sb.cfg.vartmp, "cvd")):
            say("nothing to remove")
            return 0
        sb.ensure()
    rc = sb.run([sb.cfg.cvd, *args])
    if rc == 0 and fleet_empty(sb):
        say("no instance groups left: removing sandbox state (%s)" % sb.cfg.vartmp)
        sb.teardown(purge=True)
    return rc
