import sys
import threading

import pytest

from verso.render import format_json, kind_of, parse_json, preview_payload, render_markdown


def test_kind_of():
    assert kind_of("README.md") == "markdown"
    assert kind_of("/a/b/NOTES.Markdown") == "markdown"
    assert kind_of("analiza.json") == "json"
    assert kind_of("plik.txt") is None
    assert kind_of(None) is None


def test_markdown_table_and_toc():
    html, toc, _features = render_markdown("# Tytuł\n\n## Sekcja\n\n| a | b |\n| - | - |\n| 1 | 2 |\n")
    assert "<table data-line=" in html
    assert "<td>1</td>" in html
    assert [(level, name) for level, _, name, _line in toc] == [(1, "Tytuł"), (2, "Sekcja")]
    assert all(anchor for _, anchor, _, _ in toc)


def test_markdown_task_list():
    html, _, _ = render_markdown("- [ ] do zrobienia\n- [x] zrobione\n- zwykły\n")
    assert html.count('type="checkbox"') == 2
    assert html.count("disabled checked>") == 1
    assert "task-list-item" in html
    assert "[ ]" not in html


def test_markdown_code_highlight():
    html, _, _ = render_markdown("```python\nx = 1\n```\n")
    assert 'class="highlight"' in html


def test_parse_json_error_has_line():
    data, error = parse_json('{\n  "a": 1\n  "b": 2\n}')
    assert data is None
    assert error is not None and error.startswith("Line 3")


def test_format_json_keeps_polish():
    assert format_json('{"a":"żółć","b":[1,2]}') == ('{\n  "a": "żółć",\n  "b": [\n    1,\n    2\n  ]\n}\n', None)
    formatted, error = format_json("{zły")
    assert formatted is None and error.startswith("Invalid JSON. Line 1")


def test_preview_payload():
    assert preview_payload("json", '{"a": 1}') == {"kind": "tree", "format": "json", "tree": {"o": [["a", {"n": "1"}]]}}
    assert "error" in preview_payload("json", "[")
    assert preview_payload(None, "x") == {"kind": "none"}
    assert preview_payload("markdown", "# A")["toc"][0][2] == "A"


def test_build_page_has_nonce_csp():
    from verso.render import build_page

    page = build_page()
    assert "script-src 'nonce-" in page
    assert "window.verso" in page
    assert "html.dark .highlight" in page


def _meta_csp(page):
    return page.split('http-equiv="Content-Security-Policy" content="')[1].split('"')[0]


def test_preview_policies_never_reach_the_network():
    from verso.render import PREVIEW_BASELINE_CSP, build_page

    for csp in (_meta_csp(build_page()), PREVIEW_BASELINE_CSP):
        assert "http:" not in csp and "https:" not in csp and "*" not in csp
        assert "base-uri 'none'" in csp and "form-action 'none'" in csp
        assert "default-src 'none'" in csp


def test_toc_names_are_plain_text():
    _, toc, _ = render_markdown("# A &amp; B\n\n# x < y\n")
    assert [name for _, _, name, _ in toc] == ["A & B", "x < y"]


def test_shorten_home():
    from verso.render import shorten_home

    assert shorten_home("/home/ja/Projects", "/home/ja") == "~/Projects"
    assert shorten_home("/home/ja", "/home/ja") == "~"
    assert shorten_home("/home/ja2/x", "/home/ja") == "/home/ja2/x"


def test_tree_keeps_key_order():
    from verso.render import to_tree

    tree = to_tree({"b": 1, "10": [True, None], "a": {}})
    assert [key for key, _ in tree["o"]] == ["b", "10", "a"]
    assert tree["o"][1][1] == {"a": [{"v": True}, {"v": None}]}


def test_build_page_injects_strings_safely(monkeypatch):
    from verso import render

    monkeypatch.setattr(render, "preview_strings", lambda: {"raw": "</script><b>"})
    page = render.build_page()
    assert "window.VERSO_I18N" in page
    assert "</script><b>" not in page


def test_parse_goto():
    from verso.statusbar import parse_goto

    assert parse_goto("12", 100) == (12, 0)
    assert parse_goto(" 7:3 ", 100) == (7, 3)
    assert parse_goto("500", 40) == (40, 0)
    assert parse_goto("0", 40) == (1, 0)
    assert parse_goto("abc", 40) == (None, None)
    assert parse_goto("", 40) == (None, None)


def test_count_words():
    from verso.statusbar import count_words

    assert count_words("Zażółć gęślą jaźń") == 3
    assert count_words("don't stop — well-known  42") == 4
    assert count_words("") == 0


def test_markdown_lines_math_mermaid_front_matter():
    text = "---\ntitle: T\n---\n# H\n\nCena 5$ i 6$, wzór $a_1 * b_2$.\n\n$$\nx^2\n$$\n\n```mermaid\ngraph TD; A-->B\n```\n"
    html, toc, features = render_markdown(text)
    assert '<h1 data-line="3" dir="auto" id="h">' in html
    assert '<table class="front-matter"' in html
    assert '<span class="math math-inline">a_1 * b_2</span>' in html
    assert "5$ i 6$" in html  # currency is not math
    assert '<div class="math math-display" data-line="7">x^2</div>' in html
    assert '<pre class="mermaid">' in html
    assert features == {"math": True, "mermaid": True}
    assert toc == [(1, "h", "H", 3)]


def test_markdown_autolink_and_strikethrough():
    pytest.importorskip("linkify_it")
    html, _, features = render_markdown("~~stare~~ https://example.org")
    assert "<s>stare</s>" in html and '<a href="https://example.org">' in html
    assert features == {"math": False, "mermaid": False}


def test_kinds_for_new_formats():
    assert [kind_of(n) for n in ("a.yml", "b.toml", "c.xml", "d.csv", "e.tsv", "f.html", "g.svg", "h.txt")] == [
        "yaml", "toml", "xml", "csv", "csv", "html", "svg", None]


def test_yaml_tree_keeps_order_and_dates():
    payload = preview_payload("yaml", "zeta: 1\nalfa:\n  - 2026-10-31\n  - true\n")
    assert payload["kind"] == "tree" and payload["format"] == "yaml"
    assert payload["tree"] == {"o": [["zeta", {"v": 1}], ["alfa", {"a": [{"v": "2026-10-31"}, {"v": True}]}]]}


def test_yaml_error_has_position():
    payload = preview_payload("yaml", "a: [1, 2\nb: 3\n")
    assert payload["error"].startswith("Invalid YAML. Line ")


def test_toml_tree():
    payload = preview_payload("toml", 'title = "x"\n[owner]\nname = "M"\n')
    assert payload["tree"] == {"o": [["title", {"v": "x"}], ["owner", {"o": [["name", {"v": "M"}]]}]]}
    assert preview_payload("toml", "a = ")["error"].startswith("Invalid TOML.")


def test_xml_tree_attributes_text_and_repeats():
    payload = preview_payload("xml", '<root id="1"><item>a</item><item>b</item><note lang="pl">tak</note></root>')
    root = payload["tree"]["o"][0]
    assert root[0] == "root"
    assert root[1]["o"] == [
        ["@id", {"v": "1"}], ["item", {"v": "a"}], ["item", {"v": "b"}],
        ["note", {"o": [["@lang", {"v": "pl"}], ["#text", {"v": "tak"}]]}],
    ]
    assert preview_payload("xml", "<a><b></a>")["error"].startswith("Invalid XML. Line 1")


def test_csv_sniffs_semicolon_and_limits_rows(monkeypatch):
    from verso import render

    payload = preview_payload("csv", "imię;wiek\nAla;30\nOla;25\n", "ludzie.csv")
    assert payload["header"] == ["imię", "wiek"] and payload["rows"] == [["Ala", "30"], ["Ola", "25"]]
    assert payload["delimiter"] == "semicolon" and payload["total"] == 2
    tsv = preview_payload("csv", "a\tb\n1\t2\n", "x.tsv")
    assert tsv["header"] == ["a", "b"] and tsv["delimiter"] == "tab"
    monkeypatch.setattr(render, "TABLE_ROW_LIMIT", 3)
    big = preview_payload("csv", "n\n" + "\n".join(str(i) for i in range(10)), "n.csv")
    assert len(big["rows"]) == 3 and big["total"] == 10


def test_svg_payload():
    assert preview_payload("svg", "<svg/>") == {"kind": "image", "svg": "<svg/>"}


def test_yaml_recursive_alias_and_bomb():
    from verso import render

    payload = preview_payload("yaml", "a: &x [1, *x]\n")
    assert payload["tree"]["o"][0][1]["a"][1] == {"v": "*recursive*"}
    bomb = "a: &a [x, x, x, x, x, x, x, x, x, x]\n" + "".join(
        f"{chr(98 + i)}: &{chr(98 + i)} [*{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}]\n"
        for i in range(8))
    assert "too large" in preview_payload("yaml", bomb)["error"]
    assert render.PLAIN_NODE_LIMIT >= 100_000


def test_csv_reader_error_is_reported(monkeypatch):
    import csv

    monkeypatch.setattr(csv, "field_size_limit", csv.field_size_limit)
    old = csv.field_size_limit(10)
    try:
        payload = preview_payload("csv", "a,b\n" + "x" * 50 + ",1\n", "big.csv")
    finally:
        csv.field_size_limit(old)
    assert payload["kind"] == "table" and payload["error"].startswith("Could not read the table")


def test_outline_lines_match_the_source():
    from verso.md import outline

    text = "---\ntitle: x\n---\n# One\n\ntext\n\nTwo\n===\n\n```\n# not a heading\n```\n### Three\n"
    assert [(level, title, line) for level, _, title, line in outline(text)] == [(1, "One", 3), (1, "Two", 7), (3, "Three", 13)]


def test_footnotes_and_definition_lists():
    pytest.importorskip("mdit_py_plugins")
    html, _toc, _features = render_markdown("Tekst[^1].\n\nTermin\n: Opis\n\n[^1]: Przypis.\n")
    assert '<sup class="footnote-ref"><a href="#fn1" id="fnref1">' in html
    assert '<li id="fn1" class="footnote-item">' in html
    assert "<dt" in html and ">Termin</dt>" in html and ">Opis</dd>" in html


def test_footnote_headings_and_ids_stay_out_of_the_way():
    pytest.importorskip("mdit_py_plugins")
    from verso.md import outline

    text = "Tekst[^1].\n\n[^1]: # Notka\n\n# fn1\n\n# B\n"
    assert [(title, line) for _, _, title, line in outline(text)] == [("fn1", 4), ("B", 6)]
    html, _toc, _features = render_markdown(text)
    assert html.count('id="fn1"') == 1  # the heading got another anchor


def test_new_kinds():
    from verso.render import kind_of

    assert kind_of(".env") == kind_of(".env.local") == kind_of("prod.env") == "ini"
    assert kind_of(".editorconfig") == kind_of("verso.service") == kind_of("app.desktop") == "ini"
    assert kind_of("events.jsonl") == kind_of("x.ndjson") == "jsonl"
    assert kind_of("settings.jsonc") == "json"
    assert kind_of(".environment.ini") == "ini"
    assert kind_of(".bashrc") is None


def test_json_with_comments():
    from verso.render import format_json, parse_json, strip_jsonc

    text = '{\n  // comment\n  "url": "http://x/*y*/", /* block */\n  "list": [1, 2,],\n}\n'
    assert preview_payload("json", text, "tsconfig.json")["tree"]
    assert "jsonc" in preview_payload("json", text, "package.json")["error"]  # plain JSON stays strict
    assert preview_payload("json", "[,]", "a.jsonc")["error"]  # a comma without a value is no trailing comma
    assert parse_json(text, allow_comments=True) == ({"url": "http://x/*y*/", "list": [1, 2]}, None)
    assert parse_json(text)[1]  # strict JSON still rejects it
    assert format_json(text)[0] is None  # formatting must not silently drop the comments
    assert strip_jsonc('"a,]"') == '"a,]"'
    assert len(strip_jsonc(text)) == len(text) and strip_jsonc(text).count("\n") == text.count("\n")
    _data, error = parse_json('{\n  // ok\n  "a": 1\n  "b": 2\n}', allow_comments=True)
    assert error.startswith("Line 4,")  # the real mistake, not the comment


def test_json_lines():
    from verso import render

    payload = preview_payload("jsonl", '{"a": 1}\n\n[2]\n')
    assert payload["tree"] == {"a": [{"o": [["a", {"n": "1"}]]}, {"a": [{"n": "2"}]}]}
    assert "Line 2," in preview_payload("jsonl", '1\n{x}\n')["error"]
    assert preview_payload("jsonl", '{"a": "x\u2028y"}\r\n')["tree"]  # only \n separates records
    long = "\n".join("{}" for _ in range(render.JSONL_LIMIT + 3))
    payload = preview_payload("jsonl", long)
    assert len(payload["tree"]["a"]) == render.JSONL_LIMIT and payload["note"]


def test_ini_and_env():
    from verso.render import parse_ini

    assert parse_ini("[Unit]\nDescription=X\n[Service]\nExecStart=/bin/x a=b\n", "x.service") == (
        {"Unit": {"Description": "X"}, "Service": {"ExecStart": "/bin/x a=b"}}, None)
    assert parse_ini("root = true\n[*]\nindent_size = 4\n", ".editorconfig") == ({"root": "true", "*": {"indent_size": "4"}}, None)
    assert parse_ini("export A=1\nB='two words'\nC=x # note\n# comment\n", ".env") == ({"A": "1", "B": "two words", "C": "x"}, None)
    assert parse_ini("[a]\nk=1\nbroken\n", "x.ini") == (None, "Line 3: broken")
    assert parse_ini("[Service]\nEnvironment=A=1\nEnvironment=B=2\n", "x.service") == (
        {"Service": {"Environment": ["A=1", "B=2"]}}, None)
    assert parse_ini("[DEFAULT]\na=1\n[s]\nb=2\n", "x.ini") == ({"DEFAULT": {"a": "1"}, "s": {"b": "2"}}, None)
    assert parse_ini("key: v\n; note\nother: w\n", "x.cfg") == ({"key": "v", "other": "w"}, None)
    assert parse_ini("[s]\na=1\n", ".environment.ini") == ({"s": {"a": "1"}}, None)
    assert parse_ini("TOKEN='abc' # prod\n", ".env") == ({"TOKEN": "abc"}, None)
    payload = preview_payload("ini", "[s]\nk=v\n", "x.ini")
    assert payload["tree"] == {"o": [["s", {"o": [["k", {"v": "v"}]]}]]}


def test_markdown_renders_without_linkify(monkeypatch):
    # Fedora installs markdown-it without linkify-it-py: bare URLs stay text,
    # everything else renders (it used to raise on every document)
    from verso import md

    monkeypatch.setitem(sys.modules, "linkify_it", None)  # found on the disk or not, it cannot be imported
    monkeypatch.setattr(md, "_LOCAL", threading.local())  # a fresh parser, built without linkify
    html, toc, _ = render_markdown("# T\n\n~~stare~~ https://example.org [a](https://b.org)\n")
    assert "<s>stare</s>" in html
    assert "https://example.org" in html and '<a href="https://example.org">' not in html
    assert '<a href="https://b.org">a</a>' in html
    assert toc and toc[0][2] == "T"


def test_markdown_blocks_take_direction_from_their_text():
    html = render_markdown("# Title\n\nمرحبا بالعالم\n\n- one\n\n> quote\n\n| a |\n|---|\n| b |\n\n```\ncode\n```\n")[0]
    for tag in ("h1", "p", "ul", "blockquote", "table"):
        assert 'dir="auto"' in html.split(f"<{tag} ", 1)[1].split(">", 1)[0], tag
    # nested blocks inherit: a dir of their own would hide their text from the outer dir="auto"
    assert "<li dir" not in html and '<li data-line="6" dir' not in html and "<td dir" not in html
    assert '<blockquote data-line="6" dir="auto">\n<p data-line="6">' in html


def test_markdown_fence_with_blank_info_string():
    html, _, _ = render_markdown("``` \nx\n```\n")
    assert "<code>x\n</code>" in html


def test_markdown_front_matter_alias_bomb_is_not_expanded():
    lines = ["a0: &a0 [" + ", ".join(["x"] * 10) + "]"]
    lines += [f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 10) + "]" for i in range(1, 9)]
    html, _, _ = render_markdown("---\n" + "\n".join(lines) + "\n---\n# T\n")
    assert len(html) < 10_000
    assert '<pre class="front-matter"' in html


def test_markdown_front_matter_table():
    html, _, _ = render_markdown("---\ntitle: Notatki\ndate: 2024-01-02\ntags: [a, b]\n---\n# T\n")
    assert '<th dir="auto">title</th><td dir="auto">Notatki</td>' in html
    assert '<th dir="auto">date</th><td dir="auto">2024-01-02</td>' in html
    assert '<th dir="auto">tags</th><td dir="auto">[&#x27;a&#x27;, &#x27;b&#x27;]</td>' in html
    html, _, _ = render_markdown("---\nwhen: 2024-01-02 10:00:00\n---\n")
    assert '<td dir="auto">2024-01-02 10:00:00</td>' in html  # as written, not ISO with a T


def test_format_json_matches_json_dumps():
    import json

    text = '{"a": {}, "b": [], "c": [true, false, null, "x\\n\\u00e9", {"d": [[]]}], "\\u0001": 1}'
    assert format_json(text)[0] == json.dumps(json.loads(text), ensure_ascii=False, indent=2) + "\n"


def test_format_json_keeps_numbers_as_written():
    text = '[1e400, 0.1000000000000000055511151231257827, 1.10, -0, 12345678901234567890123, 1E+2]'
    assert format_json(text)[0] == (
        "[\n  1e400,\n  0.1000000000000000055511151231257827,\n  1.10,\n  -0,\n  12345678901234567890123,\n  1E+2\n]\n")


def test_format_json_refuses_duplicate_keys():
    formatted, error = format_json('{"a": 1, "b": {"x": 1, "x": 2}}')
    assert formatted is None
    assert '"x"' in error and "twice" in error


@pytest.mark.parametrize("text", ["NaN", "[1, Infinity]", '{"a": -Infinity}'])
def test_json_rejects_nan_and_infinity(text):
    data, error = parse_json(text)
    assert data is None and error.startswith("Line 1") and "NaN and Infinity" in error
    assert format_json(text)[0] is None
    assert "error" in preview_payload("json", text, "a.json")
    assert "error" in preview_payload("json", text, "a.jsonc")
    assert "error" in preview_payload("jsonl", text)


def test_json_constant_error_points_at_it():
    _data, error = parse_json('{\n  "NaN": "Infinity",\n  "b": NaN\n}')
    assert error.startswith("Line 3, column 8")
    _data, error = parse_json('{\n  // NaN\n  "b": NaN\n}', allow_comments=True)
    assert error.startswith("Line 3, column 8")


def test_json_preview_shows_numbers_as_written():
    tree = preview_payload("json", '[12345678901234567890123, 1.0, 1e400, true, null, "1"]', "a.json")["tree"]
    assert tree == {"a": [{"n": "12345678901234567890123"}, {"n": "1.0"}, {"n": "1e400"}, {"v": True}, {"v": None}, {"v": "1"}]}
    assert preview_payload("json", '[1.50, // c\n]', "a.jsonc")["tree"] == {"a": [{"n": "1.50"}]}


def test_tree_keeps_big_yaml_integers_as_text():
    tree = preview_payload("yaml", "big: 12345678901234567890123\nsmall: 7\n")["tree"]
    assert tree == {"o": [["big", {"n": "12345678901234567890123"}], ["small", {"v": 7}]]}


def test_heading_ids_avoid_page_ids():
    _html, toc, _ = render_markdown("# Root\n## TOC\n## Content\n## Layout\n## JSON bar\n## Toc\n")
    assert [anchor for _, anchor, _, _ in toc] == ["root-1", "toc-1", "content-1", "layout-1", "json-bar-1", "toc-2"]


@pytest.mark.parametrize(("kind", "text"), [
    ("json", "[" * 5000 + "]" * 5000),
    ("jsonl", "[" * 5000 + "]" * 5000),
    ("yaml", "[" * 5000 + "]" * 5000),
    ("toml", "a = " + "[" * 5000 + "]" * 5000),
    ("xml", "<a>" * 5000 + "</a>" * 5000),
])
def test_deeply_nested_data_gives_an_error(kind, text):
    assert "nested too deeply" in preview_payload(kind, text)["error"]


def test_ini_section_named_like_a_key():
    assert "Line 2" in preview_payload("ini", "foo = 1\n[foo]\nbar = 2")["error"]


def test_yaml_impossible_date():
    assert preview_payload("yaml", "a: 2023-02-30")["error"].startswith("Invalid YAML. ")


def test_preview_payload_never_raises(monkeypatch):
    from verso import render

    def broken(*_args):
        raise KeyError("boom")

    monkeypatch.setattr(render, "render_markdown", broken)
    monkeypatch.setattr(render, "table_payload", broken)
    payload = preview_payload("markdown", "# x")
    # toc None: the headings are unknown, so the outline sidebar keeps the last ones instead of emptying
    assert payload["kind"] == "markdown" and "KeyError" in payload["html"] and payload["toc"] is None
    assert "KeyError" in preview_payload("csv", "a,b")["error"]


def test_markdown_front_matter_with_crlf():
    from verso import md

    text = "---\r\ntitle: x\r\n---\r\n# Hi\r\n"
    html, toc, _ = render_markdown(text)
    assert '<th dir="auto">title</th><td dir="auto">x</td>' in html and "<hr" not in html
    assert toc == md.outline(text) == [(1, "hi", "Hi", 3)]


def test_export_page_blocks_scripts():
    from verso.render import export_page

    content = '<article id="content"><script>alert(1)</script><img src=x onerror="alert(2)"></article>'
    page = export_page("Notes", "theme-github", content, "")
    head = page[: page.index("</head>")]
    csp = head.split('http-equiv="Content-Security-Policy" content="')[1].split('"')[0]
    assert "default-src 'none'" in csp and "script-src" not in csp
    assert "base-uri 'none'" in csp and "form-action 'none'" in csp
    assert "style-src 'unsafe-inline'" in csp and "font-src data:" in csp  # our styles and KaTeX fonts
    assert head.index("Content-Security-Policy") < head.index("<style>")


def test_huge_integers_give_a_parser_error():
    digits = "1" * 5000
    error = preview_payload("json", '{"a": %s, }' % digits, "x.json")["error"]
    assert error.startswith("Invalid JSON. Line 1") and "jsonc" in error
    assert preview_payload("json", "[%s]" % digits, "x.json")["tree"] == {"a": [{"n": digits}]}
    assert preview_payload("toml", "a = " + digits)["error"].startswith("Invalid TOML. ")


def test_export_page_drops_copy_link_tooltip():
    from verso.render import export_page

    content = ('<article id="content"><h2 id="a"><a class="heading-anchor" href="#a" title="Copy Link to Section">'
               '</a>A</h2></article>')
    page = export_page("Notes", "theme-github", content, "")
    assert '<a class="heading-anchor" href="#a"></a>A' in page and "Copy Link" not in page


def test_translatable_modules_are_in_potfiles():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent
    listed = set((root / "po" / "POTFILES.in").read_text(encoding="utf-8").split())
    for path in sorted((root / "verso").glob("*.py")):
        if re.search(r"\b(_|ngettext)\(\s*[\"']", path.read_text(encoding="utf-8")):
            assert f"verso/{path.name}" in listed, path.name


def test_yaml_fast_loader_keeps_data_and_messages():
    import yaml

    from verso.render import parse_yaml

    if getattr(yaml, "CSafeLoader", None) is None:
        pytest.skip("PyYAML without libyaml")
    good = "a: 1\nb: [x, 2.5, true, null]\nc: {d: 2024-01-02}\n---\ne: f\n"
    assert parse_yaml(good) == ([{"a": 1, "b": ["x", 2.5, True, None], "c": {"d": "2024-01-02"}}, {"e": "f"}], None)
    # libyaml words errors differently ("did not find expected ..."); the message stays the Python loader's
    assert parse_yaml("a: [1, 2\n") == (None, "Line 2, column 1: expected ',' or ']', but got '<stream end>'")
    assert parse_yaml('key: "\\q"\n')[1] == "Line 1, column 8: found unknown escape character 'q'"
