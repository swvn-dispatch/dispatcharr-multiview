"""Startup and teardown protection using small real subprocesses, without media or Django."""

import importlib.util
import io
import os
import sys
import time
import unittest
from collections import deque
from contextvars import copy_context
from unittest.mock import Mock, patch

from src import deps, server


TS = (b"\x47" + b"\x00" * 187) * server.STARTUP_PACKETS


@unittest.skipUnless(importlib.util.find_spec("gevent"), "gevent is not installed")
class WorkerStartupTests(unittest.TestCase):
    def setUp(self):
        import gevent

        self.gevent = gevent
        self.instance = server.MultiviewServer("127.0.0.1", 9292, "/unused")
        self.procs = []
        self.script = f"import sys,time; sys.stdout.buffer.write({TS!r}); sys.stdout.flush(); time.sleep(60)"
        self.native_start = server._start_compositor
        self.launch = Mock(side_effect=self.start)
        patches = [
            patch.object(self.instance, "_resolve_layout", return_value=([], "auto", "0")),
            patch.object(self.instance, "_worker_config", return_value={"tiles": [{"url": "http://localhost/source"}],
                         "out_w": 1280, "out_h": 720, "fps": "30"}),
            patch.object(server, "_settings", return_value={}),
            patch.object(deps, "detect_arch", return_value="linux-x86_64"),
            patch.object(deps, "pyav_status", return_value="installed"),
            patch.object(server, "_start_compositor", self.launch),
            patch.object(server, "EXIT_GRACE_SECONDS", 0.15),
            patch.object(server, "STDERR_DRAIN_SECONDS", 0.1),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for proc in list(self.instance._active_procs):
            self.instance._cleanup_worker(proc, "test cleanup")
        for proc in self.procs:
            if proc.returncode is None:
                proc.kill()
                self.gevent.get_hub().threadpool.apply(proc.wait)

    def start(self, _cmd, env):
        proc = self.native_start([sys.executable, "-u", "-c", self.script], env)
        self.procs.append(proc)
        return proc

    def request(self, layout="layout"):
        headers = Mock()
        response = self.instance._serve_stream(layout, headers)
        return response, headers.call_args.args

    def assert_released(self):
        self.assertEqual(self.instance._active_procs, {})
        self.assertEqual(self.instance._layout_workers, {})
        self.assertEqual(self.instance._worker_sources, {})

    def test_success_waits_for_ts_and_preserves_first_packets(self):
        response, (status, headers) = self.request()
        self.assertEqual(status, "200 OK")
        self.assertEqual(dict(headers)["Content-Type"], "video/mp2t")
        self.assertEqual(next(response), TS)
        response.close()
        self.assert_released()
        self.assertEqual(self.instance._layout_failures, {})

    def test_close_before_first_iteration_releases_worker(self):
        response, _ = self.request()
        response.close()
        response.close()
        self.assert_released()
        self.assertIsNotNone(self.procs[0].returncode)

    def test_cleanup_targets_only_the_workers_dedicated_process_group(self):
        response, _ = self.request()
        proc = self.procs[0]
        self.assertEqual(os.getpgid(proc.pid), proc.pid)
        self.assertNotEqual(os.getpgrp(), proc.pid)
        with patch.object(server.os, "killpg", wraps=os.killpg) as kill_group:
            response.close()
        kill_group.assert_called_once_with(proc.pid, server.signal.SIGKILL)

    def test_contextual_response_close_before_iteration_cleans_worker(self):
        self.instance._service_context = copy_context()
        headers = Mock()
        response = self.instance.wsgi_app({"PATH_INFO": "/stream/layout", "REMOTE_ADDR": "127.0.0.1"}, headers)
        response.close()
        self.assert_released()

    def test_empty_output_returns_503_and_preserves_delayed_final_error_and_exit(self):
        self.script = ("import os,sys,time; os.close(1); time.sleep(0.03); "
                       "sys.stderr.write('final startup failure\\n'); sys.stderr.flush(); sys.exit(23)")
        with self.assertLogs(server.logger, "INFO") as logs:
            response, (status, headers) = self.request()
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(dict(headers)["Retry-After"], "5")
        self.assertIn(b"Worker output ended during startup", b"".join(response))
        output = "\n".join(logs.output)
        self.assertIn("final startup failure", output)
        self.assertIn("exit_before_kill=23, final_returncode=23, killed=False", output)
        self.assert_released()

    def test_hung_worker_startup_is_bounded_and_killed(self):
        self.script = "import time; time.sleep(60)"
        with patch.object(server, "STARTUP_TIMEOUT", 0.05), self.assertLogs(server.logger, "INFO") as logs:
            started = time.monotonic()
            response, (status, _) = self.request()
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(status, "503 Service Unavailable")
        self.assertIn(b"startup timed out", b"".join(response))
        self.assertIn("killed=True", "\n".join(logs.output))
        self.assertIsNotNone(self.procs[0].returncode)
        self.assert_released()

    def test_partial_and_invalid_ts_never_receive_200(self):
        for data in (TS[:188], b"x" * len(TS)):
            with self.subTest(size=len(data)):
                self.instance._layout_failures.clear()
                self.script = f"import sys; sys.stdout.buffer.write({data!r}); sys.stdout.flush()"
                with self.assertLogs(server.logger, "INFO"):
                    response, (status, _) = self.request()
                self.assertEqual(status, "503 Service Unavailable")
                self.assertNotEqual(b"".join(response), data)
                self.assert_released()

    def test_concurrent_start_and_active_duplicate_do_not_spawn_workers(self):
        self.script = "import time; time.sleep(60)"
        with patch.object(server, "STARTUP_TIMEOUT", 0.1), self.assertLogs(server.logger, "INFO"):
            pending = self.gevent.spawn(self.request)
            self.gevent.sleep(0.01)
            _, (status, _) = self.request()
            self.assertEqual(status, "503 Service Unavailable")
            self.assertEqual(self.launch.call_count, 1)
            pending.get(timeout=3)
        self.instance._layout_failures.clear()
        self.script = f"import sys,time; sys.stdout.buffer.write({TS!r}); sys.stdout.flush(); time.sleep(60)"
        response, _ = self.request()
        _, (status, _) = self.request()
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(self.launch.call_count, 2)
        response.close()

    def test_failures_back_off_then_open_circuit_with_one_recovery_attempt(self):
        self.script = "import sys; sys.exit(9)"
        with self.assertLogs(server.logger, "INFO"):
            for attempt, delay in enumerate((5, 10, 120), 1):
                _, (status, headers) = self.request()
                self.assertEqual(status, "503 Service Unavailable")
                self.assertEqual(int(dict(headers)["Retry-After"]), delay)
                self.assertEqual(self.launch.call_count, attempt)
                self.request()
                self.assertEqual(self.launch.call_count, attempt)
                count, _ = self.instance._layout_failures["layout"]
                self.instance._layout_failures["layout"] = (count, time.monotonic() - 1)
        self.script = f"import sys,time; sys.stdout.buffer.write({TS!r}); sys.stdout.flush(); time.sleep(60)"
        response, (status, _) = self.request()
        self.assertEqual(status, "200 OK")
        self.request()
        self.assertEqual(self.launch.call_count, 4)
        info = next(iter(self.instance._active_procs.values()))
        info["started_at"] -= server.STABLE_STREAM_SECONDS
        next(response)
        response.close()
        self.assertEqual(self.instance._layout_failures, {})

    def test_early_runtime_eof_counts_as_failure_but_manual_stop_does_not(self):
        self.script = f"import sys; sys.stdout.buffer.write({TS!r}); sys.stdout.flush()"
        with self.assertLogs(server.logger, "INFO"):
            response, _ = self.request()
            self.assertEqual(b"".join(response), TS)
        self.assertGreater(self.instance._retry_after("layout"), 0)
        self.instance._layout_failures.clear()
        response, _ = self.request()
        self.instance.kill_stream("layout")
        with self.assertLogs(server.logger, "INFO"):
            list(response)
        self.assertEqual(self.instance._layout_failures, {})

    def test_spawn_failure_releases_reservation_and_backs_off(self):
        self.launch.side_effect = OSError("cannot exec")
        with self.assertLogs(server.logger, "INFO"):
            response, (status, _) = self.request()
        self.assertEqual(status, "503 Service Unavailable")
        self.assertIn(b"Worker could not start", b"".join(response))
        self.assert_released()
        self.assertGreater(self.instance._retry_after("layout"), 0)

    def test_other_layout_is_not_blocked_by_failure(self):
        self.script = "import sys; sys.exit(9)"
        with self.assertLogs(server.logger, "INFO"):
            self.request()
        self.script = f"import sys,time; sys.stdout.buffer.write({TS!r}); sys.stdout.flush(); time.sleep(60)"
        response, (status, _) = self.request("other")
        self.assertEqual(status, "200 OK")
        response.close()

    def test_worker_uses_owned_source_urls_without_changing_reload_signature(self):
        response, _ = self.request()
        import json

        cfg = json.loads(self.launch.call_args.args[0][-1])
        token = self.instance._layout_workers["layout"]
        self.assertTrue(cfg["tiles"][0]["url"].endswith(f"?worker={token}"))
        info = next(iter(self.instance._active_procs.values()))
        self.assertEqual(info["cfg"]["tiles"][0]["url"], "http://localhost/source")
        response.close()

    def test_cleanup_closes_only_owned_sources_and_rejects_late_requests(self):
        response, _ = self.request()
        token = self.instance._layout_workers["layout"]
        closed = []

        def source(_raw, _headers):
            def chunks():
                try:
                    yield b"tile"
                    self.gevent.sleep(60)
                finally:
                    closed.append("closed")
            return chunks()

        def consume():
            stream = self.instance._serve_worker_source("1", token, Mock())
            try:
                list(stream)
            finally:
                stream.close()

        unrelated = self.gevent.spawn(self.gevent.sleep, 60)
        try:
            with patch.object(self.instance, "_serve_realsrc", side_effect=source) as real:
                request = self.gevent.spawn(consume)
                self.gevent.sleep(0.01)
                response.close()
                self.assertTrue(request.ready())
                self.assertEqual(closed, ["closed"])
                self.assertFalse(unrelated.ready())
                headers = Mock()
                self.instance._serve_worker_source("1", token, headers)
                self.assertEqual(headers.call_args.args[0], "503 Service Unavailable")
                self.assertEqual(real.call_count, 1)
        finally:
            unrelated.kill()
        self.assert_released()

    def test_cleanup_closes_sources_still_waiting_for_first_chunk(self):
        response, _ = self.request()
        token = self.instance._layout_workers["layout"]
        closed = []

        def source(_channel):
            try:
                self.gevent.sleep(60)
                yield b"tile"
            finally:
                closed.append("closed")

        with (patch.object(server._dispatcharr, "resolve_channel_uuid", return_value="channel"),
              patch.object(server._dispatcharr, "live_stream", side_effect=source)):
            request = self.gevent.spawn(self.instance._serve_worker_source, "1", token, Mock())
            self.gevent.sleep(0.01)
            response.close()
        self.assertTrue(request.ready())
        self.assertEqual(closed, ["closed"])
        self.assert_released()


class ClosingIteratorTests(unittest.TestCase):
    def test_close_before_iteration_and_exhaustion_are_idempotent(self):
        for consume in (False, True):
            cleanup = Mock()
            iterator = server._ClosingIterator([b"x"], cleanup)
            if consume:
                self.assertEqual(list(iterator), [b"x"])
            iterator.close()
            iterator.close()
            cleanup.assert_called_once_with()

    def test_stderr_tail_is_bounded_without_truncating_diagnostic_protocol(self):
        instance = server.MultiviewServer("127.0.0.1", 9292, "/unused")
        proc = Mock(stderr=io.BytesIO((b"x" * 4096 + b"\n") * 100))
        instance._active_procs[proc] = {"stderr_tail": deque(maxlen=30)}
        instance._drain_stderr(proc, "worker")
        tail = instance._active_procs[proc]["stderr_tail"]
        self.assertEqual(len(tail), 30)
        self.assertTrue(all(len(line) <= 2048 for line in tail))


if __name__ == "__main__":
    unittest.main()
