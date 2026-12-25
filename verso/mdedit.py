"""Markdown writing helpers without GTK: list continuation, inline formatting, links from pasted URLs."""

import re

# Indent, then a bullet or a number with its delimiter, an optional task box, then the text.
_ITEM = re.compile(r"^(?P<indent>[ \t]*)(?:(?P<bullet>[-*+])|(?P<number>\d{1,9})(?P<delim>[.)]))"
                   r"(?P<space>[ \t]+)(?P<task>\[[ xX]\][ \t]+)?(?P<text>.*)$")
_QUOTE = re.compile(r"^(?P<prefix>[ \t]*(?:>[ \t]?)+)(?P<text>.*)$")
_URL = re.compile(r"^(?:https?|ftp|mailto):\S+$|^www\.\S+\.\S+$")
_RULE = re.compile(r"^[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


def continue_line(line):
    """What Enter at the end of this line should do in a list or quote:
    (None, None) for an ordinary line, ("end", None) to remove an empty item's marker,
    or ("insert", prefix) to start the next line with prefix."""
    quote = _QUOTE.match(line)
    prefix, rest = (quote["prefix"], quote["text"]) if quote else ("", line)
    if _RULE.match(rest):
        return (None, None)  # a thematic break such as "* * *", not a list item
    item = _ITEM.match(rest)
    if item:
        if not item["text"].strip():
            return ("end", None)
        if item["number"]:
            marker = f"{int(item['number']) + 1}{item['delim']}"
        else:
            marker = item["bullet"]
        task = "[ ] " if item["task"] else ""
        return ("insert", f"{prefix}{item['indent']}{marker}{item['space']}{task}")
    if quote:
        if not rest.strip():
            return ("end", None)
        return ("insert", prefix)
    return (None, None)


def _front_matter_end(lines):
    """Index of the line closing the front matter, or -1. As md._FRONT_MATTER: "---" on the first line
    and a closing "---" or "..." line from the third line on; without it, the first line is a thematic break."""
    if lines and lines[0].rstrip() == "---":
        return next((i for i in range(2, len(lines)) if lines[i].rstrip() in ("---", "...")), -1)
    return -1


def front_matter_open(lines):
    """Whether these first lines of a document start a front matter that they do not close yet."""
    return bool(lines) and lines[0].rstrip() == "---" and _front_matter_end(lines) == -1


def literal_lines(lines):
    """For each line, whether it is inside a fenced code block or the front matter (one pass)."""
    flags = []
    fence = None
    front_end = _front_matter_end(lines)
    for index, line in enumerate(lines):
        if index <= front_end:
            flags.append(True)
            continue
        match = _FENCE.match(line)
        flags.append(fence is not None or match is not None)
        if match is None:
            continue
        mark = match.group(1)
        if fence is None:
            fence = mark
        elif mark[0] == fence[0] and len(mark) >= len(fence) and not line.strip().strip(mark[0]):
            fence = None
    return flags


def in_literal_block(lines, following=()):
    """True when the line after these lines is inside a fenced code block or the front matter,
    where list markers are just text. following: the lines after that one, where the front
    matter's closing line may be."""
    return bool(lines) and literal_lines([*lines, "", *following])[len(lines)]


def toggle_wrap(text, marker):
    """Wraps text in marker (** for bold, * or _ for italic, ` for code), or unwraps it when the
    whole text already is one such span. A single * does not mistake bold (**x**) for italic: ***x*** is both."""
    if len(text) > 2 * len(marker) and _is_one_span(text, marker):
        return text[len(marker):-len(marker)]
    return f"{marker}{text}{marker}"


_SPAN_TYPES = {"*": "em", "_": "em", "**": "strong", "__": "strong"}


def _is_one_span(text, marker):
    """Whether the Markdown parser reads the whole text as one span made with this marker: not
    "*foo* and *bar*" (two spans), "*a\\*b*" (an escaped star) or "a * b" (a literal star)."""
    from . import md  # markdown-it is loaded only when formatting is used

    tokens = md.inline_tokens(text)
    if marker == "`":
        return len(tokens) == 1 and tokens[0].type == "code_inline" and tokens[0].markup == "`"
    wanted = _SPAN_TYPES.get(marker)
    last = len(tokens) - 1
    # Walk the spans that wrap everything, outermost first (***x*** is italic around bold).
    for i in range(len(tokens) // 2):
        opening = tokens[i]
        if not opening.type.endswith("_open") or _matching_close(tokens, i) != last - i:
            return False
        if opening.type == f"{wanted}_open" and opening.markup == marker:
            return True
    return False


def _matching_close(tokens, index):
    kind, depth = tokens[index].type[: -len("_open")], 0
    for j in range(index, len(tokens)):
        if tokens[j].type == f"{kind}_open":
            depth += 1
        elif tokens[j].type == f"{kind}_close":
            depth -= 1
            if depth == 0:
                return j
    return -1


def is_url(text):
    return bool(_URL.match(text.strip()))


def escape_label(text):
    """Brackets in a link's text would end or nest the label."""
    return re.sub(r"([\[\]])", r"\\\1", text)


def link(text, url):
    return f"[{escape_label(text)}]({url.strip()})"


# ---------- tables ----------

_DELIMITER_CELL = re.compile(r"^:?-+:?$")


def split_row(line):
    """Cells of a table row: outer pipes removed, escaped pipes (\\|) kept inside cells."""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", text)]


def _is_delimiter(cells):
    return bool(cells) and all(_DELIMITER_CELL.match(cell) for cell in cells)


def is_table_start(lines, index):
    """A header row followed by a delimiter row with as many cells (| --- | :---: |), as in GFM."""
    if index + 1 >= len(lines) or "|" not in lines[index] or "|" not in lines[index + 1]:
        return False
    delimiter = split_row(lines[index + 1])
    return _is_delimiter(delimiter) and len(delimiter) == len(split_row(lines[index]))


def _indented_code(lines, index):
    """Four spaces or a tab after a blank line start an indented code block, not a table."""
    line = lines[index]
    indent = len(line) - len(line.lstrip(" "))
    return (indent >= 4 or line.startswith("\t")) and (index == 0 or not lines[index - 1].strip())


def find_tables(lines):
    """(start, end) line ranges, end exclusive, of the tables outside code blocks and front matter."""
    literal = literal_lines(lines)
    tables, index = [], 0
    while index < len(lines):
        if not literal[index] and is_table_start(lines, index) and not _indented_code(lines, index):
            end = index + 2
            while end < len(lines) and "|" in lines[end] and lines[end].strip():
                end += 1
            tables.append((index, end))
            index = end
        else:
            index += 1
    return tables


def _width(text):
    import unicodedata

    return sum(0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WF" else 1
               for char in text)


def format_table(lines):
    """The table's lines with aligned columns; the delimiter row keeps each column's alignment.
    Cells past the header's count (GFM ignores them) stay at the end of their row as they were."""
    indent = lines[0][: len(lines[0]) - len(lines[0].lstrip())]
    rows = [split_row(line) for line in lines]
    count = len(rows[0])
    extra = [row[count:] for row in rows]
    rows = [row[:count] + [""] * (count - len(row)) for row in rows]
    aligns = []
    for cell in rows[1]:
        left, right = cell.startswith(":"), cell.endswith(":") and len(cell) > 1
        aligns.append("center" if left and right else "right" if right else "left" if left else None)
    widths = [max([3] + [_width(row[col]) for i, row in enumerate(rows) if i != 1]) for col in range(count)]

    def pad(text, width, align):
        space = width - _width(text)
        if align == "right":
            return " " * space + text
        if align == "center":
            return " " * (space // 2) + text + " " * (space - space // 2)
        return text + " " * space

    def delimiter(width, align):
        dashes = "-" * width
        if align == "center":
            return ":" + dashes[2:] + ":"
        if align == "right":
            return dashes[1:] + ":"
        if align == "left":
            return ":" + dashes[1:]
        return dashes

    result = []
    for i, row in enumerate(rows):
        cells = [delimiter(w, a) if i == 1 else pad(c, w, a) for c, w, a in zip(row, widths, aligns)]
        result.append(f"{indent}| " + " | ".join(cells + extra[i]) + " |")
    return result


def _cell_bounds(line):
    """(start, end) of each cell's span between the row's pipes (outer pipes excluded)."""
    pipes = [match.start() for match in re.finditer(r"(?<!\\)\|", line)]
    edges = [-1] + pipes + [len(line)]
    spans = [(edges[i] + 1, edges[i + 1]) for i in range(len(edges) - 1)]
    if pipes and not line[: pipes[0]].strip():
        spans = spans[1:]  # nothing before a leading pipe
    if pipes and len(spans) > 1 and not line[pipes[-1] + 1 :].strip():
        spans = spans[:-1]  # nor after a trailing one
    return spans


def cell_at(line, column):
    """(cell index, characters of the cell's text before the column) for a column in a table row."""
    for index, (start, end) in enumerate(_cell_bounds(line)):
        if column <= end:
            return index, len(line[start:max(start, column)].lstrip())
    return max(len(_cell_bounds(line)) - 1, 0), 0


def column_of(line, cell, offset):
    """The column offset characters into the text of a cell: the inverse of cell_at."""
    spans = _cell_bounds(line)
    if not spans:
        return len(line)
    start, end = spans[min(cell, len(spans) - 1)]
    span = line[start:end]
    text_start = start + len(span) - len(span.lstrip())
    text_end = start + len(span.rstrip())
    return min(text_start + offset, max(text_start, text_end))


# ---------- dropped files ----------

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".avif", ".ico")


def is_image_name(name):
    return name.lower().endswith(IMAGE_SUFFIXES)


def destination(url):
    """A link destination: in angle brackets when it has spaces or parentheses (my file.png → <my file.png>)."""
    url = re.sub(r"[ \t\n\r\f]+", lambda m: " " if m.group(0) == " " else "%20", url.strip())
    if re.search(r"[ <>()]", url) or not url:
        url = "<" + url.replace("<", "%3C").replace(">", "%3E") + ">"
    return url


def relative_path(target, folder):
    """The POSIX path of target as seen from folder, with "../" when it is outside."""
    import posixpath

    return posixpath.relpath(target, folder)


def path_url(path):
    """A file path as a link target: % # ? would otherwise be read as an escape, fragment or query."""
    return path.replace("%", "%25").replace("#", "%23").replace("?", "%3F")


def is_inside(target, folder):
    path = relative_path(target, folder)
    return path != ".." and not path.startswith("../")


def file_link(name, path):
    """![photo](images/photo.png) for an image, [report.pdf](../report.pdf) for any other file."""
    if is_image_name(name):
        alt = name.rsplit(".", 1)[0]
        return f"![{escape_label(alt)}]({destination(path)})"
    return f"[{escape_label(name)}]({destination(path)})"


def unique_name(name, taken):
    """name, or name-2, name-3 … before the extension, the first one that taken(name) says is free."""
    stem, dot, suffix = name.rpartition(".")
    if not dot or not stem:
        stem, suffix = name, ""
    candidate, number = name, 1
    while taken(candidate):
        number += 1
        candidate = f"{stem}-{number}{dot}{suffix}" if suffix else f"{stem}-{number}"
    return candidate


# ---------- sections ----------

_ATX = re.compile(r"#{1,6}(?:[ \t]|$)")
_SETEXT_LINE = re.compile(r"(?:=+|-+)[ \t]*$")


def _line_starts(text):
    starts = [0]
    for match in re.finditer("\n", text):
        starts.append(match.end())
    return starts


def _top_level(lines, line):
    """Whether the heading on this line stands on its own, not inside a list or a quote."""
    if line >= len(lines):
        return False
    if _ATX.match(lines[line]):
        return True
    first = lines[line][:1]
    if not first or first in " \t>" or _ITEM.match(lines[line]):
        return False
    following = lines[line + 1:]
    for text in following:  # a setext heading may have several lines above its underline
        if not text.strip():
            return False
        if _SETEXT_LINE.match(text):
            return True
    return False


def move_section(text, headings, index, step):
    """The edit that swaps a section (a heading and all under it) with the one before (step -1) or
    after it (1) under the same parent: (start, end, replacement, new offset of the heading), or None
    when there is none. headings are md.outline's entries."""
    lines = text.split("\n")
    if not 0 <= index < len(headings) or not _top_level(lines, headings[index][3]):
        return None
    movable = [(level, line, i) for i, (level, _anchor, _title, line) in enumerate(headings) if _top_level(lines, line)]
    position = next(p for p, item in enumerate(movable) if item[2] == index)
    level = movable[position][0]

    def following(p):
        """The next heading that is not under heading p."""
        return next((q for q in range(p + 1, len(movable)) if movable[q][0] <= level), None)

    if step < 0:
        first = next((q for q in range(position - 1, -1, -1) if movable[q][0] <= level), None)
        second = position
    else:
        first, second = position, following(position)
    if first is None or second is None or movable[first][0] != level or movable[second][0] != level:
        return None
    after = following(second)
    starts = _line_starts(text)
    a, b = starts[movable[first][1]], starts[movable[second][1]]
    end = starts[movable[after][1]] if after is not None else len(text)
    upper, lower = text[a:b], text[b:end]
    # The blank lines between sections stay where they are, also when the last one has none after it.
    upper_text, lower_text = upper.rstrip("\n"), lower.rstrip("\n")
    upper_gap, lower_gap = upper[len(upper_text):], lower[len(lower_text):]
    replacement = lower_text + upper_gap + upper_text + lower_gap
    offset = a if step < 0 else a + len(lower_text) + len(upper_gap)
    return a, end, replacement, offset


def table_of_contents(text, headings, offset, marks=None):
    """The edit (start, end, replacement) that puts a list of links to the headings at the line of the
    offset, or renews the one between marks (md.toc_marks); None when there is nothing to list or change.
    A single first-level heading is the title of the document and stays out."""
    titles = [entry for entry in headings if entry[0] == 1]
    if len(titles) == 1 and headings[0] is titles[0]:
        headings = headings[1:]
    if not headings:
        return None
    lines = ["<!-- toc -->", ""]
    levels = []
    for level, anchor, title, _line in headings:
        while levels and levels[-1] >= level:
            levels.pop()
        label = re.sub(r"([\\\[\]`*_<>])", r"\\\1", " ".join(title.split()))
        lines.append(f"{'  ' * len(levels)}- [{label}](#{anchor})")
        levels.append(level)
    block = "\n".join([*lines, "", "<!-- /toc -->"])
    starts = _line_starts(text)
    if marks is not None:
        first, last = marks
        start = starts[first]
        end = starts[last + 1] - 1 if last + 1 < len(starts) else len(text)
        return None if text[start:end] == block else (start, end, block)
    line = max(i for i, begin in enumerate(starts) if begin <= offset)
    start = starts[line]
    end = starts[line + 1] - 1 if line + 1 < len(starts) else len(text)
    if text[start:end].strip():
        start = end  # after the line with the cursor, which has text
    before = text[:start]
    if before.strip():
        block = "\n" * (2 - min(2, len(before) - len(before.rstrip("\n")))) + block
    rest = text[end:]
    if rest.strip():
        block += "\n" * (2 - min(2, len(rest) - len(rest.lstrip("\n"))))
    return start, end, block
