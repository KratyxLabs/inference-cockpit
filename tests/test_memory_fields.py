import unittest
from providers.splash_provider import SplashProvider


class MemoryFields(unittest.TestCase):
    def test_missing_is_not_zero(self):
        self.assertIsNone(SplashProvider.gib(None))
        self.assertIsNone(SplashProvider.gib('unknown'))
        self.assertEqual(SplashProvider.gib(0), 0)
        self.assertEqual(SplashProvider.gib(2**31), 2)
