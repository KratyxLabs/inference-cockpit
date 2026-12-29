"""Aggregate only usage counters for a fixed set of local Hermes profiles."""
from contextlib import closing
import sqlite3
from urllib.parse import urlsplit


def endpoint(value):
    try:
        url = urlsplit(value or '')
        host = url.hostname
        if host in ('localhost', '::1', '127.0.0.1'):
            host = 'localhost'
        return url.scheme, host, url.port
    except (ValueError, TypeError):
        return None


def summarize(root, upstream, since):
    result = []
    unavailable = 0
    target = endpoint(upstream)
    for label in ('Hermes', 'Bolt', 'Glyph', 'Scout'):
        directory = root if label == 'Hermes' else root / 'profiles' / label.lower()
        path = directory / 'state.db'
        if not path.is_file():
            continue
        counters = dict.fromkeys(('calls', 'input', 'cached', 'output', 'reasoning'), 0)
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=.25)) as db:
                db.execute('PRAGMA query_only=ON')
                db.execute('PRAGMA trusted_schema=OFF')
                for url, *values in db.execute('SELECT billing_base_url, SUM(api_call_count), '
                        'SUM(input_tokens), SUM(cache_read_tokens), SUM(output_tokens), SUM(reasoning_tokens) '
                        'FROM session_model_usage WHERE last_seen>=? GROUP BY billing_base_url', (since,)):
                    if target and endpoint(url) == target:
                        for key, value in zip(counters, values):
                            counters[key] += int(value or 0)
        except (sqlite3.Error, OSError, ValueError):
            unavailable += 1
            continue
        result.append(dict(name=label, **counters))
    return dict(profiles=result, unavailable=unavailable)
