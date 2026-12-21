"""Regression tests for the preview's text layer (see tools/fuzz_preview.py): work that grew quadratically
with the input, Copy as Rich Text letting scripts through, and a short run of the random fuzzer."""

import importlib.util
import time
from pathlib import Path

import pytest

from verso import html2md, md

_SPEC = importlib.util.spec_from_file_location("fuzz_preview", Path(__file__).parent.parent / "tools" / "fuzz_preview.py")
FUZZ = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(FUZZ)


def seconds(function, *args):
    start = time.perf_counter()
    function(*args)
    return time.perf_counter() - start


# Each took several seconds (emoji, headings, rich copy: tens of seconds) before the fix; a generous bound
# keeps them from coming back without making the test flaky on a slow machine.
@pytest.mark.parametrize("function, text", [
    (md.render, ":smile:" * 5000),  # linkify asked again around each ":" (5 s)
    (md.render, ":smile: " * 20000),  # markdown-it joined 20 000 text tokens one by one
    (md.render, "# a\n" * 5000),  # each repeated heading tried every earlier id (2.5 s; 55 s at 20 000)
    (md.outline, "## Example\n" * 5000),
    (md.rich_html, "<script>" * 5000),  # a regex looked for </script> from each one (1.5 s; 22 s at 20 000)
    (md.rich_html, '<div><svg class="markdown-alert-icon">' * 5000),  # 5.5 s
    (html2md.convert, "<b>a" + "<br>" * 20000 + "a</b>"),  # "(\s*)(.*?)(\s*)" on line breaks (2.4 s)
    (html2md.convert, "<a href=x>a" + "<br>" * 20000 + "a</a>"),
])
def test_no_quadratic_work(function, text):
    assert seconds(function, text) < 1.5


@pytest.mark.parametrize("text", [
    "example.com==http://http://x",  # ==mark== skipping over a linkify match that did not move on
    "abcdefghijk==http://http://x",
    "example.com[http://http://x](y)",  # markdown-it-py's own linkify inside a link label
])
def test_stale_linkify_scheme_does_not_hang(text):
    assert seconds(md.render, text) < 1.5


def test_emoji_shortcodes_stay_text_for_alt_and_linkify():
    assert 'alt="😄 cat"' in md.render("![:smile: cat](x.png)")[0]
    assert "<a" not in md.render("foo/:smile:example.com")[0]  # as with a typed 😄


def test_repeated_headings_keep_their_ids():
    toc = md.outline("# a\n# a\n# a-1\n# a\n# TOC\n# toc\n# fn1\n")
    assert [entry[1] for entry in toc] == ["a", "a-1", "a-1-1", "a-2", "toc-1", "toc-2", "fn1-1"]


def test_emoji_in_heading_title_and_next_to_links():
    assert md.outline("# Done :tada:\n")[0][2] == "Done 🎉"
    pytest.importorskip("linkify_it")  # bare URLs are links only with linkify-it-py (an optional dependency)
    html = md.render("see https://x.org/:smile: and :smile:")[0]
    assert 'href="https://x.org/:smile:"' in html and "and 😄" in html


@pytest.mark.parametrize("raw", [
    '<img src="x"/onerror="alert(1)">',  # "/" separates attributes, as a space does
    '<img src="x"onerror="alert(1)">',
    '<a/href="javascript:alert(1)">l</a>',
    '<a href="java&#9;script:alert(1)">l</a>',  # browsers drop the tab
    '<a href=" JavaScript:alert(1)">l</a>',
    '<svg><animate attributeName="href" values="javascript:alert(1)"/></svg>',
    '<a href="data:text/html,<script>alert(1)</script>">l</a>',
    '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
    '<form action="https://x.org"><button formaction="javascript:alert(1)">b</button></form>',
    '<img =onerror="alert(1)" src="a.png">',
])
def test_rich_copy_drops_scripts_written_any_way(raw):
    page = md.rich_html(f"<div>\n{raw}\n</div>\n")
    lowered = page.lower()
    assert "javascript" not in lowered and "onerror" not in lowered and "srcdoc" not in lowered
    assert "data:text" not in lowered and "<animate" not in lowered and "<iframe" not in lowered


def test_rich_copy_keeps_images_task_boxes_and_text():
    page = md.rich_html("- [x] done\n\n![i](data:image/png;base64,AA==) a < b & c\n")
    assert '<input type="checkbox" disabled checked>' in page
    assert 'src="data:image/png;base64,AA=="' in page and "a &lt; b &amp; c" in page


def test_front_matter_values_take_their_own_direction():
    html = md.render("---\ntitle: שלום\n---\ntext\n")[0]
    assert '<td dir="auto">שלום</td>' in html


def test_short_fuzz_run():
    failures = []
    FUZZ.check_random(60, 7, 2.0, lambda message, _sample: failures.append(message))
    assert failures == []
