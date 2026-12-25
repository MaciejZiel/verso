"""The folder panel: the text files of a folder as a tree, and a search in all of them."""

import os
import threading
from difflib import SequenceMatcher
from gettext import gettext as _
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from . import folder, render, settings, shortcuts

SEARCH_DELAY_MS = 180
RELIST_MS = 250  # many files can change at once (git checkout)


class FileItem(GObject.Object):
    __gtype_name__ = "VersoFileItem"

    def __init__(self, path, is_folder):
        super().__init__()
        self.path = path
        self.is_folder = is_folder


class FolderPanel(Gtk.Box):
    """open_file(path, match): called for a chosen file; match is a folder.Match or None."""

    def __init__(self, open_file, choose_folder, new_note, leave):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["verso-folder"])
        self.open_file = open_file
        self.leave = leave  # to the text
        self.root = None
        self.current = None  # path of the document in front
        self._lists = {}  # folder → (Gio.ListStore, Gio.FileMonitor, timer) of the folders shown
        self._search_timer = 0
        self._searching = False  # the results shown are not yet for the text in the entry
        self._open_found = False  # Enter was pressed meanwhile
        self._stop = threading.Event()

        self.name = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, css_classes=["heading"])
        self.change = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text=_("Choose Folder"), css_classes=["flat"])
        self.change.connect("clicked", lambda *_: choose_folder())
        self.note = Gtk.Button(icon_name="document-new-symbolic", tooltip_text=_("New Note in This Folder"), css_classes=["flat"])
        self.note.connect("clicked", lambda *_: new_note())
        head = Gtk.Box(spacing=2, margin_start=12, margin_end=6, margin_top=6)
        for part in (self.name, self.note, self.change):
            head.append(part)
        self.entry = shortcuts.hint(Gtk.SearchEntry(placeholder_text=_("Search in All Files"), margin_start=8, margin_end=8, margin_top=6, margin_bottom=6),
                                    _("Search in All Files"), "win.find-in-folder")
        self.entry.connect("changed", lambda *_: self._schedule_search())
        self.entry.connect("stop-search", lambda *_: self._leave_search())
        self.entry.connect("activate", lambda *_: self._open_first())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_entry_key)
        self.entry.add_controller(keys)
        escape = Gtk.EventControllerKey()
        escape.connect("key-pressed", lambda _c, keyval, _code, _state: keyval == Gdk.KEY_Escape and self.leave())
        self.add_controller(escape)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.selection = Gtk.SingleSelection(autoselect=False, can_unselect=True)
        self.tree = Gtk.ListView(model=self.selection, factory=factory, single_click_activate=True, css_classes=["navigation-sidebar"])
        self.tree.update_property([Gtk.AccessibleProperty.LABEL], [_("Files")])
        self.tree.connect("activate", self._on_activated)
        # A list opened with one click also selects the row under the pointer: mark the open file again.
        pointer = Gtk.EventControllerMotion()
        pointer.connect("leave", lambda *_: self.show_current(self.current, open_folders=False))
        self.tree.add_controller(pointer)

        self.results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
        self.results.connect("row-activated", lambda _l, row: self.open_file(row.path, row.match))
        nothing = Gtk.Label(label=_("Nothing Found"), css_classes=["dim-label"], margin_top=24)
        self.stack = Gtk.Stack(vexpand=True)
        choose = Gtk.Button(label=_("Choose Folder…"), halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        choose.connect("clicked", lambda *_: choose_folder())
        self.stack.add_named(Adw.StatusPage(icon_name="folder-symbolic", title=_("No Folder"), css_classes=["compact"], child=choose,
                                            description=_("Keep your notes in one folder and see them all here.")), "none")
        self.stack.add_named(Gtk.ScrolledWindow(child=self.tree, hscrollbar_policy=Gtk.PolicyType.NEVER), "tree")
        self.stack.add_named(Gtk.ScrolledWindow(child=self.results, hscrollbar_policy=Gtk.PolicyType.NEVER), "results")
        self.stack.add_named(nothing, "nothing")
        nothing.set_valign(Gtk.Align.START)
        self.head = head
        for part in (head, self.entry, self.stack):
            self.append(part)
        self._handler = settings.get().connect("changed::folder", lambda *_: self.load())
        self.load()

    # ---------- the tree ----------

    def load(self):
        """Shows the folder from the settings."""
        for path in list(self._lists):
            self._forget(path)
        chosen = settings.get().get_string("folder")
        self.root = Path(chosen) if chosen and os.path.isdir(chosen) else None
        self.head.set_visible(self.root is not None)
        self.entry.set_visible(self.root is not None)
        self.entry.set_text("")
        self._stop.set()
        if self.root is None:
            self.selection.set_model(None)
            self.stack.set_visible_child_name("none")
            return
        self.name.set_label(render.readable(self.root.name) or "/")
        self.name.set_tooltip_text(chosen)
        self.selection.set_model(Gtk.TreeListModel.new(self._list(self.root), False, False, self._children))
        self.stack.set_visible_child_name("tree")
        self.show_current(self.current)

    def _children(self, item):
        return self._list(item.path) if item.is_folder else None

    def _list(self, path):
        self._forget(path)
        store = Gio.ListStore(item_type=FileItem)
        store.splice(0, 0, [FileItem(path / name, is_folder) for name, is_folder in folder.children(path)])
        try:
            monitor = Gio.File.new_for_path(str(path)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
            monitor.connect("changed", lambda _m, _f, _o, event: self._on_changed(path, event))
        except GLib.Error:
            monitor = None  # shown as it was read
        self._lists[path] = [store, monitor, 0]
        return store

    def _forget(self, path):
        _store, monitor, timer = self._lists.pop(path, (None, None, 0))
        if monitor is not None:
            monitor.cancel()
        if timer:
            GLib.source_remove(timer)

    def _on_changed(self, path, event):
        shown = self._lists.get(path)
        if shown is None or shown[2] or event in (Gio.FileMonitorEvent.CHANGED, Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                                                  Gio.FileMonitorEvent.ATTRIBUTE_CHANGED):
            return
        shown[2] = GLib.timeout_add(RELIST_MS, self._relist, path)

    def _relist(self, path):
        """Brings the list of a folder up to date, touching only what changed: open folders stay open."""
        shown = self._lists.get(path)
        if shown is not None:
            shown[2] = 0
            store = shown[0]
            old = [(item.path.name, item.is_folder) for item in store]
            new = folder.children(path)
            for tag, start, end, new_start, new_end in reversed(SequenceMatcher(None, old, new, autojunk=False).get_opcodes()):
                if tag != "equal":
                    store.splice(start, end - start, [FileItem(path / name, is_folder) for name, is_folder in new[new_start:new_end]])
            if old != new:
                self.show_current(self.current, open_folders=False)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _setup_row(_factory, cell):
        icon = Gtk.Image()
        label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
        box = Gtk.Box(spacing=8)
        box.append(icon)
        box.append(label)
        cell.set_child(Gtk.TreeExpander(child=box, indent_for_icon=True))
        cell.icon, cell.label = icon, label

    @staticmethod
    def _bind_row(_factory, cell):
        row = cell.get_item()
        item = row.get_item()
        cell.get_child().set_list_row(row)
        cell.icon.set_from_icon_name("folder-symbolic" if item.is_folder else "text-x-generic-symbolic")
        name = render.readable(item.path.name)
        cell.label.set_label(name)
        cell.get_child().set_tooltip_text(name)

    def _on_activated(self, _view, position):
        row = self.selection.get_item(position)
        if row is None:
            return
        item = row.get_item()
        if item.is_folder:
            row.set_expanded(not row.get_expanded())
            self.show_current(self.current, open_folders=False)
        else:
            self.open_file(item.path, None)

    def show_current(self, path, open_folders=True):
        """Marks the document in front, opening the folders it is in."""
        self.current = path
        model = self.selection.get_model()
        if model is None:
            return
        if path is None or not path.is_relative_to(self.root):
            self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
            return
        position = 0
        while position < model.get_n_items():
            row = model.get_item(position)
            item = row.get_item()
            if item.path == path:
                self.selection.set_selected(position)
                return
            if item.is_folder and path.is_relative_to(item.path) and not row.get_expanded():
                if not open_folders:
                    break
                row.set_expanded(True)
            position += 1
        self.selection.set_selected(Gtk.INVALID_LIST_POSITION)

    # ---------- searching ----------

    def focus_search(self):
        if self.root is None:
            self.stack.child_focus(Gtk.DirectionType.TAB_FORWARD)
        else:
            self.entry.grab_focus()
            self.entry.select_region(0, -1)

    def _schedule_search(self):
        self._stop.set()  # the running search is for another text
        self._searching = bool(self.entry.get_text().strip())
        self._open_found = False
        if self._search_timer:
            GLib.source_remove(self._search_timer)
            self._search_timer = 0
        if not self.entry.get_text().strip():
            self.results.remove_all()
            self.stack.set_visible_child_name("tree" if self.root else "none")
            return
        self._search_timer = GLib.timeout_add(SEARCH_DELAY_MS, self._search)

    def _search(self):
        self._search_timer = 0
        stop = self._stop = threading.Event()
        root, query = self.root, self.entry.get_text().strip()
        state = {"first": True}

        def show(batch, done):
            if stop.is_set():
                return GLib.SOURCE_REMOVE
            if state["first"] and (batch or done):  # the old results stay until there are new ones
                state["first"] = False
                self.results.remove_all()
            for path, matches in batch:
                self._add_result(path, matches)
            if batch or done:
                self._searching = False
            if batch:
                self.stack.set_visible_child_name("results")
                if self._open_found:
                    self._open_first()
            elif done and self.results.get_row_at_index(0) is None:
                self.stack.set_visible_child_name("nothing")
            return GLib.SOURCE_REMOVE

        def work():
            batch = []
            for found in folder.search(root, query, stop.is_set):
                batch.append(found)
                if len(batch) >= 20:
                    GLib.idle_add(show, batch, False)
                    batch = []
            GLib.idle_add(show, batch, True)

        threading.Thread(target=work, name="verso-search", daemon=True).start()
        return GLib.SOURCE_REMOVE

    def _add_result(self, path, matches):
        name = Gtk.Label(label=render.readable(path.name), xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, css_classes=["heading"])
        self._add_row(name, path, matches[0] if matches else None, render.readable(path.relative_to(self.root)))
        for match in matches:
            before, found, after = (GLib.markup_escape_text(part) for part in (
                match.text[:match.start], match.text[match.start:match.start + match.length], match.text[match.start + match.length:]))
            line = Gtk.Label(label=f"{before}<b>{found}</b>{after}", use_markup=True, xalign=0, ellipsize=Pango.EllipsizeMode.END,
                             single_line_mode=True, margin_start=12, css_classes=["verso-match"])
            self._add_row(line, path, match, None)

    def _add_row(self, child, path, match, tooltip):
        row = Gtk.ListBoxRow(child=child, tooltip_text=tooltip)
        row.path, row.match = path, match
        self.results.append(row)

    def _open_first(self):
        self._open_found = self._searching
        if self._searching:
            return  # opened when it is found
        row = self.results.get_row_at_index(0)
        if row is not None and self.stack.get_visible_child_name() == "results":
            self.open_file(row.path, row.match)

    def _on_entry_key(self, _controller, keyval, _code, _state):
        if keyval == Gdk.KEY_Down and self.stack.get_visible_child_name() == "results":
            return self.results.get_row_at_index(0).grab_focus()
        return False

    def _leave_search(self):
        """Esc: first back to the files, then to the text."""
        if not self.entry.get_text():
            self.leave()
            return
        self.entry.set_text("")
        self.tree.grab_focus()

    def shutdown(self):
        self._stop.set()
        settings.get().disconnect(self._handler)
        for path in list(self._lists):
            self._forget(path)
