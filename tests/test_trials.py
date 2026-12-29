import unittest
from unittest.mock import patch
import bench_engine as bench
from archive import validate


class Trials(unittest.TestCase):
    def test_median_and_tail(self):
        config = validate(dict(prompt_lengths=[1024], trials=3))
        self.assertEqual(config['trials'], 3)
        run = bench.create_run(config)
        self.assertEqual(run.total_tests, 3)
        scores = [120, 30, 105]
        def trial(**kw):
            score=scores.pop(0)
            return dict(wall_tps=score, prompt_length=1024, e2e_latency_s=600/score)
        with patch.object(bench, '_run_single_test', trial), patch.object(bench, '_run_warmup'):
            bench.run_benchmark(run.bench_id, 'localhost', 'm')
        result = run.results[0]
        self.assertEqual(run.progress, 3)
        self.assertEqual(result['wall_tps'],105)
        self.assertEqual(result['p95_elapsed_s'],20)
        self.assertGreater(result['wall_stddev'],0)
        self.assertFalse(scores)

    def test_unbounded_repeats(self):
        for n in (True,0,999,2.5):
            with self.assertRaises(ValueError):
                validate(dict(prompt_lengths=[1024], trials=n))
