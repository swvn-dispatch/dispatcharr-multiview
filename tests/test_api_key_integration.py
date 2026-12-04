"""Integration with Dispatcharr's real key authenticator when Django is loaded."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

try:
    from django.conf import settings
    DJANGO_READY = settings.configured
except ImportError:
    DJANGO_READY = False


@unittest.skipUnless(DJANGO_READY, 'Dispatcharr Django environment unavailable')
class APIKeyIntegrationTests(unittest.TestCase):
    def test_dispatcharr_authenticator_and_legacy_bearer(self):
        from src.dash.api import _verify_token
        from rest_framework_simplejwt.tokens import AccessToken

        user = SimpleNamespace(is_active=True, is_authenticated=True, user_level=10, username='admin')
        with patch('apps.accounts.authentication.User.objects.get', return_value=user), \
             patch('apps.accounts.authentication.api_key_failed_auth_limited', return_value=(False, None)) as limited, \
             patch('apps.accounts.authentication._api_key_credential_failure'), \
             patch('apps.accounts.permissions.network_access_allowed', return_value=True) as network:
            self.assertTrue(_verify_token({'HTTP_X_API_KEY': 'key', 'REMOTE_ADDR': '127.0.0.1'}))
            self.assertTrue(_verify_token({'HTTP_AUTHORIZATION': 'ApiKey key', 'REMOTE_ADDR': '127.0.0.1'}))
            user.user_level = 1
            self.assertFalse(_verify_token({'HTTP_X_API_KEY': 'key'}))
            user.user_level = 10
            user.is_active = False
            self.assertFalse(_verify_token({'HTTP_X_API_KEY': 'key'}))
            user.is_active = True
            network.return_value = False
            self.assertFalse(_verify_token({'HTTP_X_API_KEY': 'key'}))
            limited.return_value = (True, 10)
            self.assertFalse(_verify_token({'HTTP_X_API_KEY': 'key'}))
            self.assertTrue(_verify_token({'HTTP_AUTHORIZATION': 'Bearer ' + str(AccessToken())}))
