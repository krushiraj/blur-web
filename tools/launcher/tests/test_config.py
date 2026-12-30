import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.tmp.name) / "config.json"
        os.environ["BLUR_LAUNCHER_CONFIG"] = str(self.cfg_path)

    def tearDown(self):
        os.environ.pop("BLUR_LAUNCHER_CONFIG", None)
        self.tmp.cleanup()

    def test_defaults_when_missing(self):
        cfg, meta = config.load_config()
        self.assertFalse(meta["recovered"])
        self.assertEqual(cfg["version"], 1)
        self.assertEqual(cfg["play"]["port"], 8765)
        self.assertTrue(cfg["setup"]["webgpu"])

    def test_auto_detect_game_next_to_launcher(self):
        root = Path(self.tmp.name) / "repo"
        game = root / "Blur"
        game.mkdir(parents=True)
        (game / "Blur.exe").write_bytes(b"x")
        self.assertEqual(config.auto_detect_game(root), str(game.resolve()))

        root.mkdir(exist_ok=True)
        (root / "blur.exe").write_bytes(b"x")
        self.assertEqual(config.auto_detect_game(root), str(root.resolve()))

    def test_auto_detect_game_from_extracted_zip_folder(self):
        root = Path(self.tmp.name) / "repo"
        game = root / "Blur_Win_EN_Full-Rip" / "BLUR"
        game.mkdir(parents=True)
        (game / "Blur.exe").write_bytes(b"x")
        (game.parent / "vcredist_x86.exe").write_bytes(b"y")
        self.assertEqual(config.auto_detect_game(root), str(game.resolve()))

    def test_auto_detect_ignores_deep_and_hidden_dirs(self):
        root = Path(self.tmp.name) / "repo"
        (root / ".hidden").mkdir(parents=True)
        (root / ".hidden" / "Blur.exe").write_bytes(b"x")
        (root / "a" / "b" / "c").mkdir(parents=True)
        (root / "a" / "b" / "c" / "Blur.exe").write_bytes(b"x")
        self.assertIsNone(config.auto_detect_game(root))

    def test_load_config_prefills_auto_detected_game(self):
        root = Path(self.tmp.name) / "repo"
        game = root / "Blur"
        game.mkdir(parents=True)
        (game / "Blur.exe").write_bytes(b"x")
        with mock.patch.object(config, "ROOT", root):
            cfg, meta = config.load_config()
        self.assertFalse(meta["recovered"])
        self.assertEqual(cfg["gamePath"], str(game.resolve()))

    def test_save_and_reload(self):
        cfg = config.default_config()
        cfg["gamePath"] = "/tmp/Blur"
        cfg["play"]["playerName"] = "Krushi"
        cfg["setup"]["jobs"] = 8
        saved = config.save_config(cfg)
        loaded, meta = config.load_config()
        self.assertEqual(saved["gamePath"], "/tmp/Blur")
        self.assertEqual(loaded["gamePath"], "/tmp/Blur")
        self.assertEqual(loaded["setup"]["jobs"], 8)
        self.assertFalse(meta["recovered"])

    def test_corrupt_config_recovers(self):
        self.cfg_path.parent.mkdir(parents=True, exist_ok=True)
        self.cfg_path.write_text("{not json")
        cfg, meta = config.load_config()
        self.assertTrue(meta["recovered"])
        self.assertEqual(cfg["version"], 1)
        backups = list(self.cfg_path.parent.glob("config.json.corrupt-*"))
        self.assertTrue(backups)

    def test_sanitize_name(self):
        self.assertEqual(config.sanitize_name("Krushi Raj!!!"), "Krushi Raj")
        self.assertEqual(config.sanitize_name("averyverylongplayername"), "averyverylongpl")
        self.assertEqual(config.sanitize_name("  _-OK_-  "), "_-OK_-")
        self.assertEqual(config.sanitize_name("???"), "")

    def test_hash_constants_match_setup(self):
        setup = (config.ROOT / "setup.sh").read_text()
        self.assertIn(f'BLUR_SHA256={config.BLUR_SHA256}', setup)
        self.assertIn(f'CRT_SHA256={config.CRT_SHA256}', setup)

    def test_sanitize_config_clamps_and_filters(self):
        raw = {
            "version": 99,
            "gamePath": "  /Games/Blur  ",
            "crtPath": "   ",
            "setup": {"webgpu": False, "jobs": 9999, "installDeps": "yes"},
            "play": {"renderer": "webgl2", "port": 80, "playerName": "Bad!Name!", "hud": True, "lan": "no"},
        }
        cfg = config.sanitize_config(raw)
        self.assertEqual(cfg["gamePath"], "/Games/Blur")
        self.assertIsNone(cfg["crtPath"])
        self.assertFalse(cfg["setup"]["webgpu"])
        self.assertEqual(cfg["setup"]["jobs"], 256)
        self.assertTrue(cfg["setup"]["installDeps"])  # invalid type keeps default
        self.assertEqual(cfg["play"]["renderer"], "webgl2")
        self.assertEqual(cfg["play"]["port"], 1024)
        self.assertEqual(cfg["play"]["playerName"], "BadName")
        self.assertTrue(cfg["play"]["hud"])
        self.assertFalse(cfg["play"]["lan"])


if __name__ == "__main__":
    unittest.main()
