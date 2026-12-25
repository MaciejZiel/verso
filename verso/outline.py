"""Outline sidebar: the headings of a Markdown document, with the current section highlighted."""

import math
from bisect import bisect_right
from gettext import gettext as _

from gi.repository import Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango

from .palette import fold

INDENT = 12
FOLLOW_MS = 70  # time constant of the highlight and the list gliding after the section in view
PIN_GAP_US = 400_000  # a chosen heading stays highlighted until the jump to it has stopped for this long
PIN_MAX_US = 1_500_000
SETTLE_FRAMES = 5
SEARCH_FROM = 12  # headings; a shorter outline needs no search button


def parents(levels):
    """For each heading the index of the one it belongs to, or -1."""
    result, stack = [], []
    for index, level in enumerate(levels):
        while stack and levels[stack[-1]] >= level:
            stack.pop()
        result.append(stack[-1] if stack else -1)
        stack.append(index)
    return result


def changed_range(old, new):
    """(start, old end, new end): what lies between the common beginning and the common end of two lists."""
    start, limit = 0, min(len(old), len(new))
    while start < limit and old[start] == new[start]:
        start += 1
    tail = 0
    while tail < limit - start and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    return start, len(old) - tail, len(new) - tail


def reading_offset(value, page, end):
    """How far below the top of the window the line being read is: at the top, but sinking to the bottom
    over the last page (end is the furthest scroll position), so the last sections light up one by one."""
    last = min(page, end)
    share = 1 - (end - value) / last if last > 0 else 0.0
    return 8 + max(0.0, min(share, 1.0)) * max(0.0, page - 16)


def follow_offset(value, page, upper, top, bottom):
    """The scroll position that keeps a row in the middle part of the list, moving as little as possible."""
    margin = page * 0.3
    if top < value + margin:
        value = top - margin
    elif bottom > value + page - margin:
        value = bottom - page + margin
    return max(0.0, min(value, upper - page))


class _HeadingList(Gtk.ListBox):
    """A list whose highlight glides from row to row instead of jumping."""

    __gtype_name__ = "VersoHeadingList"

    def __init__(self):
        super().__init__(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.SINGLE)
        self.pill = None  # (y, height) while it moves; None: it sits on the selected row

    def row_span(self, row):
        """(y, height) of a row in the list, or None while it has no place there (hidden, not laid out)."""
        if row is None or not row.get_child_visible():
            return None
        found, bounds = row.compute_bounds(self)
        return (bounds.get_y(), bounds.get_height()) if found and bounds.get_height() > 0 else None

    def do_snapshot(self, snapshot):
        row = self.get_selected_row()
        span = self.row_span(row)
        if span is not None:
            y, height = self.pill or span
            _found, bounds = row.compute_bounds(self)
            rect = Graphene.Rect().init(bounds.get_x(), y, bounds.get_width(), height)
            rounded = Gsk.RoundedRect()
            rounded.init_from_rect(rect, 6)
            color = self.get_color()
            color.alpha *= 0.1
            snapshot.push_rounded_clip(rounded)
            snapshot.append_color(color, rect)
            snapshot.pop()
        Gtk.ListBox.do_snapshot(self, snapshot)


class Outline(Gtk.Box):
    __gsignals__ = {
        # A heading was chosen; the argument is its source line.
        "heading-activated": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        # Move the section of this heading (its index) before the previous or after the next one (-1, 1).
        "move-section": (GObject.SignalFlags.RUN_FIRST, None, (int, int)),
        # Ctrl+Z (False) or Ctrl+Shift+Z (True) was pressed in the list.
        "undo": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["verso-outline"])
        self._entries = []
        self._lines = []
        self._parents = []
        self._rows = []
        self._current = -1
        self._path = []  # rows of the sections around the current one
        self._pinned = None  # (chosen at, last moved at), monotonic µs, while the view jumps to a chosen heading
        self._tick = 0
        self._tick_time = 0
        self._follow = False  # the list still scrolls to the current row
        self._settle = 0  # frames to wait for the layout after rows were added or shown
        self._query = ""
        self.can_move = lambda _index, _step: False  # set by the document

        header = Gtk.Box(css_classes=["verso-outline-header"])
        header.append(Gtk.Label(label=_("Outline"), xalign=0, hexpand=True, margin_start=12, css_classes=["heading"]))
        self.search_button = Gtk.ToggleButton(
            icon_name="edit-find-symbolic", tooltip_text=_("Search Headings"), css_classes=["flat"], visible=False
        )
        header.append(self.search_button)
        self.append(header)

        self.search = Gtk.SearchEntry(placeholder_text=_("Search Headings"), css_classes=["verso-outline-search"])
        self.search.connect("search-changed", lambda entry: self._filter(entry.get_text()))
        self.search.connect("activate", lambda _entry: self._activate_first())
        self.search.connect("stop-search", lambda _entry: self._close_search())
        self.search.connect("search-started", lambda _entry: self.search_button.set_active(True))
        self._search_revealer = Gtk.Revealer(child=self.search)
        self.append(self._search_revealer)
        self.search_button.connect("toggled", self._on_search_toggled)

        self.list = _HeadingList()
        self.list.update_property([Gtk.AccessibleProperty.LABEL], [_("Outline")])
        self.list.connect("row-activated", self._on_row_activated)
        self.list.set_filter_func(self._row_matches)
        self.list.set_placeholder(Gtk.Label(label=_("No Results"), css_classes=["dim-label"], margin_top=18))
        self._scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._scroller.set_child(self.list)
        # The reader scrolls the list: it must not be pulled back.
        wheel = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL, propagation_phase=Gtk.PropagationPhase.CAPTURE
        )
        wheel.connect("scroll", self._on_list_scrolled)
        self._scroller.add_controller(wheel)
        self.append(self._scroller)

        self.empty = Gtk.Label(
            label=_("No headings"), css_classes=["dim-label"], vexpand=True, valign=Gtk.Align.START, margin_top=12
        )
        self.append(self.empty)
        self._build_menu()
        self.connect("map", lambda *_: self._start_follow())
        self.connect("unmap", lambda *_: self._stop_tick())

    # ---------- headings ----------

    @property
    def entries(self):
        return self._entries

    def set_entries(self, entries):
        """entries: (level, anchor, title, line) from md.outline. Rows whose heading stayed are kept."""
        entries = [tuple(entry) for entry in entries]
        if entries == self._entries:
            return
        top = min((entry[0] for entry in entries), default=1)
        old = [getattr(row, "shown", None) for row in self._rows]
        new = [(level - top, title) for level, _anchor, title, _line in entries]
        start, old_end, new_end = changed_range(old, new)
        reused = min(old_end, new_end)
        for index in range(start, reused):
            self._fill_row(self._rows[index], *new[index])
        for row in self._rows[reused:old_end]:
            self.list.remove(row)
        added = []
        for index in range(reused, new_end):
            row = Gtk.ListBoxRow(child=Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END))
            self._fill_row(row, *new[index])
            self.list.insert(row, index)
            added.append(row)
        self._rows[reused:old_end] = added
        levels = [entry[0] for entry in entries]
        if levels != [entry[0] for entry in self._entries]:
            self._parents = parents(levels)
        self._entries = entries
        self._lines = [entry[3] for entry in entries]
        self._current = min(self._current, len(entries) - 1)
        self._show_path()
        self.search_button.set_visible(len(entries) >= SEARCH_FROM or self.search_button.get_active())
        self.empty.set_visible(not entries)
        self._scroller.set_visible(bool(entries))
        if self._query:
            self.list.invalidate_filter()

    def _fill_row(self, row, depth, title):
        row.shown = (depth, title)
        label = row.get_child()
        label.set_label(title or "…")
        label.set_tooltip_text(title)
        label.set_margin_start(depth * INDENT)

    # ---------- the current section ----------

    def set_current_line(self, line):
        """Highlights the last heading at or above the given source line."""
        if self._pinned is not None:
            now = GLib.get_monotonic_time()
            chosen, moved = self._pinned
            if now - moved < PIN_GAP_US and now - chosen < PIN_MAX_US:
                self._pinned = (chosen, now)
                return
            self._pinned = None
        self._set_current(bisect_right(self._lines, line) - 1)

    def _set_current(self, index):
        row = self._rows[index] if index >= 0 else None
        if index == self._current and self.list.get_selected_row() is row:
            return
        before = self.list.row_span(self.list.get_selected_row())
        if self.list.pill is None:
            self.list.pill = before
        self._current = index
        if row is None:
            self.list.unselect_all()
        else:
            self.list.select_row(row)
        self._show_path()
        self._start_follow()

    def _show_path(self):
        """The headings the current section belongs to stand out from the rest."""
        path, index = [], self._current
        while index >= 0:
            path.append(self._rows[index])
            index = self._parents[index]
        for row in self._path:
            if row not in path:
                row.remove_css_class("in-path")
        for row in path:
            row.add_css_class("in-path")
        self._path = path

    def _start_follow(self):
        self._follow = True
        self._settle = SETTLE_FRAMES
        if not self._tick and self.get_mapped():
            self._tick_time = 0
            self._tick = self.add_tick_callback(self._on_tick)

    def _stop_tick(self):
        if self._tick:
            self.remove_tick_callback(self._tick)
            self._tick = 0
        self.list.pill = None

    def _on_tick(self, _widget, clock):
        """Moves the highlight and the list a step closer to the current row; both can change target midway."""
        span = self.list.row_span(self.list.get_selected_row())
        adjustment = self._scroller.get_vadjustment()
        page = adjustment.get_page_size()
        self._settle -= 1
        if (span is None or page <= 0) and self._settle > 0 and self.list.get_selected_row() is not None:
            return GLib.SOURCE_CONTINUE
        if span is None or page <= 0:
            self._tick = 0
            self.list.pill = None
            return GLib.SOURCE_REMOVE
        now = clock.get_frame_time()
        first = not self._tick_time
        elapsed = 16.0 if first else min((now - self._tick_time) / 1000, 50.0)
        self._tick_time = now
        animated = self.get_settings().get_property("gtk-enable-animations")
        step = 1 - math.exp(-elapsed / FOLLOW_MS) if animated else 1.0
        done = True

        y, height = self.list.pill or span
        if abs(span[0] - y) > page:
            y = span[0] + math.copysign(page, y - span[0])  # from far away it enters from the edge
        y += (span[0] - y) * step
        height += (span[1] - height) * step
        if abs(span[0] - y) < 0.5 and abs(span[1] - height) < 0.5:
            self.list.pill = None
        else:
            self.list.pill = (y, height)
            done = False
        self.list.queue_draw()

        if self._follow:
            value = adjustment.get_value()
            target = follow_offset(value, page, adjustment.get_upper(), span[0], span[0] + span[1])
            if abs(target - value) < 0.5:
                adjustment.set_value(target)
                if self._settle > 0:
                    done = False  # the list may still be growing
                else:
                    self._follow = False
            else:
                adjustment.set_value(value + (target - value) * step)
                done = False
        if done:
            self._tick = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _on_list_scrolled(self, *_):
        self._follow = False
        return Gdk.EVENT_PROPAGATE

    def _on_row_activated(self, _list, row):
        now = GLib.get_monotonic_time()
        self._pinned = (now, now)  # the headings passed on the way do not light up
        index = row.get_index()
        self._set_current(index)
        self.emit("heading-activated", self._lines[index])

    def choose_line(self, line):
        """Highlights and focuses the heading at this line, as when it was chosen."""
        now = GLib.get_monotonic_time()
        self._pinned = (now, now)
        self._set_current(bisect_right(self._lines, line) - 1)
        self.focus_current()

    def focus_current(self):
        row = self.list.get_selected_row() or self.list.get_row_at_index(0)
        if row is not None:
            row.grab_focus()

    # ---------- search ----------

    def _on_search_toggled(self, button):
        shown = button.get_active()
        self._search_revealer.set_reveal_child(shown)
        if shown:
            self.search.grab_focus()
        else:
            self.search.set_text("")
            self._filter("")
            self.search_button.set_visible(len(self._entries) >= SEARCH_FROM)

    def _close_search(self):
        self.search_button.set_active(False)
        self.focus_current()

    def _filter(self, text):
        self._query = " ".join(fold(text).split())
        self.list.invalidate_filter()
        self.list.pill = None
        if not self._query:
            self._start_follow()

    def _row_matches(self, row):
        return not self._query or self._query in " ".join(fold(row.shown[1]).split())

    def _activate_first(self):
        self._filter(self.search.get_text())  # "search-changed" comes a moment after the last key
        for row in self._rows:
            if self._row_matches(row):
                self.list.emit("row-activated", row)
                return

    # ---------- menu ----------

    def _build_menu(self):
        self._menu_row = None
        actions = Gio.SimpleActionGroup()
        self._menu_actions = {}
        for name, callback in (
            ("move-up", lambda index: self.emit("move-section", index, -1)),
            ("move-down", lambda index: self.emit("move-section", index, 1)),
            ("copy-link", self._copy_link),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, run=callback: self._menu_row is not None and run(self._menu_row.get_index()))
            actions.add_action(action)
            self._menu_actions[name] = action
        self.insert_action_group("outline", actions)
        menu = Gio.Menu()
        section = Gio.Menu()
        for label, name, accel in (
            (_("Move Section Up"), "move-up", "<Alt>Up"), (_("Move Section Down"), "move-down", "<Alt>Down")
        ):
            item = Gio.MenuItem.new(label, f"outline.{name}")
            item.set_attribute_value("accel", GLib.Variant.new_string(accel))
            section.append_item(item)
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append(_("Copy Link"), "outline.copy-link")
        menu.append_section(None, section)
        self._popover = Gtk.PopoverMenu.new_from_model(menu)
        self._popover.set_has_arrow(False)
        self._popover.set_halign(Gtk.Align.START)
        self._popover.set_parent(self)
        self.connect("destroy", lambda *_: self._popover.unparent())

        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", self._on_secondary_click)
        self.list.add_controller(click)
        keys = Gtk.EventControllerKey(name="verso-outline-keys")
        keys.connect("key-pressed", self._on_list_key)
        self.list.add_controller(keys)

    def _on_secondary_click(self, gesture, _presses, x, y):
        row = self.list.get_row_at_y(int(y))
        if row is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._open_menu(row, x, y)

    def _open_menu(self, row, x, y):
        self._menu_row = row
        index = row.get_index()
        self._menu_actions["move-up"].set_enabled(self.can_move(index, -1))
        self._menu_actions["move-down"].set_enabled(self.can_move(index, 1))
        _found, point = self.list.compute_point(self, Graphene.Point().init(x, y))
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = int(point.x), int(point.y), 1, 1
        self._popover.set_pointing_to(spot)
        self._popover.popup()

    def _on_list_key(self, _controller, keyval, _code, state):
        row = self.list.get_focus_child()
        if row is None:
            return False
        mods = state & Gtk.accelerator_get_default_mod_mask()
        if mods == Gdk.ModifierType.ALT_MASK and keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
            step = -1 if keyval == Gdk.KEY_Up else 1
            if self.can_move(row.get_index(), step):
                self.emit("move-section", row.get_index(), step)
            return True
        if keyval in (Gdk.KEY_z, Gdk.KEY_Z) and mods & ~Gdk.ModifierType.SHIFT_MASK == Gdk.ModifierType.CONTROL_MASK:
            self.emit("undo", bool(mods & Gdk.ModifierType.SHIFT_MASK))
            return True
        if keyval == Gdk.KEY_Menu or (keyval == Gdk.KEY_F10 and mods == Gdk.ModifierType.SHIFT_MASK):
            y, height = self.list.row_span(row) or (0, 0)
            self._open_menu(row, 24, y + height)
            return True
        return False

    def _copy_link(self, index):
        self.get_clipboard().set("#" + self._entries[index][1])
