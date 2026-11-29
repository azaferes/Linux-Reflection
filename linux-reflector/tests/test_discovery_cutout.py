"""mDNS fallback order and screen cutout per iPhone model (no network, no GUI needed)."""
import ast
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import zeroconf  # noqa: F401
except ImportError:  # keep the test runnable without the real package
    stub = types.ModuleType("zeroconf")
    stub.IPVersion = types.SimpleNamespace(V4Only=1)
    stub.ServiceInfo = lambda *a, **k: types.SimpleNamespace(args=a, kwargs=k)
    stub.Zeroconf = object
    sys.modules["zeroconf"] = stub

from linux_reflector import discovery  # noqa: E402


def load_screen_cutout():
    """Pull the pure function out of ui.py so the test does not need Qt."""
    src = (ROOT / "linux_reflector" / "ui.py").read_text(encoding="utf-8")
    node = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "screen_cutout")
    ns = {"re": __import__("re")}
    exec(compile(ast.Module([node], []), "ui.py", "exec"), ns)
    return ns["screen_cutout"]


class Settings(dict):
    raop_prefix = "AABBCCDDEEFF"
    device_id = "aa:bb:cc:dd:ee:ff"


class AdvertiserTests(unittest.TestCase):
    def make(self, fail_first):
        calls = []

        class FakeZc:
            def __init__(self, interfaces=None, ip_version=None):
                calls.append(interfaces)
                if len(calls) <= fail_first:
                    raise OSError("boom")
                self.closed = False

            def register_service(self, info, allow_name_change=False):
                pass

            def close(self):
                self.closed = True

        adv = discovery.Advertiser(Settings(name="My.PC"), "00" * 32, 7000)
        patches = (mock.patch.object(discovery, "Zeroconf", FakeZc),
                   mock.patch.object(discovery, "local_ipv4_addresses", return_value=["192.168.1.5"]))
        return adv, calls, patches

    def run_start(self, fail_first):
        adv, calls, patches = self.make(fail_first)
        with patches[0], patches[1]:
            adv.start()
        return adv, calls

    def test_first_attempt_ok(self):
        adv, calls = self.run_start(0)
        self.assertEqual(calls, [None])
        self.assertIsNotNone(adv.zc)

    def test_falls_back_to_lan_address_only(self):
        adv, calls = self.run_start(1)
        self.assertEqual(calls, [None, ["192.168.1.5"]])

    def test_third_attempt_uses_own_host_and_safe_name(self):
        adv, calls = self.run_start(2)
        self.assertEqual(len(calls), 3)
        self.assertEqual(adv.infos[0].kwargs["server"], "linux-reflector-aabbccddeeff.local.")
        self.assertTrue(adv.infos[0].args[1].startswith("My-PC."))

    def test_all_fail_raises_with_reason(self):
        adv, calls, patches = self.make(3)
        with patches[0], patches[1]:
            with self.assertRaises(RuntimeError) as cm:
                adv.start()
        self.assertIn("boom", str(cm.exception))


class RunInThreadTests(unittest.TestCase):
    def run_coro(self, make):
        import asyncio

        async def main():
            return await make(asyncio.get_running_loop())

        return asyncio.run(main())

    def test_result(self):
        from linux_reflector import net

        self.assertEqual(self.run_coro(lambda loop: net.run_in_thread(loop, lambda a, b: a + b, 2, 3)), 5)

    def test_exception_is_raised_in_the_caller(self):
        from linux_reflector import net

        def boom():
            raise ValueError("nope")

        with self.assertRaises(ValueError):
            self.run_coro(lambda loop: net.run_in_thread(loop, boom))

    def test_works_when_asyncios_default_executor_is_broken(self):
        """Python 3.15 failure seen in the wild: concurrent.futures.ThreadPoolExecutor is not callable."""
        import concurrent.futures

        from linux_reflector import net

        with mock.patch.object(concurrent.futures, "ThreadPoolExecutor", object()):
            with self.assertRaises(TypeError):  # the default executor really is unusable here
                self.run_coro(lambda loop: loop.run_in_executor(None, int))
            self.assertEqual(self.run_coro(lambda loop: net.run_in_thread(loop, int, "7")), 7)


class SettingsNameTests(unittest.TestCase):
    def test_fqdn_default_name_is_shortened(self):
        import json
        import tempfile

        from linux_reflector import config

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "APP_DIR", Path(tmp)), \
                mock.patch.object(config.socket, "gethostname", return_value="pc1.res6.example.com"):
            path = Path(tmp) / "settings.json"
            path.write_text(json.dumps({"name": "pc1.res6.example.com"}))
            self.assertEqual(config.Settings(path)["name"], "pc1")
            path.write_text(json.dumps({"name": "My Chosen.Name"}))
            self.assertEqual(config.Settings(path)["name"], "My Chosen.Name")


class PcNameTests(unittest.TestCase):
    def name(self, host, pretty="", user="aaron"):
        from linux_reflector import config

        with mock.patch.object(config.socket, "gethostname", return_value=host), \
                mock.patch.object(config, "pretty_hostname", return_value=pretty), \
                mock.patch.object(config.getpass, "getuser", return_value=user):
            return config.default_pc_name()

    def test_device_name_wins(self):
        self.assertEqual(self.name("syn-2603-8003-2e40-27fc-0000-0000-0000-167a.res6.spectrum.com", "Aaron's Desktop"),
                         "Aaron's Desktop")

    def test_readable_hostname_is_kept(self):
        self.assertEqual(self.name("workstation.lan"), "workstation")

    def test_generated_hostnames_become_users_pc(self):
        for host in ("syn-2603-8003-2e40-27fc-0000-0000-0000-167a.res6.spectrum.com", "localhost", "localhost-live",
                     "fedora", "dhcp-10-0-0-5-a1b2-c3d4"):
            self.assertEqual(self.name(host), "Aaron's Linux PC", host)

    def test_root_gets_plain_name(self):
        self.assertEqual(self.name("localhost", user="root"), "Linux PC")

    def test_pretty_hostname_parsing(self):
        from linux_reflector import config

        for raw, want in (('PRETTY_HOSTNAME="Aaron\'s PC"', "Aaron's PC"), ("PRETTY_HOSTNAME=Study", "Study"),
                          ("ICON_NAME=computer", "")):
            with mock.patch.object(config.Path, "read_text", return_value=f"CHASSIS=desktop\n{raw}\n"):
                self.assertEqual(config.pretty_hostname(), want)

    def test_settings_replace_old_generated_name_but_keep_typed_one(self):
        import json
        import tempfile

        from linux_reflector import config

        host = "syn-2603-8003-2e40.res6.example.com"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "APP_DIR", Path(tmp)), \
                mock.patch.object(config.socket, "gethostname", return_value=host), \
                mock.patch.object(config, "pretty_hostname", return_value=""), \
                mock.patch.object(config.getpass, "getuser", return_value="aaron"):
            path = Path(tmp) / "settings.json"
            for old in (host, host.split(".")[0]):
                path.write_text(json.dumps({"name": old}))
                self.assertEqual(config.Settings(path)["name"], "Aaron's Linux PC")
            path.write_text(json.dumps({"name": "Living Room"}))
            self.assertEqual(config.Settings(path)["name"], "Living Room")


class CutoutTests(unittest.TestCase):
    def test_models(self):
        f = load_screen_cutout()
        cases = {
            "iPhone14,7": "notch",   # iPhone 14
            "iPhone14,8": "notch",   # 14 Plus
            "iPhone13,2": "notch",   # 12
            "iPhone14,5": "notch",   # 13
            "iPhone15,2": "island",  # 14 Pro
            "iPhone15,4": "island",  # 15
            "iPhone17,1": "island",  # 16 Pro
            "iPhone17,5": "notch",   # 16e
            "iPhone18,3": "island",  # 17 family
            "iPhone14,6": "none",    # SE 3
            "iPhone12,8": "none",    # SE 2
            "iPhone9,1": "none",     # 7
            "": "none",
            "AppleTV3,2": "none",
        }
        for model, want in cases.items():
            self.assertEqual(f(model), want, model)


if __name__ == "__main__":
    unittest.main()
