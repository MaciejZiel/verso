import threading

import pytest

from verso import md, worker
from verso.statusbar import _count


def test_adaptive_delay_grows_with_size_and_is_capped():
    assert worker.adaptive_delay(0) == 250
    assert worker.adaptive_delay(200_000) == 250
    assert worker.adaptive_delay(2_000_000) == 430
    assert worker.adaptive_delay(10_000_000) == 1230
    assert worker.adaptive_delay(100_000_000) == worker.MAX_DELAY_MS
    assert worker.adaptive_delay(5_000_000, base=1500) == 1500  # a base above the cap stays
    sizes = [0, 10_000, 300_000, 1_000_000, 3_000_000, 20_000_000]
    assert [worker.adaptive_delay(n) for n in sizes] == sorted(worker.adaptive_delay(n) for n in sizes)


def test_in_background_only_for_big_texts():
    assert not worker.in_background(0)
    assert not worker.in_background(worker.BACKGROUND_CHARS)
    assert worker.in_background(worker.BACKGROUND_CHARS + 1)


class Manual:
    """Runs submitted jobs and posted callbacks only when told to, like a worker thread and a main loop."""

    def __init__(self):
        self.jobs, self.posts = [], []

    def run_jobs(self):
        jobs = self.jobs[:]
        self.jobs.clear()
        for job in jobs:
            job()

    def deliver(self):
        posts = self.posts[:]
        self.posts.clear()
        for fn, args in posts:
            fn(*args)


def latest():
    manual, results = Manual(), []
    work = worker.Latest(results.append, post=lambda fn, *args: manual.posts.append((fn, args)), submit=manual.jobs.append)
    return work, manual, results


def test_latest_delivers_result():
    work, manual, results = latest()
    work.request(len, "abc")
    assert work.busy
    manual.run_jobs()
    manual.deliver()
    assert results == [3] and not work.busy


def test_latest_runs_one_job_at_a_time_and_drops_stale_results():
    work, manual, results = latest()
    work.request(len, "a")
    work.request(len, "bb")  # waits for the first job
    work.request(len, "ccc")  # replaces the waiting one
    assert len(manual.jobs) == 1
    manual.run_jobs()
    manual.deliver()  # the first result is stale; the newest request starts now
    assert results == [] and len(manual.jobs) == 1 and work.busy
    manual.run_jobs()
    manual.deliver()
    assert results == [3] and not work.busy


def test_latest_cancel_and_close_drop_results():
    work, manual, results = latest()
    work.request(len, "a")
    work.cancel()
    manual.run_jobs()
    manual.deliver()
    assert results == [] and not work.busy
    work.request(len, "ab")
    work.close()
    manual.run_jobs()
    manual.deliver()
    work.request(len, "abc")
    assert results == []


def test_latest_raises_job_errors_on_the_main_side():
    work, manual, _results = latest()
    work.request(int, "not a number")
    manual.run_jobs()  # the worker side never raises
    with pytest.raises(ValueError):
        manual.deliver()
    assert not work.busy


def test_parser_per_thread_renders_the_same():
    text = "# A\n\nsome *text* https://example.org\n\n## B\n\n```python\nx = 1\n```\n"
    expected = md.render(text)
    seen = {}

    def run():
        seen["result"] = md.render(text)
        seen["parser"] = md._parser()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    assert seen["result"] == expected
    assert seen["parser"] is not md._parser()  # markdown-it keeps state while parsing; threads never share one


def test_count_words_off_the_main_thread_helper():
    assert _count("one two\n```\ncode here\n```\n", True, None) == (2, None)
    assert _count("one two\n```\ncode here\n```\n", False, 5) == (4, 5)


def test_preview_update_brings_the_outline_headings():
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "4.0")
    from verso.document.preview import _preview_update

    text = "# Title\n\n## Part *two*\n"
    features, script, toc = _preview_update("markdown", text, "a.md")
    assert toc == md.outline(text) and not features and script.startswith("window.verso.update(")
    assert _preview_update("json", '{"a": 1}', "a.json")[2] is None


def test_fence_lexers_are_looked_up_once():
    md._lexer.cache_clear()
    html = md.render("```python\nx = 1\n```\n\n```python\ny = 2\n```\n\n```nosuchlang\nz\n```\n")[0]
    assert html.count('data-lang="python"') == 2 and "nosuchlang" in html
    info = md._lexer.cache_info()
    assert info.misses == 2 and info.hits == 1 and md._lexer("nosuchlang") is None


def test_jobs_leave_the_garbage_collector_alone():
    """gc.disable() on the worker would switch the collector off for the whole process, the main thread too."""
    import gc

    work, manual, results = latest()
    work.request(gc.isenabled)
    manual.run_jobs()
    manual.deliver()
    assert results == [True] and gc.isenabled()


def test_dumps_in_pieces_matches_json_dumps():
    import json
    import random

    rng = random.Random(3)

    def value(depth):
        pick = rng.random()
        if depth > 6 or pick < 0.3:
            return rng.choice([1, -2.5, "żółw \"q\" \\  ", None, True, float("nan"), 10**30])
        if pick < 0.6:
            return [value(depth + 1) for _ in range(rng.choice([0, 1, 3, 17, 200] if depth < 2 else [0, 1, 3]))]
        return {rng.choice(["a", "ą", "k" * 3, "\n"]) + str(i): value(depth + 1) for i in range(rng.choice([0, 2, 5]))}

    samples = [value(0) for _ in range(40)]
    samples += [{"kind": "tree", "tree": {"a": [{"o": [["id", {"v": i}]]} for i in range(5000)]}},
                {1: "int key", None: "x"}, ("toc", (1, "a", "A", 0)), [[i] * 300 for i in range(40)], [], {}]
    for sample in samples:
        assert worker.dumps(sample) == json.dumps(sample, ensure_ascii=False)


def test_word_count_in_pieces_matches_one_regex():
    import random

    from verso import statusbar

    rng = random.Random(5)
    pieces = ["słowo", "it's", "e-mail", "don’t", " ", "\n", "\t", "--", "x" * 70, "żółć", "a1_b", ".", "'"]
    for size in (0, 10, 5000, 300_000):
        text = "".join(rng.choice(pieces) for _ in range(size))
        assert statusbar.count_words(text) == len(statusbar._WORD.findall(text))
    one_long_word = "w" * (3 * statusbar.COUNT_CHUNK)  # no whitespace to cut at: still one piece
    assert statusbar.count_words(one_long_word + " a") == 2
