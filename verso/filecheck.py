"""Checks made before a file is opened: binary data, which an editor would mangle on saving, and a size
that makes editing slow. Both only ask; the file opens if the user wants it."""

from gi.repository import Gio, GLib

LARGE_FILE_BYTES = 20 * 1024 * 1024  # 20 MB of JSON reloads in ~7 s and its preview needs hundreds of MB
SNIFF_BYTES = 8192  # the start of the file that is looked at, as git and grep do

_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
_GZIP_MAGIC = b"\x1f\x8b"  # GtkSourceView reads and writes gzip-compressed text itself


def looks_binary(head):
    """NUL bytes near the start mean binary data; UTF-16 text has them too, but starts with a byte order mark."""
    return not head.startswith(_UTF16_BOMS + (_GZIP_MAGIC,)) and b"\x00" in head


def open_warning(size, head):
    """'binary', 'large' or None (opens without asking), from the file's size and its first bytes."""
    if looks_binary(head):
        return "binary"
    if size > LARGE_FILE_BYTES:
        return "large"
    return None


def read_start(file):
    """(size, first SNIFF_BYTES bytes) of a regular local file, read on the calling (main) thread; None
    when it is not checked: remote files (a slow mount would freeze the window), named pipes and devices
    (reading could block for good) and files that cannot be read (the loader says why)."""
    if not file.is_native():
        return None
    try:
        info = file.query_info("standard::type,standard::size", Gio.FileQueryInfoFlags.NONE, None)
        if info.get_file_type() != Gio.FileType.REGULAR:
            return None
        stream = file.read(None)
        try:
            head = stream.read_bytes(SNIFF_BYTES, None).get_data() or b""
        finally:
            stream.close(None)
    except GLib.Error:
        return None
    return info.get_size(), head
