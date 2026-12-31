"""The File History window: earlier versions of a file, what differs from the text now, and bringing one back."""

import time
from collections import Counter
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk, GtkSource, Pango

from . import compat, history, worker

MARKS = {"+": "+ ", "-": "− ", " ": "   ", "…": "⋯"}


def day_name(moment, today=None):
    """"Today", "Yesterday" or the date, for the headings of the list."""
    date = GLib.DateTime.new_from_unix_local(int(moment))
    now = GLib.DateTime.new_from_unix_local(int(time.time() if today is None else today))
    if date.format("%F") == now.format("%F"):
        return _("Today")
    if date.format("%F") == now.add_days(-1).format("%F"):
        return _("Yesterday")
    return date.format("%x")


def clock_time(moment, seconds=False):
    return GLib.DateTime.new_from_unix_local(int(moment)).format("%H:%M:%S" if seconds else "%H:%M")


class HistoryDialog(Adw.Dialog):
    def __init__(self, doc):
        super().__init__(title=_("File History"), content_width=940, content_height=640, width_request=340, height_request=280)
        self.doc = doc
        self.version = None
        self.text = None  # of the chosen version
        self._work = worker.Latest(self._show)
        self.connect("closed", lambda *_: self._work.close())

        self.list = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.BROWSE)
        self.list.set_header_func(self._header)
        self.list.connect("row-selected", self._on_selected)
        self.list.connect("row-activated", lambda *_: self.split.set_show_content(True))
        side = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER))
        side.add_top_bar(Adw.HeaderBar(title_widget=Adw.WindowTitle(title=_("File History"), subtitle=doc.title)))

        self.buffer = GtkSource.Buffer(style_scheme=doc.buffer.get_style_scheme(), highlight_syntax=False)
        self.buffer.create_tag("+", paragraph_background="rgba(38,162,105,0.18)")
        self.buffer.create_tag("-", paragraph_background="rgba(224,27,36,0.15)")
        self.buffer.create_tag("…", justification=Gtk.Justification.CENTER, scale=1.1)
        self.view = GtkSource.View(buffer=self.buffer, editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                   top_margin=12, bottom_margin=12, left_margin=12, right_margin=12, css_classes=["verso-source"])
        self.same = Adw.StatusPage(icon_name="object-select-symbolic", title=_("No Differences"),
                                   description=_("This version is the same as the text now."))
        self.damaged = Adw.StatusPage(icon_name="dialog-warning-symbolic", title=_("This version cannot be read"))
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        self.stack.add_named(Gtk.ScrolledWindow(child=self.view), "text")
        self.stack.add_named(self.same, "same")
        self.stack.add_named(self.damaged, "damaged")

        self.restore = Gtk.Button(label=_("_Restore"), use_underline=True, css_classes=["suggested-action"], sensitive=False)
        self.restore.connect("clicked", lambda *_: self._restore())
        self.modes = compat.ToggleGroup(valign=Gtk.Align.CENTER, css_classes=["round"])
        self.modes.add(compat.Toggle(name="changes", label=_("Changes")))
        self.modes.add(compat.Toggle(name="text", label=_("This Version")))
        self.modes.connect("notify::active-name", lambda *_: self._request())
        header = Adw.HeaderBar(title_widget=self.modes)
        header.pack_end(self.restore)
        self.summary = Gtk.Label(css_classes=["dim-label", "caption"], margin_top=8, margin_bottom=8, wrap=True, justify=Gtk.Justification.CENTER)
        content = Adw.ToolbarView(content=self.stack, top_bar_style=Adw.ToolbarStyle.RAISED_BORDER)
        content.add_top_bar(header)
        content.add_bottom_bar(self.summary)

        self.split = Adw.NavigationSplitView(min_sidebar_width=170, max_sidebar_width=220,
                                             sidebar=Adw.NavigationPage(title=_("File History"), child=side),
                                             content=Adw.NavigationPage(title=doc.title, child=content))
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 560sp"))
        narrow.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(narrow)

        history.wait()  # a save a moment ago is in the list too
        found = history.versions(doc.file.get_uri())
        if not found:
            empty = Adw.ToolbarView(content=Adw.StatusPage(
                icon_name="document-open-recent-symbolic", title=_("No Earlier Versions"),
                description=_("Verso keeps a copy each time you save this file. Copies are stored only on this computer.")))
            empty.add_top_bar(Adw.HeaderBar(show_title=False))
            self.set_child(empty)
            return
        minutes = Counter(int(version.time) // 60 for version in found)
        for version in found:
            label = clock_time(version.time, seconds=minutes[int(version.time) // 60] > 1)  # told apart within a minute
            row = Gtk.ListBoxRow(child=Gtk.Label(label=label, xalign=0, css_classes=["numeric"], ellipsize=Pango.EllipsizeMode.END))
            row.version = version
            self.list.append(row)
        self.set_child(self.split)
        # The newest version is usually the text now: start at the first one that differs from it.
        now = history.digest(self.doc.text)
        first = next((i for i, v in enumerate(found) if v.digest != now), 0)
        self.list.select_row(self.list.get_row_at_index(first))

    @staticmethod
    def _header(row, before):
        name = day_name(row.version.time)
        if before is not None and day_name(before.version.time) == name:
            row.set_header(None)
        else:
            row.set_header(Gtk.Label(label=name, xalign=0, css_classes=["heading", "dim-label"], margin_start=12, margin_top=10, margin_bottom=4))

    def _on_selected(self, _list, row):
        if row is not None:
            self.version = row.version
            self.restore.set_sensitive(False)
            self._request()

    def _request(self):
        if self.version is not None:
            self._work.request(self._prepare, self.version, self.doc.text)

    @staticmethod
    def _prepare(version, now):
        text = history.read(version)
        return version, text, history.compare(now, text) if text is not None else []

    def _show(self, result):
        version, self.text, lines = result
        self.restore.set_sensitive(bool(lines) and not self.doc.text_locked)
        added, gone = (sum(kind == mark for kind, _line in lines) for mark in "+-")
        if self.text is None:
            self.stack.set_visible_child_name("damaged")
        elif self.modes.get_active_name() == "text":
            self.buffer.set_text(self.text)
            self.stack.set_visible_child_name("text")
        elif not lines:
            self.stack.set_visible_child_name("same")
        else:
            self._show_changes(lines)
            self.stack.set_visible_child_name("text")
        self.summary.set_visible(bool(lines))
        self.summary.set_label(_("Restoring brings back the green lines (+{added}) and removes the red ones (−{removed}).").format(
            added=added, removed=gone))
        self.buffer.place_cursor(self.buffer.get_start_iter())
        self.view.scroll_to_iter(self.buffer.get_start_iter(), 0, False, 0, 0)

    def _show_changes(self, lines):
        self.buffer.set_text("\n".join(MARKS[kind] + line for kind, line in lines))
        for number, (kind, _line) in enumerate(lines):
            if kind != " ":
                start, end = self.buffer.get_iter_at_line(number)[1], self.buffer.get_iter_at_line(number)[1]
                end.forward_line()
                self.buffer.apply_tag_by_name(kind, start, end)

    def _restore(self):
        if self.text is None or self.doc.text_locked:
            return
        self.doc.replace_text(self.text)
        self.doc.toast(_("Restored the version from {time}. Save to keep it, or undo.").format(
            time=f"{day_name(self.version.time)}, {clock_time(self.version.time)}"))
        self.close()
