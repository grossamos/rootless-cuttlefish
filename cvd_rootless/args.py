from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .config import ADB_BASE_PORT, MAX_INSTANCE, Config, Fatal, Instance


def has_flag(name: str, args: Sequence[str]) -> bool:
    for a in args:
        for dash in ("--", "-"):
            if a in (dash + name, dash + "no" + name) or a.startswith(dash + name + "="):
                return True
    return False


def flag_value(name: str, args: Sequence[str]) -> Optional[str]:
    for i, a in enumerate(args):
        for dash in ("--", "-"):
            if a.startswith(dash + name + "="):
                return a[len(dash + name) + 1:]
            if a == dash + name and i + 1 < len(args) and not args[i + 1].startswith("-"):
                return args[i + 1]
    return None


def requested_instances(args: Sequence[str]) -> Tuple[Optional[List[int]], Optional[int], int]:
    nums = flag_value("instance_nums", args)
    base = flag_value("base_instance_num", args)
    count = flag_value("num_instances", args)
    try:
        return (
            [int(x) for x in nums.split(",") if x] if nums else None,
            int(base) if base else None,
            int(count) if count and int(count) > 0 else 1,
        )
    except ValueError as e:
        raise Fatal("bad instance number in arguments: %s" % e)


def check_instance_range(nums: Sequence[int]) -> None:
    bad = [n for n in nums if not 1 <= n <= MAX_INSTANCE]
    if bad:
        raise Fatal("instance number(s) %s out of range: networking supports 1..%d" % (bad, MAX_INSTANCE))


def pick_base(count: int, start: int, taken: Set[int], is_free: Callable[[Instance], bool]) -> int:
    last = MAX_INSTANCE - count + 1
    for base in list(range(start, last + 1)) + list(range(1, min(start, last + 1))):
        nums = range(base, base + count)
        if not any(n in taken for n in nums) and all(is_free(Instance(n)) for n in nums):
            return base
    raise Fatal("no free instance numbers found (valid range is 1..%d)" % MAX_INSTANCE)


def default_flags(sub: str, args: Sequence[str], cfg: Config, env: Dict[str, str]) -> List[str]:
    if not cfg.defaults:
        return []
    extra: List[str] = []
    if sub == "create":
        for flag, var in (("host_path", "ANDROID_HOST_OUT"), ("product_path", "ANDROID_PRODUCT_OUT")):
            if flag_value(flag, args) is None and env.get(var):
                extra.append("--%s=%s" % (flag, env[var]))
    for name, value in (
        ("vm_manager", "qemu_cli"),
        ("gpu_mode", "guest_swiftshader"),
        ("enable_sandbox", "false"),
        ("report_anonymous_usage_stats", "n"),
        ("cpus", cfg.cpus),
        ("memory_mb", cfg.memory_mb),
    ):
        if not has_flag(name, args):
            extra.append("--%s=%s" % (name, value))
    return extra


def instance_names(fleet: object) -> Set[int]:
    """Instance numbers anywhere in `cvd fleet` JSON: from "adb_port" (the real number, whatever
    --instance_name says), else from a numeric "instance_name"."""
    found: Set[int] = set()
    if isinstance(fleet, dict):
        name, port = fleet.get("instance_name"), fleet.get("adb_port")
        if isinstance(port, int) and port >= ADB_BASE_PORT:
            found.add(port - ADB_BASE_PORT + 1)
        elif isinstance(name, str) and name.isdigit():
            found.add(int(name))
        for k, v in fleet.items():
            if k != "instance_name":
                found |= instance_names(v)
    elif isinstance(fleet, list):
        for v in fleet:
            found |= instance_names(v)
    return found


def group_instances(fleet: object, group: Optional[str]) -> Optional[List[int]]:
    groups = [g for g in (fleet.get("groups") or []) if isinstance(g, dict)] if isinstance(fleet, dict) else []
    if group:
        groups = [g for g in groups if g.get("group_name") == group]
    if len(groups) != 1:
        return None
    return sorted(instance_names(groups[0])) or None
