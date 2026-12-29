"""Tests for PTS-gated compositor audio output."""

import unittest
import threading
from collections import deque
from unittest.mock import patch

from src.audio_policy import PresentationClock, samples_before_pts
from src.stream_resilience import presentation_target

try:
    import numpy as np
    from src.channel import Channel, AUDIO_RATE
except ModuleNotFoundError:
    np = None
    Channel = None
    AUDIO_RATE = None


class AudioPolicyTests(unittest.TestCase):
    def test_presentation_clock_does_not_advance_until_video_is_marked_presented(self):
        clock = PresentationClock(10.0)

        self.assertEqual(clock.presented_until(), 10.0)
        clock.mark_presented(10.5)
        self.assertEqual(clock.presented_until(), 10.5)

    def test_allows_samples_without_pts(self):
        self.assertEqual(samples_before_pts(None, 960, 5.0, 48000), 960)

    def test_holds_audio_that_starts_after_video_limit(self):
        self.assertEqual(samples_before_pts(5.2, 960, 5.1, 48000), 0)

    def test_limits_chunk_at_video_boundary(self):
        self.assertEqual(samples_before_pts(5.0, 960, 5.01, 48000), 480)

    def test_holds_ahead_audio_until_video_reaches_its_pts(self):
        video_pts = 5.0
        for lead in (0.25, 0.5):
            with self.subTest(lead=lead):
                audio_pts = video_pts + lead
                self.assertEqual(samples_before_pts(audio_pts, 960, video_pts, 48000), 0)
                self.assertEqual(samples_before_pts(audio_pts, 960, audio_pts, 48000), 0)
                self.assertEqual(samples_before_pts(audio_pts, 960, audio_pts + 0.01, 48000), 480)

    def test_preroll_holds_audio_until_video_pts(self):
        pts, wall, target = presentation_target(None, None, 5.0, 10.0, 0.15)
        self.assertEqual(samples_before_pts(5.0, 960, target, 48000), 0)
        _, _, target = presentation_target(pts, wall, 5.0, 10.16, 0.15)
        self.assertAlmostEqual(target, 5.01)
        self.assertEqual(samples_before_pts(5.0, 960, target, 48000), 480)

    @unittest.skipUnless(np is not None, "compositor runtime dependencies unavailable")
    def test_take_limits_partial_chunk_without_overfilling_output(self):
        track = Channel.__new__(Channel)
        track.alock = threading.Lock()
        track.aframes = [(5.0, np.ones((100, 2), np.int16))]
        track.abuffered = 100
        track.last_taken_pts = None

        pcm = track.take(980, 5.0 + 85 / AUDIO_RATE)

        self.assertTrue(np.all(pcm[:85] == 1))
        self.assertTrue(np.all(pcm[85:] == 0))
        self.assertEqual(track.aframes[0][0], 5.0 + 85 / AUDIO_RATE)
        self.assertEqual(track.aframes[0][1].shape, (15, 2))
        self.assertEqual(track.abuffered, 15)

    @unittest.skipUnless(np is not None, "compositor runtime dependencies unavailable")
    def test_take_resumes_from_a_rebased_audio_pts_limit(self):
        track = Channel.__new__(Channel)
        track.alock = threading.Lock()
        track.aframes = [(5.6, np.ones((100, 2), np.int16))]
        track.abuffered = 100
        track.last_taken_pts = None

        pcm = track.take(100, 5.6 + 100 / AUDIO_RATE)

        self.assertTrue(np.all(pcm == 1))
        self.assertEqual(track.abuffered, 0)

    @unittest.skipUnless(np is not None, "compositor runtime dependencies unavailable")
    def test_align_trims_the_stale_front_of_a_chunk(self):
        track = Channel.__new__(Channel)
        track.alock = threading.Lock()
        track.aframes = [(5.0, np.ones((100, 2), np.int16))]
        track.abuffered = 100
        track.last_taken_pts = 4.7

        track._align_to_pts(5.0 + 85 / AUDIO_RATE)

        self.assertEqual(track.aframes[0][0], 5.0 + 85 / AUDIO_RATE)
        self.assertEqual(track.aframes[0][1].shape, (15, 2))
        self.assertEqual(track.abuffered, 15)
        self.assertIsNone(track.last_taken_pts)

        pcm = track.take(15, 5.0 + 100 / AUDIO_RATE)

        self.assertTrue(np.all(pcm == 1))
        self.assertEqual(track.last_taken_pts, 5.0 + 100 / AUDIO_RATE)

    @unittest.skipUnless(np is not None, "compositor runtime dependencies unavailable")
    def test_presentation_pts_uses_the_video_clock(self):
        track = Channel.__new__(Channel)
        track.vlock = threading.Lock()
        track.present_pts = 100.0
        track.present_wall = 10.0

        self.assertEqual(track.presentation_pts_now(10.125), 100.125)

    @unittest.skipUnless(np is not None, "compositor runtime dependencies unavailable")
    def test_preroll_keeps_video_and_audio_on_same_anchor(self):
        track = Channel.__new__(Channel)
        track.vlock = threading.Lock()
        track.latest = "new frame"
        track.fallback = "fallback"
        track.display = track.fallback
        track.fresh_until = 100.0
        track.vframes = deque([(100.0, "new frame")])
        track._queue_stall_since = None
        track.present_pts = track.present_wall = None
        track.presentation_stats = None
        with patch("src.channel.time.monotonic", return_value=10.0):
            self.assertEqual(track.current_at(10.0), "fallback")
            self.assertAlmostEqual(track.presentation_pts_now(10.0), 99.85)
            self.assertEqual(track.current_at(10.151), "new frame")
            self.assertAlmostEqual(track.presentation_pts_now(10.151), 100.001)


if __name__ == "__main__":
    unittest.main()
