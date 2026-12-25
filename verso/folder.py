"""The files of a folder and searching in all of them; the panel is in folderpanel.py."""

import os
import re
from pathlib import Path
from typing import NamedTuple

from gi.repository import Gio

from . import render

SKIPPED = {"node_modules", "__pycache__", "venv", "target", "build", "dist"}  # made by tools: thousands of files nobody wrote
MAX_BYTES = 2_000_000
MAX_FILES = 20_000
MAX_MATCHES = 500
MAX_PER_FILE = 20
SNIPPET_BEFORE, SNIPPET_LENGTH = 24, 160


class Match(NamedTuple):
    line: int  # from 0
    offset: int  # of the match, in characters from the start of the text
    length: int
    text: str  # the line, or the part of it around the match
    start: int  # where the match is in text


def is_text(name):
    """Whether a file with this name is worth listing: something Verso shows, or text by its type."""
    if render.kind_of(name) or "." not in name:
        return True
    kind, _uncertain = Gio.content_type_guess(name, None)
    return Gio.content_type_is_a(kind, "text/plain")


def children(folder):
    """[(name, is a folder), …] of the visible folders and text files, folders first."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    is_folder = entry.is_dir()
                except OSError:
                    continue
                if not entry.name.startswith(".") and (entry.name not in SKIPPED if is_folder else is_text(entry.name)):
                    found.append((entry.name, is_folder))
    except OSError:
        return []
    return sorted(found, key=lambda item: (not item[1], item[0].casefold(), item[0]))


def walk(root):
    """Every text file under root, folder by folder; links to folders are not followed."""
    waiting, count = [Path(root)], 0
    while waiting:
        folder = waiting.pop(0)
        for name, is_folder in children(folder):
            path = folder / name
            if is_folder:
                if not path.is_symlink():
                    waiting.append(path)
                continue
            count += 1
            if count > MAX_FILES:
                return
            yield path


def read_text(path):
    """The text with the offsets it has in the editor, or None for a big, binary or unreadable file."""
    try:
        if path.stat().st_size > MAX_BYTES or not path.is_file():
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")  # one character for each byte, so the offsets hold


def matches_in(text, pattern):
    """The first match in each line that has one."""
    found, line, counted, after = [], 0, 0, 0
    while len(found) < MAX_PER_FILE:
        match = pattern.search(text, after)
        if match is None:
            break
        line += text.count("\n", counted, match.start())
        counted = match.start()
        start = text.rfind("\n", 0, match.start()) + 1
        end = text.find("\n", match.end())
        end = len(text) if end < 0 else end
        shown = max(start, match.start() - SNIPPET_BEFORE) if match.start() - start > 60 else start
        while shown < match.start() and text[shown].isspace():
            shown += 1
        snippet = ("…" if shown > start and text[start:shown].strip() else "") + text[shown:min(end, shown + SNIPPET_LENGTH)].rstrip("\r")
        found.append(Match(line, match.start(), match.end() - match.start(), snippet,
                           match.start() - shown + (1 if snippet.startswith("…") and text[shown] != "…" else 0)))
        after = end
    return found


def search(root, query, stopped=lambda: False):
    """Yields (path, matches) for each file with the query in its name or text."""
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    needle, total = query.lower(), 0
    for path in walk(root):
        if stopped() or total >= MAX_MATCHES:
            return
        text = read_text(path)
        # The plain search is many times faster than the pattern, and most files have no match.
        found = matches_in(text, pattern) if text is not None and needle in text.lower() else []
        if found or pattern.search(path.name):
            total += max(1, len(found))
            yield path, found
