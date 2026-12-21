#!/usr/bin/env python3
"""Fuzzes the preview's text layer: Markdown → HTML (md.render, md.outline), Copy as Rich Text
(md.rich_html) and HTML → Markdown (html2md).

Two kinds of checks:
- random documents built from the syntax the preview handles (alerts, wiki links, ==mark==, :emoji:,
  math, raw HTML, CRLF, RTL, combining marks…): no exception, a time limit per document, and the
  Copy as Rich Text output free of scripts, event handlers and script URLs;
- growth: each adversarial pattern at n and 4n repetitions; a time ratio far above 4 means
  quadratic (or worse) work, which freezes the editor on every keystroke.

    python3 tools/fuzz_preview.py [--cases 2000] [--seed 1] [--size 20000]

Exits 1 when a check fails. tests/test_preview_fuzz.py runs a small, fast version of both."""

import argparse
import os
import random
import re
import sys
import time
from html.parser import HTMLParser

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from verso import html2md, md  # noqa: E402

MD_PIECES = [
    "> [!NOTE]", "> [!tip]- Title", "> [!WARNING]+ ", "> ", "[!", "]", "[[", "]]", "[[Note|label]]", "[[#Heading]]",
    "[[a#b]]", "|", "==", "=", "==x==", ":smile:", ":", ":+1:", "smile", "$", "$$", "$x$", "\\", "`", "```", "~~",
    "*", "**", "_", "#", "## ", "- ", "1. ", "- [ ] ", "[x](y)", "[x]", "(", ")", "<", ">", "<div>", "</div>",
    "<script>", "</script>", "<img src=x onerror=a>", '<a href="javascript:x">', "<a/href=javascript:x>",
    "java\tscript:", "<svg>", "<details>", "</details>", "<!--", "-->", "&amp;", "&#", "http://a.com/", "www.a.com",
    "a@b.cd", "example.com", "http://http://x", " ", "  ", "\n", "\n\n", "\r\n", "\r", "\t", "---", "...", "|a|b|\n|-|-|\n", "[^1]", "[^1]: x",
    "Term\n: def", "שלום", "مرحبا", "é", "‏", "‮", "👍🏽", "👨‍👩‍👧", "﻿", "\x00", "x", "word",
]
HTML_PIECES = [
    "<p>", "</p>", "<b>", "</b>", "<i>", "<strong>", "<em>", "<br>", "<a href=x>", "<a href='javascript:a'>", "</a>",
    "<ul>", "<ol start=3>", "<li>", "</li>", "</ul>", "<table>", "<tr>", "<td>", "<th colspan=99999>", "</table>",
    "<pre>", "</pre>", "<code>", "</code>", "<span style='font-weight:700'>", "<span style='font-family:Courier'>",
    "</span>", "<h1>", "<h7>", "<blockquote>", "<img src=a.png alt='x]'>", "<img src=data:x>", "<dl><dt>", "<dd>",
    "<!--[if !supportLists]-->", "<!--[endif]-->", "<![if !supportLists]>", "<![endif]>", "<p style='mso-list:l0 level2'>",
    "<script>", "</script>", "<style>", "<div style='white-space:pre;font-family:monospace'>", "&nbsp;", "&lt;",
    "*", "_", "`", "[", "]", "|", "#", "1.", "-", " ", "\n", "\t", "text", "שלום", "é", "<", ">", "&",
]
_BAD_TAGS = {"script", "iframe", "object", "embed", "base", "link", "style", "frame", "frameset", "animate", "set"}


class _RichAudit(HTMLParser):
    """Reads the Copy as Rich Text output as a browser would and notes anything that could run or load code."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems = []

    def handle_starttag(self, tag, attrs):
        if tag in _BAD_TAGS or (tag == "meta" and attrs != [("charset", "utf-8")]):
            self.problems.append(f"<{tag}>")
        for name, value in attrs:
            bare = re.sub(r"[\x00-\x20\x7f]+", "", value or "").lower()
            if name.startswith("on") or name == "srcdoc" or bare.startswith(("javascript:", "vbscript:")) or (
                    bare.startswith("data:") and not bare.startswith("data:image/")):
                self.problems.append(f"<{tag} {name}={value!r}>")

    handle_startendtag = handle_starttag


def rich_problems(page):
    audit = _RichAudit()
    audit.feed(page)
    audit.close()
    return audit.problems


MD_PATTERNS = {  # repeated n times: each must grow about linearly
    "emoji run": ":smile:",
    "emoji spaced": ":smile: ",
    "colons": "::",
    "mark unclosed": "==a ",
    "mark closed": "==a== ",
    "mark in url": "www.a.com/==a==",  # one long URL (many URLs in a paragraph: linkify-it itself is quadratic)
    "mark in link": "[==a ",
    "wiki unclosed": "[[a",
    "wiki": "[[a]] ",
    "wiki ref": "[[a]][",
    "wiki bar": "[[a|",
    "math unclosed": "$a ",
    "alert": "> [!NOTE]\n> x\n\n",
    "alert marker": "[!NOTE]",
    "same headings": "# a\n",
    "raw html": "<div x='",
    "rtl": "שלום ",
}
RICH_PATTERNS = {
    "script unclosed": "<script>",
    "svg icon unclosed": '<div><svg class="markdown-alert-icon">',
    "tag unclosed": "<div <a ",
    "attrs": "<div style='",
}
HTML_PATTERNS = {
    "br in bold": ("<b>a", "<br>", "a</b>"),
    "br in link": ("<a href=x>a", "<br>", "a</a>"),
    "spaces in bold": ("<b>", "a \n", "</b>"),
    "nested": ("", "<b><i>", "x"),
    "cells": ("<table><tr>", "<td>a", "</table>"),
    "list items": ("<ul>", "<li>a", "</ul>"),
    "escapes": ("<p>", "_*[`", "</p>"),
    "unclosed tags": ("", "<a ", ""),
    "word list": ("", "<p style='mso-list:l0 level1'><!--[if !supportLists]-->1.<!--[endif]-->x</p>", ""),
}


def timed(function, *args):
    start = time.perf_counter()
    result = function(*args)
    return result, time.perf_counter() - start


def random_doc(rng, pieces, length):
    return "".join(rng.choice(pieces) for _ in range(length))


def check_random(cases, seed, limit, report):
    rng = random.Random(seed)
    for case in range(cases):
        text = random_doc(rng, MD_PIECES, rng.randint(1, 400))
        try:
            _html, took = timed(md.render, text, "/nonexistent")
            md.outline(text)
            rich, rich_took = timed(md.rich_html, text, "file:///d/")
            back, back_took = timed(html2md.convert, rich)
            md.render(back)
        except Exception as error:  # noqa: BLE001 — any exception is a finding
            report(f"markdown case {case}: {type(error).__name__}: {error}", text)
            continue
        if max(took, rich_took, back_took) > limit:
            report(f"markdown case {case}: slow ({max(took, rich_took, back_took):.2f}s)", text)
        bad = rich_problems(rich)
        if bad:
            report(f"markdown case {case}: unsafe Copy as Rich Text output {bad[0]}", text)
        source = random_doc(rng, HTML_PIECES, rng.randint(1, 400))
        try:
            converted, took = timed(html2md.convert, source)
            html2md.for_paste(source, True)
            md.render(converted)
        except Exception as error:  # noqa: BLE001
            report(f"html case {case}: {type(error).__name__}: {error}", source)
            continue
        if took > limit:
            report(f"html case {case}: slow ({took:.2f}s)", source)


def growth(function, make, n):
    """Seconds for make(n) and make(4n)."""
    function(make(max(1, n // 20)))  # warm up (parser, regex caches)
    return timed(function, make(n))[1], timed(function, make(4 * n))[1]


def check_growth(size, report, ratio_limit=10.0, floor=0.05):
    cases = [(f"render: {name}", md.render, lambda n, p=piece: p * n) for name, piece in MD_PATTERNS.items()]
    cases += [(f"outline: {name}", md.outline, lambda n, p=piece: p * n) for name, piece in MD_PATTERNS.items()
              if name in ("same headings", "alert")]
    cases += [(f"rich_html: {name}", md.rich_html, lambda n, p=piece: p * n) for name, piece in RICH_PATTERNS.items()]
    cases += [(f"html2md: {name}", html2md.convert, lambda n, p=parts: p[0] + p[1] * n + p[2])
              for name, parts in HTML_PATTERNS.items()]
    results = []
    for name, function, make in cases:
        small, large = growth(function, make, size)
        # Below the floor the timings are noise; a ratio near 4 is linear, near 16 quadratic.
        ratio = large / max(small, floor / 4)
        results.append((name, small, large, ratio))
        print(f"{name:32s} {small:7.3f}s {large:7.3f}s ×{ratio:5.1f}", flush=True)
        if large > floor and ratio > ratio_limit:
            report(f"{name}: {small:.3f}s → {large:.3f}s for 4× the input (×{ratio:.1f})", None)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cases", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--size", type=int, default=5000, help="repetitions of each growth pattern (and 4×)")
    parser.add_argument("--limit", type=float, default=1.0, help="seconds allowed per random document")
    args = parser.parse_args()
    failures = []

    def report(message, sample):
        failures.append(message)
        print("FAIL", message)
        if sample is not None:
            print("     ", repr(sample[:300]))

    check_growth(args.size, report)
    check_random(args.cases, args.seed, args.limit, report)
    print(f"{len(failures)} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
