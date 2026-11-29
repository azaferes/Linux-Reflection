"""install.sh / uninstall.sh in a throw-away home directory (no packages, no network)."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ("install.sh", "uninstall.sh", "run.sh")


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.app = self.home / "Programs" / "linux-reflector"
        self.home.mkdir()
        shutil.copytree(ROOT, self.app, ignore=shutil.ignore_patterns(".git", "__pycache__", "assets"))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        self.env.update(HOME=str(self.home))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def sh(self, *args, stdin=subprocess.DEVNULL):
        return subprocess.run(["bash", *args], cwd=self.app, env=self.env, stdin=stdin,
                              capture_output=True, text=True, timeout=120)

    def make_leftovers(self):
        h = self.home
        files = [
            h / ".config/linux-reflector/settings.json", h / ".local/state/linux-reflector/linux_reflector.log",
            h / ".cache/linux-reflector/x", h / ".local/share/linux-reflector/venv/bin/python",
            h / "Pictures/Linux Reflector/iPhone 1.png",
            h / ".config/iphone-mirror/settings.json", h / ".local/share/iphone-mirror/venv/bin/python",
            h / ".local/share/applications/iphone-mirror.desktop",
            h / ".local/share/icons/hicolor/scalable/apps/iphone-mirror.svg",
            h / "Pictures/iPhone Mirror/old.png", h / "Downloads/WebDriverAgentRunner.ipa",
            h / ".pymobiledevice3/pair.plist",
        ]
        for f in files:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("x")
        return files

    def make_decoys(self):
        h = self.home
        decoys = [h / "Documents/keep.txt", h / "Pictures/holiday.png", h / ".config/other-app/conf",
                  h / "Downloads/other.zip", h / ".local/share/other-app/data"]
        for f in decoys:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("keep me")
        return decoys

    def test_scripts_parse(self):
        for name in SCRIPTS:
            r = self.sh("-n", name)
            self.assertEqual(r.returncode, 0, f"{name}: {r.stderr}")

    def test_install_without_deps_creates_entry_icons_and_launcher(self):
        r = self.sh("install.sh", "--no-deps")
        self.assertEqual(r.returncode, 0, r.stderr)
        desktop = (self.home / ".local/share/applications/linux-reflector.desktop").read_text()
        self.assertIn("Name=Linux Reflector", desktop)
        self.assertIn(f"Exec={self.app}/run.sh", desktop)
        for size in (512, 256, 128, 64, 48, 32):
            icon = self.home / f".local/share/icons/hicolor/{size}x{size}/apps/linux-reflector.png"
            self.assertTrue(icon.read_bytes().startswith(b"\x89PNG"), icon)
        launcher = self.home / ".local/bin/linux-reflector"
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertIn(f'exec "{self.app}/run.sh"', launcher.read_text())

    def test_uninstall_removes_everything_and_nothing_else(self):
        self.assertEqual(self.sh("install.sh", "--no-deps").returncode, 0)
        gone = self.make_leftovers()
        decoys = self.make_decoys()
        r = self.sh("uninstall.sh", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        everything = gone + [
            self.home / ".local/share/applications/linux-reflector.desktop", self.home / ".local/bin/linux-reflector",
            self.home / ".local/share/icons/hicolor/512x512/apps/linux-reflector.png",
            self.home / ".config/linux-reflector", self.home / ".local/share/linux-reflector",
            self.home / "Pictures/Linux Reflector", self.home / ".pymobiledevice3", self.app,
        ]
        for p in everything:
            self.assertFalse(p.exists(), f"still there: {p}")
        for d in decoys:
            self.assertTrue(d.exists(), f"wrongly deleted: {d}")
        self.assertTrue(self.home.exists())

    def test_uninstall_without_yes_and_without_terminal_deletes_nothing(self):
        self.assertEqual(self.sh("install.sh", "--no-deps").returncode, 0)
        r = self.sh("uninstall.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--yes", r.stderr)
        self.assertTrue((self.app / "uninstall.sh").exists())
        self.assertTrue((self.home / ".local/share/applications/linux-reflector.desktop").exists())

    def test_uninstall_confirmation_prompt(self):
        self.assertEqual(self.sh("install.sh", "--no-deps").returncode, 0)
        no = subprocess.run(["bash", "uninstall.sh"], cwd=self.app, env=self.env, input="n\n", capture_output=True,
                            text=True, timeout=60)
        # no terminal on stdin: refuses before asking, so a stray 'y' cannot delete anything either
        self.assertNotEqual(no.returncode, 0)
        self.assertTrue(self.app.exists())

    def test_nothing_to_remove_is_not_an_error(self):
        lone = self.tmp / "elsewhere"
        lone.mkdir()
        shutil.copy(ROOT / "uninstall.sh", lone / "uninstall.sh")
        r = subprocess.run(["bash", "uninstall.sh", "--yes"], cwd=lone, env=self.env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing found", r.stdout)
        self.assertTrue(lone.exists())  # not a Linux Reflector folder: left alone


if __name__ == "__main__":
    unittest.main()
