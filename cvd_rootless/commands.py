from __future__ import annotations

import os
import shutil
import sys
from typing import List

from .args import check_instance_range, default_flags, flag_value, group_instances, pick_base, requested_instances
from .config import MAX_INSTANCE, SELF, Fatal, Instance, say
from .procs import cid_in_use, port_busy, run_tool
from .sandbox import Sandbox


def cmd_create(sb: Sandbox, sub: str, args: List[str]) -> int:
    cfg = sb.cfg
    host_out = flag_value("host_path", args) or os.environ.get("ANDROID_HOST_OUT", "")
    product_out = flag_value("product_path", args) or os.environ.get("ANDROID_PRODUCT_OUT", "")
    sb.ensure()
    nums, base, count = requested_instances(args)
    extra: List[str] = []
    if nums is None and base is None and sub == "start":
        # `start` revives an existing group: keep its numbers.
        nums = group_instances(sb.fleet(), flag_value("group_name", args))
    if nums is None:
        if base is None:
            base = pick_base(count, cfg.base_instance, sb.fleet_instances(),
                             lambda i: not cid_in_use(i) and not port_busy(i.host_port(cfg.port_offset)))
            say("using instance number(s) starting at %d (override with --base_instance_num or "
                "CVD_ROOTLESS_BASE_INSTANCE)" % base)
            extra.append("--base_instance_num=%d" % base)
        else:
            for n in range(base, base + count):
                if cid_in_use(Instance(n)):
                    raise Fatal("instance %d: vsock CID %d is already in use on this host (CIDs are "
                                "host-global); pick another --base_instance_num" % (n, n + 2))
        nums = list(range(base, base + count))
    check_instance_range(nums)
    instances = [Instance(n) for n in nums]
    for inst in instances:
        sb.run([sys.executable, "-I", SELF, "__inst-net", str(inst.num)])
        sb.forward_adb(inst)
    extra += default_flags(sub, args, cfg, dict(os.environ))
    rc = sb.run([cfg.cvd, sub, *extra, *args], sb.env(host_out, product_out))
    if rc == 0:
        adb = shutil.which("adb")
        for inst in instances:
            serial = "127.0.0.1:%d" % inst.host_port(cfg.port_offset)
            if adb:
                run_tool(adb, "connect", serial, check=False)
                say("instance %d: adb serial %s" % (inst.num, serial))
            else:
                say("instance %d: adb serial %s (adb not found in PATH: run `adb connect %s` yourself)"
                    % (inst.num, serial, serial))
    return rc


def cmd_stop_reset(sb: Sandbox, sub: str, args: List[str]) -> int:
    if sb.holder_pid() is None:
        say("sandbox is not running; nothing to %s" % sub)
        return 0
    rc = sb.run([sb.cfg.cvd, sub, *args])
    # `stop` with arguments targets a subset: keep the sandbox for the rest.
    if sub == "reset" or not args:
        if rc == 0 or not sb.fleet_instances():
            sb.teardown()
    return rc


def cmd_rm(sb: Sandbox, args: List[str]) -> int:
    if sb.holder_pid() is None:
        # `stop` leaves the groups' files in the sandbox's /var/tmp: bring it back to remove them.
        if not os.path.exists(os.path.join(sb.cfg.state, "vartmp", "cvd")):
            say("nothing to remove")
            return 0
        sb.ensure()
    rc = sb.run([sb.cfg.cvd, *args])
    if rc == 0 and not sb.fleet_instances():
        say("no instance groups left: removing sandbox state (%s)" % os.path.join(sb.cfg.state, "vartmp"))
        sb.teardown(purge=True)
    return rc
