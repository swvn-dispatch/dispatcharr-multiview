"""Tests for Dispatcharr channel streaming without a Django installation."""

import http.client
import builtins
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

from src import dispatcharr
from src.config import _build_warnings_fields


class LoopbackAccessTests(unittest.TestCase):
    def test_checks_dispatcharr_policy_with_loopback_peer(self):
        for allowed in (True, False):
            with self.subTest(allowed=allowed):
                policy = Mock(return_value=allowed)
                package = types.ModuleType("dispatcharr")
                utils = types.ModuleType("dispatcharr.utils")
                utils.network_access_allowed = policy
                with patch.dict(sys.modules, {"dispatcharr": package, "dispatcharr.utils": utils}):
                    self.assertIs(dispatcharr.loopback_stream_access(), allowed)
                request, key = policy.call_args.args
                self.assertEqual(request.META, {"REMOTE_ADDR": "127.0.0.1"})
                self.assertEqual(key, "STREAMS")

    def test_unavailable_policy_is_unknown_not_blocked(self):
        with patch.dict(sys.modules, {"dispatcharr.utils": None}):
            self.assertIsNone(dispatcharr.loopback_stream_access())

    def test_settings_warning_only_when_policy_denies_loopback(self):
        for access in (True, False, None):
            with self.subTest(access=access), patch.object(
                dispatcharr, "loopback_stream_access", return_value=access
            ):
                warnings = _build_warnings_fields({})
                matches = [field for field in warnings if field["id"] == "_warn_stream_loopback"]
                self.assertEqual(bool(matches), access is False)
                if matches:
                    self.assertIn("127.0.0.1/32", matches[0]["description"])


class LiveStreamTests(unittest.TestCase):
    def setUp(self):
        self.response = Mock(status=200)
        self.response.read1.side_effect = [b"tile", b""]
        self.connection = Mock()
        self.connection.getresponse.return_value = self.response
        connection_patch = patch.object(
            dispatcharr, "_stream_connection", return_value=self.connection
        )
        self.connection_factory = connection_patch.start()
        self.addCleanup(connection_patch.stop)

    def test_streams_through_dispatcharr_and_closes_connection(self):
        with patch.dict("os.environ", {"DISPATCHARR_PORT": "8080"}):
            self.assertEqual(list(dispatcharr.live_stream("channel")), [b"tile"])

        self.connection_factory.assert_called_once_with("127.0.0.1", 8080, timeout=30)
        self.connection.request.assert_called_once_with(
            "GET", "/proxy/ts/stream/channel?output_format=mpegts",
            headers={"User-Agent": "multiview-plugin"},
        )
        self.response.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_close_after_first_chunk_closes_upstream(self):
        stream = dispatcharr.live_stream("channel")
        self.assertEqual(next(stream), b"tile")
        stream.close()
        self.response.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_non_success_and_redirect_do_not_stream_or_follow_location(self):
        for status in (302, 403, 503):
            with self.subTest(status=status):
                self.response.status = status
                with self.assertLogs("src.dispatcharr", level="WARNING"):
                    self.assertEqual(list(dispatcharr.live_stream("channel")), [])
        self.response.read1.assert_not_called()
        self.assertEqual(self.connection.close.call_count, 3)

    def test_forbidden_logs_network_access_guidance(self):
        self.response.status = 403
        with self.assertLogs("src.dispatcharr", level="WARNING") as logs:
            self.assertEqual(list(dispatcharr.live_stream("channel")), [])
        self.assertIn("127.0.0.1/32", logs.output[0])

    def test_connection_failure_closes_connection(self):
        self.connection.getresponse.side_effect = http.client.HTTPException("failed")
        with self.assertLogs("src.dispatcharr", level="WARNING"):
            self.assertEqual(list(dispatcharr.live_stream("channel")), [])
        self.connection.close.assert_called_once()

    def test_read_failure_closes_response_and_connection(self):
        self.response.read1.side_effect = OSError("read failed")
        with self.assertLogs("src.dispatcharr", level="WARNING"):
            self.assertEqual(list(dispatcharr.live_stream("channel")), [])
        self.response.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_cancellation_during_connect_closes_connection(self):
        class Cancelled(BaseException):
            pass

        self.connection.request.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            next(dispatcharr.live_stream("channel"))
        self.connection.close.assert_called_once()

    def test_invalid_port_falls_back_to_default(self):
        with patch.dict("os.environ", {"DISPATCHARR_PORT": "invalid"}):
            with self.assertLogs("src.dispatcharr", level="WARNING"):
                list(dispatcharr.live_stream("channel"))
        self.connection_factory.assert_called_once_with("127.0.0.1", 9191, timeout=30)


class LiveStreamSocketTests(unittest.TestCase):
    def test_unpatched_process_streams_without_blocking_gevent_hub(self):
        try:
            import gevent
            from gevent.pywsgi import WSGIServer
        except ImportError:
            self.skipTest("gevent is not installed")

        requests = []

        def app(environ, start_response):
            requests.append((environ["PATH_INFO"], environ["QUERY_STRING"]))
            start_response("200 OK", [("Content-Type", "video/mp2t")])
            yield b"tile"
            gevent.sleep(60)

        listener = WSGIServer(("127.0.0.1", 0), app, log=None)
        listener.start()
        stream = None
        constructor = http.client.HTTPConnection
        try:
            with (patch.dict(os.environ, {"DISPATCHARR_PORT": str(listener.server_port)}),
                  patch.object(http.client, "HTTPConnection", wraps=constructor) as guarded):
                stream = dispatcharr.live_stream("channel")
                with gevent.Timeout(2):
                    self.assertEqual(next(stream), b"tile")
                guarded.assert_called_once()
                self.assertEqual(
                    requests, [("/proxy/ts/stream/channel", "output_format=mpegts")]
                )
        finally:
            if stream is not None:
                stream.close()
            listener.stop(timeout=0)


class SandboxImportTests(unittest.TestCase):
    def test_module_loads_when_http_connection_is_guarded_function(self):
        original_import = builtins.__import__
        http_proxy = types.ModuleType("http")
        client_proxy = types.ModuleType("http.client")
        client_proxy.HTTPConnection = lambda *args, **kwargs: http.client.HTTPConnection(*args, **kwargs)
        client_proxy.HTTPException = http.client.HTTPException
        http_proxy.client = client_proxy

        def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "http.client" and level == 0:
                return client_proxy if fromlist else http_proxy
            return original_import(name, globals, locals, fromlist, level)

        module = types.ModuleType("sandboxed_dispatcharr_test")
        module.__builtins__ = dict(vars(builtins), __import__=guarded_import)
        with open(dispatcharr.__file__, encoding="utf-8") as source:
            exec(compile(source.read(), dispatcharr.__file__, "exec"), module.__dict__)
        self.assertTrue(callable(module.live_stream))
