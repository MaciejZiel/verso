"""The outline sidebar without a window: which rows change, where the list scrolls, moving sections and
the table of contents kept in a document."""

import pytest

from verso import md, mdedit
from verso.outline import changed_range, follow_offset, parents, reading_offset


def test_parents_follow_the_levels():
    assert parents([1, 2, 3, 3, 2, 1, 3]) == [-1, 0, 1, 1, 0, -1, 5]
    assert parents([3, 2, 1]) == [-1, -1, -1]


@pytest.mark.parametrize(("old", "new", "expected"), [
    ("abc", "abc", (3, 3, 3)),
    ("abc", "axc", (1, 2, 2)),
    ("abc", "abxc", (2, 2, 3)),
    ("abc", "ac", (1, 2, 1)),
    ("aa", "aaa", (2, 2, 3)),
    ("", "ab", (0, 0, 2)),
])
def test_only_the_changed_rows_are_replaced(old, new, expected):
    assert changed_range(list(old), list(new)) == expected


def test_the_list_moves_only_when_the_row_leaves_the_middle():
    assert follow_offset(500, 100, 2000, 540, 560) == 500
    assert follow_offset(500, 100, 2000, 575, 595) == 525  # just enough
    assert follow_offset(500, 100, 2000, 510, 530) == 480
    assert follow_offset(0, 100, 2000, 5, 25) == 0
    assert follow_offset(1900, 100, 2000, 1980, 2000) == 1900


def test_the_reading_line_sinks_to_the_bottom_without_a_jump():
    page, end = 600, 3000
    lines = [value + reading_offset(value, page, end) for value in range(0, end + 1, 10)]
    steps = [b - a for a, b in zip(lines, lines[1:])]
    assert lines[0] == 8 and lines[-1] == end + page - 8
    assert min(steps) > 0 and max(steps) <= 20
    assert reading_offset(0, 600, 0) == 8  # the whole text fits


TEXT = "# Doc\n\nIntro\n\n## A\n\na\n\n### A1\n\na1\n\n## B\n\nb"


def move(text, index, step):
    edit = mdedit.move_section(text, *md.sections(text), index, step)
    if edit is None:
        return None
    start, end, replacement, offset = edit
    return text[:start] + replacement + text[end:], offset


def test_a_section_moves_with_everything_under_it():
    down, offset = move(TEXT, 1, 1)
    assert down == "# Doc\n\nIntro\n\n## B\n\nb\n\n## A\n\na\n\n### A1\n\na1"
    assert down[offset:].startswith("## A\n")
    up, offset = move(TEXT, 3, -1)
    assert up == down and up[offset:].startswith("## B\n")
    assert move(down, 2, -1)[0] == TEXT  # and back


def test_a_section_stays_under_its_parent():
    assert move(TEXT, 0, 1) is None
    assert move(TEXT, 1, -1) is None  # the first one
    assert move(TEXT, 2, 1) is None  # A1 does not leave A
    assert move(TEXT, 3, 1) is None


def test_headings_in_code_quotes_and_lists_do_not_split_a_section():
    text = "## A\n\n```\n## code\n```\n\n> ## quote\n\n- ## item\n\n## B\n\nb\n"
    outline = md.outline(text)
    last = len(outline) - 1
    assert outline[last][2] == "B"
    assert move(text, last, -1)[0] == "## B\n\nb\n\n## A\n\n```\n## code\n```\n\n> ## quote\n\n- ## item\n"
    assert move(text, 1, 1) is None  # the quoted heading itself


def test_sections_with_underlined_headings_and_front_matter():
    text = "---\ntitle: x\n---\n\nOne\n===\n\n1\n\nTwo\n===\n\n2\n"
    assert move(text, 0, 1)[0] == "---\ntitle: x\n---\n\nTwo\n===\n\n2\n\nOne\n===\n\n1\n"


def contents(text, offset=0):
    line = md.line_after_block(text, text[:offset].count("\n"))
    edit = mdedit.table_of_contents(text, md.outline(text), line, md.toc_marks(text))
    return None if edit is None else text[:edit[0]] + edit[2] + text[edit[1]:]


def test_a_table_of_contents_is_inserted_and_links_to_the_headings():
    result = contents(TEXT, TEXT.index("Intro"))
    assert result.startswith("# Doc\n\nIntro\n\n<!-- toc -->\n\n- [A](#a)\n  - [A1](#a1)\n- [B](#b)\n\n<!-- /toc -->\n\n## A\n")
    html, _toc, _features = md.render(result)
    for _level, anchor, _title, _line in md.outline(result):
        assert f'id="{anchor}"' in html
    assert 'href="#a1"' in html


def test_a_table_of_contents_is_renewed_in_place():
    first = contents(TEXT, TEXT.index("Intro"))
    assert contents(first) is None  # nothing changed
    renewed = contents(first.replace("## B", "## C [x] `y`"), len(first))
    assert renewed.count("<!-- toc -->") == 1
    assert "- [C \\[x\\] y](#c-x-y)" in renewed and "(#b)" not in renewed


def test_marks_in_a_code_block_are_not_the_table_of_contents():
    text = "```\n<!-- toc -->\n<!-- /toc -->\n```\n\n## A\n"
    assert md.toc_marks(text) is None
    assert contents(text, len(text)).endswith("## A\n\n<!-- toc -->\n\n- [A](#a)\n\n<!-- /toc -->")


def test_no_headings_no_table_of_contents():
    assert contents("text") is None
    assert contents("# Only the title\n") is None


def test_a_moved_underlined_heading_does_not_join_the_text_above_it():
    moved, offset = move("A\n---\ntext\n## B\n\nbody\n", 0, 1)
    assert [entry[2] for entry in md.outline(moved)] == ["B", "A"]
    assert moved[offset:].startswith("A\n---")


def test_indented_headings_are_sections_too():
    text = "## A\n\na\n\n ## B\n\nb\n\n## C\n\nc"
    assert move(text, 2, -1)[0] == "## A\n\na\n\n## C\n\nc\n\n ## B\n\nb"


@pytest.mark.parametrize(("text", "start"), [
    ("---\ntitle: x\n---\n\n## A\n", "---\ntitle: x\n---\n\n<!-- toc -->"),
    ("Title\n=====\n\n## A\n", "Title\n=====\n\n<!-- toc -->"),
    ("```\ncode\n\nmore\n```\n## A\n", "```\ncode\n\nmore\n```\n\n<!-- toc -->"),
    ("one\ntwo\n\n## A\n", "one\ntwo\n\n<!-- toc -->"),
    ("- a\n- b\n\n## A\n", "- a\n- b\n\n<!-- toc -->"),
])
def test_a_table_of_contents_does_not_split_a_block(text, start):
    result = contents(text)
    assert result.startswith(start)
    assert contents(result) is None  # found again, not inserted twice
    assert "A" in [entry[2] for entry in md.outline(result)]
