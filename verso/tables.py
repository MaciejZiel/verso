"""Editing Markdown (GFM) tables without GTK: moving between cells, adding and removing rows and
columns, column alignment. Each edit takes the table's lines and the cursor's (row, cell), row 0
being the header and row 1 the delimiter row, and returns the re-aligned lines (mdedit.format_table)
with the (row, cell) the cursor goes to."""

from .mdedit import _cell_bounds, format_table, split_row

ALIGN_MARKERS = {"left": ":---", "center": ":---:", "right": "---:", None: "---"}


def _rows(lines):
    """The cells of every row, each padded to the header's count (extra cells stay after them)."""
    rows = [split_row(line) for line in lines]
    count = len(rows[0])
    return [row + [""] * (count - len(row)) for row in rows]


def _build(lines, rows):
    """The rows written as table lines with the indent of the original first line, aligned."""
    indent = lines[0][: len(lines[0]) - len(lines[0].lstrip())]
    return format_table([f"{indent}| " + " | ".join(row) + " |" for row in rows])


def _columns(lines):
    return len(split_row(lines[0]))


def _data_index(row):
    """The row among the header and body rows (the delimiter row counts as the header)."""
    return max(row - 1, 0)


def _table_row(data):
    return data + 1 if data else 0


def move(lines, row, cell, step):
    """Tab (step 1) or Shift+Tab (step -1): the aligned table and the next or previous cell, row by
    row, skipping the delimiter row. Tab in the last cell adds an empty row; Shift+Tab stops in the first cell."""
    count = _columns(lines)
    data = _data_index(row)
    index = data * count + min(max(cell, 0), count - 1) + step
    rows = _rows(lines)
    if index < 0:
        index = 0
    elif index >= (len(rows) - 1) * count:
        rows.append([""] * count)
    data, cell = divmod(index, count)
    return _build(lines, rows), (_table_row(data), cell)


def insert_row(lines, row, cell, below=True):
    """An empty row above or below, with the cursor in it; above the header the new row becomes the header."""
    rows = _rows(lines)
    data = [rows[0]] + rows[2:]
    at = _data_index(row) + (1 if below else 0)
    data.insert(at, [""] * _columns(lines))
    return _build(lines, [data[0], rows[1]] + data[1:]), (_table_row(at), cell)


def delete_row(lines, row, cell):
    """Without the row (deleting the header makes the first body row the header); no lines at all
    when the table had no other row. The delimiter row stays."""
    rows = _rows(lines)
    if row == 1:
        return _build(lines, rows), (row, cell)
    data = [rows[0]] + rows[2:]
    at = _data_index(row)
    if len(data) == 1:
        return [], (0, 0)
    del data[at]
    return _build(lines, [data[0], rows[1]] + data[1:]), (_table_row(min(at, len(data) - 1)), cell)


def insert_column(lines, row, cell, right=True):
    """An empty column left or right of the cell, with the cursor in it."""
    rows = _rows(lines)
    at = min(max(cell, 0), _columns(lines) - 1) + (1 if right else 0)
    for index, cells in enumerate(rows):
        cells.insert(at, "---" if index == 1 else "")
    return _build(lines, rows), (row, at)


def delete_column(lines, row, cell):
    """Without the column; no lines at all when it was the only one."""
    count = _columns(lines)
    if count == 1:
        return [], (0, 0)
    at = min(max(cell, 0), count - 1)
    rows = _rows(lines)
    for cells in rows:
        del cells[at]
    return _build(lines, rows), (row, min(at, count - 2))


def align_column(lines, row, cell, align):
    """The column aligned "left", "center", "right" or, with None, by default: the delimiter row
    gets :---, :---:, ---: or ---."""
    rows = _rows(lines)
    rows[1][min(max(cell, 0), _columns(lines) - 1)] = ALIGN_MARKERS[align]
    return _build(lines, rows), (row, cell)


def is_empty_row(line):
    return not any(split_row(line))


def cell_range(line, cell):
    """(start, end) columns of a cell's text in a row, to select it; in an empty cell both are just
    after the opening pipe and one space."""
    spans = _cell_bounds(line)
    if not spans:
        return len(line), len(line)
    start, end = spans[min(cell, len(spans) - 1)]
    span = line[start:end]
    if not span.strip():
        column = start + (1 if span.startswith(" ") else 0)
        return column, column
    return start + len(span) - len(span.lstrip()), start + len(span.rstrip())


def skeleton(columns=3, rows=2):
    """An empty table to fill in: a header, the delimiter row and the body rows."""
    return format_table(["|" + " |" * columns, "|" + "---|" * columns] + ["|" + " |" * columns] * rows)



def insertion(current, previous, following):
    """Insert Table on a line: the lines that replace it (the skeleton, kept apart from text around it
    by blank lines) and the index of the table's header among them. previous and following are the
    lines around it, None at the start or end of the document."""
    before = [current, ""] if current.strip() else [""] if previous and previous.strip() else []
    after = [""] if following and following.strip() else []
    return before + skeleton() + after, len(before)
