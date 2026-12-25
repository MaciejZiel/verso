"""Earlier versions of files: a compressed copy is kept each time Verso saves one.

~/.local/share/verso/history/<file>/<milliseconds>-<digest>.gz; <file> is a digest of the file's URI.
Many saves in a short time are thinned out as they get older (see kept)."""

import gzip
import hashlib
import os
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from typing import NamedTuple

from .session import data_dir

MAX_BYTES = 2_000_000  # bigger files are not notes, and a copy of each save would fill the disk
MAX_TOTAL = 300_000_000
CONTEXT = 3  # unchanged lines shown around a change
HOUR, DAY = 3600, 86400

# One worker: the version read before a save is stored before the one saved.
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="verso-history")


class Version(NamedTuple):
    time: float  # seconds since the epoch
    digest: str
    path: Path


def history_dir():
    return data_dir() / "history"


def _folder(uri):
    return history_dir() / hashlib.sha256(uri.encode()).hexdigest()[:32]


def digest(text):
    """Tells versions apart; texts that differ only in their line ends are the same one."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def versions(uri):
    """The versions of a file, newest first."""
    found = []
    for path in _folder(uri).glob("*.gz"):
        moment, _dash, digest = path.stem.partition("-")
        if moment.isdigit() and digest:
            found.append(Version(int(moment) / 1000, digest, path))
    return sorted(found, reverse=True)


def read(version):
    """The text of a version, or None when its file is damaged or gone."""
    try:
        with gzip.open(version.path, "rt", encoding="utf-8", errors="surrogatepass", newline="") as handle:
            return handle.read()
    except (OSError, EOFError, ValueError):
        return None


def kept(times, now):
    """Which of the times (newest first) stay: all of the last hour, then the last one of every ten minutes
    for a day, of every hour for a month, and of every day before that. The oldest one always stays."""
    keep, seen = set(), set()
    for moment in times:
        age = now - moment
        size = 0 if age < HOUR else 600 if age < DAY else HOUR if age < 30 * DAY else DAY
        slot = (size, moment if not size else moment // size)
        if slot not in seen:
            seen.add(slot)
            keep.add(moment)
    return keep | set(times[-1:])


def add(uri, text, when=None, before_save=False):
    """Stores a version unless it is the newest one already. before_save: the text that was in the file before
    Verso wrote to it, which is new only when another program (or Verso without the history) wrote it."""
    if len(text) > MAX_BYTES:
        return
    known, mark = versions(uri), digest(text)
    if any(v.digest == mark for v in (known if before_save else known[:1])):
        return
    folder = _folder(uri)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    now = time.time()
    # A file older than its newest version (a backup copied back) was the text until now. With its own time it
    # could land among the old versions that kept() thins out, and be lost at once.
    moment = now if when is None or (known and when <= known[0].time) else when
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".new.")  # readable by the owner only
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(gzip.compress(text.encode("utf-8", "surrogatepass"), 6))
        stamp = int(moment * 1000)
        if known and moment == now:
            stamp = max(stamp, round(known[0].time * 1000) + 1)  # after the one saved in the same millisecond
        os.replace(tmp, folder / f"{stamp:015d}-{mark}.gz")
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    known = versions(uri)
    keep = kept([v.time for v in known], time.time())
    for version in known:
        if version.time not in keep:
            version.path.unlink(missing_ok=True)


def limit_total(maximum=MAX_TOTAL):
    """Forgets the files saved longest ago once all histories together take too much room."""
    folders = []
    for folder in history_dir().glob("*/"):
        stats = [p.stat() for p in folder.glob("*.gz")]
        folders.append((max((s.st_mtime for s in stats), default=0), sum(s.st_size for s in stats), folder))
    total = sum(size for _moment, size, _folder in folders)
    for _moment, size, folder in sorted(folders)[:-1]:
        if total <= maximum:
            break
        shutil.rmtree(folder, ignore_errors=True)
        total -= size


def _quietly(job, *args, **options):
    try:
        job(*args, **options)
    except OSError:
        pass  # a full disk must not get in the way of saving the file itself


def add_later(uri, text, when=None, before_save=False):
    _writer.submit(_quietly, add, uri, text, when, before_save)


def limit_total_later():
    _writer.submit(_quietly, limit_total)


def wait():
    """Blocks until the versions queued so far are on disk."""
    _writer.submit(lambda: None).result()


def clear():
    wait()
    shutil.rmtree(history_dir(), ignore_errors=True)


def text_of_file(data, charsets):
    """The bytes of a file as the text in the editor, which leaves out only the last line end. Read as UTF-8 when
    they are that, otherwise in the first of the charsets they fit; None when there is none."""
    for charset in ("UTF-8", *charsets):
        try:
            text = data.decode(charset)
        except (UnicodeDecodeError, LookupError):
            continue
        if "\0" not in text:  # UTF-16 read as something else
            break
    else:
        return None
    return text[:-2] if text.endswith("\r\n") else text[:-1] if text.endswith(("\n", "\r")) else text


def compare(current, version):
    """What bringing a version back would change: [(kind, line), …] with "+" for a line that returns, "-" for one
    that goes, " " for the lines around them and "…" where unchanged lines are left out. Empty: no difference."""
    if current == version:
        return []
    old, new = ([line.rstrip("\r") for line in text.split("\n")] for text in (current, version))
    lines, last = [], 0
    for group in SequenceMatcher(None, old, new).get_grouped_opcodes(CONTEXT):
        if lines or group[0][1] > 0:
            lines.append(("…", ""))
        last = group[-1][2]
        for tag, start, end, new_start, new_end in group:
            if tag == "equal":
                lines += [(" ", line) for line in old[start:end]]
            else:
                lines += [("-", line) for line in old[start:end]] + [("+", line) for line in new[new_start:new_end]]
    if lines and last < len(old):
        lines.append(("…", ""))
    return lines
