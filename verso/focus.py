"""Focus mode helpers: the paragraph or sentence at the cursor, which stays bright while the rest is dimmed."""

import re

_BLANK_LINE = re.compile(r"\n[ \t]*(?=\n)")
# A run of . ! ? … ends a sentence, with closing quotes or brackets, when whitespace or the end follows.
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’»)\]]*(?=\s|$)")


def paragraph_range(text, offset):
    """(start, end) of the paragraph around offset; paragraphs are separated by blank lines.
    On a blank line the range is empty (start == end == offset)."""
    line_start = text.rfind("\n", 0, offset) + 1
    line_end = text.find("\n", offset)
    line_end = len(text) if line_end < 0 else line_end
    if not text[line_start:line_end].strip():
        return offset, offset
    start = 0
    for match in _BLANK_LINE.finditer(text, 0, line_start):
        start = match.end() + 1
    blank = _BLANK_LINE.search(text, line_end)
    end = blank.start() if blank else len(text)
    return start, end


def sentence_range(text, offset):
    """(start, end) of the sentence around offset, within its paragraph. The cursor right after the
    closing period still belongs to that sentence; in the space after it, to the next one (being typed)."""
    para_start, para_end = paragraph_range(text, offset)
    if para_start == para_end:
        return offset, offset
    paragraph = text[para_start:para_end]
    local = offset - para_start
    start, end = 0, len(paragraph.rstrip())
    for match in _SENTENCE_END.finditer(paragraph):
        if match.end() >= local:
            end = match.end()
            break
        start = match.end()
    while start < local and paragraph[start].isspace():
        start += 1
    return para_start + start, para_start + max(end, local)


def current_range(text, offset, unit):
    """The range that stays bright for this unit ("sentence" or "paragraph"); None for "none".
    Any line break works (\r\n, \r, U+2029), the offsets stay those of the text."""
    text = text.replace("\r\n", " \n").replace("\r", "\n").replace("\u2029", "\n")  # same length
    if unit == "sentence":
        return sentence_range(text, offset)
    if unit == "paragraph":
        return paragraph_range(text, offset)
    return None
