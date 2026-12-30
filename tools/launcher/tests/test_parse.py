import unittest

from jobs import build_play_cmd, build_setup_cmd, parse_stage_line, strip_ansi


class ParseTests(unittest.TestCase):
    def test_strip_ansi(self):
        self.assertEqual(strip_ansi("\x1b[31mhello\x1b[0m"), "hello")

    def test_parse_stage_numbered(self):
        self.assertEqual(parse_stage_line("==> 3/9 msvcr90.dll"), {"step": 3, "total": 9, "title": "msvcr90.dll"})

    def test_parse_stage_optional(self):
        self.assertEqual(parse_stage_line("==> optional: offline shader cache"), {"step": None, "total": 9, "title": "optional: offline shader cache"})

    def test_parse_non_stage(self):
        self.assertIsNone(parse_stage_line("just a line"))

    def test_build_setup_cmd(self):
        cfg = {
            "setup": {"installDeps": True, "webgpu": True, "shaders": False, "interpOnly": False, "force": False, "jobs": 8},
            "play": {},
        }
        validation = {"exePath": "/Games/Blur/Blur.exe", "crt": {"effectivePath": "/Games/Blur/msvcr90.dll"}}
        cmd = build_setup_cmd(cfg, validation)
        self.assertIn("--yes", cmd)
        self.assertIn("--webgpu", cmd)
        self.assertIn("--jobs", cmd)
        self.assertIn("8", cmd)
        self.assertIn("/Games/Blur/msvcr90.dll", cmd)
        self.assertEqual(cmd[1], "/Games/Blur/Blur.exe")

    def test_build_setup_cmd_skip_deps_interp_force(self):
        cfg = {
            "setup": {"installDeps": False, "webgpu": False, "shaders": True, "interpOnly": True, "force": True, "jobs": None},
            "play": {},
        }
        validation = {"exePath": "/g/Blur.exe", "crt": {"effectivePath": None}}
        cmd = build_setup_cmd(cfg, validation)
        self.assertIn("--skip-deps", cmd)
        self.assertIn("--shaders", cmd)
        self.assertIn("--interp-only", cmd)
        self.assertIn("--force", cmd)
        self.assertNotIn("--crt", cmd)

    def test_build_play_cmd(self):
        cfg = {"play": {"renderer": "webgl2", "hud": True, "lan": True, "share": False, "playerName": "Krushi!"}}
        cmd, name = build_play_cmd(cfg, 9000)
        self.assertIn("--port", cmd)
        self.assertIn("9000", cmd)
        self.assertIn("--no-open", cmd)
        self.assertIn("--webgl2", cmd)
        self.assertIn("--hud", cmd)
        self.assertIn("--lan", cmd)
        self.assertIn("--name", cmd)
        self.assertEqual(name, "Krushi")


if __name__ == "__main__":
    unittest.main()
