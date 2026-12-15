"""FFmpeg input queue compatibility for software and GPU compositors."""

import subprocess
import unittest
from unittest.mock import patch

from src import parameters


class InputQueueTests(unittest.TestCase):
    def tearDown(self):
        parameters._input_queue_supported.cache_clear()

    def test_probe_handles_supported_unsupported_and_missing_ffmpeg(self):
        for result, expected in (
            (subprocess.CompletedProcess([], 0), True),
            (subprocess.CompletedProcess([], 1), False),
            (FileNotFoundError(), False),
            (subprocess.TimeoutExpired("ffmpeg", 5), False),
        ):
            with self.subTest(result=result):
                parameters._input_queue_supported.cache_clear()
                with patch("src.parameters.subprocess.run") as run:
                    if isinstance(result, Exception):
                        run.side_effect = result
                    else:
                        run.return_value = result
                    self.assertEqual(parameters._input_queue_supported(), expected)
                    self.assertEqual(parameters._input_queue_supported(), expected)
                    run.assert_called_once()

    def test_queue_options_cover_all_inputs_only_when_supported(self):
        cfg = {"fps": "30", "tiles": [{"x": 0, "y": 0}, {"x": 640, "y": 0}]}
        for supported in (True, False):
            with self.subTest(supported=supported), patch.object(
                parameters, "_input_queue_supported", return_value=supported,
            ):
                cpu = parameters.build_encoder_cmd(cfg, 1280, 720, [5, 6])
                gpu = parameters.build_encoder_cmd(
                    cfg, 1280, 720, [5, 6], [(3, 640, 720), (4, 640, 720)],
                    {"name": "cuda", "init": []},
                )
                for cmd, sizes in ((cpu, ["512", "512", "512"]),
                                   (gpu, ["8", "8", "512", "512"])):
                    actual = [cmd[i + 1] for i, arg in enumerate(cmd)
                              if arg == "-thread_queue_size"]
                    self.assertEqual(actual, sizes if supported else [])


if __name__ == "__main__":
    unittest.main()
