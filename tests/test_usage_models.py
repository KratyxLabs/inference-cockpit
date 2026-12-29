from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import usage_history as u


class ModelUsage(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key in ['BASELINE_STATE_PATH','SESSION_STATE_PATH','USAGE_HISTORY_PATH']:
            m=patch.object(u,key,str(Path(tmp.name)/key));m.start();self.addCleanup(m.stop)
        m=patch('usage_history.atexit.register');m.start();self.addCleanup(m.stop)

    def test_partial_write_keeps_prior_history(self):
        h=u.UsageHistory()
        h.add_sample(1,1,1,1)
        h.add_sample(3,4,5,6)
        path=Path(u.USAGE_HISTORY_PATH)
        old=path.read_bytes()
        with patch('usage_history.json.dump',side_effect=OSError('full')), patch('builtins.print'):
            h.save_alltime()
        self.assertEqual(path.read_bytes(),old)

    def test_models_and_reset(self):
        h=u.UsageHistory()
        h.add_sample(1,10,10,0,model='A',source='a')
        h.add_sample(2,20,20,5,model='A',source='a')
        h.add_sample(3,30,30,5,model='B',source='b')
        h.add_sample(4,40,40,9,model='B',source='b')
        h=u.UsageHistory()
        h.add_sample(5,50,50,20,model='B',source='b')
        groups={r['id']:r for r in h.by_model()}
        self.assertEqual(groups['A']['periods']['today']['requests'],1)
        self.assertEqual(groups['B']['periods']['today']['requests'],2)
        self.assertEqual(groups['B']['heatmap'][-1]['total'],20)
        h.clear_session()
        self.assertEqual(h.by_model()[0]['periods']['session']['requests'],0)

    def test_no_guess_for_legacy_samples(self):
        h=u.UsageHistory()
        h.add_sample(1,1,1,1)
        h.add_sample(3,4,5,6)
        self.assertEqual(h.by_model()[0]['id'],'Unattributed')
