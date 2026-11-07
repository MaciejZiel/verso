"""Background work for big documents: pure functions (rendering, parsing, counting) run on one worker
thread and their results come back on the main loop, so typing in a large file does not wait for them.

The work is pure Python and holds the GIL, but the main loop gets it back between bytecodes; what
matters is that no single handler on the main thread runs for seconds."""

import sys
from concurrent.futures import ThreadPoolExecutor

from gi.repository import GLib

BACKGROUND_CHARS = 20_000  # above this, rendering or counting takes more than a frame (~16 ms)
BASE_DELAY_MS = 250
MAX_DELAY_MS = 1500

# One worker: jobs of all tabs run one after another and never compete with each other for the GIL.
_pool = None


def _executor():
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="verso-work")
        # The default switch interval (5 ms) lets a worker keep the GIL for 5 ms each time the main
        # loop asks for it; typing runs several Python handlers per key, so keep the hand-over short.
        sys.setswitchinterval(min(sys.getswitchinterval(), 0.001))
    return _pool


def in_background(chars):
    """Whether work on a text of this many characters should leave the main thread."""
    return chars > BACKGROUND_CHARS


def adaptive_delay(chars, base=BASE_DELAY_MS):
    """Debounce delay for work on a text of this size: base up to 200k characters, then growing
    by 1 ms for every 10k characters, up to MAX_DELAY_MS (2 MB: 430 ms, 10 MB: 1.23 s)."""
    extra = max(0, chars - 200_000) // 10_000
    return min(base + extra, max(base, MAX_DELAY_MS))


class Latest:
    """Runs jobs for one owner, one at a time; only the newest request matters.

    While a job runs, a new request waits (replacing any older waiting one) and starts when the
    running job ends. The result of a job reaches on_result only if no newer request was made
    meanwhile, so a stale render never overwrites a fresher one. post and submit are for tests."""

    def __init__(self, on_result, post=None, submit=None):
        self._on_result = on_result
        self._post = post or (lambda fn, *args: GLib.idle_add(lambda: fn(*args) and False))
        self._submit = submit or (lambda job: _executor().submit(job))
        self._serial = 0
        self._running = False
        self._waiting = None
        self._closed = False

    @property
    def busy(self):
        """A job is running or waiting; its result is still to come."""
        return self._running or self._waiting is not None

    def request(self, fn, *args):
        self._serial += 1
        if self._running:
            self._waiting = (self._serial, fn, args)
        else:
            self._waiting = None
            self._start(self._serial, fn, args)

    def cancel(self):
        """Forgets the waiting job and drops the result of the running one."""
        self._serial += 1
        self._waiting = None

    def close(self):
        self.cancel()
        self._closed = True

    def _start(self, serial, fn, args):
        self._running = True

        def job():
            try:
                result, error = fn(*args), None
            except Exception as exc:  # noqa: BLE001 — raised again on the main thread, as if run there
                result, error = None, exc
            self._post(self._done, serial, result, error)

        self._submit(job)

    def _done(self, serial, result, error):
        self._running = False
        if self._closed:
            return
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            self._start(*waiting)
        if serial != self._serial:
            return  # a newer request was made; its result follows
        if error is not None:
            raise error
        self._on_result(result)
