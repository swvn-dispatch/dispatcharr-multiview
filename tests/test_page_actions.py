"""Plugin page actions accept only declared settings and narrow stream commands."""
import unittest
from unittest.mock import patch
from src import page_actions


class PageActionTests(unittest.TestCase):
    def setUp(self):
        self.settings = {'multiview_order': ['12345678'], 'secret': 'not exposed'}
        self.context = {'data_dir': '/example'}
        self.load = patch.object(page_actions.config, 'load_settings', return_value=self.settings)
        self.save = patch.object(page_actions.config, 'update_settings_transaction', side_effect=lambda callback: callback(self.settings))
        self.load.start(); self.saved = self.save.start()
        self.addCleanup(self.load.stop); self.addCleanup(self.save.stop)

    def test_data_excludes_unrelated_settings(self):
        result = page_actions.run('styles.list', {}, self.context)
        self.assertNotIn('secret', result)
        self.assertEqual(result['styles'], {})

    def test_invalid_stream(self):
        with self.assertRaises(ValueError):
            page_actions.run('streams.command', {'command': 'reload', 'layout': '../unsafe'}, self.context)

    def test_style_save_preserves_existing_background(self):
        self.settings['multiview_custom_layouts'] = {'abc12345': {'name': 'Old', 'background_image': 'saved.png', 'elements': []}}
        self.settings['multiview_custom_layouts_order'] = ['abc12345']
        elements = [{'id': 'tile', 'type': 'static', 'x': 0, 'y': 0, 'w': 1, 'h': 1, 'valign': 'center', 'halign': 'center'}]
        result = page_actions.run('styles.edit', {'operation': 'save', 'id': 'abc12345', 'name': 'New', 'elements': elements}, self.context)
        self.assertEqual(result['_dispatcharr'], {'refresh': 'ui'})
        update = self.saved.call_args.args[0](self.settings)
        self.assertEqual(update['multiview_custom_layouts']['abc12345']['background_image'], 'saved.png')
        self.assertEqual(update['multiview_custom_layouts']['abc12345']['elements'], elements)
        with self.assertRaises(ValueError):
            page_actions.run('styles.edit', {'operation': 'save', 'id': 'abc12345', 'name': 'New', 'elements': [{**elements[0], 'w': 2}]}, self.context)
