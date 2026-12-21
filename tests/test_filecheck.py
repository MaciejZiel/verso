from verso.filecheck import LARGE_FILE_BYTES, SNIFF_BYTES, open_warning, read_start


def test_text_opens_without_a_question():
    assert open_warning(12, "Zażółć gęślą\n".encode()) is None
    assert open_warning(0, b"") is None


def test_nul_bytes_mean_binary_data():
    assert open_warning(100, b"\x7fELF\x02\x01\x01\x00\x00") == "binary"
    assert open_warning(100, b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") == "binary"


def test_utf16_with_a_byte_order_mark_is_text():
    assert open_warning(100, "﻿hello".encode("utf-16-le")) is None
    assert open_warning(100, "﻿hello".encode("utf-16-be")) is None


def test_big_files_ask_first():
    assert open_warning(LARGE_FILE_BYTES, b"text") is None
    assert open_warning(LARGE_FILE_BYTES + 1, b"text") == "large"
    assert open_warning(LARGE_FILE_BYTES + 1, b"\x00") == "binary"  # the stronger reason wins


def _checked(path):
    from gi.repository import Gio

    return open_warning(*read_start(Gio.File.new_for_path(str(path))))


def test_gzip_files_are_checked_by_the_text_inside(tmp_path):
    # GtkSourceView opens .gz files decompressed; their raw bytes are full of NULs either way.
    import gzip

    (tmp_path / "notes.md.gz").write_bytes(gzip.compress(b"# Notes\n" * 5000))
    (tmp_path / "backup.tar.gz").write_bytes(gzip.compress(b"notes.md\x00\x00\x000000644\x00" * 500))
    (tmp_path / "big.json.gz").write_bytes(gzip.compress(b" " * (LARGE_FILE_BYTES + 1)))
    (tmp_path / "broken.gz").write_bytes(b"\x1f\x8b" + b"\x00" * 40)
    assert _checked(tmp_path / "notes.md.gz") is None
    assert _checked(tmp_path / "backup.tar.gz") == "binary"
    assert _checked(tmp_path / "big.json.gz") == "large"
    assert _checked(tmp_path / "broken.gz") == "binary"


def test_start_of_a_regular_file(tmp_path):
    from gi.repository import Gio

    path = tmp_path / "notes.md"
    path.write_bytes(b"# Notes\n" * 2000)
    size, head = read_start(Gio.File.new_for_path(str(path)))
    assert size == 16000 and head == (b"# Notes\n" * 2000)[:SNIFF_BYTES]


def test_named_pipes_and_remote_files_are_not_read(tmp_path):
    import os
    import threading

    from gi.repository import Gio

    os.mkfifo(tmp_path / "pipe")
    result = {}
    reader = threading.Thread(target=lambda: result.update(pipe=read_start(Gio.File.new_for_path(str(tmp_path / "pipe")))),
                              daemon=True)
    reader.start()
    reader.join(2)
    assert not reader.is_alive(), "reading a named pipe blocks until something writes to it"
    assert result["pipe"] is None
    assert read_start(Gio.File.new_for_uri("sftp://example.invalid/notes.md")) is None
