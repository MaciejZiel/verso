import re

import gi
import pytest

gi.require_version("Gtk", "4.0")

from verso import folder, render


@pytest.fixture
def notes(tmp_path):
    (tmp_path / "b.md").write_text("# Title\r\nThe Needle here\r\nand needle needle\r\n")
    (tmp_path / "Archive").mkdir()
    (tmp_path / "Archive" / "a.txt").write_text("nothing\n")
    (tmp_path / "Archive" / "needle.txt").write_text("")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.md").write_text("needle")
    (tmp_path / ".hidden.md").write_text("needle")
    (tmp_path / "photo.png").write_bytes(b"\x89PNG\0needle")
    (tmp_path / "LICENSE").write_text("text")
    (tmp_path / "data.json").write_text("{}")
    (tmp_path / "loop").symlink_to(tmp_path)
    return tmp_path


def test_children_are_folders_then_text_files(notes):
    assert folder.children(notes) == [("Archive", True), ("loop", True), ("b.md", False), ("data.json", False), ("LICENSE", False)]
    assert folder.children(notes / "gone") == []


def test_walk_does_not_follow_links_to_folders(notes):
    assert [p.relative_to(notes).as_posix() for p in folder.walk(notes)] == [
        "b.md", "data.json", "LICENSE", "Archive/a.txt", "Archive/needle.txt"]


def test_search_finds_text_and_names(notes):
    found = {p.name: m for p, m in folder.search(notes, "needle")}
    assert set(found) == {"b.md", "needle.txt"} and found["needle.txt"] == []
    first, second = found["b.md"]
    text = "# Title\r\nThe Needle here\r\nand needle needle\r\n"
    assert (first.line, second.line) == (1, 2)
    assert second.text == "and needle needle"
    for match in (first, second):
        assert text[match.offset:match.offset + match.length].lower() == "needle"
        assert match.text[match.start:match.start + match.length].lower() == "needle"


def test_search_can_be_stopped_and_takes_the_query_literally(notes):
    assert list(folder.search(notes, "needle", stopped=lambda: True)) == []
    assert list(folder.search(notes, ".*")) == []


@pytest.mark.parametrize("line", ["\t  word", "x" * 300 + " word " + "y" * 300, "… word", "x " * 40 + "… word", " " * 100 + "word"])
def test_the_match_is_marked_in_the_shown_part(line):
    [match] = folder.matches_in(line, re.compile("word"))
    assert match.text[match.start:match.start + 4] == "word" and len(match.text) <= folder.SNIPPET_LENGTH + 1


def test_binary_big_and_other_encodings(tmp_path):
    (tmp_path / "a").write_bytes(b"a\0b")
    (tmp_path / "b").write_bytes(b"x" * (folder.MAX_BYTES + 1))
    (tmp_path / "c").write_bytes("café".encode("cp1252"))
    assert [folder.read_text(tmp_path / n) for n in "abc"] == [None, None, "café"]


def test_a_name_that_is_not_utf_8_can_be_shown(tmp_path):
    import os

    with open(os.fsencode(tmp_path) + b"/caf\xe9.md", "w") as handle:
        handle.write("coffee")
    [(path, _matches)] = folder.search(tmp_path, "coffee")
    assert render.readable(path.name) == "caf\ufffd.md"
