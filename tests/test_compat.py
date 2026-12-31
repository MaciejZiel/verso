import pytest
from gi.repository import Adw

from verso import compat


@pytest.mark.parametrize("name", list(compat._ACCENTS))
def test_the_accent_colors_are_those_of_libadwaita(name):
    if not hasattr(Adw, "AccentColor"):
        pytest.skip("libadwaita before 1.6")
    real, own = getattr(Adw.AccentColor, name.upper()), compat.accent(name)
    assert real.value_nick == name
    try:
        pairs = [(own.to_rgba(), real.to_rgba())] + [(own.to_standalone_rgba(dark), real.to_standalone_rgba(dark)) for dark in (False, True)]
    except TypeError:
        pytest.skip("an older PyGObject cannot ask the enumeration")
    for ours, theirs in pairs:
        assert all(abs(getattr(ours, part) - getattr(theirs, part)) < 0.005 for part in ("red", "green", "blue"))


def test_the_css_variables_have_an_older_form(monkeypatch):
    monkeypatch.setattr(compat, "GTK_VARIABLES", False)
    assert compat.css("a { color: var(--accent-bg-color); }") == "a { color: @accent_bg_color; }"
