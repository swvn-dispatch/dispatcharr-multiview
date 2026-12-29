"""Recovery from a full presentation queue without changing the audio clock."""

import unittest
from unittest.mock import Mock, patch

try:
    import numpy as np
    from src.channel import Channel, VIDEO_QUEUE_FRAMES
except ModuleNotFoundError:
    np = None
    Channel = None


@unittest.skipUnless(Channel is not None, "compositor runtime dependencies unavailable")
class PresentationStallTests(unittest.TestCase):
    def setUp(self):
        self.channel = Channel({
            "url": "unused", "x": 0, "y": 0, "w": 2, "h": 2,
            "name": "test", "audio": True, "output_fps": "60",
        })
        self.channel.latest = "latest"
        self.channel.display = "held"
        self.channel.fresh_until = 1000
        self.channel.present_pts = 0.0
        self.channel.present_wall = 0.0
        self.channel.vframes.extend((100 + i / 60, i) for i in range(VIDEO_QUEUE_FRAMES))
        self.channel.reconnect = Mock(wraps=self.channel.reconnect)

    def present(self, wall_time):
        with patch("src.channel.time.monotonic", return_value=wall_time):
            return self.channel.current_at(wall_time)

    def test_active_full_queue_requests_only_one_reconnect(self):
        self.assertEqual(self.present(1), "held")
        self.channel._video_queue_overflows += 1
        self.assertEqual(self.present(1.9), "held")
        self.channel.reconnect.assert_not_called()
        self.assertEqual(self.present(2.1), "held")
        self.assertEqual(self.present(3.1), "held")
        self.channel.reconnect.assert_called_once_with()
        self.assertTrue(self.channel._reconnect_event.is_set())
        self.assertEqual((self.channel.present_pts, self.channel.present_wall), (0.0, 0.0))

    def test_full_queue_without_new_frames_does_not_reconnect(self):
        self.present(1)
        self.present(10)
        self.channel.reconnect.assert_not_called()

    def test_presentation_progress_clears_stall_timer(self):
        self.present(1)
        self.channel._video_queue_overflows += 1
        self.channel.vframes.clear()
        self.channel.vframes.append((1.5, "fresh"))
        self.assertEqual(self.present(1.5), "fresh")
        self.channel.vframes.extend((100 + i / 60, i) for i in range(VIDEO_QUEUE_FRAMES))
        self.present(2.1)
        self.channel.reconnect.assert_not_called()

    def test_existing_reconnect_resets_video_and_audio_together(self):
        self.channel.aframes = [(0.0, np.ones((100, 2), dtype=np.int16))]
        self.channel.abuffered = 100
        self.channel.last_taken_pts = 0.1
        self.present(1)
        self.channel._video_queue_overflows += 1
        self.present(2.1)
        self.channel.reconnect.assert_called_once_with()

        self.channel._begin_recovery("connection opened")
        self.assertIsNone(self.channel.presentation_pts_now(2.1))
        self.assertEqual(self.channel.audio_status()[:2], (None, 0))
        self.assertEqual(self.channel.aframes, [])
        self.assertFalse(self.channel._queue_reconnect_requested)

        self.channel.vframes.append((200.0, "recovered"))
        self.present(3.0)
        self.assertAlmostEqual(self.channel.presentation_pts_now(3.0), 199.85)
        self.assertEqual(self.present(3.16), "recovered")
        self.assertAlmostEqual(self.channel.presentation_pts_now(3.16), 200.01)
