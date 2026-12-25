import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from verso.steady import Part, blend, place  # noqa: E402


def path(old, new, old_width, new_width, rtl=False):
    """Where the text of a pane is on the screen for each width on the way; the window is as wide as the wider layout."""
    whole = max(old_width, new_width)
    step = 1 if new_width > old_width else -1
    return [place(old, new, old_width, new_width, w, rtl)[2] + (0 if rtl else whole - w)
            for w in range(old_width, new_width + step, step)]


def test_text_glides_from_its_old_place_to_the_new_one():
    centred_wide, centred = Part(0, 1600, 370), Part(0, 1320, 230)
    opening = path(centred_wide, centred, 1600, 1320)
    assert opening[0] == 370 and opening[-1] == 280 + 230
    assert opening == sorted(opening)
    closing = path(centred, centred_wide, 1320, 1600)
    assert closing[0] == 510 and closing[-1] == 370 and closing == sorted(closing, reverse=True)
    steps = [b - a for a, b in zip(opening, opening[1:])]
    assert max(steps) - min(steps) < 1e-6  # in step with the panel


def test_text_at_the_edge_stays_beside_the_panel():
    for old_width, new_width in ((1000, 750), (750, 1000)):
        for width in (old_width, 800, 900, new_width):
            left, right, text = place(Part(0, old_width, 0), Part(0, new_width, 0), old_width, new_width, width)
            assert (round(left, 6), round(right, 6), round(text, 6)) == (0, width, 0)


def test_right_to_left_the_other_edge_is_the_still_one():
    texts = path(Part(0, 1600, 370), Part(0, 1320, 230), 1600, 1320, rtl=True)
    assert texts[0] == 370 and texts[-1] == 230 and texts == sorted(texts, reverse=True)


def test_two_panes_stay_side_by_side():
    for width in (1000, 910, 750):
        first = place(Part(0, 500, 0), Part(0, 375, 0), 1000, 750, width)
        second = place(Part(500, 500, 532), Part(375, 375, 407), 1000, 750, width)
        assert abs(first[1] - second[0]) < 1e-6 and abs(second[1] - width) < 1e-6


def test_the_new_layout_shows_before_the_panel_stops():
    assert blend(0) == 0 and blend(0.7) == blend(1) == 1
    values = [blend(i / 50) for i in range(51)]
    assert values == sorted(values)
