"""Alerts, emoji shortcodes, [[wiki links]] and ==highlight== in the Markdown preview."""

import re

import pytest

from verso import md
from verso.emoji import EMOJI
from verso.render import preview_payload, render_markdown


def html_of(text, base_dir=None):
    return render_markdown(text, base_dir)[0]


# ---------- alerts ----------

@pytest.mark.parametrize("kind", ["NOTE", "TIP", "IMPORTANT", "WARNING", "CAUTION"])
def test_github_alert_kinds(kind):
    html = html_of(f"> [!{kind}]\n> Body text\n")
    name = kind.lower()
    assert f'<div class="markdown-alert markdown-alert-{name}" data-line="0" dir="auto">' in html
    assert f'<p class="markdown-alert-title"><svg class="markdown-alert-icon"' in html
    assert f"</svg>{kind.capitalize()}</p>" in html
    assert '<p data-line="1">Body text</p>' in html
    assert "[!" not in html and "<blockquote" not in html


def test_alert_lowercase_and_marker_alone_in_its_paragraph():
    html = html_of("> [!note]\n>\n> First\n>\n> Second\n")
    assert "markdown-alert-note" in html
    assert '<p data-line="2">First</p>' in html and '<p data-line="4">Second</p>' in html
    assert len(re.findall(r"<p[ >]", html)) == 3  # title + two paragraphs, no empty one for the marker


def test_alert_with_only_the_marker():
    html = html_of("> [!WARNING]\n")
    assert "markdown-alert-warning" in html and len(re.findall(r"<p[ >]", html)) == 1


def test_alert_keeps_inline_markdown_in_body():
    html = html_of("> [!TIP]\n> Use **bold** and `[!NOTE]`\n")
    assert "<strong>bold</strong>" in html and "<code>[!NOTE]</code>" in html


def test_unknown_kind_and_text_before_marker_stay_quotes():
    assert "markdown-alert" not in html_of("> [!FOO]\n> x\n")
    assert "markdown-alert" not in html_of("> Hello [!NOTE]\n")
    assert "markdown-alert" not in html_of("> \\[!NOTE]\n> x\n")
    assert "<blockquote" in html_of("> [!FOO]\n> x\n")


def test_obsidian_custom_title_is_escaped():
    html = html_of('> [!note] My <b>"title"</b>\n> body\n')
    assert "</svg>My &lt;b&gt;&quot;title&quot;&lt;/b&gt;</p>" in html
    assert "<b>" not in html


def test_obsidian_aliases_map_to_github_kinds():
    html = html_of("> [!bug]\n> x\n")
    assert "markdown-alert-caution" in html and "</svg>Bug</p>" in html
    assert "markdown-alert-tip" in html_of("> [!success] Done\n> x\n")


def test_foldable_alerts_are_details():
    folded = html_of("> [!warning]- Spoiler\n> hidden\n")
    assert folded.startswith('<details class="markdown-alert markdown-alert-warning" data-line="0" dir="auto">')
    assert '<summary class="markdown-alert-title">' in folded and "</svg>Spoiler</summary>" in folded
    assert folded.rstrip().endswith("</details>")
    opened = html_of("> [!tip]+\n> shown\n")
    assert '<details class="markdown-alert markdown-alert-tip" data-line="0" dir="auto" open>' in opened


def test_nested_quote_alert_and_alert_with_nested_quote():
    html = html_of("> > [!NOTE]\n> > inner\n")
    assert html.startswith('<blockquote data-line="0" dir="auto">')
    assert '<div class="markdown-alert markdown-alert-note" data-line="0">' in html  # inner: no dir of its own
    html = html_of("> [!NOTE]\n> outer\n> > quoted\n")
    assert html.count("<blockquote") == 1 and html.count("</div>") == 1
    assert html.index("<blockquote") < html.index("</div>")


def test_alert_in_list_and_after_other_blocks():
    html = html_of("# Head\n\ntext\n\n- item\n\n  > [!IMPORTANT]\n  > in a list\n")
    assert '<div class="markdown-alert markdown-alert-important" data-line="6">' in html
    assert '<p data-line="7">in a list</p>' in html


def test_alert_crlf():
    html = html_of("> [!CAUTION]\r\n> careful\r\n\r\nafter\r\n")
    assert "markdown-alert-caution" in html and '<p data-line="1">careful</p>' in html
    assert '<p data-line="3" dir="auto">after</p>' in html


def test_alert_lazy_continuation():
    html = html_of("> [!NOTE]\nlazy line\n")
    assert "markdown-alert-note" in html and '<p data-line="1">lazy line</p>' in html


def test_alert_in_code_block_untouched():
    html = html_of("```\n> [!NOTE]\n```\n\n    > [!TIP]\n")
    assert "markdown-alert" not in html and "&gt; [!NOTE]" in html and "&gt; [!TIP]" in html


def test_alert_headings_stay_in_toc():
    _html, toc, _ = render_markdown("> [!NOTE]\n> ## Inside\n")
    assert [(level, title, line) for level, _a, title, line in toc] == [(2, "Inside", 1)]


# ---------- emoji ----------

def test_emoji_shortcodes():
    html = html_of(":smile: :+1: and :-1: :100: :tada:\n")
    assert html == '<p data-line="0" dir="auto">😄 👍 and 👎 💯 🎉</p>\n'


def test_emoji_unknown_glued_or_in_code_stays():
    assert ":nosuchemoji:" in html_of(":nosuchemoji:\n")
    assert "a:smile:" in html_of("a:smile:\n")
    assert "10:30:45" in html_of("10:30:45\n")
    html = html_of("`:smile:`\n\n```\n:smile:\n```\n")
    assert "😄" not in html and html.count(":smile:") == 2


def test_emoji_in_links_and_headings():
    html = html_of("[:rocket: go](https://example.com/:smile:)\n\n## Ship it :rocket:\n")
    assert "🚀 go" in html and 'href="https://example.com/:smile:"' in html
    assert "Ship it 🚀" in html


def test_emoji_table():
    assert len(EMOJI) >= 200
    assert all(re.fullmatch(r"[a-z0-9_+\-]+", name) for name in EMOJI)
    assert all(value and not value.isascii() for value in EMOJI.values())


# ---------- wiki links ----------

@pytest.fixture
def notes(tmp_path):
    md._wiki_index.clear()
    (tmp_path / "Other note.md").write_text("x")
    (tmp_path / "sub" / "deep").mkdir(parents=True)
    (tmp_path / "sub" / "Nested.md").write_text("x")
    (tmp_path / "sub" / "deep" / "Deeper.md").write_text("x")
    (tmp_path / "data.json").write_text("{}")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "Secret.md").write_text("x")
    yield tmp_path
    md._wiki_index.clear()


def test_wikilink_same_folder(notes):
    html = html_of("See [[Other note]].\n", str(notes))
    assert '<a href="Other%20note.md" class="wikilink">Other note</a>' in html


def test_wikilink_label_and_heading(notes):
    html = html_of("[[Other note#Some Part|the part]]\n", str(notes))
    assert '<a href="Other%20note.md#some-part" class="wikilink">the part</a>' in html


def test_wikilink_found_in_subfolders_case_insensitive(notes):
    html = html_of("[[nested]] [[Deeper]] [[sub/Nested]]\n", str(notes))
    assert 'href="sub/Nested.md"' in html and 'href="sub/deep/Deeper.md"' in html
    assert html.count('href="sub/Nested.md"') == 2


def test_wikilink_with_extension(notes):
    assert 'href="data.json"' in html_of("[[data.json]]\n", str(notes))


def test_wikilink_missing_and_hidden(notes):
    html = html_of("[[Nope]] [[Secret]]\n", str(notes))
    assert html.count('class="wikilink wikilink-missing"') == 2 and "href" not in html


def test_wikilink_without_folder_is_missing():
    assert "wikilink-missing" in html_of("[[Other note]]\n")


def test_wikilink_same_document_heading():
    assert '<a href="#intro" class="wikilink">#Intro</a>' in html_of("[[#Intro]]\n")


def test_wikilink_escapes_label_and_title(notes):
    html = html_of('[[<img src=x onerror=alert(1)>|<b>"bold"</b>]] [[a"b<c]]\n', str(notes))
    assert "<img" not in html and "<b>" not in html
    assert "&lt;b&gt;&quot;bold&quot;&lt;/b&gt;" in html
    assert 'title="No file “a&quot;b&lt;c.md” found"' in html


def test_wikilink_href_cannot_leave_relative_paths(notes):
    (notes / "javascript:alert(1).md").write_text("x")
    html = html_of("[[javascript:alert(1)]] [[//Other note]]\n", str(notes))
    assert 'href="javascript%3Aalert%281%29.md"' in html
    assert 'href="Other%20note.md"' in html


def test_wikilink_not_in_code_and_never_nested_in_a_link(notes):
    html = html_of("`[[Other note]]`\n\n[a [[Other note]] b](#y)\n", str(notes))
    assert "<code>[[Other note]]</code>" in html
    # As with [a [b](c) d](e) in CommonMark, the inner link wins and the outer one stays text.
    assert '[a <a href="Other%20note.md" class="wikilink">Other note</a> b](#y)' in html


def test_wikilink_unclosed_or_empty_stays_text():
    html = html_of("[[open\n\n[[]] [[ ]]\n")
    assert "wikilink" not in html and "[[open" in html


def test_wikilink_regular_links_still_work():
    html = html_of("[x](y.md) and [ref]\n\n[ref]: https://example.com\n")
    assert '<a href="y.md">x</a>' in html and '<a href="https://example.com">ref</a>' in html


def test_wikilink_index_is_cached(notes, monkeypatch):
    html_of("[[Nested]]\n", str(notes))
    calls = []
    monkeypatch.setattr(md.os, "scandir", lambda *a: calls.append(a) or [])
    assert 'href="sub/Nested.md"' in html_of("[[Nested]]\n", str(notes))
    assert not calls


def test_preview_payload_passes_folder(notes):
    payload = preview_payload("markdown", "[[Other note]]\n", "a.md", str(notes))
    assert 'href="Other%20note.md"' in payload["html"]


# ---------- ==highlight== ----------

def test_mark():
    assert "<mark>marked</mark>" in html_of("some ==marked== text\n")
    assert "<mark>with <strong>bold</strong></mark>" in html_of("==with **bold**==\n")


def test_mark_needs_tight_delimiters():
    for text in ("a == b == c\n", "==open\n", "x ==a ==\n", "====\n", "a === b ===\n"):
        assert "<mark>" not in html_of(text), text


def test_mark_skips_code_spans_and_code_blocks():
    assert "<mark>a <code>b==c</code> d</mark>" in html_of("==a `b==c` d==\n")
    html = html_of("`==no==`\n\n```\n==no==\n```\n")
    assert "<mark>" not in html


def test_mark_escapes_content_and_setext_heading_unaffected():
    assert "<mark>a &lt; b &amp; c</mark>" in html_of("==a < b & c==\n")
    assert "<mark>" not in html_of("Title\n==\n") and "<h1" in html_of("Title\n==\n")


# ---------- everything together ----------

def test_combined_keeps_data_lines_and_dir():
    text = "# T :smile:\n\n> [!NOTE]\n> ==hi== [[x]]\n\npara\n"
    html = html_of(text)
    assert re.findall(r'<(\w+)[^>]*data-line="(\d+)"', html) == [("h1", "0"), ("div", "2"), ("p", "3"), ("p", "5")]
    assert html.count('dir="auto"') == 3
    assert md.outline(text)[0][2] == "T 😄"
