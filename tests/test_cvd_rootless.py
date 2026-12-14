import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from cvd_rootless import args as a  # noqa: E402
from cvd_rootless import commands, execproxy  # noqa: E402
from cvd_rootless.config import Config, Fatal, Instance  # noqa: E402
from cvd_rootless.procs import wait_for  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "chroot_launcher", os.path.join(os.path.dirname(__file__), "..", "pkgs", "chroot-launcher.py"))
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)


def cfg(**kw):
    env = {"CVD_ROOTLESS_HOME": "/tmp/state", "CVD_ROOTLESS_CFBASE": "/cf"}
    env.update(kw)
    return Config.from_env(env)


class FlagParsing(unittest.TestCase):
    def test_has_flag_forms(self):
        self.assertTrue(a.has_flag("cpus", ["--cpus=2"]))
        self.assertTrue(a.has_flag("cpus", ["-cpus", "2"]))
        self.assertTrue(a.has_flag("enable_sandbox", ["--noenable_sandbox"]))
        self.assertTrue(a.has_flag("enable_sandbox", ["-noenable_sandbox"]))

    def test_has_flag_ignores_lookalikes(self):
        self.assertFalse(a.has_flag("cpus", ["--cpus_extra=2", "--mycpus=1", "cpus", "--cpus2"]))

    def test_flag_value(self):
        self.assertEqual(a.flag_value("host_path", ["--host_path=/a"]), "/a")
        self.assertEqual(a.flag_value("host_path", ["--host_path", "/a"]), "/a")
        self.assertEqual(a.flag_value("host_path", ["-host_path=/a"]), "/a")
        self.assertEqual(a.flag_value("host_path", ["--host_path=a=b"]), "a=b")

    def test_flag_value_absent_or_valueless(self):
        self.assertIsNone(a.flag_value("host_path", []))
        self.assertIsNone(a.flag_value("host_path", ["--host_path", "--x"]))
        self.assertIsNone(a.flag_value("host_path", ["--host_path"]))

    def test_requested_instances(self):
        self.assertEqual(a.requested_instances([]), (None, None, 1))
        self.assertEqual(a.requested_instances(["--instance_nums=3,,4"]), ([3, 4], None, 1))
        self.assertEqual(a.requested_instances(["--base_instance_num=7", "--num_instances=2"]), (None, 7, 2))
        self.assertEqual(a.requested_instances(["--num_instances=0"]), (None, None, 1))

    def test_requested_instances_rejects_garbage(self):
        for bad in ("--base_instance_num=x", "--instance_nums=1,a", "--num_instances=two"):
            with self.assertRaises(Fatal):
                a.requested_instances([bad])


class RangeValidation(unittest.TestCase):
    def test_bounds(self):
        a.check_instance_range([1, 63])
        for bad in ([0], [64], [1, 64], [-1]):
            with self.assertRaises(Fatal):
                a.check_instance_range(bad)


class DefaultFlags(unittest.TestCase):
    def test_injects_all_when_user_passed_none(self):
        extra = a.default_flags("start", [], cfg(), "", "")
        self.assertEqual(
            extra,
            ["--vm_manager=qemu_cli", "--gpu_mode=guest_swiftshader", "--enable_sandbox=false",
             "--report_anonymous_usage_stats=n", "--cpus=4", "--memory_mb=4096"])

    def test_only_missing_flags_injected(self):
        args = ["--cpus=2", "--vm_manager", "crosvm", "--nogpu_mode", "-memory_mb=1"]
        extra = a.default_flags("create", args, cfg(), "", "")
        self.assertEqual(extra, ["--enable_sandbox=false", "--report_anonymous_usage_stats=n"])

    def test_paths_only_for_create_and_only_if_not_passed(self):
        create = a.default_flags("create", [], cfg(), "/h", "/p")
        self.assertEqual(create[:2], ["--host_path=/h", "--product_path=/p"])
        self.assertFalse([e for e in a.default_flags("start", [], cfg(), "/h", "/p") if "_path" in e])
        passed = a.default_flags("create", ["--host_path", "/mine"], cfg(), "/mine", "/p")
        self.assertNotIn("--host_path=/mine", passed)
        self.assertIn("--product_path=/p", passed)

    def test_empty_paths_add_nothing(self):
        self.assertFalse([e for e in a.default_flags("create", [], cfg(), "", "") if "_path" in e])

    def test_disabled(self):
        self.assertEqual(a.default_flags("create", [], cfg(CVD_ROOTLESS_NO_DEFAULTS="1"), "/h", "/p"), [])


class PickBase(unittest.TestCase):
    free = staticmethod(lambda i: i.num not in (31, 33))

    def test_start_is_used_when_free(self):
        self.assertEqual(a.pick_base(1, 30, set(), self.free), 30)

    def test_skips_busy(self):
        self.assertEqual(a.pick_base(1, 31, set(), self.free), 32)

    def test_skips_taken_and_wraps(self):
        self.assertEqual(a.pick_base(1, 63, {63}, self.free), 1)
        self.assertEqual(a.pick_base(1, 5, set(range(5, 64)), self.free), 1)

    def test_block_needs_every_member_free(self):
        self.assertEqual(a.pick_base(2, 30, {31}, self.free), 34)

    def test_block_never_exceeds_max(self):
        seen = []
        a.pick_base(3, 62, set(), lambda i: seen.append(i.num) or True)
        self.assertEqual(seen, [1, 2, 3])

    def test_exhausted(self):
        with self.assertRaises(Fatal):
            a.pick_base(1, 30, set(), lambda i: False)
        with self.assertRaises(Fatal):
            a.pick_base(1, 30, set(range(1, 64)), lambda i: True)


class PickBaseUsedCids(unittest.TestCase):
    used = {33, 34}  # CIDs of instances 31 and 32

    def free(self, inst):
        return inst.cid not in self.used

    def test_skips_instances_whose_cid_is_used(self):
        self.assertEqual(a.pick_base(1, 31, set(), self.free), 33)
        self.assertEqual(a.pick_base(2, 30, set(), self.free), 33)

    def test_combines_with_taken(self):
        self.assertEqual(a.pick_base(1, 31, {33}, self.free), 34)


class FleetJson(unittest.TestCase):
    def test_numeric_names_only(self):
        fleet = {"groups": [{"instances": [{"instance_name": "1"}, {"instance_name": "x"}]},
                            {"instances": [{"instance_name": "45"}]}]}
        self.assertEqual(a.instance_names(fleet), {1, 45})
        self.assertEqual(a.instance_names({}), set())
        self.assertEqual(a.instance_names("junk"), set())

    def test_adb_port_wins_over_name(self):
        fleet = {"groups": [{"group_name": "g1", "instances": [{"instance_name": "1", "adb_port": 6566}]},
                            {"group_name": "g2", "instances": [{"instance_name": "2", "adb_port": 6521}]}]}
        self.assertEqual(a.instance_names(fleet), {47, 2})

    def test_low_adb_port_falls_back_to_name(self):
        self.assertEqual(a.instance_names({"instance_name": "5", "adb_port": 10}), {5})

    def test_group_instances(self):
        g1 = {"group_name": "g1", "instances": [{"adb_port": 6566}, {"adb_port": 6521}]}
        g2 = {"group_name": "g2", "instances": [{"adb_port": 6522}]}
        fleet = {"groups": [g1, g2]}
        self.assertEqual(a.group_instances(fleet, "g1"), [2, 47])
        self.assertEqual(a.group_instances(fleet, "g2"), [3])
        self.assertIsNone(a.group_instances(fleet, None))
        self.assertIsNone(a.group_instances(fleet, "nope"))
        self.assertEqual(a.group_instances({"groups": [g2]}, None), [3])
        self.assertIsNone(a.group_instances({}, "g1"))
        self.assertIsNone(a.group_instances({"groups": [{"group_name": "e"}]}, None))


class InstanceNetworking(unittest.TestCase):
    def test_gateway_range(self):
        self.assertEqual((Instance(1).gateway, Instance(1).tag), (1, "01"))
        self.assertEqual(Instance(63).gateway, 249)


class FleetFailure(unittest.TestCase):
    def sb(self, fleet_instances, rc=0, holder=1234):
        sb = mock.MagicMock()
        sb.holder_pid.return_value = holder
        sb.run.return_value = rc
        sb.fleet_instances.return_value = fleet_instances
        sb.fleet.return_value = None if fleet_instances is None else {}
        return sb

    def test_fleet_empty_only_when_known(self):
        self.assertTrue(commands.fleet_empty(self.sb(set())))
        self.assertFalse(commands.fleet_empty(self.sb({3})))
        self.assertFalse(commands.fleet_empty(self.sb(None)))

    def test_rm_never_purges_on_unknown_fleet(self):
        sb = self.sb(None)
        commands.cmd_rm(sb, ["rm"])
        sb.teardown.assert_not_called()
        sb = self.sb(set())
        commands.cmd_rm(sb, ["rm"])
        sb.teardown.assert_called_once_with(purge=True)

    def test_failed_stop_with_unknown_fleet_keeps_sandbox(self):
        sb = self.sb(None, rc=1)
        commands.cmd_stop_reset(sb, "stop", [])
        sb.teardown.assert_not_called()

    def test_start_refuses_unknown_fleet(self):
        sb = self.sb(None)
        sb.cfg = cfg()
        with self.assertRaises(Fatal):
            commands.cmd_create(sb, "start", [])


class ExecProxy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="cvd")
        cls.sock = os.path.join(cls.dir, "e.sock")
        threading.Thread(target=execproxy.serve_exec, args=(cls.sock, "setsid"), daemon=True).start()
        assert wait_for(lambda: os.path.exists(cls.sock), 5)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def run_cmd(self, argv, env=None):
        env = {"PATH": os.environ["PATH"], **(env or {})}
        with tempfile.TemporaryFile() as out, open(os.devnull) as null:
            rc = execproxy.sandbox_run(self.sock, argv, env, (null.fileno(), out.fileno(), out.fileno()), timeout=30)
            out.seek(0)
            return rc, out.read().decode()

    def test_exit_status_and_stdout(self):
        self.assertEqual(self.run_cmd(["sh", "-c", "echo hi; exit 0"]), (0, "hi\n"))
        self.assertEqual(self.run_cmd(["sh", "-c", "echo out; exit 7"]), (7, "out\n"))

    def test_env_and_cwd(self):
        rc, out = self.run_cmd(["sh", "-c", 'echo "$FOO"; pwd'], {"FOO": "bar"})
        self.assertEqual((rc, out.split()), (0, ["bar", os.getcwd()]))

    def test_missing_command(self):
        rc, out = self.run_cmd(["/nonexistent/prog"])
        self.assertEqual(rc, 127)
        self.assertIn("cannot run", out)

    def test_unreachable(self):
        with self.assertRaises(execproxy.Unreachable):
            execproxy.sandbox_run(os.path.join(self.dir, "none.sock"), ["true"], {})


class ChrootLauncher(unittest.TestCase):
    def root(self, nix_config, me="/nix/store/x/bin/cvd"):
        env = {"NIX_CONFIG": nix_config, "HOME": "/nonexistent", "XDG_CONFIG_HOME": "/nonexistent"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(launcher, "ME", me), \
                mock.patch("builtins.open", side_effect=OSError):
            return launcher.physical_root()

    def test_root_from_nix_config(self):
        self.assertEqual(self.root("a = b\nstore = local?root=/r/x&foo=1\n"), "/r/x")
        self.assertEqual(self.root("  store=local?root=/r;x"), "/r")

    def test_no_root(self):
        for text in ("experimental-features = flakes", "store = daemon", "# store = local?root=/r", ""):
            self.assertIsNone(self.root(text))

    def test_root_from_physical_path(self):
        self.assertEqual(self.root("", "/raid/n/root/nix/store/x/bin/cvd"), "/raid/n/root")
