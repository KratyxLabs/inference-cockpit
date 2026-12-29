"""Local benchmark archive. Never persist model responses or arbitrary config."""
from contextlib import closing
import json
import sqlite3
import threading
import time


if __package__:
    from .bench_engine import (BenchmarkContextProfile, BenchmarkWarmupMode,
                              VALID_BATCH_SIZES, VALID_PROMPT_LENGTHS)
else:  # Direct checkout: python3 dashboard.py
    from bench_engine import (BenchmarkContextProfile, BenchmarkWarmupMode,
                              VALID_BATCH_SIZES, VALID_PROMPT_LENGTHS)


def validate(config):
    if not isinstance(config, dict):
        raise ValueError('Expected a benchmark configuration')
    clean = {}
    for key, allowed in [('prompt_lengths', VALID_PROMPT_LENGTHS), ('batch_sizes', VALID_BATCH_SIZES)]:
        items = config.get(key, [])
        if (not isinstance(items, list) or len(items) > len(allowed) or
                any(type(x) is not int or x not in allowed for x in items) or
                len(items) != len(set(items))):
            raise ValueError('Invalid or repeated ' + key)
        clean[key] = items
    if not clean['prompt_lengths']:
        raise ValueError('Select at least one prompt length')
    trials = config.get('trials', 1)
    if type(trials) is not int or trials not in (1, 3, 5):
        raise ValueError('Choose 1, 3 or 5 trials')
    clean['trials'] = trials
    size = config.get('generation_length', 128)
    if type(size) is not int or not 1 <= size <= 8192:
        raise ValueError('Invalid output length')
    clean.update(generation_length=size,
                 context_profile=BenchmarkContextProfile(config.get('context_profile', 'code_python')).value,
                 warmup_mode=BenchmarkWarmupMode(config.get('warmup_mode', 'quick')).value)
    return clean


class Archive:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created REAL, payload TEXT)')

    def watch(self, run, model):
        created = time.time()

        def finish():
            run._done_event.wait()
            self.save(dict(bench_id=run.bench_id, model=model, created=created, status=run.status,
                           results=run.results, batch_results=run.batch_results, config=run.config))
        threading.Thread(target=finish, name='archive', daemon=True).start()

    def save(self, row):
        data = {key: row[key] for key in ('bench_id', 'model', 'created', 'status')}
        data['config'] = validate(row['config'])
        for key in ('results', 'batch_results'):
            data[key] = [dict({k: v for k, v in result.items() if type(v) in (bool, int, float, type(None))},
                              failed=bool(result.get('error'))) for result in row[key]]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT OR REPLACE INTO runs VALUES (?,?,?)',
                       (data['bench_id'], data['created'], json.dumps(data, allow_nan=False)))
            db.execute('DELETE FROM runs WHERE id IN (SELECT id FROM runs ORDER BY created DESC LIMIT -1 OFFSET 100)')

    def history(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [json.loads(row[0]) for row in db.execute('SELECT payload FROM runs ORDER BY created DESC')]
