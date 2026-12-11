import itertools

import pytest

from verso.mdedit import front_matter_open, in_literal_block


@pytest.mark.parametrize("lines, expected", [
    ([], False),
    (["# Title"], False),
    (["---"], True),
    (["--- "], True),
    (["---", "title: x"], True),
    (["---", "---"], True),  # the second line does not close it
    (["---", "title: x", "---"], False),
    (["---", "title: x", "..."], False),
    (["---", "title: x", "---", "- a"], False),
])
def test_front_matter_open(lines, expected):
    assert front_matter_open(lines) == expected


def test_lines_after_the_cursor_matter_only_in_an_open_front_matter():
    """Enter in a Markdown list reads the rest of the buffer only when front_matter_open says so:
    leaving those lines out otherwise must not change the answer."""
    pool = ["---", "...", "- a", "```", "text", ""]
    for size in range(1, 5):
        for before in itertools.product(pool, repeat=size):
            for following in itertools.product(pool, repeat=2):
                full = in_literal_block(list(before), list(following))
                short = in_literal_block(list(before), list(following) if front_matter_open(list(before)) else [])
                assert full == short, (before, following)
