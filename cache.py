"""Slow readings, answered at once: the last value is served while a new one is collected behind it."""
import threading
import time

IDLE_S = 86400   # nobody asked for a day: stop refreshing on our own
_all = []


class Kept:
    """read(), kept. Younger than fresh: as is. Younger than stale: as is, and refreshed behind. Older: waited for."""

    def __init__(self, read, fresh, stale=900):
        self.read, self.fresh, self.stale = read, fresh, stale
        self.value, self.at, self.asked = None, 0.0, 0.0
        self.lock = threading.Lock()
        _all.append(self)

    def __call__(self):
        self.asked = time.time()
        age = self.asked - self.at
        if age >= self.stale:
            with self.lock:
                if time.time() - self.at >= self.stale:
                    self._collect()
        elif age >= self.fresh:
            self.behind()
        return self.value

    def behind(self):
        """One collection at a time; a failed one keeps the old value until it is too old."""
        if self.lock.acquire(blocking=False):
            def work():
                try:
                    self._collect()
                finally:
                    self.lock.release()
            threading.Thread(target=work, daemon=True).start()

    def _collect(self):
        value = self.read()
        self.value, self.at = value, time.time()

    def forget(self):
        self.at = 0.0


def keep_warm(every=300):
    """Collect once now, then keep what is in use recent, so no page waits for a cold reading."""
    def work():
        while True:
            for kept in _all:
                if not kept.asked or time.time() - kept.asked < IDLE_S:
                    kept.behind()
            time.sleep(every)
    threading.Thread(target=work, daemon=True).start()
