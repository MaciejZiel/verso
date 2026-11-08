from verso import html2md
from verso.md import rich_html


def test_rich_html_has_inline_styles_and_no_scripts():
    page = rich_html("# T\n\n`c` and a onclick=x\n\n```\nx\n```\n\n<script>alert(1)</script><img src='a.png' onerror='alert(1)'>")
    assert page.startswith('<meta charset="utf-8">')
    assert "<script" not in page and "onerror" not in page and "data-line" not in page
    assert "a onclick=x" in page  # text that only looks like an attribute stays
    assert '<code style="font-family:monospace;background:' in page  # inline code
    assert '<pre style="background:#f6f8fa;' in page and '<code style="font-family:monospace;">x' in page


def test_rich_html_resolves_relative_links():
    page = rich_html("[a](notes.md) ![i](<images/a b.png>) [t](#top) [w](https://x.org) [j](javascript:alert(1))",
                     "file:///home/u/doc/")
    assert 'href="file:///home/u/doc/notes.md"' in page
    assert 'src="file:///home/u/doc/images/a%20b.png"' in page
    assert 'href="#top"' in page and 'href="https://x.org"' in page and "javascript:" not in page.split("[j]")[0]


def test_rich_html_keeps_alignment_and_skips_front_matter():
    page = rich_html("---\ntitle: x\n---\n| a | b |\n|--:|---|\n| 1 | 2 |\n")
    assert "front-matter" not in page and "title" not in page
    assert '<td style="border:1px solid #d0d7de;padding:4px 8px;text-align:right">1</td>' in page


def test_rich_html_round_trips_through_html2md():
    text = "# Title\n\nSome **bold**, *italic* and `code` with a [link](https://x.org).\n\n- one\n  - two\n- three\n\n> quoted"
    assert html2md.convert(rich_html(text)) == text


def test_rich_html_drops_unquoted_script_links_and_styles_alerts():
    page = rich_html("> [!NOTE]\n> hi\n\n<a href=javascript:alert(1)>x</a> <img src=a.png>", "file:///d/")
    assert "javascript" not in page and 'src="file:///d/a.png"' in page
    assert '<div style="margin:0 0 1em;' in page and "<svg" not in page and ">Note</p>" in page


def test_rich_html_resolves_wiki_links(tmp_path):
    (tmp_path / "Other note.md").write_text("x")
    page = rich_html("[[Other note]]", tmp_path.as_uri() + "/", str(tmp_path))
    assert f'href="{tmp_path.as_uri()}/Other%20note.md"' in page
