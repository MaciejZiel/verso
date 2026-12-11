from verso.filecheck import LARGE_FILE_BYTES, open_warning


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


def test_compressed_text_is_not_called_binary():
    # GtkSourceView reads and writes .gz files itself; their raw bytes are full of NULs.
    assert open_warning(300, b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03" + b"\x00" * 20) is None
