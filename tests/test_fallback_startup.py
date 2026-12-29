"""Exercise fallback output while source connections are blocked."""

import importlib.util
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
RUNTIME_AVAILABLE = all(importlib.util.find_spec(name) for name in ("av", "numpy"))


@unittest.skipUnless(
    RUNTIME_AVAILABLE and shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "compositor dependencies unavailable",
)
class FallbackStartupTests(unittest.TestCase):
    def test_transport_stream_starts_before_sources_are_opened(self):
        config = {
            "out_w": 320, "out_h": 180, "fps": "30", "bitrate": 500,
            "preset": "ultrafast", "video_encoder": "libx264",
            "tiles": [
                {"url": "unused", "x": 0, "y": 0, "w": 160, "h": 180,
                 "name": "one", "audio": True},
                {"url": "unused", "x": 160, "y": 0, "w": 160, "h": 180,
                 "name": "two", "audio": True},
            ],
        }
        script = """
import json, sys, threading
sys.path.insert(0, 'src')
import compositor_worker as worker

original = sys.stdout
published = threading.Event()
class Output:
    @property
    def buffer(self):
        return self
    def write(self, data):
        result = original.buffer.write(data)
        original.buffer.flush()
        published.set()
        return result
    def flush(self):
        original.buffer.flush()
sys.stdout = Output()

def blocked_source(self):
    if not published.is_set():
        print('source started before fallback', file=sys.stderr, flush=True)
        return
    print('source started after fallback', file=sys.stderr, flush=True)
    threading.Event().wait(60)
worker.Channel.run = blocked_source
sys.argv = ['worker', json.dumps(%s)]
worker.main()
""" % repr(config)
        proc = subprocess.Popen(
            [sys.executable, "-u", "-c", script], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 8
            data = bytearray()
            while len(data) < 100_000 and time.monotonic() < deadline:
                ready, _, _ = select.select([proc.stdout], [], [], max(0, deadline - time.monotonic()))
                if not ready:
                    break
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                data.extend(chunk)
        finally:
            os.killpg(proc.pid, signal.SIGKILL)
            _, stderr = proc.communicate(timeout=5)
        self.assertGreaterEqual(len(data), 100_000, stderr.decode(errors="replace"))
        self.assertTrue(all(data[i] == 0x47 for i in range(0, 188 * 10, 188)))
        self.assertNotIn(b"source started before fallback", stderr)
        self.assertEqual(stderr.count(b"source started after fallback"), 2)
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type",
             "-of", "json", "-i", "pipe:0"],
            input=bytes(data), capture_output=True, timeout=10,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr.decode(errors="replace"))
        streams = json.loads(probe.stdout)["streams"]
        self.assertEqual([s["codec_name"] for s in streams], ["h264", "ac3", "ac3"])


if __name__ == "__main__":
    unittest.main()
