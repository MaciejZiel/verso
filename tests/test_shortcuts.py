import gi
import pytest

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from verso import settings, shortcuts  # noqa: E402

CONTROL, SHIFT, ALT = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK, Gdk.ModifierType.ALT_MASK


class Prefs:
    value = GLib.Variant("a{sas}", {})

    def get_value(self, _key):
        return self.value

    def set_value(self, _key, value):
        self.value = value


@pytest.fixture(autouse=True)
def prefs(monkeypatch):
    fake = Prefs()
    monkeypatch.setattr(settings, "get", lambda: fake)
    return fake


def test_shortcuts_window_lists_every_application_shortcut():
    listed = {(title, accel) for _section, items in shortcuts.shortcut_sections() for title, accel in items}
    for _section, title, accels, _action in shortcuts.SHORTCUTS:
        assert (title, accels[0]) in listed


def test_every_accelerator_parses():
    accels = [accel for _section, _title, accels, _action in shortcuts.SHORTCUTS for accel in accels]
    for accel in [*accels, *shortcuts.EDITOR_KEYS]:
        ok, key, _mods = Gtk.accelerator_parse(accel)
        assert ok and key, accel


def test_each_action_has_one_entry():
    actions = [action for _s, _t, _a, action in shortcuts.SHORTCUTS if action]
    assert len(actions) == len(set(actions))
    assert {"app.quit", "app.preferences", "win.save", "win.find", "win.command-palette"} <= set(actions)


def test_built_in_shortcuts_do_not_collide():
    for action, accels in shortcuts.DEFAULTS.items():
        for accel in accels:
            assert shortcuts.taken_by(accel, action) is None, (action, accel)


@pytest.mark.parametrize("keyval, state, consumed, expected", [
    (Gdk.KEY_j, CONTROL, 0, "<Control>j"),
    (Gdk.KEY_J, CONTROL | SHIFT, SHIFT, "<Shift><Control>j"),
    (Gdk.KEY_plus, CONTROL | SHIFT, SHIFT, "<Control>plus"),
    (Gdk.KEY_F7, 0, 0, "F7"),
    (Gdk.KEY_F7, SHIFT, 0, "<Shift>F7"),
    (Gdk.KEY_ISO_Left_Tab, CONTROL | SHIFT, SHIFT, "<Shift><Control>Tab"),
    (Gdk.KEY_j, 0, 0, None),
    (Gdk.KEY_J, SHIFT, SHIFT, None),
    (Gdk.KEY_Control_L, CONTROL, 0, None),
])
def test_accelerator_of_a_pressed_key(keyval, state, consumed, expected):
    accel = shortcuts.from_key(keyval, Gdk.ModifierType(state), Gdk.ModifierType(consumed))
    assert (accel and Gtk.accelerator_parse(accel)[1:]) == (expected and Gtk.accelerator_parse(expected)[1:])


def test_own_shortcuts_are_kept_turned_off_and_reset(prefs):
    shortcuts.set_own({"win.bold": ["<Control>j"], "win.italic": []})
    assert prefs.value.unpack() == {"win.bold": ["<Control>j"], "win.italic": []}
    assert shortcuts.accels_for("win.bold") == ["<Control>j"]
    assert shortcuts.taken_by("<Control>j", "win.code") == "win.bold"
    assert shortcuts.taken_by("<Control>b", "win.code") is None and shortcuts.taken_by("<Control>i", "win.code") is None
    assert "Italic" not in [title for _s, items in shortcuts.shortcut_sections() for title, _accel in items]
    shortcuts.set_own({"win.bold": None, "win.italic": ["<Control>i"]})  # the second one is the built-in key
    assert prefs.value.unpack() == {}


def test_keys_of_the_editor_are_taken():
    assert shortcuts.taken_by("<Control>c", "win.bold") == ""
    assert shortcuts.taken_by("<Control>z", "win.bold") == ""


@pytest.mark.parametrize("accel", ["<Control><Shift>Right", "<Alt>Left", "F10", "<Control><Shift>End"])
def test_keys_that_move_or_select_are_taken(accel):
    assert shortcuts.taken_by(accel, "win.next-tab") == ""


def test_a_key_of_another_script_counts_as_its_latin_one():
    on_the_key = [Gdk.KEY_c, Gdk.KEY_C, Gdk.KEY_Cyrillic_es, Gdk.KEY_Cyrillic_ES]
    assert shortcuts.latin_key(Gdk.KEY_Cyrillic_es, on_the_key) == Gdk.KEY_c
    assert shortcuts.latin_key(Gdk.KEY_Cyrillic_es, [Gdk.KEY_Cyrillic_es]) == Gdk.KEY_Cyrillic_es  # no Latin layout
    for keyval in (Gdk.KEY_c, Gdk.KEY_lstroke, Gdk.KEY_F7, Gdk.KEY_Left):
        assert shortcuts.latin_key(keyval, on_the_key) == keyval


def test_focus_mode_can_always_be_left():
    class App(dict):
        set_accels_for_action = dict.__setitem__

    app = App()
    assert shortcuts.allow_leaving_focus_mode(app) == "F11" and app == {}
    shortcuts.set_own({"win.focus-mode": [], "win.bold": ["F11"]})
    assert shortcuts.allow_leaving_focus_mode(app) == "F11"
    assert app == {"win.focus-mode": ["F11"], "win.bold": []}


def test_unknown_actions_in_the_setting_are_ignored(prefs):
    prefs.value = GLib.Variant("a{sas}", {"win.gone": ["<Control>j"]})
    assert shortcuts.own() == {}


def test_another_action_loses_only_the_key_that_was_taken():
    assert shortcuts.without("win.zoom-in", "<Control>equal") == ["<Control>plus", "<Control>KP_Add"]


def test_a_built_in_shortcut_gives_way_to_one_chosen_before_it_existed():
    shortcuts.set_own({"win.focus-mode": ["<Shift><Control>f"]})
    assert shortcuts.accels_for("win.find-in-folder") == []
    assert shortcuts.accels_for("win.find") == ["<Control>f"]
    shortcuts.set_own({"win.focus-mode": None})
    assert shortcuts.accels_for("win.find-in-folder") == ["<Control><Shift>f"]
