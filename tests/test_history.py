import time

import pytest

from verso import history

URI = "file:///home/me/notes.md"


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "data_dir", lambda: tmp_path)
    return tmp_path / "history"


def texts(uri=URI):
    return [history.read(v) for v in history.versions(uri)]


def test_versions_come_newest_first_and_only_when_the_text_changed():
    for text in ("one", "two", "two", "one"):
        history.add(URI, text)
        time.sleep(0.002)
    assert texts() == ["one", "two", "one"]
    assert history.versions("file:///other.md") == []


def test_the_text_from_before_a_save_is_kept_once():
    history.add(URI, "saved")
    time.sleep(0.002)
    history.add(URI, "newer")
    history.add(URI, "saved", when=5.0, before_save=True)  # already known
    history.add(URI, "from another program", when=6.0, before_save=True)
    assert texts() == ["from another program", "newer", "saved"]  # it was in the file until now


def test_unusual_text_survives():
    text = "zażółć\r\n\u2028 \ud800 \0 🎉"
    history.add(URI, text)
    assert texts() == [text]


def test_a_damaged_copy_is_none():
    history.add(URI, "text")
    [version] = history.versions(URI)
    version.path.write_bytes(b"\x1f\x8bnonsense")
    assert history.read(version) is None


def test_copies_are_private_and_big_files_are_left_out(folder):
    history.add(URI, "text")
    [version] = history.versions(URI)
    assert version.path.stat().st_mode & 0o077 == 0 and version.path.parent.stat().st_mode & 0o077 == 0
    history.add("file:///big", "x" * (history.MAX_BYTES + 1))
    assert history.versions("file:///big") == []


def test_old_versions_are_thinned_out():
    now = 1_800_000_000.0
    times = [now - 60 * i for i in range(60 * 24 * 40)]  # a save every minute for 40 days
    keep = history.kept(times, now)
    assert set(times[:60]) <= keep and times[-1] in keep
    assert 60 + 130 <= len(keep) <= 60 + 145 + 24 * 29 + 15
    assert history.kept(sorted(keep, reverse=True), now) == keep  # thinning again changes nothing
    assert history.kept([], now) == set()


def test_the_files_saved_longest_ago_go_when_there_is_too_much():
    import os
    for i in range(3):
        history.add(f"file:///{i}", str(i) * 50)
        os.utime(history.versions(f"file:///{i}")[0].path, (i + 1, i + 1))
    size = history.versions("file:///2")[0].path.stat().st_size
    history.limit_total(size * 2)
    assert [len(history.versions(f"file:///{i}")) for i in range(3)] == [0, 1, 1]
    history.limit_total(1)
    assert len(history.versions("file:///2")) == 1  # the last file always stays


def test_clear():
    history.add_later(URI, "text")
    history.wait()
    assert texts() == ["text"]
    history.clear()
    assert texts() == []


def test_the_text_of_a_file_is_the_one_in_the_editor():
    assert history.text_of_file("\ufeffa\r\nb\r\n".encode(), []) == "\ufeffa\r\nb"
    assert history.text_of_file("ż\n\n".encode("iso-8859-2"), ["ISO-8859-2"]) == "ż\n"
    assert history.text_of_file(b"\xff", []) is None


def apply(current, lines):
    """Only for texts shown whole (no lines left out)."""
    assert [l for k, l in lines if k in " -"] == current.split("\n")
    return "\n".join(l for k, l in lines if k in " +")


def test_compare():
    assert history.compare("a\nb", "a\nb") == []
    assert apply("a\nb\nc", history.compare("a\nb\nc", "a\nX\nc\nd")) == "a\nX\nc\nd"
    assert history.compare("a\nb", "a\r\nb") == []  # the same words; only the line ends differ
    assert history.compare("", "a") == [("-", ""), ("+", "a")]
    long = [str(i) for i in range(40)]
    changed = [*long[:20], "new", *long[20:]]
    lines = history.compare("\n".join(long), "\n".join(changed))
    assert lines[0] == lines[-1] == ("…", "") and ("+", "new") in lines and len(lines) == 9


def test_line_ends_alone_are_not_a_new_version():
    history.add(URI, "a\nb")
    history.add(URI, "a\r\nb", before_save=True)
    assert len(history.versions(URI)) == 1


def test_an_old_file_copied_back_is_kept_when_verso_saves_over_it():
    old = time.time() - 3 * history.DAY
    old -= old % 86400 - 50000
    history.add(URI, "that day", when=old)
    history.add(URI, "backup", when=old - 60, before_save=True)
    history.add(URI, "saved now")
    assert [history.read(v) for v in history.versions(URI)] == ["saved now", "backup", "that day"]


def test_the_encoding_of_the_file_that_is_replaced():
    text = "zażółć gęślą jaźń"
    assert history.text_of_file(text.encode("cp1250"), ["UTF-8", "WINDOWS-1250"]) == text
    assert history.text_of_file(text.encode(), ["ISO-8859-1"]) == text
    assert history.text_of_file(text.encode("utf-16"), ["UTF-16", "ISO-8859-1"]) == text
    assert history.text_of_file(b"\xff", ["US-ASCII"]) is None
