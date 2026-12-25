"""Keyboard shortcuts: the built-in ones, the user's own (the `shortcuts` setting) and the tooltips that name them."""

from gettext import gettext as _

from gi.repository import Gdk, GLib, Gtk

from . import settings


def N_(text):  # marks a string for translation; it is translated where it is shown
    return text


# Every keyboard shortcut, in the order of the Keyboard Shortcuts window: (section, title, accelerators,
# action). The first accelerator is the one shown; action None marks keys a widget handles itself.
SHORTCUTS = (
    (N_("Files"), N_("Open"), ["<Control>o"], "win.open"),
    (N_("Files"), N_("New Tab"), ["<Control>t", "<Control>n"], "win.new-tab"),
    (N_("Files"), N_("New Window"), ["<Control><Shift>n"], "app.new-window"),
    (N_("Files"), N_("Save"), ["<Control>s"], "win.save"),
    (N_("Files"), N_("Save As"), ["<Control><Shift>s"], "win.save-as"),
    (N_("Files"), N_("File History"), ["<Control><Alt>h"], "win.history"),
    (N_("Files"), N_("Search in All Files"), ["<Control><Shift>f"], "win.find-in-folder"),
    (N_("Files"), N_("Print"), ["<Control>p"], "win.print"),
    (N_("Files"), N_("Close Tab"), ["<Control>w"], "win.close-tab"),
    (N_("Files"), N_("Reopen Closed Tab"), ["<Control><Shift>t"], "win.reopen-tab"),
    (N_("View"), N_("Command Palette"), ["<Control><Shift>p"], "win.command-palette"),
    (N_("View"), N_("Switch Between Edit and Preview"), ["<Control>e"], "win.toggle-view"),
    (N_("View"), N_("Show Outline"), ["F9"], "win.outline"),
    (N_("View"), N_("Show Folder"), ["<Shift>F9"], "win.folder"),
    (N_("View"), N_("Focus Mode"), ["F11"], "win.focus-mode"),
    (N_("View"), N_("Zoom In"), ["<Control>plus", "<Control>equal", "<Control>KP_Add"], "win.zoom-in"),
    (N_("View"), N_("Zoom Out"), ["<Control>minus", "<Control>KP_Subtract"], "win.zoom-out"),
    (N_("View"), N_("Reset Zoom"), ["<Control>0", "<Control>KP_0"], "win.zoom-reset"),
    (N_("View"), N_("Next Tab"), ["<Control>Page_Down", "<Control>Tab"], "win.next-tab"),
    (N_("View"), N_("Previous Tab"), ["<Control>Page_Up", "<Control><Shift>Tab"], "win.prev-tab"),
    (N_("View"), N_("Split View"), ["<Control><Alt>backslash"], "win.split-view"),
    (N_("View"), N_("Switch to Other Pane"), ["F6"], "win.focus-other-pane"),
    (N_("Editing"), N_("Find"), ["<Control>f"], "win.find"),
    (N_("Editing"), N_("Find and Replace"), ["<Control>h"], "win.replace"),
    (N_("Editing"), N_("Go to Line"), ["<Control>l"], "win.goto-line"),
    (N_("Editing"), N_("Format JSON or Markdown Table"), ["<Control><Shift>i"], "win.format-json"),
    (N_("Editing"), N_("Undo"), ["<Control>z"], None),
    (N_("Editing"), N_("Redo"), ["<Control><Shift>z"], None),
    (N_("Editing"), N_("Paste as Plain Text"), ["<Control><Shift>v"], None),
    (N_("Editing"), N_("Show Completion"), ["<Control>space"], None),
    (N_("Markdown"), N_("Bold"), ["<Control>b"], "win.bold"),
    (N_("Markdown"), N_("Italic"), ["<Control>i"], "win.italic"),
    (N_("Markdown"), N_("Code"), ["<Control>grave"], "win.code"),
    (N_("Markdown"), N_("Insert Link"), ["<Control>k"], "win.link"),
    (N_("Markdown"), N_("Copy as Rich Text"), ["<Control><Shift>c"], "win.copy-rich"),
    (N_("Markdown"), N_("Move Section Up or Down (in the Outline)"), ["<Alt>Up", "<Alt>Down"], None),
    (N_("Markdown"), N_("Expand Snippet"), ["Tab"], None),
    (N_("General"), N_("Preferences"), ["<Control>comma"], "app.preferences"),
    (N_("General"), N_("Keyboard Shortcuts"), ["<Control>question"], "app.shortcuts"),
    (N_("General"), N_("Quit"), ["<Control>q"], "app.quit"),
)

TITLES = {action: title for _section, title, _accels, action in SHORTCUTS if action}
DEFAULTS = {action: accels for _section, _title, accels, action in SHORTCUTS if action}
# Keys the text editor handles itself: a command on one of them would never run, or break typing.
EDITOR_KEYS = ("<Control>c", "<Control>v", "<Control>x", "<Control>a", "<Control>slash", "<Control><Shift>a", "<Shift>F10", "F10",
               "<Control>Left", "<Control>Right", "<Control>Up", "<Control>Down", "<Control>Home", "<Control>End",
               "<Control><Shift>Left", "<Control><Shift>Right", "<Control><Shift>Up", "<Control><Shift>Down",
               "<Control><Shift>Home", "<Control><Shift>End", "<Alt>Left", "<Alt>Right",
               "<Control>BackSpace", "<Control>Delete", "<Control>Return", "<Control>Insert", "<Shift>Insert", "<Shift>Delete")


def own():
    """{action: [accelerator, …]} of the shortcuts the user changed; an empty list is a shortcut turned off."""
    return {action: accels for action, accels in settings.get().get_value("shortcuts").unpack().items() if action in DEFAULTS}


def accels_for(action):
    """The shortcuts of an action. A built-in one gives way to a shortcut the user chose for another action,
    also when it is new in this version."""
    chosen = own()
    if action in chosen:
        return chosen[action]
    taken = {_parsed(accel) for accels in chosen.values() for accel in accels}
    return [accel for accel in DEFAULTS.get(action, []) if _parsed(accel) not in taken]


def set_own(changes):
    """changes: {action: accelerators}; None brings the built-in shortcut back."""
    chosen = own()
    for action, accels in changes.items():
        if accels is None or accels == DEFAULTS[action]:
            chosen.pop(action, None)
        else:
            chosen[action] = accels
    settings.get().set_value("shortcuts", GLib.Variant("a{sas}", chosen))


def apply(app):
    for action in DEFAULTS:
        app.set_accels_for_action(action, accels_for(action))


def suspend(app):
    """No shortcut runs while a new one is being typed; apply() brings them back."""
    for action in DEFAULTS:
        app.set_accels_for_action(action, [])


def allow_leaving_focus_mode(app):
    """Focus mode hides the menu, so it always has a key to leave it: F11 when its shortcut is turned off.

    Returns the key as people read it; apply() ends the exception."""
    if not accels_for("win.focus-mode"):
        other = taken_by("F11", "win.focus-mode")
        if other:
            app.set_accels_for_action(other, without(other, "F11"))
        app.set_accels_for_action("win.focus-mode", ["F11"])
        return "F11"
    return label("win.focus-mode")


def shortcut_sections():
    """[(section, [(title, accelerator), …]), …] for the Keyboard Shortcuts window; without those turned off."""
    sections = {}
    for section, title, accels, action in SHORTCUTS:
        shown = accels_for(action) if action else accels
        if shown:
            sections.setdefault(section, []).append((title, shown[0]))
    return list(sections.items())


# ---------- choosing a key ----------

def latin_key(keyval, keyvals):
    """The Latin letter or sign on the pressed key when the layout in use is another script (Cyrillic, Greek, …).

    keyvals: everything the key types in the installed layouts. GTK matches Ctrl+C on the same key in every
    layout, so a shortcut is compared and saved the Latin way too."""
    if Gdk.keyval_to_unicode(keyval) <= 0x24F:
        return keyval
    return next((k for k in keyvals if 0x20 < Gdk.keyval_to_unicode(k) < 0x7F), keyval)


def from_key(keyval, state, consumed=Gdk.ModifierType(0)):
    """The accelerator for a pressed key, or None for a key that cannot be a shortcut on its own."""
    mods = state & Gtk.accelerator_get_default_mod_mask()
    if keyval == Gdk.KEY_ISO_Left_Tab:
        keyval = Gdk.KEY_Tab
    elif Gdk.keyval_to_lower(keyval) == Gdk.keyval_to_upper(keyval):
        mods &= ~consumed  # Shift only made "+" out of "="; with a letter it is a part of the shortcut
    keyval = Gdk.keyval_to_lower(keyval)
    function_key = Gdk.KEY_F1 <= keyval <= Gdk.KEY_F35
    command = mods & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK)
    # GTK does not count Tab as a valid key, but takes it, as the built-in Ctrl+Tab shows.
    if not (Gtk.accelerator_valid(keyval, mods) or keyval == Gdk.KEY_Tab) or not (command or function_key):
        return None
    return Gtk.accelerator_name(keyval, mods)


def _parsed(accel):
    _ok, keyval, mods = Gtk.accelerator_parse(accel)
    return keyval, mods


def without(action, accel):
    """The action's accelerators after another action took this one."""
    return [a for a in accels_for(action) if _parsed(a) != _parsed(accel)]


def taken_by(accel, action):
    """What already uses the accelerator, other than `action`: another action, "" for a key of the editor, or None."""
    wanted = _parsed(accel)
    for _section, _title, accels, other in SHORTCUTS:
        if other != action and any(_parsed(a) == wanted for a in (accels_for(other) if other else accels)):
            return other or ""
    return "" if any(_parsed(a) == wanted for a in EDITOR_KEYS) else None


# ---------- shortcuts named in the interface ----------

def label(action):
    """The shortcut as people read it, e.g. Ctrl+T; empty when it is turned off."""
    accels = accels_for(action)
    return Gtk.accelerator_get_label(*_parsed(accels[0])) if accels else ""


def with_key(text, action):
    key = label(action)
    return f"{text} ({key})" if key else text


def hint(widget, text, action):
    """A tooltip with the current shortcut in it."""
    widget.verso_hint = (text, action)
    widget.set_tooltip_text(with_key(text, action))
    return widget


def refresh_hints(widget):
    """Writes the tooltips made with hint() again, in the widget and everything inside."""
    if getattr(widget, "verso_hint", None):
        widget.set_tooltip_text(with_key(*widget.verso_hint))
    child = widget.get_first_child()
    while child is not None:
        refresh_hints(child)
        child = child.get_next_sibling()
