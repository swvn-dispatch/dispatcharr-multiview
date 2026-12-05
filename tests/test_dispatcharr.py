"""Tests for Dispatcharr live-proxy adapters that need no Django setup."""

import unittest
import sys
import types
from unittest.mock import Mock, patch

from src import dispatcharr
from src.dispatcharr import RECOVERY_BEHIND_CHUNKS, _LiveEdgeRecoveryBuffer


class _Buffer:
    def __init__(self, index):
        self.index = index
        self.oldest_calls = []

    def find_oldest_available_chunk(self, local_index):
        self.oldest_calls.append(local_index)
        return 12


class LiveEdgeRecoveryBufferTests(unittest.TestCase):
    def test_expired_multiview_cursor_rebases_behind_live_head(self):
        buffer = _Buffer(index=100)

        with self.assertLogs("src.dispatcharr", level="WARNING"):
            index = _LiveEdgeRecoveryBuffer(buffer, "channel").find_oldest_available_chunk(42)

        self.assertEqual(index, 100 - RECOVERY_BEHIND_CHUNKS)
        self.assertEqual(buffer.oldest_calls, [])

    def test_recovery_index_does_not_become_negative(self):
        buffer = _Buffer(index=2)

        with self.assertLogs("src.dispatcharr", level="WARNING"):
            index = _LiveEdgeRecoveryBuffer(buffer, "channel").find_oldest_available_chunk(1)

        self.assertEqual(index, 0)

    def test_nonexpired_cursor_delegates_to_dispatcharr(self):
        buffer = _Buffer(index=42)

        index = _LiveEdgeRecoveryBuffer(buffer, "channel").find_oldest_available_chunk(42)

        self.assertEqual(index, 12)
        self.assertEqual(buffer.oldest_calls, [42])


class LiveClientCleanupTests(unittest.TestCase):
    def setUp(self):
        self.manager = Mock()
        self.proxy = Mock(client_managers={"channel": self.manager})
        self.generator = Mock(return_value=iter([b"tile"]))
        generate = self.generator

        class StreamGenerator:
            def __init__(self, *args, **kwargs):
                self.args = args

            def generate(self):
                return generate()

        self.base = StreamGenerator
        attrs = {
            "apps.proxy.live_proxy.server": {"ProxyServer": Mock(get_instance=Mock(return_value=self.proxy))},
            "apps.proxy.live_proxy.services.channel_service": {"ChannelService": Mock()},
            "apps.proxy.live_proxy.url_utils": {"get_stream_info_for_switch": Mock()},
            "apps.proxy.live_proxy.output.ts.generator": {"StreamGenerator": StreamGenerator},
        }
        modules = {}
        for name, values in attrs.items():
            parts = name.split(".")
            for i in range(1, len(parts) + 1):
                parent = ".".join(parts[:i])
                modules.setdefault(parent, types.ModuleType(parent))
            modules[name].__dict__.update(values)
        module_patch = patch.dict(sys.modules, modules)
        module_patch.start()
        self.addCleanup(module_patch.stop)

    def test_constructor_failure_removes_registered_client(self):
        with patch.object(self.base, "__init__", side_effect=RuntimeError("constructor failed")):
            with self.assertRaisesRegex(RuntimeError, "constructor failed"):
                next(dispatcharr.live_stream("channel"))
        self.manager.add_client.assert_called_once()
        self.manager.remove_client.assert_called_once_with(self.manager.add_client.call_args.args[0])

    def test_cancellation_during_buffer_lookup_removes_registered_client(self):
        class Cancelled(BaseException):
            pass

        self.proxy.get_buffer.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            next(dispatcharr.live_stream("channel"))
        self.manager.remove_client.assert_called_once_with(self.manager.add_client.call_args.args[0])

    def test_closing_active_source_closes_generator_and_removes_client(self):
        closed = []

        def source():
            try:
                yield b"tile"
            finally:
                closed.append(True)

        self.generator.side_effect = source
        stream = dispatcharr.live_stream("channel")
        self.assertEqual(next(stream), b"tile")
        stream.close()
        self.assertEqual(closed, [True])
        self.manager.remove_client.assert_called_once_with(self.manager.add_client.call_args.args[0])
