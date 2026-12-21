import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from verso import app  # noqa: E402


def test_shortcuts_window_lists_every_application_shortcut():
    listed = {(title, accel) for _section, items in app.shortcut_sections() for title, accel in items}
    for _section, title, accels, _action in app.SHORTCUTS:
        assert (title, accels[0]) in listed


def test_every_accelerator_parses():
    for _section, title, accels, _action in app.SHORTCUTS:
        for accel in accels:
            ok, key, _mods = Gtk.accelerator_parse(accel)
            assert ok and key, (title, accel)


def test_each_action_has_one_entry():
    actions = [action for _s, _t, _a, action in app.SHORTCUTS if action]
    assert len(actions) == len(set(actions))
    assert {"app.quit", "app.preferences", "win.save", "win.find", "win.command-palette"} <= set(actions)
