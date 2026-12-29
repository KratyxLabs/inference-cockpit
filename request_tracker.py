"""One Splash log reader for both request records and execution lanes."""
import os
import re
import threading
import time

START = re.compile(r'Started · request (\d+) · input ([\d,]+) · cached ([\d,]+)')
END = re.compile(r'(Done|Cancelled) · request (\d+) · input ([\d,]+) · cached ([\d,]+) ·.*?output ([\d,]+)')
TTFT = re.compile(r'TTFT of request (\d+): ([\d.]+) ms')
RATE = re.compile(r'([\d.]+) tok/s')


def count(value):
    return int(value.replace(',', ''))


class RequestTracker:
    def __init__(self, log_path, baseline_tok_s=0, max_lanes=8):
        self.log_path = log_path
        self.lock = threading.RLock()
        self.active_requests = {}
        self.completed_requests = []
        self.max_lanes = max_lanes
        self.baseline_tok_s = baseline_tok_s

    def parse_log_line(self, line):
        started, done, first = START.search(line), END.search(line), TTFT.search(line)
        now = time.time()
        with self.lock:
            if started:
                rid, tokens, cached = map(count, started.groups())
                used = {r['slot'] for r in self.active_requests.values()}
                slot = next((i for i in range(1, self.max_lanes + 1) if i not in used), None)
                self.active_requests[rid] = dict(id=rid, start_time=now, status='prefilling',
                    slot=slot, input_tokens=tokens, cached_tokens=cached, output_tokens=0, tok_s=0)
            elif first:
                req = self.active_requests.get(int(first[1]))
                if req:
                    req.update(status='generating', ttft_ms=float(first[2]))
            elif done:
                rid, tokens, cached, output = map(count, done.groups()[1:])
                req = self.active_requests.pop(rid, dict(id=rid, start_time=None, slot=None))
                rate = RATE.search(line)
                elapsed = now - req['start_time'] if req['start_time'] is not None else None
                req.update(status='cancelled' if done[1]=='Cancelled' else 'completed',
                           input_tokens=tokens, cached_tokens=cached, output_tokens=output,
                           tok_s=float(rate[1]) if rate else None, end_time=now,
                           duration_s=elapsed if elapsed and elapsed >= req.get('ttft_ms', 0)/1000 else None)
                self.completed_requests.append(req)
                del self.completed_requests[:-50]

    def reconcile(self, active):
        # Long generations are legitimate. Only reap stale requests on an idle server.
        if active == 0:
            with self.lock:
                self.active_requests = {k:r for k,r in self.active_requests.items()
                                        if time.time() - r['start_time'] < 3}

    def get_active_requests(self):
        with self.lock:
            now = time.time()
            return [dict(r, elapsed_s=now-r['start_time']) for r in self.active_requests.values()]

    def get_recent_completed(self, limit=10):
        with self.lock:
            return self.completed_requests[-limit:]

    def get_active_lanes(self):
        with self.lock:
            result = []
            for req in self.get_active_requests():
                decoding = req['status']=='generating'
                rate = self.baseline_tok_s if decoding else 0
                elapsed = req['elapsed_s']
                result.append(dict(id=req['id'], slot=req['slot'], elapsed_s=elapsed,
                                   status='decoding' if decoding else 'prefilling', estimated_tok_s=rate,
                                   estimated_tokens=int(rate * max(0,elapsed-req.get('ttft_ms',0)/1000))))
            for req in self.completed_requests[-10:]:
                if req['end_time'] and time.time()-req['end_time'] < 2.5:
                    result.append(dict(id=req['id'], slot=None, elapsed_s=req['duration_s'] or 0,
                                       status='completed', estimated_tok_s=req['tok_s'],
                                       estimated_tokens=req['output_tokens']))
            return sorted(result, key=lambda row: row['slot'] or self.max_lanes+1)

    def backfill(self, stream):
        end = stream.seek(0, 2)
        stream.seek(max(0, end - 512 * 1024))
        history = RequestTracker(self.log_path)
        for line in stream.read(end - stream.tell()).decode('utf-8', 'replace').splitlines():
            history.parse_log_line(line)
        with self.lock:
            self.completed_requests = [dict(r, start_time=None, end_time=None, duration_s=None)
                                       for r in history.completed_requests]

    def tail_log(self):
        initial = True
        while True:
            try:
                with open(self.log_path, 'rb') as stream:
                    if initial:
                        self.backfill(stream)
                        initial = False
                    inode = os.fstat(stream.fileno()).st_ino
                    while True:
                        pos = stream.tell()
                        line = stream.readline()
                        if line.endswith(b'\n'):
                            try:
                                self.parse_log_line(line.decode('utf8', 'replace'))
                            except ValueError:
                                continue
                        else:
                            stream.seek(pos)
                            state = os.stat(self.log_path)
                            if state.st_ino != inode or state.st_size < pos:
                                break
                            time.sleep(.05)
            except OSError:
                time.sleep(2)


_tracker = None
_guard = threading.Lock()


def get_tracker():
    global _tracker
    with _guard:
        if _tracker is None:
            if __package__:
                from . import settings
            else:
                import settings
            filename = settings.serve_log()
            if not filename:
                return None
            _tracker = RequestTracker(str(settings.LOG_DIR / filename))
            threading.Thread(target=_tracker.tail_log, daemon=True, name='serve-log').start()
        return _tracker
