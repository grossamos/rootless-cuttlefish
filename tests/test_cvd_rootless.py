import importlib.machinery
import importlib.util
import os
import sys
import unittest

_path = os.path.join(os.path.dirname(__file__), "..", "cvd-rootless")
_loader = importlib.machinery.SourceFileLoader("cvd_rootless", _path)
_spec = importlib.util.spec_from_loader("cvd_rootless", _loader)
m = importlib.util.module_from_spec(_spec)
sys.modules["cvd_rootless"] = m
_loader.exec_module(m)


def cfg(**kw):
    env = {"CVD_ROOTLESS_HOME": "/tmp/state", "CVD_ROOTLESS_CFBASE": "/cf"}
    env.update(kw)
    return m.Config.from_env(env)


class Flags(unittest.TestCase):
    def test_has_flag(self):
        self.assertTrue(m.has_flag("cpus", ["--cpus=2"]))
        self.assertTrue(m.has_flag("cpus", ["-cpus", "2"]))
        self.assertTrue(m.has_flag("enable_sandbox", ["--noenable_sandbox"]))
        self.assertFalse(m.has_flag("cpus", ["--cpus_extra=2", "x"]))

    def test_flag_value(self):
        self.assertEqual(m.flag_value("host_path", ["--host_path=/a"]), "/a")
        self.assertEqual(m.flag_value("host_path", ["--host_path", "/a"]), "/a")
        self.assertIsNone(m.flag_value("host_path", ["--host_path", "--x"]))
        self.assertIsNone(m.flag_value("host_path", []))

    def test_requested_instances(self):
        self.assertEqual(m.requested_instances([]), (None, None, 1))
        self.assertEqual(m.requested_instances(["--instance_nums=3,4"]), ([3, 4], None, 1))
        self.assertEqual(m.requested_instances(["--base_instance_num=7", "--num_instances=2"]), (None, 7, 2))
        with self.assertRaises(m.Fatal):
            m.requested_instances(["--base_instance_num=x"])


class Defaults(unittest.TestCase):
    def test_all_defaults(self):
        extra = m.default_flags("start", [], cfg(), {})
        self.assertIn("--vm_manager=qemu_cli", extra)
        self.assertIn("--cpus=4", extra)
        self.assertIn("--memory_mb=4096", extra)
        self.assertFalse([e for e in extra if "host_path" in e])

    def test_user_flags_win(self):
        extra = m.default_flags("create", ["--cpus=2", "--vm_manager", "crosvm", "--host_path=/h"], cfg(), {})
        self.assertNotIn("--cpus=4", extra)
        self.assertFalse([e for e in extra if e.startswith("--vm_manager")])
        self.assertFalse([e for e in extra if "host_path" in e])

    def test_env_paths_only_for_create(self):
        env = {"ANDROID_HOST_OUT": "/h", "ANDROID_PRODUCT_OUT": "/p"}
        self.assertIn("--host_path=/h", m.default_flags("create", [], cfg(), env))
        self.assertNotIn("--host_path=/h", m.default_flags("start", [], cfg(), env))

    def test_no_defaults(self):
        self.assertEqual(m.default_flags("create", [], cfg(CVD_ROOTLESS_NO_DEFAULTS="1"), {}), [])

    def test_env_overrides(self):
        extra = m.default_flags("start", [], cfg(CVD_ROOTLESS_CPUS="2", CVD_ROOTLESS_MEMORY_MB="3072"), {})
        self.assertIn("--cpus=2", extra)
        self.assertIn("--memory_mb=3072", extra)


class Instances(unittest.TestCase):
    def test_port_math(self):
        i = m.Instance(40)
        self.assertEqual((i.cid, i.adb_port, i.host_port(10000), i.tag, i.gateway), (42, 6559, 16559, "40", 157))
        self.assertEqual((m.Instance(1).adb_port, m.Instance(1).gateway, m.Instance(1).tag), (6520, 1, "01"))

    def test_pick_base(self):
        free = lambda i: i.num not in (31, 33)  # noqa: E731
        self.assertEqual(m.pick_base(1, 30, set(), free), 30)
        self.assertEqual(m.pick_base(1, 31, set(), free), 32)
        self.assertEqual(m.pick_base(1, 63, {63}, free), 1)  # wraps below start
        self.assertEqual(m.pick_base(2, 30, {31}, free), 34)  # 30,31 taken; 31..; 32,33 busy
        with self.assertRaises(m.Fatal):
            m.pick_base(1, 30, set(), lambda i: False)

    def test_default_base_from_uid(self):
        self.assertEqual(cfg().base_instance, (29 + m.host_uid() % 1000) % 63 + 1)
        self.assertEqual(cfg(CVD_ROOTLESS_BASE_INSTANCE="77").base_instance, 77)

    def test_fleet_json(self):
        fleet = {"groups": [{"instances": [{"instance_name": "1"}, {"instance_name": "x"}]},
                            {"instances": [{"instance_name": "45"}]}]}
        self.assertEqual(m.instance_names(fleet), {1, 45})
        self.assertEqual(m.instance_names({}), set())

    def test_fleet_json_adb_port_wins_over_name(self):
        fleet = {"groups": [{"group_name": "g1", "instances": [{"instance_name": "1", "adb_port": 6566}]},
                            {"group_name": "g2", "instances": [{"instance_name": "2", "adb_port": 6521}]}]}
        self.assertEqual(m.instance_names(fleet), {47, 2})
        self.assertEqual(m.group_instances(fleet, "g1"), [47])
        self.assertIsNone(m.group_instances(fleet, None))  # two groups: ambiguous
        self.assertEqual(m.group_instances({"groups": fleet["groups"][:1]}, None), [47])
        self.assertIsNone(m.group_instances({}, "g1"))


class NixConf(unittest.TestCase):
    def test_root(self):
        self.assertEqual(m.parse_nix_conf_root("a = b\nstore = local?root=/r/x&foo=1\n"), "/r/x")
        self.assertIsNone(m.parse_nix_conf_root("experimental-features = flakes"))


if __name__ == "__main__":
    unittest.main()
