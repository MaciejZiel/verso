from verso.statusbar import document_stats, format_reading_time, markdown_prose, parse_goto


def test_stats_of_plain_text():
    text = "Ala ma kota. Kot ma Alę!\nCzy to prawda?\n\nDrugi akapit bez kropki"
    stats = document_stats(text)
    assert stats["words"] == 13
    assert stats["sentences"] == 4
    assert stats["paragraphs"] == 2
    assert stats["lines"] == 4
    assert stats["characters"] == len(text) == 64
    assert stats["characters_no_spaces"] == 64 - 10 - 3
    assert stats["reading_minutes"] == 0


def test_stats_of_empty_and_blank_text():
    assert document_stats("") == {
        "words": 0, "characters": 0, "characters_no_spaces": 0, "lines": 0,
        "paragraphs": 0, "sentences": 0, "reading_minutes": 0,
    }
    stats = document_stats(" \n\t\n")
    assert (stats["words"], stats["paragraphs"], stats["sentences"], stats["lines"]) == (0, 0, 0, 3)


def test_sentence_heuristic():
    assert document_stats("One... Two?! „Three.” (Four.)")["sentences"] == 4
    assert document_stats("Version 1.5 is out. See example.com now")["sentences"] == 2
    assert document_stats("# Heading\n\n- item one\n- item two.")["sentences"] == 2


def test_crlf_counts_as_one_line_break():
    stats = document_stats("a\r\nb\r\n\r\nc")
    assert (stats["lines"], stats["paragraphs"], stats["characters"]) == (4, 2, 6)


def test_reading_time():
    assert document_stats("słowo " * 229)["reading_minutes"] == 1
    assert document_stats("słowo " * 1000)["reading_minutes"] == 4
    assert format_reading_time(0) == "< 1 min"
    assert format_reading_time(4) == "4 min"


def test_markdown_skips_front_matter_and_fenced_code():
    text = "---\ntitle: Notatki o kodzie\n---\n# Tytuł\n\nTekst akapitu.\n\n```python\nprint('nie liczyć tych słów')\n```\n"
    stats = document_stats(text, markdown=True)
    assert stats["words"] == 3
    assert stats["sentences"] == 2
    assert stats["paragraphs"] == 2
    assert stats["lines"] == text.count("\n") + 1
    assert stats["characters"] == len(text)
    assert document_stats(text)["words"] > 3


def test_markdown_prose_keeps_a_leading_rule_and_line_count():
    text = "---\n\nZwykły tekst po linii.\n"
    assert markdown_prose(text) == text
    assert markdown_prose("~~~\nkod\n~~~\npo").split("\n") == ["", "", "", "po"]


def test_parse_goto():
    assert parse_goto("12", 100) == (12, 0)
    assert parse_goto("12:5", 100) == (12, 5)
    assert parse_goto("500", 100) == (100, 0)
    assert parse_goto("abc", 100) == (None, None)


def test_markdown_prose_fast_path_keeps_text():
    text = "Plain *Markdown* with no code.\n\n- item\n"
    assert markdown_prose(text) is text
