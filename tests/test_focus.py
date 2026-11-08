import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from verso.focus import current_range, paragraph_range, sentence_range  # noqa: E402

TEXT = "# Title\n\nFirst one. Second one!\nStill second? Third\n\n  \nLast paragraph."


def span(text, start_end):
    return text[start_end[0]:start_end[1]]


def test_paragraph_between_blank_lines():
    offset = TEXT.index("Second")
    assert span(TEXT, paragraph_range(TEXT, offset)) == "First one. Second one!\nStill second? Third"


def test_paragraph_at_edges_of_text():
    assert span(TEXT, paragraph_range(TEXT, 3)) == "# Title"
    assert span(TEXT, paragraph_range(TEXT, len(TEXT))) == "Last paragraph."
    assert paragraph_range("", 0) == (0, 0)


def test_blank_line_has_no_paragraph():
    offset = TEXT.index("\n  \n") + 2  # inside the whitespace-only line
    assert paragraph_range(TEXT, offset) == (offset, offset)
    assert paragraph_range("a\n\nb", 2) == (2, 2)


def test_paragraph_cursor_at_line_end():
    text = "one\ntwo\n\nthree"
    assert span(text, paragraph_range(text, 3)) == "one\ntwo"
    assert span(text, paragraph_range(text, 7)) == "one\ntwo"


def test_sentence_inside_and_at_the_period():
    offset = TEXT.index("Second") + 2
    assert span(TEXT, sentence_range(TEXT, offset)) == "Second one!"
    after_period = TEXT.index("First one.") + len("First one.")
    assert span(TEXT, sentence_range(TEXT, after_period)) == "First one."


def test_sentence_across_a_line_break_and_unterminated():
    offset = TEXT.index("Still")
    assert span(TEXT, sentence_range(TEXT, offset)) == "Still second?"
    assert span(TEXT, sentence_range(TEXT, TEXT.index("Third"))) == "Third"


def test_sentence_being_typed_after_a_space():
    text = "Done. "
    assert sentence_range(text, len(text)) == (len(text), len(text))


def test_sentence_with_closing_quote():
    text = 'He said "stop." Then left.'
    assert span(text, sentence_range(text, 3)) == 'He said "stop."'
    assert span(text, sentence_range(text, text.index("left"))) == "Then left."


def test_current_range_units():
    assert current_range(TEXT, 3, "none") is None
    assert span(TEXT, current_range(TEXT, 3, "paragraph")) == "# Title"
    assert span(TEXT, current_range(TEXT, TEXT.index("Third"), "sentence")) == "Third"


def test_other_line_breaks():
    text = "One. Two.\r\n\r\nThree.\rStill three.\u2029\u2029Four."
    assert span(text, current_range(text, 1, "paragraph")) == "One. Two.\r"
    assert span(text, current_range(text, text.index("Still"), "paragraph")) == "Three.\rStill three."
    assert span(text, current_range(text, text.index("Two"), "sentence")) == "Two."
    assert span(text, current_range(text, text.index("Four"), "paragraph")) == "Four."
