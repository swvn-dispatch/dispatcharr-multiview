"""Existing custom backgrounds remain confined to plugin storage."""
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch
from src import server, storage

class BackgroundSecurityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.instance = types.SimpleNamespace(data_dir=str(Path(self.directory.name) / "data"), storage=storage)

    def test_worker_ignores_traversal_background(self):
        instance = server.MultiviewServer("127.0.0.1", 9292, self.instance.data_dir)
        settings = {"multiview_custom_layouts": {"style": {"background_image": "../../secret"}}}
        tiles = [{"id": 1, "name": "One"}, {"id": 2, "name": "Two"}]
        rects = [(0, 0, 100, 100, "center", "center"), (100, 0, 100, 100, "center", "center")]
        with patch.object(server._layouts, "tile_rects", return_value=rects), self.assertLogs(server.logger, level="WARNING"):
            cfg = instance._worker_config(tiles, "custom:style", "0", settings)
        self.assertIsNone(cfg["background"])
