"""The legacy API paths and enablement semantics remain available without the PWA."""
import json
import sys
import types
import unittest
from unittest.mock import Mock, patch

from src import config, server
from src.dash import api


class LegacyAPICompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.server = server.MultiviewServer('127.0.0.1', 9292, '/example')

    def test_old_api_routes_use_same_handlers_at_both_mounts(self):
        routes = {
            '/auth/token': 'handle_auth_token', '/auth/refresh': 'handle_auth_refresh',
            '/config': 'handle_config', '/channels': 'handle_channels', '/fields': 'handle_fields',
            '/refresh': 'handle_refresh', '/streams': 'handle_streams_list',
            '/streams/restart': 'handle_streams_restart', '/styles/preview': 'handle_styles_preview',
            '/styles/background': 'handle_style_background',
        }
        for path, handler in routes.items():
            for prefix in ('/api', '/dash/api', '/legacy/api'):
                with self.subTest(path=path, prefix=prefix), \
                     patch.object(server, '_settings', return_value={'dash_enabled': 'enabled', 'dash_path': '/legacy'}), \
                     patch.object(server, '_load_dash_api', return_value=api), \
                     patch.object(api, handler, return_value=[b'legacy']) as callback:
                    result = self.server._route(prefix + path, False, {'REQUEST_METHOD': 'GET'}, Mock())
                    self.assertEqual(result, [b'legacy'])
                    callback.assert_called_once()

    def test_legacy_api_is_disabled_by_default_and_dashboard_is_not_served(self):
        for path in ('/api/config', '/dash/api/config'):
            response = Mock()
            with patch.object(server, '_settings', return_value={}):
                self.assertEqual(self.server._route(path, False, {}, response), [b'Not Found\n'])
            self.assertEqual(response.call_args.args[0], '404 Not Found')
        response = Mock()
        with patch.object(server, '_settings', return_value={'dash_enabled': 'enabled'}):
            self.assertEqual(self.server._route('/dash/', False, {}, response), [b'Not Found\n'])
        self.assertEqual(response.call_args.args[0], '404 Not Found')

    def test_enabled_legacy_config_route_keeps_authentication_and_response_shape(self):
        loaded_api = server._load_dash_api()
        with patch.object(server, '_settings', return_value={'dash_enabled': 'enabled'}), \
             patch.object(loaded_api, '_get_settings', return_value={'multiview_order': ['12345678']}):
            with patch.object(loaded_api, '_verify_token', return_value=False):
                response = Mock()
                body = self.server._route('/api/config', False, {'REQUEST_METHOD': 'GET'}, response)
                self.assertEqual(response.call_args.args[0], '401 Unauthorized')
                self.assertEqual(json.loads(b''.join(body))['error'], 'Authentication required')
            with patch.object(loaded_api, '_verify_token', return_value=True):
                response = Mock()
                body = self.server._route('/dash/api/config', False, {'REQUEST_METHOD': 'GET'}, response)
                self.assertEqual(response.call_args.args[0], '200 OK')
                self.assertEqual(json.loads(b''.join(body))['layout_count'], 1)

    def test_api_fields_keep_original_dashboard_and_layout_fields(self):
        with patch.object(api, '_verify_token', return_value=True), \
             patch.object(api, '_get_settings', return_value={'multiview_order': ['12345678']}), \
             patch.object(api, '_get_config_mod', return_value=config), \
             patch.object(api, '_server', self.server, create=True), \
             patch.object(config, '_build_warnings_fields', return_value=[]):
            response = Mock()
            result = api.handle_fields({'REQUEST_METHOD': 'GET'}, response)
        data = json.loads(b''.join(result))
        self.assertEqual(response.call_args.args[0], '200 OK')
        self.assertIn('dash_enabled', {field['id'] for field in data['global']})
        self.assertIn('multiview_12345678_name', {field['id'] for field in data['layouts'][0]['fields']})

    def test_api_key_auth_uses_dispatcharr_authentication_and_admin_permissions(self):
        authentication = types.ModuleType('apps.accounts.authentication')
        permissions = types.ModuleType('apps.accounts.permissions')
        user = object()
        authenticator = Mock()
        authenticator.authenticate.return_value = (user, None)
        authentication.ApiKeyAuthentication = Mock(return_value=authenticator)
        permission = Mock()
        permission.has_permission.return_value = True
        permissions.IsAdmin = Mock(return_value=permission)
        with patch.dict(sys.modules, {'apps': types.ModuleType('apps'), 'apps.accounts': types.ModuleType('apps.accounts'),
                                     'apps.accounts.authentication': authentication, 'apps.accounts.permissions': permissions}):
            for environ in ({'HTTP_X_API_KEY': 'example', 'REMOTE_ADDR': '192.0.2.1'},
                            {'HTTP_AUTHORIZATION': 'ApiKey example', 'REMOTE_ADDR': '192.0.2.1'}):
                self.assertTrue(api._verify_token(environ))
                request = authenticator.authenticate.call_args.args[0]
                self.assertIs(request.META, environ)
                self.assertIs(request.user, user)
                permission.has_permission.assert_called_with(request, None)
            permission.has_permission.return_value = False
            self.assertFalse(api._verify_token({'HTTP_X_API_KEY': 'standard-user-key'}))
            authenticator.authenticate.side_effect = ValueError('invalid or rate limited')
            self.assertFalse(api._verify_token({'HTTP_X_API_KEY': 'invalid'}))
            self.assertFalse(api._verify_token({'HTTP_X_API_KEY': 'invalid', 'HTTP_AUTHORIZATION': 'Bearer valid'}))

    def test_cors_allows_api_key_header(self):
        response = Mock()
        api.cors_preflight(response)
        headers = dict(response.call_args.args[1])
        self.assertIn('X-API-Key', headers['Access-Control-Allow-Headers'])
