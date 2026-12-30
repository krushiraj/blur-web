import os
import tempfile
import unittest
from pathlib import Path

import config


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["BLUR_LAUNCHER_CONFIG"] = str(self.root / "config.json")

    def tearDown(self):
        os.environ.pop("BLUR_LAUNCHER_CONFIG", None)
        self.tmp.cleanup()

    def _make_game(self, name="Blur.exe", content=b"fake blur"):
        game = self.root / "My Games" / "Blur"
        (game / "cache").mkdir(parents=True, exist_ok=True)
        exe = game / name
        exe.write_bytes(content)
        return game, exe

    def test_resolve_game_folder(self):
        game, exe = self._make_game()
        res = config.resolve_game(str(game))
        self.assertTrue(res["ok"])
        self.assertEqual(res["gamePath"], str(game.resolve()))
        self.assertEqual(res["exePath"], str(exe.resolve()))
        self.assertTrue(res["cachePresent"])
        self.assertFalse(res["hashMatches"])

    def test_resolve_game_nested(self):
        game = self.root / "install"
        nested = game / "deep" / "dir"
        nested.mkdir(parents=True)
        exe = nested / "blur.exe"
        exe.write_bytes(b"x")
        res = config.resolve_game(str(game))
        self.assertTrue(res["ok"])
        self.assertEqual(res["exePath"], str(exe.resolve()))

    def test_depth_limit(self):
        game = self.root / "install"
        deep = game / "a" / "b" / "c" / "d"
        deep.mkdir(parents=True)
        (deep / "Blur.exe").write_bytes(b"x")
        res = config.resolve_game(str(game))
        self.assertFalse(res["ok"])

    def test_validate_blocks_bad_hash_without_force(self):
        game, _ = self._make_game()
        crt = game / "msvcr90.dll"
        crt.write_bytes(b"bad")
        v = config.validate_game(str(game), crt_path=str(crt), force=False)
        self.assertFalse(v["ok"])
        self.assertTrue(any("Unsupported Blur.exe build" in b for b in v["blocking"]))

    def test_validate_force_allows_bad_hash(self):
        game, _ = self._make_game()
        crt = game / "msvcr90.dll"
        crt.write_bytes(b"bad")
        v = config.validate_game(str(game), crt_path=str(crt), force=True)
        # hash mismatch warning but no block for hash mismatch; crt mismatch is warning and still selected? crt hash mismatch with force is accepted by resolve_crt
        self.assertTrue(any("Unsupported Blur.exe build" in w for w in v["warnings"]))
        self.assertTrue(v["ok"])

    def test_crt_autodetect_in_game_dir(self):
        game, _ = self._make_game()
        crt = game / "msvcr90.dll"
        crt.write_bytes(b"crt")
        res = config.resolve_crt(game, None, force=True)
        self.assertEqual(res["effectivePath"], str(crt.resolve()))
        self.assertEqual(res["source"], "game-dir")

    def test_validate_warns_when_cinematics_are_missing(self):
        game, _ = self._make_game()
        movies = game / "UI" / "movies"
        movies.mkdir(parents=True)
        (movies / "atvi.bik").write_bytes(b"bik")
        crt = game / "msvcr90.dll"
        crt.write_bytes(b"crt")
        v = config.validate_game(str(game), force=True)
        self.assertTrue(v["ok"])
        self.assertEqual(v["movieCount"], 1)
        self.assertEqual(v["expectedMovies"], config.EXPECTED_MOVIES)
        self.assertTrue(any("Bink cinematics" in w for w in v["warnings"]))

    def test_resolve_game_counts_cinematics_case_insensitively(self):
        game, _ = self._make_game()
        movies = game / "ui" / "Movies"
        movies.mkdir(parents=True)
        (movies / "01_Career.BIK").write_bytes(b"bik")
        (movies / "readme.txt").write_bytes(b"txt")
        res = config.resolve_game(str(game))
        self.assertEqual(res["movieCount"], 1)

    def test_validate_extracted_zip_layout(self):
        game, exe = self._make_game()
        redist = game.parent / "vcredist_x86.exe"
        redist.write_bytes(b"exe")
        v = config.validate_game(str(game), force=True)
        self.assertTrue(v["ok"])
        self.assertEqual(v["crt"]["effectivePath"], str(redist.resolve()))
        self.assertEqual(v["crt"]["source"], "parent")
        self.assertEqual(v["crt"]["kind"], "redist")

    def test_crt_accepts_vcredist_exe(self):
        game, _ = self._make_game()
        redist = game / "vcredist_x86.exe"
        redist.write_bytes(b"exe")
        res = config.resolve_crt(game, str(redist), force=False)
        self.assertEqual(res["kind"], "redist")
        self.assertEqual(res["effectivePath"], str(redist.resolve()))

    def test_crt_rejects_other_exe(self):
        game, exe = self._make_game()
        res = config.validate_game(str(game), crt_path=str(exe), force=True)
        self.assertFalse(res["ok"])
        self.assertIn("Choose msvcr90.dll or vcredist_x86.exe.", res["blocking"])

    def test_space_in_path(self):
        game = self.root / "My Games Folder" / "Blur Install"
        (game / "cache").mkdir(parents=True)
        exe = game / "Blur.exe"
        exe.write_bytes(b"x")
        res = config.resolve_game(str(game))
        self.assertTrue(res["ok"])
        self.assertIn("My Games Folder", res["gamePath"])


if __name__ == "__main__":
    unittest.main()
