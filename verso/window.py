"""The main window, laid out like GNOME Text Editor: an Open button, tabs and the main menu."""

import os
from gettext import gettext as _
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import compat, filecheck, render, settings, shortcuts
from .document import Document
from .steady import Steady, content_width

TEXT_FILTER_SUFFIXES = ("*.md", "*.markdown", "*.json", "*.txt", "*.yaml", "*.yml", "*.py", "*.csv", "*.toml", "*.html", "*.css", "*.js")
FIRST_FRAME_MS = 1500


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        prefs = settings.get()
        super().__init__(
            application=app,
            default_width=prefs.get_int("window-width"),
            default_height=prefs.get_int("window-height"),
            maximized=prefs.get_boolean("window-maximized"),
            title="Verso",
            width_request=480,  # breakpoints need a smallest size
            height_request=294,
        )
        self.set_icon_name(app.get_application_id())
        self._after_drawn = []  # what waits for the first frame; None once it has been drawn
        self._first_map = self.connect_after("map", self._on_first_map)

        self.tab_view = Adw.TabView()
        self._keep_text_keys(self.tab_view)
        self.tab_view.connect("notify::selected-page", self._on_page_selected)
        self.tab_view.connect("close-page", self._on_close_page)
        self.tab_view.connect("notify::n-pages", self._on_pages_changed)
        # A tab can also come from (and go to) another window by dragging it between the tab bars.
        self._doc_handlers = {}  # document → its signal handlers that point at this window
        self.tab_view.connect("page-attached", self._on_page_attached)
        self.tab_view.connect("page-detached", self._on_page_detached)
        self.tab_bar = Adw.TabBar(view=self.tab_view, autohide=True)

        self.window_title = Adw.WindowTitle(title="Verso")
        header = Adw.HeaderBar(title_widget=self.window_title)
        header.pack_start(self._build_open_button())
        new_tab = Gtk.Button(icon_name="tab-new-symbolic", action_name="win.new-tab")
        shortcuts.hint(new_tab, _("New Tab"), "win.new-tab")
        header.pack_start(new_tab)
        # A narrow window keeps the room for the file name; New Tab is in the menu too.
        # (Below the size request the window would cut its content off.)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 560sp"))
        narrow.add_setter(new_tab, "visible", False)
        narrow.add_setter(self.open_label, "visible", False)
        narrow.add_setter(self.open_icon, "visible", True)
        # Not bound to the action: in a narrow window the outline can be on and still closed.
        self.outline_button = Gtk.ToggleButton(icon_name="sidebar-show-symbolic")
        shortcuts.hint(self.outline_button, _("Show Outline"), "win.outline")
        self.outline_button.connect("clicked", self._on_outline_button)
        self.folder_button = Gtk.ToggleButton(icon_name="folder-symbolic")
        shortcuts.hint(self.folder_button, _("Show Folder"), "win.folder")
        self.folder_button.connect("clicked", self._on_folder_button)
        header.pack_start(self.folder_button)
        header.pack_start(self.outline_button)
        header.pack_end(self._build_menu_button())
        self.mode_group = self._build_mode_group()
        header.pack_end(self.mode_group)

        self.toasts = Adw.ToastOverlay(child=self._build_folder_split(self._build_panes()))
        # Only the last breakpoint that fits applies, so the narrow one has the setter of the wider one too.
        medium = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 860sp"))
        for breakpoint in (medium, narrow):
            breakpoint.add_setter(self.folder_split, "collapsed", True)
            self.add_breakpoint(breakpoint)
        self._zoom_toast, self._zoom_part = None, 0.0
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", self._on_zoom_scroll)
        self.toasts.add_controller(wheel)
        self.toolbar = Adw.ToolbarView(content=self.toasts)
        self.toolbar.add_top_bar(header)
        self.toolbar.add_top_bar(self.tab_bar)
        self.set_content(self.toolbar)

        self._install_actions()
        self._install_drop_target()
        self.connect("close-request", self._on_close_request)
        self._closing = False
        self._quitting = False  # closed by Ctrl+Q after the session was saved for every window

    # ---------- the first frame ----------

    def when_drawn(self, callback):
        """Calls callback() once the window is on the screen: for work that would only delay it."""
        if self._after_drawn is None:
            callback()
        else:
            self._after_drawn.append(callback)

    def _on_first_map(self, *_):
        self.disconnect(self._first_map)
        clock = self.get_frame_clock()

        def drawn(*_args):
            clock.disconnect(painted)
            GLib.source_remove(waiter)
            waiting, self._after_drawn = self._after_drawn, None
            for callback in waiting:  # one at a time, so that input and drawing get their turn
                GLib.idle_add(lambda callback=callback: callback() and False, priority=GLib.PRIORITY_DEFAULT)

        def wait():
            nonlocal waiter
            waiter = GLib.timeout_add(FIRST_FRAME_MS, drawn)  # a window nobody can see may never be painted
            return GLib.SOURCE_REMOVE

        painted = clock.connect("after-paint", drawn)
        waiter = GLib.idle_add(wait)  # counts from the end of the start, which may itself take long

    # ---------- header bar ----------

    def _build_open_button(self):
        self.recent_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
        self.recent_list.connect("row-activated", self._on_recent_activated)
        self.recent_search = Gtk.SearchEntry(placeholder_text=_("Search Recent Documents"))
        self.recent_search.connect("search-changed", lambda *_: self.recent_list.invalidate_filter())
        self.recent_search.connect("activate", lambda *_: self._activate_first_recent())
        self.recent_list.set_filter_func(self._filter_recent)
        self.recent_empty = Gtk.Label(label=_("No Recent Documents"), css_classes=["dim-label"], margin_top=24, margin_bottom=24)
        self.recent_list.set_placeholder(self.recent_empty)

        scroller = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=420, min_content_width=340)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(self.recent_list)
        browse = Gtk.Button(label=_("Browse Files…"), action_name="win.open", css_classes=["flat"])

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.recent_search)
        box.append(scroller)
        box.append(Gtk.Separator())
        box.append(browse)
        self.open_popover = Gtk.Popover(child=box)
        self.open_popover.connect("show", lambda *_: self._fill_recent())

        button = shortcuts.hint(Gtk.MenuButton(popover=self.open_popover), _("Open a File"), "win.open")
        # As in Text Editor: a label with the arrow on its right.
        label_box = Gtk.Box(spacing=6)
        self.open_label = Gtk.Label(label=_("Open"))
        self.open_icon = Gtk.Image(icon_name="document-open-symbolic", visible=False)  # in a narrow window
        label_box.append(self.open_label)
        label_box.append(self.open_icon)
        label_box.append(Gtk.Image(icon_name="pan-down-symbolic"))
        button.set_child(label_box)
        return button

    def _build_menu_button(self):
        menu = Gio.Menu()
        section = Gio.Menu()
        themes = Gio.MenuItem()
        themes.set_attribute_value("custom", GLib.Variant("s", "themes"))
        section.append_item(themes)
        section.append(_("Appearance"), "app.appearance")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append(_("New Tab"), "win.new-tab")
        section.append(_("New Window"), "app.new-window")
        section.append(_("Save"), "win.save")
        section.append(_("Save As…"), "win.save-as")
        section.append(_("File History…"), "win.history")
        section.append(_("Print…"), "win.print")
        section.append(_("Export as PDF…"), "win.export-pdf")
        section.append(_("Export as HTML…"), "win.export-html")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append(_("Find…"), "win.find")
        section.append(_("Find and Replace…"), "win.replace")
        section.append(_("Search in All Files…"), "win.find-in-folder")
        section.append(_("Go to Line…"), "win.goto-line")
        section.append(_("Format"), "win.format-json")
        section.append(_("Copy as Rich Text"), "win.copy-rich")
        section.append(_("Insert or Update Table of Contents"), "win.table-of-contents")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append(_("Focus Mode"), "win.focus-mode")
        section.append(_("Split View"), "win.split-view")
        section.append(_("Check Spelling"), "win.spellcheck")
        section.append(_("Wrap Lines"), "win.wrap")
        section.append(_("Show Outline"), "win.outline")
        section.append(_("Show Folder"), "win.folder")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append(_("Command Palette"), "win.command-palette")
        section.append(_("Preferences"), "app.preferences")
        section.append(_("Keyboard Shortcuts"), "app.shortcuts")
        section.append(_("About Verso"), "app.about")
        menu.append_section(None, section)
        self.main_menu = menu  # the command palette lists its items
        popover = Gtk.PopoverMenu.new_from_model(menu)
        popover.add_child(self._build_themes(), "themes")
        return Gtk.MenuButton(icon_name="open-menu-symbolic", popover=popover, tooltip_text=_("Main Menu"), primary=True)

    @staticmethod
    def _build_themes():
        """The colors of the window at the top of the menu, as in Text Editor."""
        box = Gtk.Box(spacing=18, halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=6)
        first = None
        for name, title in (("system", _("Follow System")), ("light", _("Light")), ("dark", _("Dark"))):
            button = Gtk.CheckButton(action_name="app.color-scheme", action_target=GLib.Variant("s", name), tooltip_text=title,
                                     focus_on_click=False, group=first, css_classes=["verso-theme", f"verso-theme-{name}"])
            button.update_property([Gtk.AccessibleProperty.LABEL], [title])
            first = first or button
            box.append(button)
        return box

    def _build_mode_group(self):
        group = compat.ToggleGroup(css_classes=["flat", "round"], valign=Gtk.Align.CENTER)
        for name, icon in (("edit", "document-edit-symbolic"), ("split", "view-dual-symbolic"), ("preview", "view-reveal-symbolic")):
            group.add(compat.Toggle(name=name, icon_name=icon, tooltip=self._mode_tooltip(name)))
        group.connect("notify::active-name", self._on_mode_toggled)
        return group

    @staticmethod
    def _mode_tooltip(name):
        mode = {"edit": _("Edit"), "split": _("Edit and Preview Side by Side"), "preview": _("Preview")}[name]
        key = shortcuts.label("win.toggle-view")
        return _("{mode} ({key} to switch)").format(mode=mode, key=key) if key else mode

    def refresh_key_hints(self):
        """The shortcuts were changed: the tooltips name the new ones."""
        shortcuts.refresh_hints(self)
        for name in ("edit", "split", "preview"):
            self.mode_group.get_toggle_by_name(name).set_tooltip(self._mode_tooltip(name))

    # ---------- actions ----------

    def _install_actions(self):
        def add(name, callback, state=None):
            if state is None:
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", lambda *_: callback())
            else:
                action = Gio.SimpleAction.new_stateful(name, None, GLib.Variant.new_boolean(state))
                action.connect("change-state", lambda a, value: callback(a, value))
            self.add_action(action)
            return action

        add("open", self.choose_file)
        add("new-tab", lambda: self.new_document())
        add("save", lambda: self.save_document(self.current))
        add("save-as", lambda: self.save_document_as(self.current))
        add("close-tab", self._close_current_tab)
        self.reopen_action = add("reopen-tab", self.reopen_tab)
        add("find", lambda: self.current and self.current.show_search(False))
        add("replace", lambda: self.current and self.current.show_search(True))
        add("toggle-view", lambda: self.current and self.current.cycle_mode())
        add("format-json", lambda: self.current and self.current.format_document())
        add("goto-line", lambda: self.current and self.current.show_goto())
        add("print", lambda: self.current and self.current.print_document())
        self.history_action = add("history", self.show_history)
        add("export-pdf", self.export_pdf)
        add("export-html", self.export_html)
        add("bold", lambda: self.current and self.current.wrap_selection("**"))
        add("italic", lambda: self.current and self.current.wrap_selection("*"))
        add("code", lambda: self.current and self.current.wrap_selection("`"))
        add("link", lambda: self.current and self.current.insert_link())
        add("copy-rich", lambda: self.current and self.current.copy_rich_text())
        add("table-of-contents", lambda: self.current and self.current.insert_toc())
        add("zoom-in", lambda: self.get_application().change_zoom(+1))
        add("zoom-out", lambda: self.get_application().change_zoom(-1))
        add("zoom-reset", lambda: self.get_application().change_zoom(0))
        add("next-tab", lambda: self.active_view.select_next_page() or self._wrap_tabs(True))
        add("prev-tab", lambda: self.active_view.select_previous_page() or self._wrap_tabs(False))
        self.spell_action = add("spellcheck", self._on_spellcheck, state=settings.get().get_boolean("spellcheck"))
        self.wrap_action = add("wrap", self._on_wrap, state=settings.get().get_boolean("wrap-lines"))
        self.outline_action = add("outline", self._on_outline, state=settings.get().get_boolean("show-outline"))
        self.folder_action = add("folder", self._on_folder, state=settings.get().get_boolean("show-folder"))
        add("find-in-folder", self.find_in_folder)
        self.focus_action = add("focus-mode", self._on_focus_mode, state=False)
        self.connect("notify::fullscreened", self._on_fullscreened)
        # After the find bar, a list of completions and Vim keybindings had a chance to use Esc, but before
        # the toast overlay, which closes a toast with it: the one that says to press Esc here.
        for widget in (self.folder_split, self):
            escape = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.BUBBLE)
            escape.connect("key-pressed", self._on_escape)
            widget.add_controller(escape)
        self._install_split_actions()
        self._install_palette()
        # Keep the menu checkmarks in sync when the Preferences dialog changes the same settings.
        self._settings_handlers = [
            settings.get().connect("changed::wrap-lines", lambda s, k: self.wrap_action.set_state(GLib.Variant.new_boolean(s.get_boolean(k)))),
            settings.get().connect("changed::spellcheck", lambda s, k: self.spell_action.set_state(GLib.Variant.new_boolean(s.get_boolean(k)))),
            settings.get().connect("changed::show-outline", lambda s, k: self.outline_action.set_state(GLib.Variant.new_boolean(s.get_boolean(k)))),
            settings.get().connect("changed::show-folder", lambda *_: self._on_show_folder_changed()),
            settings.get().connect("changed::folder", lambda *_: self._sync_folder_button()),
        ]
        self._show_folder(steady=False)

    @staticmethod
    def _keep_text_keys(view):
        """Ctrl+Home and Ctrl+End (and with Shift) go to the ends of the text; the tab view would switch and move tabs."""
        keys = Adw.TabViewShortcuts
        view.remove_shortcuts(keys.CONTROL_HOME | keys.CONTROL_END | keys.CONTROL_SHIFT_HOME | keys.CONTROL_SHIFT_END)

    def _wrap_tabs(self, forward):
        n = self.active_view.get_n_pages()
        if n > 1:
            self.active_view.set_selected_page(self.active_view.get_nth_page(0 if forward else n - 1))

    def _on_spellcheck(self, action, value):
        # Global setting: every document applies it (JSON stays without spell checking).
        action.set_state(value)
        settings.get().set_boolean("spellcheck", value.get_boolean())

    def _on_wrap(self, action, value):
        action.set_state(value)
        settings.get().set_boolean("wrap-lines", value.get_boolean())

    def _on_outline_button(self, button):
        self.outline_action.activate(None)
        button.set_active(self.current is not None and self.current.split_view.get_show_sidebar())

    def _on_outline(self, action, value):
        if not value.get_boolean() and self.current and self.current.toggle_narrow_outline():
            return
        action.set_state(value)
        settings.get().set_boolean("show-outline", value.get_boolean())
        if value.get_boolean() and self.current:
            self.current.toggle_narrow_outline()
            self.current.focus_outline()  # F9 also brings keyboard users to the headings
        elif self.current and self.get_focus() is not None and self.get_focus().is_ancestor(self.current.outline):
            self.current.focus_text()  # the focused row is being hidden

    @property
    def focus_mode(self):
        return self.focus_action.get_state().get_boolean()

    def _on_focus_mode(self, action, value):
        """F11: full screen without the header and tabs; the documents hide their bars too."""
        active = value.get_boolean()
        action.set_state(value)
        self.toolbar.set_reveal_top_bars(not active)
        self._sync_pane_bars()
        for doc in self.documents:
            doc.set_focus_mode(active)
        self._show_folder(steady=False)
        if active:
            self.fullscreen()
            key = shortcuts.allow_leaving_focus_mode(self.get_application())
            if not settings.get().get_boolean("vim-mode"):  # where Esc leaves the insert mode
                key = Gtk.accelerator_get_label(Gdk.KEY_Escape, Gdk.ModifierType(0))
            self._focus_toast = Adw.Toast(title=_("Focus mode. Press {key} to leave it.").format(key=key), timeout=3)
            self.toasts.add_toast(self._focus_toast)
        else:
            self._focus_toast.dismiss()
            shortcuts.apply(self.get_application())
            self.unfullscreen()
        if self.current:
            self.current.focus_text()

    def _on_escape(self, _controller, keyval, _code, _state):
        if keyval != Gdk.KEY_Escape or not self.focus_mode:
            return False
        self.focus_action.change_state(GLib.Variant.new_boolean(False))
        return True

    def _on_fullscreened(self, *_):
        # Leaving full screen another way (the window manager, a gesture) leaves focus mode too.
        if not self.is_fullscreen() and self.focus_mode:
            self.focus_action.change_state(GLib.Variant.new_boolean(False))

    def _install_drop_target(self):
        target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        target.connect("drop", lambda _t, value, _x, _y: [self.open_file(f) for f in value.get_files()] or True)
        self.add_controller(target)

    # ---------- documents ----------

    @property
    def current(self):
        page = self.active_view.get_selected_page()
        return page.get_child() if page else None

    @property
    def documents(self):
        return [view.get_nth_page(i).get_child() for view in (self.tab_view, self.split_view) for i in range(view.get_n_pages())]

    def _add_document(self, doc, select=True):
        page = self.active_view.append(doc)  # _on_page_attached connects it to this window
        if select:
            self.active_view.set_selected_page(page)
        self._on_doc_state(doc)
        return doc

    def _on_page_attached(self, _view, page, _position):
        doc = page.get_child()
        app = self.get_application()
        self._doc_handlers[doc] = [
            doc.connect("state-changed", self._on_doc_state),
            doc.connect("state-changed", lambda *_: self.get_application() and self.get_application().schedule_session_save()),
            doc.connect("open-file", lambda _d, f: self.open_file(f)),
        ]
        doc.set_zoom(app.zoom)
        doc.set_focus_mode(self.focus_mode)
        app.schedule_session_save()  # a tab dragged in from another window changes the session too

    def _on_page_detached(self, _view, page, _position):
        doc = page.get_child()
        for handler in self._doc_handlers.pop(doc, []):
            doc.disconnect(handler)

    def restore_draft(self, file, text, draft_id, encoding=None, newline=None, etag=None):
        current = self.current
        doc = current if current is not None and current.is_blank else self._add_document(Document())
        doc.restore_draft(file, text, draft_id, encoding, newline, etag)
        return doc

    def new_document(self):
        doc = self._add_document(Document())
        doc.view.grab_focus()
        return doc

    def open_file(self, file, check=True, background=False):
        """Opens file in a tab (or selects its tab); None when it first asks whether to open binary data
        or a very big file (check=False: no question, e.g. when restoring the session).
        background: a tab that is not shown now; its file is read once the window is on the screen."""
        for doc in self.documents:
            if doc.file is not None and doc.file.equal(file):
                self.select_document(doc)
                return doc
        if check and self._ask_before_opening(file):
            return None
        current = self.current
        if current is not None and current.is_blank:
            doc = current  # an empty, untouched draft is replaced, as in Text Editor
        else:
            doc = self._add_document(Document(), select=not background)
        doc.load(file, start=self.when_drawn if background else None)
        Gtk.RecentManager.get_default().add_item(file.get_uri())
        return doc

    def _ask_before_opening(self, file):
        """Asks before opening binary data or a very big file; True when it asked (the answer opens it)."""
        start = filecheck.read_start(file)
        if start is None:
            return False
        size, head = start
        warning = filecheck.open_warning(size, head)
        if warning is None:
            return False
        name = file.get_basename() or file.get_uri()
        if warning == "binary":
            heading = _("Open Binary File?")
            body = _("“{name}” does not look like text. Editing and saving it can damage it.").format(name=name)
        else:
            heading = _("Open Large File?")
            body = _("“{name}” is {size}. Verso may respond slowly while it is open.").format(name=name, size=GLib.format_size(size))
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("open", _("_Open Anyway"))
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: response == "open" and self.open_file(file, check=False))
        dialog.present(self)
        return True

    def choose_file(self):
        dialog = Gtk.FileDialog(title=_("Open File"))
        filters = Gio.ListStore.new(Gtk.FileFilter)
        text_filter = Gtk.FileFilter(name=_("Text Files"))
        text_filter.add_mime_type("text/*")
        text_filter.add_mime_type("application/json")
        for pattern in TEXT_FILTER_SUFFIXES:
            text_filter.add_pattern(pattern)
        all_filter = Gtk.FileFilter(name=_("All Files"))
        all_filter.add_pattern("*")
        filters.append(text_filter)
        filters.append(all_filter)
        dialog.set_filters(filters)
        if self.current and self.current.file and self.current.file.get_parent():
            dialog.set_initial_folder(self.current.file.get_parent())

        def done(d, result):
            try:
                files = d.open_multiple_finish(result)
            except GLib.Error:
                return
            for i in range(files.get_n_items()):
                self.open_file(files.get_item(i))

        dialog.open_multiple(self, None, done)

    def export_pdf(self):
        doc = self.current
        if doc is None:
            return
        dialog = Gtk.FileDialog(title=_("Export as PDF"))
        dialog.set_initial_name(doc.title.rsplit(".", 1)[0] + ".pdf")
        if doc.file and doc.file.get_parent():
            dialog.set_initial_folder(doc.file.get_parent())

        def done(d, result):
            try:
                target = d.save_finish(result)
            except GLib.Error:
                return
            doc.print_document(
                export_file=target,
                # ok is None when the print dialog took over (no direct PDF printer available).
                on_done=lambda ok: ok is not None
                and self.toast(_("Saved as {name}").format(name=target.get_basename()) if ok else _("Could not export the PDF")),
            )

        dialog.save(self, None, done)

    def export_html(self):
        doc = self.current
        if doc is None or doc.kind != "markdown":
            return
        dialog = Gtk.FileDialog(title=_("Export as HTML"))
        dialog.set_initial_name(doc.title.rsplit(".", 1)[0] + ".html")
        if doc.file and doc.file.get_parent():
            # The same folder keeps relative images and links working.
            dialog.set_initial_folder(doc.file.get_parent())

        def done(d, result):
            try:
                target = d.save_finish(result)
            except GLib.Error:
                return
            doc.export_html(target, lambda ok: self.toast(
                _("Saved as {name}").format(name=target.get_basename()) if ok else _("Could not export the HTML file")))

        dialog.save(self, None, done)

    def save_document(self, doc, callback=None):
        if doc is None:
            return
        if doc.file is None:
            self.save_document_as(doc, callback)
        else:
            doc.save(callback=callback)

    def save_document_as(self, doc, callback=None):
        if doc is None:
            return
        dialog = Gtk.FileDialog(title=_("Save As"))
        dialog.set_initial_name(doc.file.get_basename() if doc.file else _("New Document") + ".md")
        if doc.file and doc.file.get_parent():
            dialog.set_initial_folder(doc.file.get_parent())
        elif settings.get().get_boolean("show-folder") and os.path.isdir(settings.get().get_string("folder")):
            dialog.set_initial_folder(Gio.File.new_for_path(settings.get().get_string("folder")))

        def done(d, result):
            try:
                file = d.save_finish(result)
            except GLib.Error:
                if callback:
                    callback(False)
                return
            doc.save(file, callback)

        dialog.save(self, None, done)

    # ---------- closing ----------

    def _close_current_tab(self):
        page = self.active_view.get_selected_page()
        if page:
            self.active_view.close_page(page)

    def _on_close_page(self, view, page):
        doc = page.get_child()

        def finish(ok):
            if ok:
                self._remember_closed(doc)
                doc.discard_draft()  # closing the tab on purpose: its unsaved text is gone
                doc.shutdown()
            self._quiet_select = True  # the neighbour tab it selects does not take the focus from the other pane
            view.close_page_finish(page, ok)
            self._quiet_select = False
            if ok and self.get_application() is not None:
                self.get_application().schedule_session_save()

        if not doc.modified:
            finish(True)
        else:
            self._confirm_save(doc, finish)
        return True

    def _remember_closed(self, doc):
        app = self.get_application()
        if app is not None and doc.file is not None:
            app.closed_tabs.append((doc.file, doc.place))
            del app.closed_tabs[:-20]

    def reopen_tab(self):
        """Ctrl+Shift+T: the file of the tab closed last, at the place where the cursor was."""
        closed = self.get_application().closed_tabs
        while closed:
            file, place = closed.pop()
            if any(doc.file is not None and doc.file.equal(file) for doc in self.documents) or not file.query_exists(None):
                continue  # open again already, or deleted
            self.open_file(file, check=False).open_at = place  # opened before: no question about its size again
            return
        self.toast(_("No closed tab to reopen"))

    def _on_pages_changed(self, *_):
        if self.split_active:
            self._schedule_pane_check()  # a tab dragged between the panes is in neither for a moment
            return
        if self._moving:
            return
        if self.tab_view.get_n_pages() == 0 and not self._closing:
            self.close()

    def _on_close_request(self, *_):
        if self._closing:
            return False
        pending = [d for d in self.documents if d.modified]
        # Like GNOME Text Editor: with session restore, closing the last window (or quitting) keeps
        # unsaved documents as drafts and brings them back next time, so there is nothing to ask.
        if pending and settings.get().get_boolean("restore-session") and (self._quitting or self._is_last_window()):
            if not self._quitting:  # Ctrl+Q has already written the drafts of every window
                for doc in pending:
                    doc.flush_draft()
            pending = []
        if not pending:
            self._finish_close()
            return False

        def step(ok):
            if not ok:
                return
            if pending:
                doc = pending.pop(0)
                self.select_document(doc)
                self._confirm_save(doc, lambda ok, doc=doc: (ok and doc.discard_draft(), step(ok)))
            else:
                self._finish_close()
                self.close()

        step(True)
        return True

    def close_for_quit(self):
        """Ctrl+Q with session restore: the application has already saved the session and the drafts
        of every window, so this window closes without asking and without writing the session again
        (it would leave out the windows closed before it)."""
        self._quitting = True
        self.close()

    def _finish_close(self):
        """Everything that must happen exactly once before the window goes away."""
        self._closing = True
        self._save_state()
        for handler in self._settings_handlers:
            settings.get().disconnect(handler)
        self._settings_handlers = []
        if self.folder_panel is not None:
            self.folder_panel.shutdown()
        for doc in self.documents:
            doc.shutdown()

    def _save_state(self):
        prefs = settings.get()
        prefs.set_boolean("window-maximized", self.is_maximized())
        if not self.is_maximized():
            width, height = self.get_default_size()
            prefs.set_int("window-width", width)
            prefs.set_int("window-height", height)
        app = self.get_application()
        if app is not None and self._is_last_window() and not self._quitting:
            app.save_session_now(closing=self)

    def is_closing(self):
        return self._closing

    def _is_last_window(self):
        app = self.get_application()
        return app is None or not [w for w in app.get_windows() if w is not self and isinstance(w, Window)]

    def _confirm_save(self, doc, callback):
        """Asks whether to save the changes; callback(True) when the document may be closed."""
        dialog = Adw.AlertDialog(
            heading=_("Save Changes?"),
            body=_("Unsaved changes to “{title}” will be lost if you don’t save them.").format(title=doc.title),
        )
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("discard", _("_Discard"))
        dialog.add_response("save", _("_Save"))
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response):
            if response == "save":
                self.save_document(doc, callback)
            else:
                callback(response == "discard")

        dialog.connect("response", on_response)
        dialog.present(self)

    # ---------- state ----------

    def _on_page_selected(self, view, *_):
        if view is not self.active_view:
            # A tab chosen in the other pane (a click on its tab bar) makes that pane the active one.
            if self.split_active and not self._quiet_select and view.get_selected_page() is not None:
                self._set_active_view(view, focus=True)
            return
        doc = self.current
        if doc is None:
            return
        self._on_doc_state(doc)

    def _on_doc_state(self, doc):
        view = self.view_of(doc)
        page = view.get_page(doc) if view is not None else None
        if page is None:
            return
        title = ("• " if doc.modified else "") + doc.title
        page.set_title(title)
        page.set_tooltip(render.readable(doc.file.get_path()) if doc.file and doc.file.get_path() else doc.title)
        page.set_icon(Gio.ThemedIcon.new("text-x-generic-symbolic"))
        if doc is not self.current:
            return
        self.window_title.set_title(title)
        self.window_title.set_subtitle(doc.subtitle)
        self.set_title(f"{doc.title} – Verso")
        self.mode_group.set_visible(doc.kind is not None)
        self.outline_button.set_visible(doc.kind == "markdown")
        self.outline_button.set_active(doc.split_view.get_show_sidebar())
        self._syncing_mode = True
        self.mode_group.set_active_name(doc.mode)
        self._syncing_mode = False
        # Formatting goes through strict JSON and would drop the comments of JSONC files.
        jsonc = doc.file is not None and render.json_allows_comments(doc.file.get_basename())
        self.lookup_action("format-json").set_enabled((doc.kind == "json" and not jsonc) or doc.kind == "markdown")
        self.history_action.set_enabled(doc.file is not None and doc.file.get_path() is not None)
        self._show_in_folder(doc)
        self.lookup_action("export-html").set_enabled(doc.kind == "markdown")
        self.lookup_action("copy-rich").set_enabled(doc.kind == "markdown")
        self.lookup_action("table-of-contents").set_enabled(doc.kind == "markdown")

    def _on_mode_toggled(self, group, _pspec):
        if getattr(self, "_syncing_mode", False):
            return
        doc = self.current
        name = group.get_active_name()
        if doc is not None and name and name != doc.mode:
            doc.set_mode(name)

    def toast(self, message):
        self.toasts.add_toast(Adw.Toast(title=message, timeout=3))

    def toast_zoom(self, message):
        """One toast that follows the zoom, not a queue of them while the wheel turns."""
        if self._zoom_toast is None:
            self._zoom_toast = Adw.Toast(timeout=2)
            self._zoom_toast.connect("dismissed", lambda *_: setattr(self, "_zoom_toast", None))
        self._zoom_toast.set_title(message)
        self.toasts.add_toast(self._zoom_toast)  # shown already: starts its time again

    def _on_zoom_scroll(self, controller, _dx, dy):
        """Ctrl and the mouse wheel. A touchpad sends small parts of a step, so they are added up."""
        if not controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            self._zoom_part = 0.0
            return False
        if controller.get_unit() == Gdk.ScrollUnit.SURFACE:
            dy /= 40  # pixels
        self._zoom_part += dy
        if abs(self._zoom_part) >= 1:
            self.get_application().change_zoom(-1 if self._zoom_part > 0 else 1)
            self._zoom_part = 0.0
        return True

    # ---------- file history ----------

    def show_history(self):
        doc = self.current
        if doc is not None and doc.file is not None:
            from .historydialog import HistoryDialog

            HistoryDialog(doc).present(self)

    # ---------- folder panel ----------

    def _build_folder_split(self, content):
        self.folder_panel = None  # made when it is first shown
        self.folder_steady = Steady(content)
        self.folder_split = Adw.OverlaySplitView(content=self.folder_steady, show_sidebar=False, enable_show_gesture=False, min_sidebar_width=200,
                                                 max_sidebar_width=300, sidebar_width_fraction=0.2)
        self.folder_split.connect("notify::collapsed", lambda *_: self._show_folder(steady=False))
        self.folder_split.connect("notify::show-sidebar", lambda *_: self._sync_folder_button())
        return self.folder_split

    def _make_folder_panel(self):
        if self.folder_panel is None:
            from .folderpanel import FolderPanel

            self.folder_panel = FolderPanel(self._open_from_folder, self.choose_folder, self.new_document, self._leave_folder)
            self.folder_split.set_sidebar(self.folder_panel)
            if self.current is not None:
                self._show_in_folder(self.current)
        return self.folder_panel

    def _leave_folder(self):
        if self.folder_split.get_collapsed():
            self.folder_split.set_show_sidebar(False)
        return self.current is not None and self.current.focus_text()

    def _on_folder_button(self, _button):
        self.folder_action.activate(None)
        self._sync_folder_button()

    def _sync_folder_button(self):
        self.folder_button.set_active(self.folder_split.get_show_sidebar())
        self.folder_button.set_visible(bool(settings.get().get_string("folder")) or self.folder_split.get_show_sidebar())

    def _on_folder(self, action, value):
        shown = value.get_boolean()
        if not shown and self.folder_split.get_collapsed() and not self.folder_split.get_show_sidebar():
            shown = True  # turned on, but closed in a narrow window: open it
        action.set_state(GLib.Variant.new_boolean(shown))
        settings.get().set_boolean("show-folder", shown)
        self._show_folder()
        if self.folder_split.get_collapsed():
            if shown:
                self._make_folder_panel()
            self.folder_split.set_show_sidebar(shown and not self.focus_mode)
        if not shown and self.current is not None and self.folder_panel is not None and (
                self.get_focus() is not None and self.get_focus().is_ancestor(self.folder_panel)):
            self.current.focus_text()

    def _on_show_folder_changed(self):
        self.folder_action.set_state(GLib.Variant.new_boolean(settings.get().get_boolean("show-folder")))
        self._show_folder()

    def _show_folder(self, steady=True):
        """Shows or hides the panel as the settings say; over the text of a narrow window only when asked for."""
        split = self.folder_split
        shown = settings.get().get_boolean("show-folder") and not self.focus_mode and not split.get_collapsed()
        if shown:
            self._make_folder_panel()
        if self.folder_steady.waiting:
            if shown != split.get_show_sidebar():
                return  # it is on its way there
            self.folder_steady.settle()
        if steady and shown != split.get_show_sidebar() and not split.get_collapsed():
            panes = [self.panes]
            for doc in (self.current, self.other_current):
                if doc is not None:
                    panes += ([doc.outline] if doc.split_view.get_show_sidebar() else []) + doc.text_panes()
            self.folder_steady.slide(lambda: content_width(split, shown), lambda: split.set_show_sidebar(shown), panes, self._measure_pane)
        else:
            split.set_show_sidebar(shown)
        self._sync_folder_button()

    def _measure_pane(self, pane, width, done):
        for doc in (self.current, self.other_current):
            if doc is not None and pane in (doc.editor_box, doc.preview_box):
                doc.measure_text(pane, width, done)
                return
        # Bars go with the edge that does not move: most of what is in them is there.
        done(pane.get_width() if pane is self.panes else 0)

    def _show_in_folder(self, doc):
        path = doc.file.get_path() if doc.file is not None else None
        path = Path(path) if path else None
        if self.folder_panel is not None and self.folder_panel.current != path:
            self.folder_panel.show_current(path)

    def _open_from_folder(self, path, match):
        if self.folder_split.get_collapsed():
            self.folder_split.set_show_sidebar(False)  # it covers the text
        doc = self.open_file(Gio.File.new_for_path(str(path)))
        if doc is not None and match is not None:
            doc.show_match(match)

    def find_in_folder(self):
        if not self.folder_split.get_show_sidebar():
            self.folder_steady.settle()
            self.folder_action.change_state(GLib.Variant.new_boolean(True))
            self.folder_steady.settle()  # the entry can take the focus only once it is shown
        self._make_folder_panel().focus_search()

    def choose_folder(self):
        dialog = Gtk.FileDialog(title=_("Choose Folder"))
        chosen = settings.get().get_string("folder")
        if chosen:
            dialog.set_initial_folder(Gio.File.new_for_path(chosen))

        def done(d, result):
            try:
                target = d.select_folder_finish(result)
            except GLib.Error:
                return
            if target.get_path():
                settings.get().set_string("folder", target.get_path())

        dialog.select_folder(self, None, done)

    # ---------- recent files ----------

    def _fill_recent(self):
        self.recent_list.remove_all()
        self.recent_search.set_text("")
        for path in self.recent_paths():
            row = Adw.ActionRow(title=GLib.markup_escape_text(path.name), activatable=True)
            row.set_subtitle(GLib.markup_escape_text(render.shorten_home(str(path.parent))))
            row.uri = path.as_uri()
            row.search_text = str(path).lower()
            self.recent_list.append(row)
        GLib.idle_add(lambda: self.recent_search.grab_focus() and False)

    def _filter_recent(self, row):
        query = self.recent_search.get_text().strip().lower()
        return not query or query in row.search_text

    def _activate_first_recent(self):
        # The placeholder label is among the list's children too: take only the file rows.
        row = next((r for r in self._rows() if hasattr(r, "uri") and self._filter_recent(r)), None)
        if row:
            self._on_recent_activated(self.recent_list, row)

    def _rows(self):
        child = self.recent_list.get_first_child()
        while child:
            yield child
            child = child.get_next_sibling()

    def _on_recent_activated(self, _list, row):
        self.open_popover.popdown()
        self.open_file(Gio.File.new_for_uri(row.uri))

    @staticmethod
    def recent_paths(limit=50):
        """Recently used local text files that still exist, newest first."""
        items = [i for i in Gtk.RecentManager.get_default().get_items() if i.get_uri().startswith("file://") and i.exists()]
        items.sort(key=lambda i: i.get_modified().to_unix(), reverse=True)
        paths = []
        for item in items:
            path = Path(GLib.filename_from_uri(item.get_uri())[0])
            mime = item.get_mime_type() or ""
            if mime.startswith("text/") or mime == "application/json" or render.kind_of(path.name):
                paths.append(path)
                if len(paths) >= limit:
                    break
        return paths

    # ---------- command palette ----------

    def _install_palette(self):
        self.palette = None  # made on first use
        action = Gio.SimpleAction.new("command-palette", None)
        action.connect("activate", lambda *_: self.show_palette())
        self.add_action(action)
        # Bound to the setting: the palette and the preferences switch stay in step by themselves.
        self.add_action(settings.get().create_action("vim-mode"))

    def show_palette(self):
        if self.palette is None:
            from .palette import Palette

            self.palette = Palette(self)
            self.palette.set_parent(self.toolbar)
            # The toolbar does not know about the popover: unparent it before the toolbar is finalized.
            self.toolbar.connect("destroy", lambda *_: self.palette.unparent())
        # Not inside the key event of Ctrl+Shift+P: a popover popped up there stays unmapped (no focus, no keys).
        GLib.idle_add(lambda: self.palette.open() and False)

    # ---------- split view ----------

    def _build_panes(self):
        """Two tab panes side by side; the second one stays hidden until the split view is turned on."""
        self.split_view = Adw.TabView(vexpand=True)
        self._keep_text_keys(self.split_view)
        self.split_view.connect("notify::selected-page", self._on_page_selected)
        self.split_view.connect("close-page", self._on_close_page)
        self.split_view.connect("notify::n-pages", self._on_pages_changed)
        # Documents moved into this pane keep their signals to the window (see _on_page_attached).
        self.split_view.connect("page-attached", self._on_page_attached)
        self.split_view.connect("page-detached", self._on_page_detached)
        self.split_bar = Adw.TabBar(view=self.split_view, autohide=False)
        self.tab_view.set_vexpand(True)
        self.active_view = self.tab_view  # the pane with keyboard focus: window.current comes from it
        self._moving = False  # set_split moves pages: an empty first pane in between must not close the window
        self._quiet_select = False  # pages selected by our own moves and closes do not switch the active pane
        self._pane_check = 0
        self._menu_page = None  # the tab whose context menu is open
        self._focus_on_map = None
        self.connect("map", self._on_map_focus)
        self.left_pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.left_pane.append(self.tab_view)
        self.right_pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.right_pane.append(self.split_bar)
        self.right_pane.append(self.split_view)
        menu = Gio.Menu()
        menu.append(_("Move to Other Pane"), "win.move-to-other-pane")
        for view, pane in ((self.tab_view, self.left_pane), (self.split_view, self.right_pane)):
            focus = Gtk.EventControllerFocus()
            focus.connect("enter", lambda _c, view=view: self._set_active_view(view))
            pane.add_controller(focus)
            view.set_menu_model(menu)
            view.connect("setup-menu", self._on_setup_menu)
        self.panes = Gtk.Paned(start_child=self.left_pane, end_child=self.right_pane,
                               shrink_start_child=False, shrink_end_child=False)
        return self.panes

    def _install_split_actions(self):
        self.split_action = Gio.SimpleAction.new_stateful("split-view", None, GLib.Variant.new_boolean(False))
        self.split_action.connect("change-state", lambda _a, value: self._on_split_toggled(value.get_boolean()))
        move = Gio.SimpleAction.new("move-to-other-pane", None)
        move.connect("activate", lambda *_: self._move_menu_page())
        self.focus_pane_action = Gio.SimpleAction.new("focus-other-pane", None)
        self.focus_pane_action.set_enabled(False)
        self.focus_pane_action.connect("activate", lambda *_: self.focus_other_pane())
        for action in (self.split_action, move, self.focus_pane_action):
            self.add_action(action)

    @property
    def split_active(self):
        return self.right_pane.get_visible()

    @property
    def other_view(self):
        return self.split_view if self.active_view is self.tab_view else self.tab_view

    def view_of(self, doc):
        """The pane (tab view) holding doc, or None (the document is elsewhere or closed)."""
        view = doc.get_ancestor(Adw.TabView)
        return view if view is self.tab_view or view is self.split_view else None

    def pane_of(self, doc):
        """0 for the first pane, 1 for the second one (for the session)."""
        return 1 if self.view_of(doc) is self.split_view else 0

    @property
    def other_current(self):
        """The document shown in the pane without focus, None without the split view."""
        page = self.other_view.get_selected_page() if self.split_active else None
        return page.get_child() if page else None

    def select_document(self, doc):
        """Shows doc in its pane and makes that pane the active one, with the keyboard focus."""
        view = self.view_of(doc)
        if view is not None:
            view.set_selected_page(view.get_page(doc))
            self._set_active_view(view)
            focus = self.get_focus()
            if not self.split_active or (focus is not None and focus.is_ancestor(view)):
                return
            if self.get_mapped():
                doc.focus_text()
            else:  # session restore: the window is not shown yet, so the focus cannot move there
                self._focus_on_map = doc

    def _on_map_focus(self, *_):
        doc, self._focus_on_map = self._focus_on_map, None
        if doc is not None:
            # After GTK has put the focus on its first choice, which may be in the other pane.
            GLib.idle_add(lambda: self.view_of(doc) is not None and self.select_document(doc) and False)

    def _set_active_view(self, view, focus=False):
        if view is self.active_view:
            return
        self.active_view = view
        doc = self.current
        if doc is None:
            return
        self._on_doc_state(doc)
        if focus and not (self.get_focus() is not None and self.get_focus().is_ancestor(view)):
            doc.focus_text()

    def _on_split_toggled(self, on):
        if not on:
            self.set_split(False)
        elif self.current is not None:
            self.move_to_other_pane(self.current)
        else:
            self.set_split(True)

    def set_split(self, on):
        """Shows or hides the second pane; hiding it moves its documents to the first pane."""
        if on != self.split_active:
            self._moving = self._quiet_select = True
            try:
                if on:
                    self.toolbar.remove(self.tab_bar)
                    self.left_pane.prepend(self.tab_bar)
                    self.tab_bar.set_autohide(False)  # each pane shows its tabs, even a single one
                    self.right_pane.set_visible(True)
                    self._center_split()
                else:
                    keep = self.current or self.other_current  # the document being edited stays in front
                    self.right_pane.set_visible(False)
                    self._set_active_view(self.tab_view)
                    while self.split_view.get_n_pages():
                        self.split_view.transfer_page(self.split_view.get_nth_page(0), self.tab_view, self.tab_view.get_n_pages())
                    if keep is not None:
                        self.select_document(keep)
                        keep.focus_text()  # its pane is gone: keep typing in it
                    self.left_pane.remove(self.tab_bar)
                    self.toolbar.add_top_bar(self.tab_bar)
                    self.tab_bar.set_autohide(True)
            finally:
                self._moving = self._quiet_select = False
            self._sync_pane_bars()
        self.split_action.set_state(GLib.Variant.new_boolean(self.split_active))
        self.focus_pane_action.set_enabled(self.split_active)
        if self.get_application() is not None:
            self.get_application().schedule_session_save()

    def _center_split(self):
        """Puts the divider in the middle, once the panes have their width (not yet during session restore)."""
        if self.panes.get_width() > 0:
            self.panes.set_position(self.panes.get_width() // 2)
            return

        def tick(paned, _clock):
            if paned.get_width() <= 0:
                return GLib.SOURCE_CONTINUE
            paned.set_position(paned.get_width() // 2)
            return GLib.SOURCE_REMOVE

        self.panes.add_tick_callback(tick)

    def _sync_pane_bars(self):
        """In focus mode the tab bars inside the panes hide with the header bar."""
        for bar in (self.tab_bar, self.split_bar):
            bar.set_visible(not (self.split_active and self.focus_mode))

    def move_to_other_pane(self, doc):
        """Moves doc to the other pane, turning the split view on; a lone document gets a new empty one beside it."""
        source = self.view_of(doc)
        if source is None:
            return
        if not self.split_active:
            self.set_split(True)
            if self.tab_view.get_n_pages() == 1:
                self._set_active_view(self.split_view)
                self.new_document()
                return
        target = self.split_view if source is self.tab_view else self.tab_view
        self.move_document(doc, target)
        self.select_document(doc)
        doc.focus_text()

    def move_document(self, doc, target):
        source = self.view_of(doc)
        if source is None or source is target:
            return
        self._quiet_select = True
        try:
            source.transfer_page(source.get_page(doc), target, target.get_n_pages())
        finally:
            self._quiet_select = False
        self._schedule_pane_check()
        if self.get_application() is not None:
            self.get_application().schedule_session_save()

    def restore_split(self, docs):
        """Session restore: shows docs in the second pane."""
        self.set_split(True)
        for doc in docs:
            self.move_document(doc, self.split_view)

    def focus_other_pane(self):
        if self.split_active and self.other_view.get_n_pages():
            self._set_active_view(self.other_view, focus=True)

    def _on_setup_menu(self, _view, page):
        if page is not None:
            self._menu_page = page
        else:  # the menu closes before its item runs: forget the tab a moment later
            GLib.idle_add(lambda: setattr(self, "_menu_page", None) or False)

    def _move_menu_page(self):
        page, self._menu_page = self._menu_page, None
        doc = page.get_child() if page is not None else self.current
        if doc is not None:
            self.move_to_other_pane(doc)

    def _schedule_pane_check(self):
        if not self._pane_check:
            self._pane_check = GLib.idle_add(self._check_panes)

    def _check_panes(self):
        """An empty pane closes the split view; no documents at all close the window."""
        self._pane_check = 0
        if self._closing or not self.split_active:
            return GLib.SOURCE_REMOVE
        if not self.tab_view.get_n_pages() or not self.split_view.get_n_pages():
            empty = not self.documents
            self.set_split(False)
            if empty:
                self.close()
        return GLib.SOURCE_REMOVE
