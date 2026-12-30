import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config
import server


class ServerStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["BLUR_LAUNCHER_CONFIG"] = str(self.root / "config.json")

    def tearDown(self):
        os.environ.pop("BLUR_LAUNCHER_CONFIG", None)
        self.tmp.cleanup()

    def test_get_cfg_auto_detects_game_copied_after_startup(self):
        game = self.root / "BLUR"
        with mock.patch.object(server, "ROOT", self.root), mock.patch.object(config, "ROOT", self.root), \
                mock.patch.object(config, "_prefill_from_setup"), \
                mock.patch.object(server, "auto_detect_game", return_value=str(game)), \
                mock.patch.object(config, "auto_detect_game", return_value=str(game)):
            state = server.LauncherState()
            self.assertEqual(state.get_cfg()["gamePath"], str(game))
            self.assertTrue(state.state_payload()["derived"]["autoDetectedGame"])


if __name__ == "__main__":
    unittest.main()
