"""The newer libadwaita widgets Verso uses, with plain stand-ins for older systems.

Ubuntu 24.04 and Linux Mint 22 ship GTK 4.14 and libadwaita 1.5, Debian 13 ships libadwaita 1.7. The names here are the
real classes where they exist; the stand-ins copy only what Verso calls.
"""

from gi.repository import Adw, Gdk, GObject, Gtk

GTK_VARIABLES = Gtk.check_version(4, 16, 0) is None  # var(--accent-bg-color) in CSS

# name: (fill, as text on a light background, as text on a dark one), the values of libadwaita 1.9
_ACCENTS = {
    "blue": ("#3584e4", "#0461be", "#81d0ff"),
    "teal": ("#2190a4", "#007184", "#7bdff4"),
    "green": ("#3a944a", "#15772e", "#8de698"),
    "yellow": ("#c88800", "#905300", "#ffc057"),
    "orange": ("#ed5b00", "#b62200", "#ff9c5b"),
    "red": ("#e62d42", "#c00023", "#ff888c"),
    "pink": ("#d56199", "#a2326c", "#ffa0d8"),
    "purple": ("#9141ac", "#8939a4", "#fba7ff"),
    "slate": ("#6f8396", "#526678", "#bbd1e5"),
}


def _rgba(text):
    color = Gdk.RGBA()
    color.parse(text)
    return color


class Accent:
    """An accent color. Adw.AccentColor has the same two methods, but Debian 13 cannot call them from Python."""

    def __init__(self, fill, on_light, on_dark):
        self._fill, self._on_light, self._on_dark = fill, on_light, on_dark

    def to_rgba(self):
        return _rgba(self._fill)

    def to_standalone_rgba(self, dark):
        """The shade that stays readable as text on a light or dark background."""
        return _rgba(self._on_dark if dark else self._on_light)


def accent(name):
    """The accent color with this name ("blue", "teal"…)."""
    return Accent(*_ACCENTS.get(name, _ACCENTS["blue"]))


def system_accent():
    """(fill, Accent) of the system; blue before the system had a choice (libadwaita 1.6)."""
    style = Adw.StyleManager.get_default()
    if hasattr(style, "get_accent_color"):
        return style.get_accent_color_rgba(), accent(style.get_accent_color().value_nick)
    return accent("blue").to_rgba(), accent("blue")


def css(text):
    """The style sheet with the CSS variables of GTK 4.16 replaced by the older named colors."""
    if GTK_VARIABLES:
        return text
    return text.replace("var(--accent-bg-color)", "@accent_bg_color").replace("var(--accent-fg-color)", "@accent_fg_color")


class PlainToggle:
    def __init__(self, name, label=None, icon_name=None, tooltip=None):
        self.name = name
        self.button = Gtk.ToggleButton(tooltip_text=tooltip)
        if icon_name:
            self.button.set_icon_name(icon_name)
        else:
            self.button.set_label(label)

    def set_tooltip(self, text):
        self.button.set_tooltip_text(text)


class PlainToggleGroup(Gtk.Box):
    """Linked buttons of which one is on, with the active-name of Adw.ToggleGroup."""

    active_name = GObject.Property(type=str, default=None)

    def __init__(self, css_classes=(), **properties):
        super().__init__(css_classes=["linked"], **properties)
        self._toggles = {}

    def add(self, toggle):
        first = next(iter(self._toggles.values()), None)
        self._toggles[toggle.name] = toggle
        self.append(toggle.button)
        if first is None:
            self.active_name = toggle.name
            toggle.button.set_active(True)
        else:
            toggle.button.set_group(first.button)
        toggle.button.connect("toggled", self._on_toggled, toggle.name)

    def _on_toggled(self, button, name):
        if button.get_active() and self.active_name != name:
            self.active_name = name

    def get_toggle_by_name(self, name):
        return self._toggles.get(name)

    def get_active_name(self):
        return self.active_name

    def set_active_name(self, name):
        if name in self._toggles:
            self._toggles[name].button.set_active(True)


class PlainButtonRow(Adw.PreferencesRow):
    """A row that is one button."""

    __gsignals__ = {"activated": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self, title):
        super().__init__(title=title, activatable=True)
        self.label = Gtk.Label(label=title, margin_top=14, margin_bottom=14, css_classes=["heading"])
        self.set_child(self.label)
        self._list = None
        self.connect("notify::parent", self._on_parent)

    def _on_parent(self, *_):
        parent = self.get_parent()
        if self._list is not None:
            self._list[0].disconnect(self._list[1])
            self._list = None
        if isinstance(parent, Gtk.ListBox):
            self._list = (parent, parent.connect("row-activated", lambda _list, row: row is self and self.emit("activated")))

    def add_css_class(self, name):
        if name == "destructive-action":  # on a whole row it would fill it with red
            self.label.add_css_class("error")
        else:
            super().add_css_class(name)


class PlainWrapBox(Gtk.FlowBox):
    def __init__(self, child_spacing=0, line_spacing=0):
        super().__init__(column_spacing=child_spacing, row_spacing=line_spacing, selection_mode=Gtk.SelectionMode.NONE,
                         max_children_per_line=10, min_children_per_line=5, halign=Gtk.Align.START)


ToggleGroup = getattr(Adw, "ToggleGroup", PlainToggleGroup)
Toggle = getattr(Adw, "Toggle", PlainToggle)
ButtonRow = getattr(Adw, "ButtonRow", PlainButtonRow)
WrapBox = getattr(Adw, "WrapBox", PlainWrapBox)
ShortcutLabel = getattr(Adw, "ShortcutLabel", Gtk.ShortcutLabel)


def shortcuts_dialog(sections, parent):
    """Shows the keyboard shortcuts; sections is a list of (title, [(title, accelerator)])."""
    if hasattr(Adw, "ShortcutsDialog"):
        dialog = Adw.ShortcutsDialog()
        for section_title, items in sections:
            section = Adw.ShortcutsSection(title=section_title)
            for title, accel in items:
                section.add(Adw.ShortcutsItem(title=title, accelerator=accel))
            dialog.add(section)
        dialog.present(parent)
        return dialog
    window = Gtk.ShortcutsWindow(transient_for=parent, modal=True)
    section = Gtk.ShortcutsSection(section_name="shortcuts", max_height=12)
    for section_title, items in sections:
        group = Gtk.ShortcutsGroup(title=section_title)
        for title, accel in items:
            group.add_shortcut(Gtk.ShortcutsShortcut(title=title, accelerator=accel))
        section.add_group(group)
    window.add_section(section)
    window.present()
    return window
