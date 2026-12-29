"""One producer for all browser tabs and the local telemetry store."""
import logging
import threading
import time

log = logging.getLogger(__name__)


class Collector:
    def __init__(self, collect, record, interval=2):
        self.collect = collect
        self.record = record
        self.interval = interval
        self.lock = threading.RLock()
        self.changed = threading.Condition()
        self.seq = 0
        self.latest = {'error': 'Collecting first snapshot'}
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.worker = threading.Thread(target=self._run, daemon=True, name='telemetry')

    def start(self):
        self.worker.start()

    def refresh(self):
        self.wake.set()

    def invalidate(self, upstream):
        """Publish a boundary before the next server's first sample."""
        with self.lock, self.changed:
            self.latest = {'error': 'Collecting first snapshot', 'upstream': upstream}
            self.seq += 1
            self.changed.notify_all()
            self.refresh()

    def stop(self):
        self.closed.set()
        self.refresh()
        with self.changed:
            self.changed.notify_all()
        self.worker.join(timeout=5)

    def _run(self):
        while not self.closed.is_set():
            self.wake.clear()
            started = time.monotonic()
            self.collect_once()
            self.wake.wait(max(0.1, self.interval - (time.monotonic() - started)))

    def collect_once(self):
        with self.lock:
            try:
                data = self.collect()
            except Exception:
                log.exception('Provider collection failed')
                data = {'error': 'Provider collection failed'}
            data['sampled_at'] = time.time()
            if not data.get('error'):
                try:
                    self.record(data, data['sampled_at'])
                except Exception:
                    if not self.latest.get('storage_error'):
                        log.exception('Telemetry persistence failed')
                    data['storage_error'] = True
            with self.changed:
                self.latest = data
                self.seq += 1
                self.changed.notify_all()

    def snapshot(self, after=0, timeout=0):
        with self.changed:
            self.changed.wait_for(lambda: self.seq > after or self.closed.is_set(), timeout)
            return self.seq, self.latest
