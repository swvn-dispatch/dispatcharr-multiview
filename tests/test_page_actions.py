"""Plugin page actions accept only declared settings and narrow stream commands."""
import json
import unittest
from unittest.mock import Mock, patch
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

    def test_active_streams_use_current_names_and_keep_ids(self):
        self.settings.update({'multiview_order': ['12345678', 'abcdef12'],
                              'multiview_12345678_name': 'Sports'})
        response = Mock(status=200)
        response.read.return_value = json.dumps({'active': [
            {'n': '12345678', 'channels': []}, {'n': 'abcdef12', 'channels': []},
            {'n': 'deadbeef', 'channels': []},
        ]}).encode()
        connection = Mock()
        connection.getresponse.return_value = response
        with patch.object(page_actions.http.client, 'HTTPConnection', return_value=connection):
            result = page_actions.run('streams.list', {}, self.context)
        self.assertEqual([(stream['n'], stream['name']) for stream in result['active']], [
            ('12345678', 'Sports'), ('abcdef12', 'Multiview 2'), ('deadbeef', 'Unknown layout')])
        self.settings['multiview_12345678_name'] = 'Renamed'
        with patch.object(page_actions.http.client, 'HTTPConnection', return_value=connection):
            self.assertEqual(page_actions.run('streams.list', {}, self.context)['active'][0]['name'], 'Renamed')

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
