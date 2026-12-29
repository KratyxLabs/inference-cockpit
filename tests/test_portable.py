from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os
import agent_usage
import settings
from providers.splash_provider import SplashProvider


class Portable(unittest.TestCase):
    def test_paths(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            home = Path(tmp)
            self.assertEqual(settings.state_root(home), home / '.inference-cockpit')
            legacy = home / '.omlx/staging'
            legacy.mkdir(parents=True)
            (legacy / 'splash-usage-history.json').touch()
            self.assertEqual(settings.state_root(home), legacy)
            os.environ['COCKPIT_STATE_DIR'] = str(home / 'custom')
            self.assertEqual(settings.state_root(home), home / 'custom')

    def test_profiles(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            home = Path(tmp)
            self.assertFalse(list(agent_usage.profiles(home)))
            for name in ('blue', 'Red'):
                path = home / 'profiles' / name
                path.mkdir(parents=True)
                (path / 'state.db').touch()
            (home / 'profiles' / 'alias').symlink_to(path)
            self.assertEqual([n for n, _ in agent_usage.profiles(home)], ['blue','Red'])
            os.environ['COCKPIT_PROFILES'] = 'Red'
            self.assertEqual([n for n, _ in agent_usage.profiles(home)], ['Red'])

    def test_service_not_assumed(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertNotIn('controls', SplashProvider('http://127.0.0.1:8000').capabilities())
