import unittest
from unittest.mock import patch
from providers.splash_provider import SplashProvider
from providers.discovery import identify


class Primary(unittest.TestCase):
    def test_other_inventory_never_enables_execution(self):
        provider = SplashProvider('http://example.invalid:4321')
        with patch.object(provider, '_fetch_json', return_value=None), patch.object(provider, '_fetch_text', return_value=''), \
                patch.object(provider, 'discover', create=True, return_value=dict(engine=None, models=['test'], ready=True, version=None)):
            data = provider.collect()
            self.assertEqual(data['provider'], 'OpenAI-compatible')
            self.assertEqual(data['inventory'], ['test'])
            self.assertFalse(data['ready'])
            self.assertNotIn('chat', provider.capabilities())

    def test_unconfirmed_endpoint_never_enables_execution(self):
        provider = SplashProvider('http://example.invalid:4321')
        self.assertEqual(provider.capabilities(), ['inventory'])
        self.assertIsNone(identify(provider.upstream, lambda _: {'instance': None, 'scheduler': None})['engine'])
