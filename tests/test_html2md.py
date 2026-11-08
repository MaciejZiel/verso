from verso.html2md import convert, decode, for_paste, has_formatting


def test_headings_paragraphs_and_emphasis():
    html = "<h1>Title</h1><h3>Sub <b>bold</b></h3><p>Plain <b>bold</b>, <strong>strong</strong>, <i>it</i>, <em>em</em>, <del>gone</del>.</p>"
    assert convert(html) == "# Title\n\n### Sub bold\n\nPlain **bold**, **strong**, *it*, *em*, ~~gone~~."


def test_emphasis_spaces_move_outside_the_markers():
    assert convert("<p>a<b> bold </b>b</p>") == "a **bold** b"
    assert convert("<p><b><i>both</i></b></p>") == "***both***"
    assert convert("<p><b>   </b>x</p>") == "x"
    assert convert("<p><b>nested <b>twice</b></b></p>") == "**nested twice**"


def test_adjacent_runs_merge():
    assert convert('<p><span style="font-weight:700">Hel</span><span style="font-weight:700">lo</span></p>') == "**Hello**"


def test_links_and_images():
    assert convert('<p><a href="https://gnome.org" title="GNOME">site</a></p>') == '[site](https://gnome.org "GNOME")'
    assert convert('<p><a href="https://gnome.org">https://gnome.org</a></p>') == "<https://gnome.org>"
    assert convert('<p><a href="/a b(1)">x</a></p>') == "[x](</a b(1)>)"
    assert convert('<p><a href="javascript:void(0)">click</a> <a>anchor</a></p>') == "click anchor"
    assert convert('<p><img src="pic.png" alt="A [b]"></p>') == "![A \\[b\\]](pic.png)"
    assert convert('<p><a href="https://x.org"><img src="p.png" alt="p"></a></p>') == "[![p](p.png)](https://x.org)"
    assert convert('<p><img src="data:image/png;base64,AAAA"></p>') == ""


def test_google_redirect_links_are_unwrapped():
    html = '<a href="https://www.google.com/url?q=https://example.com/x&amp;sa=D&amp;ust=1">here</a>'
    assert convert(html) == "[here](https://example.com/x)"


def test_lists_nested_and_ordered():
    html = "<ul><li>a<ul><li>b<ol><li>c</li></ol></li></ul></li><li>d</li></ul>"
    assert convert(html) == "- a\n  - b\n    1. c\n- d"
    assert convert('<ol start="9"><li>nine</li><li>ten<ul><li>x</li></ul></li></ol>') == "9. nine\n10. ten\n    - x"
    assert convert("<ul><li><p>one</p><p>two</p></li></ul>") == "- one\n\n  two"


def test_list_items_without_closing_tags():
    assert convert("<ul><li>a<li>b</ul><p>after") == "- a\n- b\n\nafter"


def test_task_list_checkboxes():
    html = '<ul><li><input type="checkbox" checked> done</li><li><input type="checkbox"> todo</li></ul>'
    assert convert(html) == "- [x] done\n- [ ] todo"


def test_blockquote_and_code():
    html = "<blockquote><p>one</p><blockquote><p>two</p></blockquote></blockquote>"
    assert convert(html) == "> one\n>\n> > two"
    assert convert("<p>use <code>a_b*c</code> and <code>x`y</code></p>") == "use `a_b*c` and ``x`y``"
    assert convert("<p><kbd>Ctrl</kbd></p>") == "`Ctrl`"


def test_code_blocks_keep_whitespace_and_language():
    html = '<pre><code class="language-python">def f():\n    return  1\n\n</code></pre>'
    assert convert(html) == "```python\ndef f():\n    return  1\n```"
    assert convert("<pre>\n```\ninner\n```</pre>") == "````\n```\ninner\n```\n````"
    assert convert("<pre>a<br>b</pre>") == "```\na\nb\n```"


def test_code_from_an_editor_is_a_code_block():
    # VS Code: a monospace <div> with white-space: pre and a <div> per line.
    html = ('<div style="font-family: \'Droid Sans Mono\', monospace;white-space: pre;"><div><span style="color:#569cd6">def'
            '</span><span> f():</span></div><div><br></div><div><span>    pass</span></div></div>')
    assert convert(html) == "```\ndef f():\n\n    pass\n```"
    assert has_formatting(html)


def test_tables():
    html = ("<table><thead><tr><th>Name</th><th align='right'>Qty</th></tr></thead>"
            "<tbody><tr><td>a|b</td><td>1<br>2</td></tr><tr><td colspan=2>wide</td></tr></tbody></table>")
    assert convert(html) == ("| Name |    Qty |\n"
                             "| ---- | -----: |\n"
                             "| a\\|b | 1<br>2 |\n"
                             "| wide |        |")


def test_table_without_header_and_ragged_rows():
    html = "<table><tr><td>a</td><td>b</td><td>c</td></tr><tr><td><p>x</p><p>y</p></td></tr></table>"
    assert convert(html) == "| a      | b   | c   |\n| ------ | --- | --- |\n| x<br>y |     |     |"


def test_layout_table_with_one_column_is_text():
    assert convert("<table><tr><td><p>One</p></td></tr><tr><td>Two</td></tr></table>") == "One\n\nTwo"


def test_line_breaks():
    assert convert("<p>one<br>two</p>") == "one\\\ntwo"
    assert convert("<p>one<br><br>two</p>") == "one\n\ntwo"
    assert convert("<p>end<br></p>") == "end"


def test_markdown_characters_in_text_are_escaped():
    html = "<p># no heading</p><p>1. no list</p><p>- no item</p><p>&gt; no quote</p><p>*a* _b_ snake_case [c] &lt;div&gt; ~~d~~ &amp;amp;</p>"
    assert convert(html) == ("\\# no heading\n\n1\\. no list\n\n\\- no item\n\n\\> no quote\n\n"
                             "\\*a\\* \\_b\\_ snake_case \\[c\\] \\<div> \\~\\~d\\~\\~ \\&amp;")
    assert convert("<p>a\\b `c`</p>") == "a\\\\b \\`c\\`"


def test_scripts_styles_and_comments_are_dropped():
    html = ("<html><head><title>T</title><style>p{color:red}</style><meta charset='utf-8'></head><body>"
            "<!--StartFragment--><p>text<script>alert(1)</script></p><noscript>no</noscript><!--EndFragment--></body></html>")
    assert convert(html) == "text"


def test_whitespace_and_nbsp():
    assert convert("<p>  a \n\t b&nbsp;&nbsp;c&nbsp;</p>\n\n  <div>\n</div>") == "a b c"
    assert convert("<div><div><div>deep</div></div><div>er</div></div>") == "deep\n\ner"


def test_google_docs():
    html = ('<meta charset="utf-8"><b style="font-weight:normal;" id="docs-internal-guid-6e2c">'
            '<h2 dir="ltr" style="line-height:1.38"><span style="font-size:16pt;font-weight:400;white-space:pre-wrap;">Plan</span></h2>'
            '<p dir="ltr"><span style="font-weight:700;white-space:pre-wrap;">Bold</span>'
            '<span style="font-weight:400;white-space:pre-wrap;"> and </span>'
            '<span style="font-weight:400;font-style:italic;white-space:pre-wrap;">italic</span>'
            '<span style="font-weight:400;text-decoration:line-through;"> gone</span>'
            '<span style="font-family:\'Courier New\',monospace;font-weight:400;"> code()</span></p>'
            '<br><ul style="margin-top:0;"><li dir="ltr" style="list-style-type:disc;" aria-level="1">'
            '<p dir="ltr" role="presentation"><span style="font-weight:400;">first</span></p></li>'
            '<ul><li aria-level="2"><p><span>nested</span></p></li></ul>'
            '<li aria-level="1"><p><span>second</span></p></li></ul>'
            '<div dir="ltr" align="left"><table style="border:none"><colgroup><col width="100"></colgroup><tbody>'
            '<tr><td><p><span style="font-weight:700">H1</span></p></td><td><p><span>H2</span></p></td></tr>'
            '<tr><td><p><span>v1</span></p></td><td><p><span>v2</span></p></td></tr></tbody></table></div></b>')
    assert convert(html) == ("## Plan\n\n**Bold** and *italic* ~~gone~~ `code()`\n\n"
                             "- first\n  - nested\n- second\n\n"
                             "| **H1** | H2  |\n| ------ | --- |\n| v1     | v2  |")


def test_microsoft_word():
    html = ("<html xmlns:o='urn:schemas-microsoft-com:office:office'><head><meta name=Generator content='Microsoft Word 15'>"
            "<!--[if gte mso 9]><xml><o:OfficeDocumentSettings></o:OfficeDocumentSettings></xml><![endif]-->"
            "<style><!-- p.MsoNormal {margin:0cm;} --></style></head><body lang=PL>"
            "<p class=MsoNormal><b><span style='mso-bidi-font-weight:normal'>Heading text</span></b><o:p></o:p></p>"
            "<p class=MsoListParagraphCxSpFirst style='text-indent:-18.0pt;mso-list:l0 level1 lfo1'>"
            "<![if !supportLists]><span style='font-family:Symbol'>·<span style='font:7.0pt \"Times New Roman\"'>&nbsp;&nbsp; </span></span><![endif]>"
            "Bullet one<o:p></o:p></p>"
            "<p class=MsoListParagraphCxSpLast style='mso-list:l0 level2 lfo1'>"
            "<!--[if !supportLists]--><span>o<span>&nbsp; </span></span><!--[endif]-->Sub bullet<o:p></o:p></p>"
            "<p class=MsoListParagraphCxSpFirst style='mso-list:l1 level1 lfo2'><![if !supportLists]>2.&nbsp;<![endif]>Second</p>"
            "<p class=MsoNormal><o:p>&nbsp;</o:p></p><p class=MsoNormal>Last<span style='mso-spacerun:yes'>  </span>line</p>"
            "</body></html>")
    assert convert(html) == "**Heading text**\n\n- Bullet one\n    - Sub bullet\n2. Second\n\nLast line"
    assert has_formatting(html)


def test_libreoffice_paragraphs():
    html = ('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.0 Transitional//EN"><html><head><meta http-equiv="content-type" '
            'content="text/html; charset=utf-8"/><style type="text/css">p { margin-bottom: 0.25cm }</style></head>'
            '<body lang="pl-PL" dir="ltr"><p style="margin-bottom: 0cm">First line</p>'
            '<p style="margin-bottom: 0cm"><font face="Liberation Serif"><b>Second</b></font></p></body></html>')
    assert convert(html) == "First line\n\n**Second**"


def test_definition_lists():
    assert convert("<dl><dt>Term</dt><dd>One</dd><dd>Two</dd><dt>Next</dt><dd>Three</dd></dl>") == (
        "Term\n: One\n: Two\n\nNext\n: Three")


def test_horizontal_rule_and_stray_items():
    assert convert("<p>a</p><hr><p>b</p>") == "a\n\n---\n\nb"
    assert convert("<li>stray</li>") == "- stray"


def test_broken_html_does_not_fail():
    for html in ("", "<", "<p", "</b></i>text", "<table><td>x", "<ul><ul><li>a", "<b><i>a</b>b</i>", "<![endif]>",
                 "<pre>", "<a href>", "<ol start=x><li>a</ol>", "<td colspan=zz>a</td>"):
        assert isinstance(convert(html), str)
    assert convert("<b><i>a</b>b</i>") == "***a***b"
    assert convert("<ol start=x><li>a</ol>") == "1. a"


def test_has_formatting():
    assert not has_formatting("<meta charset='utf-8'><span style='color:red'>just text</span>")
    assert not has_formatting("<p>one paragraph<br>with a break</p>")
    assert not has_formatting('<b style="font-weight:normal"><span style="white-space:pre-wrap">x</span></b>')
    assert has_formatting("<p>one</p><p>two</p>")
    assert has_formatting("<span>a <b>b</b></span>")
    assert has_formatting('<span style="font-style:italic">a</span>')
    assert has_formatting('<a href="https://x.org">x</a>')
    assert not has_formatting("<a name='top'>x</a>")
    assert has_formatting("<ul><li>a</li></ul>")


def test_decode():
    assert decode("<p>zażółć</p>".encode()) == "<p>zażółć</p>"
    assert decode("﻿<p>x</p>".encode("utf-16-le")[0:0] + b"\xff\xfe" + "<p>x</p>".encode("utf-16-le")) == "<p>x</p>"
    assert decode(b"<p>x</p>\x00") == "<p>x</p>"
    assert decode(b"\xff<p>") == "�<p>"


def test_deep_nesting_does_not_hit_the_recursion_limit():
    assert convert("<div>" * 5000 + "x") == "x"
    assert convert("<b>" * 5000 + "x") == "**x**"


def test_for_paste_skips_plain_html_only_when_there_is_plain_text():
    assert for_paste("<span>a</span><br>b", True) == ""
    assert for_paste("<span>a</span><br>b", False) == "a\\\nb"
    assert for_paste("<p><b>a</b></p>", True) == "**a**"
