"""Background work for big documents: pure functions (rendering, parsing, counting) run on one worker
thread and their results come back on the main loop, so typing in a large file does not wait for them.

The work is pure Python and holds the GIL, but the main loop gets it back between bytecodes; what
matters is that no single handler on the main thread runs for seconds."""

import gc
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from gi.repository import GLib

# Results come back after input and drawing (GDK_PRIORITY_REDRAW is HIGH_IDLE + 20), but before
# GtkSourceView's highlighting and text validation (HIGH_IDLE + 25): at the default idle priority
# they waited for the highlighting of a big file, 20 s and more for 20 MB of JSON.
RESULT_PRIORITY = GLib.PRIORITY_HIGH_IDLE + 22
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


def _without_gc(fn, args):
    """fn(*args) with the cyclic garbage collector paused. Building a big tree or token list makes it
    walk every live object again and again, each time holding the GIL for up to a second (20 MB of
    JSON: 1.5 s of stalls on the main thread per render); what the job leaves behind is freed by
    reference counting. Only the one worker thread pauses it, so the calls never overlap."""
    enabled = gc.isenabled()
    gc.disable()
    try:
        return fn(*args)
    finally:
        if enabled:
            gc.enable()


CHUNK_CHARS = 1 << 16  # JSON text per json.dumps call; about a millisecond of holding the GIL


def dumps(value):
    """json.dumps(value, ensure_ascii=False), made in pieces. One call on a big preview payload
    (the tree of 20 MB of JSON) holds the GIL for a second; between pieces the main loop gets it."""
    parts = []
    _dump_parts(value, parts, 8)
    return "".join(parts)


def _dump_parts(value, parts, depth):
    if depth and isinstance(value, dict) and all(isinstance(key, str) for key in value):
        parts.append("{")
        for i, (key, child) in enumerate(value.items()):
            parts.append(("" if i == 0 else ", ") + json.dumps(key, ensure_ascii=False) + ": ")
            _dump_parts(child, parts, depth - 1)
        parts.append("}")
    elif depth and isinstance(value, list) and len(value) <= 16:
        parts.append("[")
        for i, child in enumerate(value):
            if i:
                parts.append(", ")
            _dump_parts(child, parts, depth - 1)
        parts.append("]")
    elif isinstance(value, list):
        # Long lists go in slices, sized so that each slice gives about CHUNK_CHARS of text.
        parts.append("[")
        start, size = 0, 16
        while start < len(value):
            text = json.dumps(value[start:start + size], ensure_ascii=False)[1:-1]
            parts.append(text if start == 0 else ", " + text)
            start += size
            size = max(1, min(size * 2, size * CHUNK_CHARS // max(1, len(text))))
        parts.append("]")
    else:
        parts.append(json.dumps(value, ensure_ascii=False))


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
        self._post = post or (lambda fn, *args: GLib.idle_add(lambda: fn(*args) and False, priority=RESULT_PRIORITY))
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
                result, error = _without_gc(fn, args), None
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
