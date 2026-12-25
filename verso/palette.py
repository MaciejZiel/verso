"""Command palette (Ctrl+Shift+P): every window and application action, searchable by name.

The entries come from the main menu, the keyboard shortcuts of the application and a few
actions that only have a shortcut; matching and ranking are plain functions (tested on their own)."""

import unicodedata
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import render

MAX_RECENT = 10


def fold(text):
    """Lower case without accents, so "zrodlo" finds "Źródło"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).replace("ł", "l")


def _word_score(word, text):
    """How well one query word matches the folded text: None when it does not match at all."""
    index = text.find(word)
    if index == 0:
        return 100
    if index > 0:
        return 80 if not text[index - 1].isalnum() else 60
    # Fuzzy: the letters in order; matches at word starts count more, gaps count less.
    score, position, previous = 40, 0, -1
    for char in word:
        position = text.find(char, position)
        if position < 0:
            return None
        if position == 0 or not text[position - 1].isalnum():
            score += 3
        elif previous >= 0 and position != previous + 1:
            score -= 2
        previous = position
        position += 1
    return max(1, min(score, 59))


def match_score(query, title, extra=""):
    """Score of an entry for the query (higher is better), or None when it does not match.
    Every word of the query has to match; matches in the title beat matches in the extra text."""
    words = fold(query).split()
    if not words:
        return 0
    title, extra = fold(title), fold(extra)
    total = 0
    for word in words:
        score = _word_score(word, title)
        if score is None:
            score = _word_score(word, extra)
            if score is None:
                return None
            score -= 50
        total += score
    return total


def rank(query, entries):
    """The entries matching the query, best first; equal scores keep their original order."""
    scored = []
    for index, entry in enumerate(entries):
        score = match_score(query, entry.title, entry.extra)
        if score is not None:
            scored.append((-score, index, entry))
    scored.sort(key=lambda item: item[:2])
    return [entry for _score, _index, entry in scored]


class Entry:
    """One line of the palette: what it says and what it does."""

    def __init__(self, title, run, extra="", accel=None, state=None, icon=None, subtitle=None, action=None):
        self.title = title
        self.action = action  # detailed action name, for window and application actions
        self.run = run
        self.extra = extra  # searched too, but ranked lower (the folder of a recent file)
        self.accel = accel
        self.state = state  # True or False for toggles, None for plain commands
        self.icon = icon
        self.subtitle = subtitle


def other_actions():
    """Actions that have a shortcut but no menu item, with the names the shortcuts window uses."""
    return (
        ("win.open", _("Open")),
        ("win.close-tab", _("Close Tab")),
        ("win.reopen-tab", _("Reopen Closed Tab")),
        ("win.toggle-view", _("Switch Between Edit and Preview")),
        ("win.bold", _("Bold")),
        ("win.italic", _("Italic")),
        ("win.code", _("Code")),
        ("win.link", _("Insert Link")),
        ("win.zoom-in", _("Zoom In")),
        ("win.zoom-out", _("Zoom Out")),
        ("win.zoom-reset", _("Reset Zoom")),
        ("win.next-tab", _("Next Tab")),
        ("win.prev-tab", _("Previous Tab")),
        ("win.move-to-other-pane", _("Move to Other Pane")),
        ("win.focus-other-pane", _("Switch to Other Pane")),
        ("win.vim-mode", _("Vim Keybindings")),
        ("app.quit", _("Quit")),
    )


MARKDOWN_ONLY = {"win.bold", "win.italic", "win.code", "win.link", "win.export-html"}
NEEDS_PREVIEW = {"win.toggle-view"}


def menu_items(model):
    """(label, detailed action) of every item of a menu model, sections included, in menu order."""
    items = []
    for i in range(model.get_n_items()):
        section = model.get_item_link(i, "section")
        if section is not None:
            items += menu_items(section)
            continue
        label = model.get_item_attribute_value(i, "label", GLib.VariantType.new("s"))
        action = model.get_item_attribute_value(i, "action", GLib.VariantType.new("s"))
        if label is not None and action is not None:
            items.append((label.get_string(), action.get_string()))
    return items


def window_entries(window):
    """Every action that can run now in this window, with its shortcut and, for toggles, its state."""
    app = window.get_application()
    doc = window.current
    kind = doc.kind if doc is not None else None
    entries, seen = [], set()
    for title, name in menu_items(window.main_menu) + [(title, name) for name, title in other_actions()]:
        if name in seen or name == "win.command-palette":
            continue
        seen.add(name)
        group, _dot, short = name.partition(".")
        action = (app if group == "app" else window).lookup_action(short)
        if action is None or not action.get_enabled():
            continue
        if (name in MARKDOWN_ONLY and kind != "markdown") or (name in NEEDS_PREVIEW and not kind):
            continue
        state = action.get_state()
        accels = app.get_accels_for_action(name) if app is not None else []
        entries.append(Entry(
            title, lambda name=name: window.activate_action(name, None), action=name,
            accel=accels[0] if accels else None,
            state=state.get_boolean() if state is not None and state.is_of_type(GLib.VariantType.new("b")) else None,
        ))
    if doc is not None and kind:
        modes = (("edit", _("Edit")), ("split", _("Side by Side")), ("preview", _("Preview")))
        for mode, label in modes:
            entries.append(Entry(_("View: {mode}").format(mode=label), lambda mode=mode: doc.set_mode(mode), state=doc.mode == mode))
    if doc is not None and kind == "markdown":
        for title, run in doc.table_commands():  # those that apply at the cursor
            entries.append(Entry(title, run, extra=_("Table")))
    current = doc.file.get_path() if doc is not None and doc.file is not None else None
    for path in [p for p in window.recent_paths(MAX_RECENT + 1) if str(p) != current][:MAX_RECENT]:
        folder = render.shorten_home(str(path.parent))
        entries.append(Entry(
            path.name, lambda path=path: window.open_file(Gio.File.new_for_path(str(path))),
            extra=folder, subtitle=folder, icon="document-open-recent-symbolic",
        ))
    return entries


class Palette(Gtk.Popover):
    """The palette itself: a search entry over the list, at the top centre of the window."""

    def __init__(self, window):
        super().__init__(has_arrow=False, position=Gtk.PositionType.BOTTOM)
        self.window = window
        self.entries = []
        self.search = Gtk.SearchEntry(placeholder_text=_("Search Commands and Recent Files"), hexpand=True)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_("Command Palette")])
        self.search.connect("search-changed", lambda *_: self._refilter())
        self.search.connect("activate", lambda *_: self._run_selected())
        self.search.connect("stop-search", lambda *_: self.popdown())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.search.add_controller(keys)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, css_classes=["navigation-sidebar"])
        self.list.connect("row-activated", lambda _l, row: self._run(row))
        self.list.set_placeholder(Gtk.Label(label=_("No Matching Commands"), css_classes=["dim-label"], margin_top=24, margin_bottom=24))
        # width_request, not min_content_width: with no horizontal scrollbar GTK ignores the latter and the rows wrap.
        self.scroller = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=420, width_request=460)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_child(self.list)

        # The entry gets the focus once the popover is mapped (grabbing it before popup() is lost).
        self.connect("map", lambda *_: self.search.grab_focus())
        self.connect("closed", lambda *_: GLib.idle_add(self._restore_focus))
        self._return_focus = None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.search)
        box.append(self.scroller)
        self.set_child(box)

    def open(self):
        """Fills the list for the current document and shows the palette under the header bar."""
        focus = self.window.get_focus()
        if focus is not None and not focus.is_ancestor(self):
            self._return_focus = focus
        self.entries = window_entries(self.window)
        self.search.set_text("")
        self._refilter()
        width = self.window.get_width()
        top = self.window.toolbar.get_top_bar_height() if self.window.toolbar.get_reveal_top_bars() else 0
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = width // 2, max(top - 6, 0), 1, 1
        self.set_pointing_to(rect)
        self.popup()

    def _restore_focus(self):
        """Back to where the keyboard was: closing hands it to the parent, so to the first header button.
        Runs before the chosen command, which may move the focus on."""
        focus, self._return_focus = self._return_focus, None
        if focus is not None and focus.get_mapped():
            focus.grab_focus()
        return False

    def _refilter(self):
        self.list.remove_all()
        for entry in rank(self.search.get_text(), self.entries):
            self.list.append(self._row(entry))
        first = self.list.get_row_at_index(0)
        if first is not None:
            self.list.select_row(first)
        self.scroller.get_vadjustment().set_value(0)

    def _row(self, entry):
        row = Adw.ActionRow(title=GLib.markup_escape_text(entry.title), activatable=True)
        if entry.subtitle:
            row.set_subtitle(GLib.markup_escape_text(entry.subtitle))
        if entry.icon:
            row.add_prefix(Gtk.Image(icon_name=entry.icon))
        if entry.accel:
            row.add_suffix(Gtk.ShortcutLabel(accelerator=entry.accel, valign=Gtk.Align.CENTER))
        if entry.state is not None:
            row.add_suffix(Gtk.Image(icon_name="object-select-symbolic", opacity=1 if entry.state else 0,
                                     tooltip_text=_("On") if entry.state else None))
        row.entry = entry
        return row

    def _on_key(self, _controller, keyval, _code, _state):
        step = {Gdk.KEY_Down: 1, Gdk.KEY_Up: -1, Gdk.KEY_Page_Down: 8, Gdk.KEY_Page_Up: -8}.get(keyval)
        if step is None:
            return False
        row = self.list.get_selected_row()
        index = (row.get_index() if row else -1) + step
        count = len(self._rows())
        if count:
            target = self.list.get_row_at_index(max(0, min(count - 1, index)))
            self.list.select_row(target)
            target.grab_focus()
            self.search.get_delegate().grab_focus_without_selecting()  # the row only scrolled into view
        return True

    def _rows(self):
        rows, child = [], self.list.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.ListBoxRow):
                rows.append(child)
            child = child.get_next_sibling()
        return rows

    def _run_selected(self):
        row = self.list.get_selected_row()
        if row is not None:
            self._run(row)

    def _run(self, row):
        self.popdown()
        # After the popover is gone, so dialogs and focus changes land in the window.
        GLib.idle_add(lambda: row.entry.run() and False)

