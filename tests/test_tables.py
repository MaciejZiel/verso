from verso.tables import (align_column, cell_range, delete_column, delete_row, insert_column, insert_row,
                          insertion, is_empty_row, move, skeleton)

TABLE = ["|a|b|", "|-|-|", "|1|2|"]
ALIGNED = ["| a   | b   |", "| --- | --- |", "| 1   | 2   |"]


def test_move_forward_and_back_skips_the_delimiter():
    assert move(TABLE, 0, 0, 1) == (ALIGNED, (0, 1))
    assert move(TABLE, 0, 1, 1) == (ALIGNED, (2, 0))
    assert move(TABLE, 2, 0, -1) == (ALIGNED, (0, 1))
    assert move(TABLE, 0, 0, -1) == (ALIGNED, (0, 0))  # Shift+Tab stops in the first cell
    assert move(TABLE, 1, 0, 1) == (ALIGNED, (0, 1))  # on the delimiter row: as in the header


def test_move_past_the_last_cell_adds_a_row():
    lines, target = move(TABLE, 2, 1, 1)
    assert lines == ALIGNED + ["|     |     |"] and target == (3, 0)
    lines, target = move(["|a|b|", "|-|-|"], 0, 1, 1)  # a table with only its header
    assert lines == ALIGNED[:2] + ["|     |     |"] and target == (2, 0)


def test_move_clamps_extra_cells():
    lines, target = move(["|a|b|", "|-|-|", "|1|2|3|"], 2, 2, -1)
    assert target == (2, 0) and lines[2] == "| 1   | 2   | 3 |"


def test_insert_row():
    assert insert_row(TABLE, 2, 1, below=True) == (ALIGNED + ["|     |     |"], (3, 1))
    assert insert_row(TABLE, 2, 0, below=False) == (ALIGNED[:2] + ["|     |     |", ALIGNED[2]], (2, 0))
    assert insert_row(TABLE, 0, 0, below=True) == (ALIGNED[:2] + ["|     |     |", ALIGNED[2]], (2, 0))
    lines, row = insert_row(TABLE, 0, 0, below=False)  # above the header: the new row is the header
    assert lines == ["|     |     |", "| --- | --- |", "| a   | b   |", "| 1   | 2   |"] and row == (0, 0)


def test_delete_row():
    assert delete_row(TABLE, 2, 1) == (ALIGNED[:2], (0, 1))
    three = TABLE + ["|x|y|"]
    assert delete_row(three, 2, 0) == (["| a   | b   |", "| --- | --- |", "| x   | y   |"], (2, 0))
    assert delete_row(three, 3, 0)[1] == (2, 0)  # the last row: the cursor goes to the one above
    assert delete_row(TABLE, 0, 0) == (["| 1   | 2   |", "| --- | --- |"], (0, 0))  # the first row becomes the header
    assert delete_row(["|a|b|", "|-|-|"], 0, 1)[0] == []  # nothing left
    assert delete_row(TABLE, 1, 0) == (ALIGNED, (1, 0))  # the delimiter row stays


def test_insert_and_delete_column():
    lines, cell = insert_column(TABLE, 2, 0, right=True)
    assert lines == ["| a   |     | b   |", "| --- | --- | --- |", "| 1   |     | 2   |"] and cell == (2, 1)
    lines, cell = insert_column(TABLE, 0, 0, right=False)
    assert lines == ["|     | a   | b   |", "| --- | --- | --- |", "|     | 1   | 2   |"] and cell == (0, 0)
    assert delete_column(TABLE, 2, 1) == (["| a   |", "| --- |", "| 1   |"], (2, 0))
    assert delete_column(TABLE, 0, 0)[1] == (0, 0)
    assert delete_column(["|a|", "|-|"], 0, 0)[0] == []


def test_align_column():
    assert align_column(TABLE, 2, 1, "right")[0][1] == "| --- | --: |"
    assert align_column(TABLE, 2, 0, "center")[0][1] == "| :-: | --- |"
    assert align_column(TABLE, 2, 0, "left")[0][1] == "| :-- | --- |"
    assert align_column(align_column(TABLE, 2, 0, "left")[0], 2, 0, None)[0][1] == "| --- | --- |"
    assert align_column(TABLE, 2, 1, "right")[0][2] == "| 1   |   2 |"


def test_wide_characters_and_escaped_pipes():
    lines, target = move(["|名前|x|", "|-|-|", "|a \\| b|😀|"], 0, 0, 1)
    assert lines == ["| 名前   | x   |", "| ------ | --- |", "| a \\| b | 😀  |"] and target == (0, 1)
    assert cell_range(lines[2], 0) == (2, 8) and lines[2][2:8] == "a \\| b"
    assert cell_range(lines[2], 1) == (11, 12)


def test_keeps_the_indent():
    lines, _target = move(["  |a|b|", "  |-|-|"], 0, 1, 1)
    assert lines == ["  | a   | b   |", "  | --- | --- |", "  |     |     |"]


def test_cell_range_and_empty_rows():
    assert cell_range("| a   | bb  |", 1) == (8, 10)
    assert cell_range("|     | bb  |", 0) == (2, 2)  # empty: after the pipe and a space
    assert cell_range("a|b", 1) == (2, 3)  # without outer pipes
    assert is_empty_row("|   |  |") and not is_empty_row("| x |  |")


def test_skeleton():
    assert skeleton() == ["|     |     |     |", "| --- | --- | --- |", "|     |     |     |", "|     |     |     |"]


def test_insertion_keeps_blank_lines_around():
    table = skeleton()
    assert insertion("", None, None) == (table, 0)
    assert insertion("", "text", "more") == ([""] + table + [""], 1)
    assert insertion("text", None, "") == (["text", ""] + table, 2)
    assert insertion("text", "", "next") == (["text", ""] + table + [""], 2)
