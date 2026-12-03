"""Page previews use the same geometry as the streaming compositor."""
import unittest
from unittest.mock import patch

from src import layout_editor, layouts


class LayoutEditorTests(unittest.TestCase):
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
