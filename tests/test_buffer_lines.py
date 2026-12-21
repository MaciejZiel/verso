import gi
import pytest

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from verso.document import buffer_lines  # noqa: E402
from verso.mdedit import find_tables  # noqa: E402


@pytest.mark.parametrize("text", [
    "",
    "one",
    "a\nb\n",
    "a\rb\nc",
    "a\r\nb\rc d\n\ne",
    "\r\r\n\n",
    "line same line",  # U+2028 does not end a line in GtkTextBuffer
])
def test_lines_match_the_buffer(text):
    buffer = Gtk.TextBuffer()
    buffer.set_text(text)
    lines = buffer_lines(buffer)
    assert len(lines) == buffer.get_line_count()
    for number, line in enumerate(lines):
        _found, start = buffer.get_iter_at_line(number)
        end = start.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        assert line == buffer.get_text(start, end, True)


def test_table_found_on_the_buffer_lines_after_a_stray_cr():
    buffer = Gtk.TextBuffer()
    buffer.set_text("Tekst\rdalej\n\n|a|b|\n|-|-|\n|1|2|\n")
    lines = buffer_lines(buffer)
    (start, end), = find_tables(lines)
    _found, first = buffer.get_iter_at_line(start)
    assert (start, end) == (3, 6) and first.get_char() == "|"
