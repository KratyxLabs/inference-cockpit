"""Aggregate only usage counters for discovered local Hermes profiles."""
from contextlib import closing
import os
import sqlite3


def profiles(root):
    selection = os.getenv('COCKPIT_PROFILES')
    allowed = None if selection is None else {n.strip() for n in selection.split(',')}
    def valid(path):
        return not path.is_symlink() and path.is_file()
    if (allowed is None or 'default' in allowed) and valid(root / 'state.db'):
        yield 'Hermes', root / 'state.db'
    directory = root / 'profiles'
    if directory.is_symlink():
        return
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith('.') or entry.is_symlink() or (allowed is not None and entry.name not in allowed):
            continue
        if valid(entry / 'state.db'):
            yield ('profile: ' + entry.name if entry.name == 'Hermes' else entry.name), entry / 'state.db'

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
    for label, path in profiles(root):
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


class AgentMeter:
    """Read-only observations while Agents is open. Never persist session IDs."""
    fields = ('calls', 'input', 'cached', 'output', 'reasoning')

    def __init__(self, root, upstream):
        from threading import RLock
        self.root = root
        self.target = endpoint(upstream)
        self.lock = RLock()
        self.previous = {}
        self.history = {}
        self.last = None
        self.unavailable = 0

    def _read(self, path):
        rows = {}
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=.25)) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            for row in db.execute('''SELECT session_id, model, billing_provider, billing_base_url,
                    billing_mode, task, first_seen, api_call_count, input_tokens, cache_read_tokens,
                    output_tokens, reasoning_tokens FROM session_model_usage'''):
                if self.target and endpoint(row[3]) == self.target:
                    rows[row[:6]] = (float(row[6] or 0), tuple(int(n or 0) for n in row[7:]))
        return rows

    def sample(self, now):
        with self.lock:
            if self.last is not None and 0 <= now - self.last < 15:
                return  # multiple tabs share one baseline
            if self.last is not None and now < self.last:
                self.history.clear()
                self.previous.clear()
            self.last = now
            self.unavailable = 0
            current = dict(profiles(self.root))
            for gone in self.previous.keys() - current.keys():
                self.previous.pop(gone, None)
                self.history.pop(gone, None)
            for label, path in current.items():
                old = self.previous.pop(label, None)
                try:
                    if not path.is_file():
                        continue
                    rows = self._read(path)
                except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
                    self.unavailable += 1
                    continue
                self.previous[label] = now, rows
                history = self.history.setdefault(label, [])
                self.history[label] = history = [x for x in history if x[0] >= now - 604800]
                if old is None or now - old[0] > 90:
                    continue  # do not charge time spent offline to the current interval
                start, before = old
                totals = [0] * len(self.fields)
                for key, (created, counters) in rows.items():
                    if key in before and before[key][0] == created:
                        baseline = before[key][1]
                    elif start <= created <= now:
                        baseline = (0,) * len(self.fields)
                    else:
                        continue  # imported record of unknown age
                    for i, value in enumerate(counters):
                        totals[i] += max(0, value - baseline[i])
                history.append((start, now, totals))

    def report(self, since):
        with self.lock:
            profiles = []
            for label in self.previous:
                intervals = [r for r in self.history[label] if r[0] >= since]
                row = dict(name=label, intervals=len(intervals),
                           seconds=int(sum(end-start for start, end, _ in intervals)))
                for i, field in enumerate(self.fields):
                    row[field] = sum(values[i] for _, _, values in intervals)
                profiles.append(row)
            return dict(mode='observed', profiles=profiles, unavailable=self.unavailable)
