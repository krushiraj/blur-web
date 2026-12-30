import tempfile
import unittest
from pathlib import Path
from unittest import mock

import browsers
import config

SAFARI = {"name": "Safari", "supported": False}


class MacBrowserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.apps = Path(self.tmp.name)
        for p in (
            mock.patch.object(browsers.sys, "platform", "darwin"),
            mock.patch.object(browsers, "APP_DIRS", [self.apps]),
            mock.patch.object(browsers, "system_default", return_value=SAFARI),
        ):
            p.start()
            self.addCleanup(p.stop)

    def install(self, app):
        contents = self.apps / app / "Contents"
        contents.mkdir(parents=True)
        (contents / "Info.plist").touch()

    def test_nothing_installed_has_no_target(self):
        self.assertIsNone(browsers.resolve("auto")["target"])

    def test_leftover_app_folder_is_not_installed(self):
        (self.apps / "Google Chrome.app").mkdir()
        self.assertEqual(browsers.installed(), [])

    def test_auto_prefers_chrome_then_variants(self):
        self.install("Chromium.app")
        self.install("Google Chrome Beta.app")
        self.assertEqual(browsers.resolve("auto")["target"]["id"], "chrome-beta")
        self.install("Google Chrome.app")
        self.assertEqual(browsers.resolve("auto")["target"]["id"], "chrome")

    def test_explicit_choice_wins(self):
        self.install("Google Chrome.app")
        self.install("Brave Browser.app")
        self.assertEqual(browsers.resolve("brave")["target"]["id"], "brave")

    def test_removed_choice_falls_back_with_warning(self):
        self.install("Google Chrome.app")
        out = browsers.resolve("brave")
        self.assertEqual(out["target"]["id"], "chrome")
        self.assertIn("Brave is no longer installed", out["warning"])

    def test_unsupported_system_default_warns(self):
        out = browsers.resolve("system")
        self.assertEqual(out["target"]["name"], "Safari")
        self.assertIn("not supported", out["warning"])

    def test_open_url_uses_app_bundle(self):
        self.install("Google Chrome.app")
        with mock.patch.object(browsers.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertTrue(browsers.open_url("http://127.0.0.1:1/", browsers.resolve("auto")["target"]))
            self.assertEqual(run.call_args[0][0], ["open", "-a", str(self.apps / "Google Chrome.app"), "http://127.0.0.1:1/"])
            run.return_value.returncode = 1
            self.assertFalse(browsers.open_url("http://127.0.0.1:1/"))


class LinuxBrowserTests(unittest.TestCase):
    def test_finds_browser_on_path(self):
        which = lambda c: "/usr/bin/chromium" if c == "chromium" else None
        with mock.patch.object(browsers.sys, "platform", "linux"), \
                mock.patch.object(browsers, "FLATPAK_BIN_DIRS", []), \
                mock.patch.object(browsers.shutil, "which", side_effect=which):
            self.assertEqual(browsers.resolve("auto")["target"]["path"], "/usr/bin/chromium")
            self.assertIsNone(browsers.brew_path())


class BrowserConfigTests(unittest.TestCase):
    def test_unknown_browser_is_reset(self):
        for value, want in (("brave", "brave"), ("system", "system"), ("/bin/sh", "auto"), (["x"], "auto"), (None, "auto")):
            self.assertEqual(config.sanitize_config({"play": {"browser": value}})["play"]["browser"], want)


if __name__ == "__main__":
    unittest.main()
