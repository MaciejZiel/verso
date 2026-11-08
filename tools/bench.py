#!/usr/bin/env python3
"""Benchmark of the work Verso does for big files: preview payloads, outline, word count, drafts.

Run from the source tree (no display needed; generated files go to a temporary folder):

    python3 tools/bench.py                  # Markdown 2 MB and 10 MB, JSON 20 MB, CSV 50k rows, YAML 5 MB
    python3 tools/bench.py --quick          # smaller files, a few seconds
    python3 tools/bench.py --file notes.md  # one of your own files (kind from the extension)

For each step it prints the time in ms and where Verso runs it: "main" steps block typing for that
long, "worker" steps run on the background thread (see verso/worker.py), "main, after Nms" runs on
the main thread once typing has paused for N ms. Peak memory (VmRSS) of this process is printed at
the end. In Side by Side and Preview the outline takes its headings from the preview's render.
Typing latency in the real window: tools/bench_gui.py.
"""

import argparse
import csv
import io
import json
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gi  # noqa: E402

gi.require_version("GtkSource", "5")

from verso import document, md, render, session, statusbar, worker  # noqa: E402
from verso.document import AUTOSAVE_DELAY_MS, OUTLINE_DELAY_MS, PREVIEW_DELAY_MS  # noqa: E402

WORDS = "lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor ala ma kota".split()


def _words(rng, n):
    return " ".join(rng.choice(WORDS) for _ in range(n)).capitalize() + "."


def make_markdown(size, rng):
    parts, total, i = ["# Benchmark\n\n"], 0, 0
    while total < size:
        i += 1
        block = f"## Section {i}\n\n{_words(rng, 60)} **bold** *italic* `code` [link](https://example.com).\n\n- one\n- two\n\n"
        if i % 5 == 0:
            block += "```python\ndef f(x):\n    return x * 2\n```\n\n"
        if i % 7 == 0:
            block += "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        parts.append(block)
        total += len(block)
    return "".join(parts)


def make_json(size, rng):
    items, total, i = [], 0, 0
    while total < size:
        item = {"id": i, "name": _words(rng, 3), "tags": [rng.choice(WORDS) for _ in range(3)], "nested": {"x": i * 1.5, "ok": i % 2 == 0}}
        items.append(item)
        total += 130  # about the size of one item with indent=1
        i += 1
    return json.dumps(items, indent=1)


def make_csv(rows, rng):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "name", "city", "value", "date"])
    for i in range(rows):
        writer.writerow([i, _words(rng, 2), rng.choice(WORDS), rng.random() * 1000, f"2024-01-{i % 28 + 1:02d}"])
    return out.getvalue()


def make_yaml(size, rng):
    parts, total, i = [], 0, 0
    while total < size:
        i += 1
        block = f"item{i}:\n  name: {_words(rng, 4)}\n  values: [1, 2, 3]\n  nested:\n    flag: true\n    note: \"{_words(rng, 3)}\"\n"
        parts.append(block)
        total += len(block)
    return "".join(parts)


def timed(fn):
    start = time.perf_counter()
    result = fn()
    return (time.perf_counter() - start) * 1000, result


def where(chars, delay):
    return "worker" if worker.in_background(chars) else f"main, after {worker.adaptive_delay(chars, delay)}ms"


def bench(name, kind, text):
    chars = len(text)
    print(f"\n{name}: {chars / 1e6:.1f} M characters, kind {kind}")
    rows = []
    ms, _ = timed(lambda: document._preview_update(kind, text, name))
    rows.append(("preview payload + JSON", ms, where(chars, PREVIEW_DELAY_MS)))
    if kind == "markdown":
        ms, _ = timed(lambda: md.outline(text))
        rows.append(("outline (shown, Edit mode)", ms, where(chars, OUTLINE_DELAY_MS)))
        if chars <= statusbar.COUNT_LIMIT:
            ms, _ = timed(lambda: statusbar._count(text, True, None))
            rows.append(("word count", ms, where(chars, statusbar.COUNT_DELAY_MS)))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "draft.txt"
        ms, _ = timed(lambda: session._atomic_write(path, text))
        rows.append(("draft write (fsync)", ms, f"worker, after {AUTOSAVE_DELAY_MS}ms"))
    if kind == "markdown":
        print(f"  typing debounce: preview {worker.adaptive_delay(chars, PREVIEW_DELAY_MS)} ms")
    for label, ms, place in rows:
        print(f"  {label:26s} {ms:9.1f} ms   {place}")


def rss_peak_mb():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmHWM"):
            return int(line.split()[1]) // 1024
    return 0


def main():
    parser = argparse.ArgumentParser(description="Benchmark of the work Verso does for big files.")
    parser.add_argument("--quick", action="store_true", help="smaller generated files")
    parser.add_argument("--file", type=Path, help="benchmark this file instead of generated ones")
    args = parser.parse_args()
    if args.file:
        kind = render.kind_of(args.file.name) or "markdown"
        bench(args.file.name, kind, args.file.read_text(encoding="utf-8"))
    else:
        rng = random.Random(1)
        scale = 0.1 if args.quick else 1
        bench("big.md (2 MB)", "markdown", make_markdown(int(2e6 * scale), rng))
        bench("huge.md (10 MB)", "markdown", make_markdown(int(10e6 * scale), rng))
        bench("data.json (20 MB)", "json", make_json(int(20e6 * scale), rng))
        bench("rows.csv (50k rows)", "csv", make_csv(int(50_000 * scale), rng))
        bench("data.yaml (5 MB)", "yaml", make_yaml(int(5e6 * scale), rng))
    print(f"\npeak memory of this process: {rss_peak_mb()} MB")


if __name__ == "__main__":
    main()
