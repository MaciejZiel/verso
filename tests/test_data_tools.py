"""Source lines of tree nodes (click in the data preview → editor line) and the table row cap."""
from verso import render
from verso.render import source_line

JSON = '{\n  "a": 1,\n  "b": [\n    10,\n    {"c": "x", "d": [true, null]}\n  ],\n  "e": "}{\\"[" \n}\n'


def test_json_lines():
    assert source_line("json", JSON, "x.json", []) == 0
    assert source_line("json", JSON, "x.json", [0]) == 1  # "a": the line of its key
    assert source_line("json", JSON, "x.json", [1]) == 2
    assert source_line("json", JSON, "x.json", [1, 0]) == 3
    assert source_line("json", JSON, "x.json", [1, 1]) == 4
    assert source_line("json", JSON, "x.json", [1, 1, 1, 1]) == 4
    assert source_line("json", JSON, "x.json", [2]) == 6  # brackets inside a string do not count


def test_json_missing_or_bad_path():
    assert source_line("json", JSON, "x.json", [5]) is None
    assert source_line("json", JSON, "x.json", [0, 0]) is None
    assert source_line("json", JSON, "x.json", [1, 9]) is None
    assert source_line("json", JSON, "x.json", ["a"]) is None
    assert source_line("json", JSON, "x.json", [-1]) is None
    assert source_line("json", JSON, "x.json", "0") is None


def test_jsonc_comments_with_brackets():
    text = '{\n  // a comment with { and "\n  "a": 1,\n  /* ] */ "b": 2,\n}\n'
    assert source_line("json", text, "tsconfig.json", [1]) == 3


def test_jsonl_lines():
    text = '{"id": 1}\n\n{"id": 2, "x": [1]}\n'
    assert source_line("jsonl", text, "a.jsonl", [1]) == 2
    assert source_line("jsonl", text, "a.jsonl", [1, 1, 0]) == 2
    assert source_line("jsonl", text, "a.jsonl", [5]) is None


def test_yaml_lines():
    text = "servers:\n  - host: a\n    port: 1\n  - host: b\n    port: 2\nname: x\n"
    assert source_line("yaml", text, "a.yaml", [0, 1, 0]) == 3
    assert source_line("yaml", text, "a.yaml", [0, 1, 1]) == 4
    assert source_line("yaml", text, "a.yaml", [1]) == 5
    assert source_line("yaml", "a: 1\n---\nb: 2\n", "a.yaml", [1, 0]) == 2
    assert source_line("yaml", "a: [", "a.yaml", [0]) is None


def test_xml_lines():
    text = '<rss>\n  <channel>\n    <item>A</item>\n    <item>\n      <t>B</t>\n    </item>\n  </channel>\n</rss>\n'
    assert source_line("xml", text, "a.xml", [0]) == 0
    assert source_line("xml", text, "a.xml", [0, 0, 1]) == 3
    assert source_line("xml", text, "a.xml", [0, 0, 1, 0]) == 4
    assert source_line("xml", text, "a.xml", [0, 0, 5]) is None
    assert source_line("xml", "<a><b></a>", "a.xml", [0, 0]) == 0  # found before the error


def test_other_kinds_have_no_lines():
    assert source_line("toml", "a = 1\n", "a.toml", [0]) is None
    assert source_line("ini", "a = 1\n", "a.ini", [0]) is None


def test_table_rows_capped_by_cells(monkeypatch):
    monkeypatch.setattr(render, "TABLE_CELL_LIMIT", 3000)
    wide = ",".join(f"c{i}" for i in range(10)) + "\n" + "\n".join(",".join("1" * 10) for _ in range(1500))
    payload = render.preview_payload("csv", wide, "w.csv")
    assert len(payload["rows"]) == 1000 and payload["total"] == 1500
    assert render.TABLE_ROW_LIMIT >= 100_000


def test_new_strings():
    strings = render.preview_strings()
    assert {"copyPath", "copyValue", "copyColumn", "copyMarkdown", "statMean"} <= set(strings)
