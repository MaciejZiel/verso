#!/usr/bin/env python3
"""Typing latency and memory of a real Verso window with big files (needs a display).

Run in the invisible GNOME Shell, one GUI session at a time:

    mkdir -p .dev/schemas && glib-compile-schemas --targetdir=.dev/schemas data
    GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tools/bench_gui.py [--quick]

For each file: time until the text is loaded and until the first preview update is sent to the page,
then "typing" in Edit and in Side by Side mode: bursts of 8 characters 60 ms apart with a 700 ms pause
after each burst, for about 8 s. A key's latency is the time from when it was due until the first frame
drawn after it was inserted, so a main thread busy with a render shows up as a late key. Typing goes
through the buffer (begin_user_action + insert_interactive_at_cursor), which runs the same change
handlers as a key press. Draft and session writes made during typing are counted; memory is the
process RSS after loading, after typing and after closing the tab. Before each file the worker
finishes what the previous one left running, so times to the first preview do not add up.
"""

import argparse
import gc
import os
import random
import statistics
import sys
import tempfile
import time
import traceback
import weakref
from pathlib import Path

os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="verso-bench-data-")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib  # noqa: E402

from bench import make_csv, make_json, make_markdown, make_yaml  # noqa: E402
from verso import session  # noqa: E402
from verso.app import Application  # noqa: E402

try:
    from verso import worker  # noqa: E402
except ImportError:  # sources from before the background worker, for a before/after comparison
    worker = None

BURST, KEY_GAP_MS, PAUSE_MS, TYPING_S = 8, 60, 700, 8.0


def rss_mb():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS"):
            return int(line.split()[1]) // 1024
    return 0


class Counter:
    """Counts calls of a module or object function while it is installed."""

    def __init__(self, owner, name):
        self.owner, self.name, self.calls = owner, name, 0
        self.real = getattr(owner, name)

        def counting(*args, **kwargs):
            self.calls += 1
            return self.real(*args, **kwargs)

        setattr(owner, name, counting)


def files(folder, quick):
    rng = random.Random(1)
    scale = 0.1 if quick else 1
    made = [
        ("big.md", make_markdown(int(2e6 * scale), rng)),
        ("huge.md", make_markdown(int(10e6 * scale), rng)),
        ("data.json", make_json(int(20e6 * scale), rng)),
        ("rows.csv", make_csv(int(50_000 * scale), rng)),
        ("data.yaml", make_yaml(int(5e6 * scale), rng)),
    ]
    for name, text in made:
        (folder / name).write_text(text, encoding="utf-8")
        yield name


def typing(doc, out):
    """Generator step: types bursts into doc and appends each key's latency (ms) to out."""
    pending = []  # due times of inserted keys still waiting for a frame

    def on_tick(_widget, _clock):
        now = time.perf_counter()
        out.extend((now - due) * 1000 for due in pending)
        pending.clear()
        return GLib.SOURCE_CONTINUE

    tick = doc.view.add_tick_callback(on_tick)
    doc.buffer.place_cursor(doc.buffer.get_iter_at_line(min(40, doc.buffer.get_line_count() - 1))[1])
    start = time.perf_counter()
    due = start
    while due - start < TYPING_S:
        for _ in range(BURST):
            wait = due - time.perf_counter()
            if wait > 0:
                yield max(1, int(wait * 1000))
            doc.buffer.begin_user_action()
            doc.buffer.insert_interactive_at_cursor("x", -1, True)
            doc.buffer.end_user_action()
            pending.append(due)
            due += KEY_GAP_MS / 1000
        due += PAUSE_MS / 1000
    yield 1500  # renders started by the last burst finish
    doc.view.remove_tick_callback(tick)


def summary(values):
    if not values:
        return "-"
    values = sorted(values)
    p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
    return f"median {statistics.median(values):7.1f}  p95 {p95:7.1f}  max {values[-1]:7.1f}"


def steps(app, win, folder, names, report):
    writes = Counter(session, "write_draft_async")
    sessions = Counter(type(app), "save_session_now")
    for name in names:
        # A render of the previous (closed) file may still run on the worker; let it end first.
        pool = getattr(worker, "_pool", None)
        idle = pool.submit(lambda: None) if pool is not None else None
        while idle is not None and not idle.done():
            yield 50
        before = rss_mb()
        started = time.perf_counter()
        doc = win.open_file(Gio.File.new_for_path(str(folder / name)))
        pushed = []
        real_run_js = doc._run_js

        def run_js(script, real=real_run_js, pushed=pushed):
            if script.startswith("window.verso.update(") and not pushed:
                pushed.append(time.perf_counter())
            return real(script)

        doc._run_js = run_js
        while doc.loading:
            yield 20
        loaded = time.perf_counter()
        for _ in range(3000):
            if pushed or doc.mode == "edit":
                break
            yield 20
        row = {"file": name, "load": (loaded - started) * 1000,
               "preview": (pushed[0] - started) * 1000 if pushed else None, "rss_loaded": rss_mb() - before}
        for mode in ("edit", "split"):
            doc.set_mode(mode)
            yield 1500
            latencies = []
            writes.calls = sessions.calls = 0
            yield from typing(doc, latencies)
            row[mode] = latencies
            row[mode + "_writes"] = (writes.calls, sessions.calls)
        row["rss_typed"] = rss_mb() - before
        report.append(row)
        win.new_document()  # the window closes with its last tab
        doc.buffer.set_modified(False)
        win.tab_view.close_page(win.tab_view.get_page(doc))
        alive = weakref.ref(doc)
        doc = real_run_js = None  # the bench keeps no reference to the closed tab
        del run_js
        yield 3000
        gc.collect()
        row["rss_closed"] = rss_mb() - before
        row["freed"] = alive() is None
    app.quit()


def main():
    parser = argparse.ArgumentParser(description="Typing latency of a real Verso window with big files.")
    parser.add_argument("--quick", action="store_true", help="smaller generated files")
    args = parser.parse_args()
    folder = Path(tempfile.mkdtemp(prefix="verso-bench-"))
    names = list(files(folder, args.quick))
    report = []
    app = Application()
    app.set_application_id("io.github.maciejziel.VersoBench")

    def on_activate(app):
        state = {}

        def tick():
            windows = app.get_windows()
            if not windows:
                GLib.timeout_add(100, tick)  # the window is not there yet
                return False
            gen = state.setdefault("gen", steps(app, windows[0], folder, names, report))
            try:
                GLib.timeout_add(next(gen), tick)
            except StopIteration:
                pass
            except Exception:
                traceback.print_exc()
                app.quit()
            return False

        GLib.timeout_add(500, tick)

    app.connect("activate", on_activate)
    GLib.timeout_add_seconds(1200, lambda: app.quit() or False)
    app.run([])
    for row in report:
        preview = f"{row['preview']:.0f} ms" if row["preview"] is not None else "-"
        print(f"\n{row['file']}: loaded {row['load']:.0f} ms, first preview update {preview}")
        for mode in ("edit", "split"):
            drafts, sessions = row[mode + "_writes"]
            print(f"  key latency {mode:5s} ms: {summary(row[mode])}   draft writes {drafts}, session writes {sessions}")
        print(f"  memory MB: +{row['rss_loaded']} loaded, +{row['rss_typed']} after typing, +{row['rss_closed']} after closing"
              f" (tab {'freed' if row['freed'] else 'still alive'})")


if __name__ == "__main__":
    main()
