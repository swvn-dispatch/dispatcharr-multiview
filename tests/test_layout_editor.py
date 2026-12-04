"""Page previews use the same geometry as the streaming compositor."""
import unittest
import sys
import types
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import layout_editor, layouts


class LayoutEditorTests(unittest.TestCase):
    def test_channel_resolution_preserves_classic_order_and_regex_sort(self):
        from src import server
        first = SimpleNamespace(id=1, name='A', channel_number=10)
        second = SimpleNamespace(id=2, name='B', channel_number=2)
        missing = type('DoesNotExist', (Exception,), {})
        query = Mock()
        query.get.side_effect = lambda id: {1: first, 2: second}[id] if id in (1, 2) else (_ for _ in ()).throw(missing())
        query.filter.return_value.exclude.return_value = [first, second]
        channel = SimpleNamespace(objects=SimpleNamespace(select_related=Mock(return_value=query)), DoesNotExist=missing)
        modules = {'apps': types.ModuleType('apps'), 'apps.channels': types.ModuleType('apps.channels'), 'apps.channels.models': types.ModuleType('apps.channels.models')}
        modules['apps.channels.models'].Channel = channel
        with patch.dict(sys.modules, modules), \
             patch.object(server._mvconfig, '_get_multiview_channel_ids', return_value={7}), \
             patch.object(server._mvconfig, '_get_streamless_channel_ids', return_value={8}):
            settings = {'multiview_ab_channel_1': '2', 'multiview_ab_channel_2': '99', 'multiview_ab_channel_3': '1'}
            self.assertEqual(server._layout_channels(settings, 'ab', 3), [second, first])
            settings = {'multiview_ab_selector_type': 'regex', 'multiview_ab_regex_pattern': '.', 'multiview_ab_regex_sort': 'channel_number'}
            self.assertEqual(server._layout_channels(settings, 'ab', 2), [second, first])
            query.filter.return_value.exclude.assert_called_once_with(id__in={7, 8})

    def test_preview_targets_use_resolved_channels_and_actual_count(self):
        settings = {'multiview_order': ['12345678'], 'multiview_12345678_channel_count': 4}
        fields = [{'id': 'multiview_12345678_layout', 'type': 'select', 'options': [{'value': 'auto'}]}]
        channels = [SimpleNamespace(name='First', logo_id=3), SimpleNamespace(name='Second', logo_id=None)]
        with patch.object(layout_editor.config, 'load_settings', return_value=settings), \
             patch.object(layout_editor.config, 'build_plugin_fields', return_value=fields), \
             patch('src.server._layout_channels', return_value=channels):
            result = layout_editor.list_layouts({'data_dir': '/example'})
        self.assertEqual(result['targets']['12345678'], [{'name': 'First', 'logo_id': 3}, {'name': 'Second', 'logo_id': None}])
        self.assertEqual(len(result['previews']['12345678']['auto']['tiles']), 2)

    def test_style_previews_match_compositor_and_explain_fallback(self):
        settings = {'multiview_order': ['12345678'], 'multiview_12345678_channel_count': 3,
                    'multiview_12345678_channels': [{'_row_id': 'first'}, {'_row_id': 'second'}],
                    'multiview_custom_layouts': {'a1b2c3d4': {'name': 'One', 'elements': [
                        {'id': 'a', 'type': 'static', 'x': 0, 'y': 0, 'w': 1, 'h': 1},
                    ]}}}
        fields = [{'id': 'multiview_12345678_layout', 'type': 'select', 'default': 'auto', 'options': [
            {'value': 'auto', 'label': 'Auto'}, {'value': 'custom:a1b2c3d4', 'label': 'Custom'},
        ]}]
        with patch.object(layout_editor.config, 'load_settings', return_value=settings), \
             patch.object(layout_editor.config, 'build_plugin_fields', return_value=fields):
            result = layout_editor.list_layouts({'data_dir': '/example'})
        preview = result['previews']['12345678']
        expected = [[x / 1920, y / 1080, w / 1920, h / 1080] for x, y, w, h, *_ in layouts.tile_rects('auto', 3, 1920, 1080)]
        self.assertEqual(preview['auto']['tiles'], expected)
        self.assertFalse(preview['auto']['fallback'])
        self.assertTrue(preview['custom:a1b2c3d4']['fallback'])
        self.assertEqual(preview['custom:a1b2c3d4']['tiles'], expected)
        self.assertEqual(result['row_ids']['12345678'], ['first', 'second'])
