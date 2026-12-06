"""One tab: the GtkSourceView editor, the WebKit preview, the find bar and the file it edits."""

import gettext
import json
import math
import os
import re
import threading
from functools import partial
from gettext import gettext as _
from gettext import ngettext

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GtkSource", "5")
gi.require_version("WebKit", "6.0")
gi.require_version("Spelling", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, GtkSource, Pango, Spelling, WebKit  # noqa: E402

from . import completion, editorconfig, focus, fonts, html2md, md, mdedit, render, session, settings, spellcheck  # noqa: E402
from . import links, tables, worker  # noqa: E402
from .outline import Outline  # noqa: E402
from .preferences import resolve_scheme  # noqa: E402
from .statusbar import COMMON_ENCODINGS, StatusBar, markdown_prose  # noqa: E402

PREVIEW_DELAY_MS = 250
OUTLINE_DELAY_MS = 300
AUTOSAVE_DELAY_MS = 1500
DELETE_CHECK_MS = 500  # a file reported deleted is looked for again after this (some saves replace it)
DIM_DELAY_MS = 40  # the dimmed text follows the cursor and the scrolling this much later
TYPEWRITER_MS = 120  # length of the typewriter scroll animation
DIM_ALPHA = 0.3  # opacity of the text outside the current sentence or paragraph
PREVIEW_FIND_MAX = 1000  # matches WebKit counts in the preview; more show as "1000+"
COMPLETION_WAIT_US = 500_000  # Ctrl+Space: time the list has to appear before a key ends the request

# Windows code pages first: they are supersets of the ISO ones for printable text, and files from
# Windows are far more common. GtkSourceView's own order makes cp1250 Polish text look broken.
_WINDOWS_FIRST = {"ISO-8859-1": "WINDOWS-1252", "ISO-8859-15": "WINDOWS-1252", "ISO-8859-2": "WINDOWS-1250",
                  "ISO-8859-5": "WINDOWS-1251", "ISO-8859-7": "WINDOWS-1253", "ISO-8859-9": "WINDOWS-1254"}


_EPHEMERAL = None


def _preview_update(kind, text, name, folder=None):
    """(math or diagrams?, the page's update call, Markdown headings or None) for this text; pure,
    so big texts render on the worker."""
    payload = render.preview_payload(kind, text, name, folder)
    features = any((payload.get("features") or {}).values())
    return features, f"window.verso.update({worker.dumps(payload)})", payload.get("toc")


def _preview_session():
    """One shared ephemeral WebKit session: previews never store cookies, caches or site data on disk."""
    global _EPHEMERAL
    if _EPHEMERAL is None:
        # The previews use the default context; it starts no web process before the first preview.
        fonts.share_with_web_process(WebKit.WebContext.get_default())
        _EPHEMERAL = WebKit.NetworkSession.new_ephemeral()
    return _EPHEMERAL



def candidate_encodings():
    result, seen = [GtkSource.Encoding.get_utf8()], {"UTF-8"}
    for encoding in GtkSource.Encoding.get_default_candidates():
        charsets = [_WINDOWS_FIRST.get(encoding.get_charset()), encoding.get_charset()]
        for charset in charsets:
            if charset and charset not in seen:
                candidate = GtkSource.Encoding.get_from_charset(charset)
                if candidate is not None:
                    result.append(candidate)
                    seen.add(charset)
    return result


# Where GtkTextBuffer ends a line (pango_find_paragraph_boundary): LF, CR, CR LF and U+2029.
_LINE_BREAK = re.compile("\r\n|[\n\r\u2029]")


def buffer_lines(buffer):
    """The buffer's lines without their line breaks, numbered as the buffer numbers them
    (str.split("\\n") would miss a lone CR or a paragraph separator and shift every later line)."""
    return _LINE_BREAK.split(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True))


def _rgba(spec):
    color = Gdk.RGBA()
    color.parse(spec)
    return color


class Document(Gtk.Box):
    __gsignals__ = {
        # The title, path, modified state or view mode changed.
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # A link in the preview to another file with a preview (.md, .json…): open it in a new tab.
        "open-file": (GObject.SignalFlags.RUN_FIRST, None, (Gio.File,)),
    }

    _untitled_counter = 0

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        Document._untitled_counter += 1
        self.untitled_number = Document._untitled_counter
        self.file = None
        self.kind = None
        self.mode = "edit"
        self._etag = None
        self._monitor = None
        self._preview_ready = False
        self._html_shown = False
        self._html_serial = 0
        self._html_scroll = 0
        self._async_features = False  # last Markdown preview had math or diagrams
        self._preview_timer = 0
        self._loading = False
        self._incomplete = False  # a reload failed partway: the buffer holds only part of the file
        self._lossy = False  # some bytes did not fit the encoding and were replaced: read-only until reopened
        self._load_cancellable = None
        self._next_load = None  # (file, encoding) asked for while another load was running
        self._load_language = None  # the buffer's language, taken away while a load runs
        self._loads = 0  # loads started so far: a clipboard answer can tell the text was reloaded meanwhile
        self._closed = False  # set by shutdown(); late async callbacks must leave the tab alone
        self._change_serial = 0  # grows with every buffer change; detects typing during a save
        self.source_file = GtkSource.File()
        self._save_encoding = None  # set when the user picks another encoding for saving
        self._save_newline = None
        self._indent_override = None  # (insert_spaces, width) chosen in the status bar for this document
        self._editorconfig = (None, None)  # (insert_spaces, width) from the project's .editorconfig
        self.draft_id = None  # set while unsaved text is kept in the drafts folder
        self._autosave_timer = 0
        self._saving = False
        self._outline_timer = 0
        # Big texts render and parse on the worker thread; only the newest result is shown.
        self._preview_work = worker.Latest(self._on_preview_result)
        self._outline_work = worker.Latest(self._show_outline)
        self._preview_line = 0.0  # top line of the preview, as reported by the page
        self._zoom = 1.0
        self._focus_mode = False
        self._focus_handler = 0
        self._focus_layout = None  # (width, character width) the margins were computed for
        self.word_goal = 0  # words the writer aims for in this document; 0: none (kept in the session)
        self._search_surface = "buffer"  # where the find bar searches: "buffer" or "preview"
        self._preview_matches = 0  # matches of the find bar's text in the preview (WebKit find)
        self._preview_match = 0  # which of them is selected, 1-based; 0 = none
        self._preview_search_stale = False  # searched before the page had content: search again after update
        self._page_search_pending = None  # query for the data page's own search box, once the page is ready

        self._build_banner()
        self._build_search()
        self._build_editor()
        # The WebView (and its web process, tens of MB) is made only once the preview is shown:
        # tabs in the background and plain text files never start one.
        self.webview = None
        self.preview_box = Gtk.Box(hexpand=True, vexpand=True, visible=False)
        self._pending = set()  # keys of prints waiting for the preview
        self.connect("map", self._on_map)

        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, vexpand=True, hexpand=True)
        self.paned.set_start_child(self.editor_box)
        self.paned.set_end_child(self.preview_box)
        self.paned.set_resize_start_child(True)
        self.paned.set_resize_end_child(True)
        self.paned.set_shrink_start_child(False)
        self.paned.set_shrink_end_child(False)
        self.outline = Outline()
        self.outline.connect("heading-activated", lambda _o, line: self.go_to_heading(line))
        outline_keys = Gtk.EventControllerKey()
        outline_keys.connect("key-pressed", lambda _c, keyval, _code, _state: keyval == Gdk.KEY_Escape and self.focus_text())
        self.outline.add_controller(outline_keys)
        self.split_view = Adw.OverlaySplitView(
            sidebar=self.outline, content=self.paned, show_sidebar=False, min_sidebar_width=180, max_sidebar_width=280
        )
        self.append(self.split_view)
        self.statusbar = StatusBar(self)
        self.append(self.statusbar)
        self._vim = None  # (key controller, Vim input method, status labels, lock controller) while Vim keybindings are on
        self._apply_vim()
        self.editor_overlay.add_overlay(self.statusbar.goal_badge)

        style = Adw.StyleManager.get_default()
        self._style_handler = style.connect("notify::dark", lambda *_: self._apply_theme())
        self._settings_handler = settings.get().connect("changed", self._on_setting_changed)
        self._apply_editor_settings()
        self._apply_theme()
        self.set_mode("edit")

    # ---------- construction ----------

    def _build_banner(self):
        self.banner = Adw.Banner()
        self._banner_action = None
        self.banner.connect("button-clicked", lambda *_: self._banner_action and self._banner_action())
        self.append(self.banner)

    def _show_banner(self, title, button_label=None, action=None):
        """The banner above the text: a problem with the file, and the button that solves it, if any."""
        self._banner_action = action
        self.banner.set_title(title)
        self.banner.set_button_label(button_label)
        self.banner.set_revealed(True)

    def _build_editor(self):
        self.buffer = GtkSource.Buffer()
        self.buffer.set_highlight_matching_brackets(True)
        self.view = GtkSource.View(buffer=self.buffer)
        self.view.set_smart_backspace(True)
        self.view.set_top_margin(10)
        self.view.set_bottom_margin(120)
        self.view.set_left_margin(6)
        self.view.set_right_margin(12)
        self.view.add_css_class("verso-source")

        self.source_scroller = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        self.source_scroller.set_child(self.view)
        self.source_scroller.get_vadjustment().connect("value-changed", self._on_editor_scroll)
        self._scroll_lock_until = 0  # monotonic µs; ignore scroll echoes from the other side until then
        # The overview map is created only when enabled: an existing but hidden GtkSource.Map
        # clears the editor's selection shortly after it is made (breaks find next/previous).
        self.map = None
        self.editor_box = Gtk.Box(hexpand=True, vexpand=True)
        self.editor_overlay = Gtk.Overlay(child=self.source_scroller, hexpand=True, vexpand=True)
        self.editor_box.append(self.editor_overlay)

        # Capture phase: the view's input method would otherwise take "(" and Enter before this sees them.
        pairs = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        pairs.connect("key-pressed", self._on_editor_key)
        self._preedit = ""  # text an input method is still composing: its keys (Enter picks a candidate) are its own
        self.view.connect("preedit-changed", lambda _view, text: setattr(self, "_preedit", text))
        self.view.add_controller(pairs)
        self.view.connect("paste-clipboard", self._on_paste)
        self._install_clipboard_extras()
        self._build_completion()
        self._build_tables()

        self.buffer.connect("modified-changed", self._on_modified_changed)
        self.buffer.connect("changed", self._on_buffer_changed)

        # Spell checking as in Text Editor (libspelling, system dictionaries). Loading the dictionaries
        # blocks for a quarter of a second, so the adapter is made once the tab is shown and its
        # preview, if any, has loaded (see _schedule_spelling).
        self.spelling = None
        self._spelling_idle = 0
        self._spelling_delay = 0
        self._spell_user = None  # dictionary chosen for this document (status bar, context menu, session)
        self._spell_hint = None  # language from the front matter or detected in the text ('pl', 'en-GB')
        self._spell_hint_front = False  # the hint came from the front matter

        self.search_settings = GtkSource.SearchSettings(wrap_around=True)
        self.search_context = GtkSource.SearchContext(buffer=self.buffer, settings=self.search_settings)
        self.search_context.connect("notify::occurrences-count", lambda *_: self._update_search_label())
        self._build_writing()

    def _on_map(self, *_):
        if self.mode != "edit" and self.webview is None:
            self._ensure_preview()
            self._focus_main()  # set_mode could not focus the preview while it did not exist
        # Normally once the preview has loaded (_on_load_changed); this is the fallback.
        self._schedule_spelling(delay=0 if self.mode == "edit" else 2000)

    def _ensure_preview(self):
        if self.webview is not None:
            return
        content = WebKit.UserContentManager()
        content.register_script_message_handler("verso", None)
        content.connect("script-message-received::verso", self._on_preview_message)
        self.webview = WebKit.WebView(
            hexpand=True, vexpand=True, user_content_manager=content, network_session=_preview_session(),
            default_content_security_policy=render.PREVIEW_BASELINE_CSP,
        )
        settings = self.webview.get_settings()
        settings.set_enable_developer_extras(False)
        settings.set_allow_file_access_from_file_urls(True)
        settings.set_enable_back_forward_navigation_gestures(False)
        self.webview.connect("decide-policy", self._on_decide_policy)
        self.webview.connect("load-changed", self._on_load_changed)
        finder = self.webview.get_find_controller()
        finder.connect("counted-matches", self._on_preview_matches_counted)
        finder.connect("found-text", self._on_preview_text_found)
        finder.connect("failed-to-find-text", self._on_preview_text_not_found)
        self.webview.set_zoom_level(self._zoom)
        self.preview_box.append(self.webview)
        self.webview.set_background_color(_rgba("#1e1e1e" if Adw.StyleManager.get_default().get_dark() else "#ffffff"))
        self._load_page()

    def _build_search(self):
        self.search_entry = Gtk.SearchEntry(hexpand=True, placeholder_text=_("Find"))
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.search_entry.connect("activate", lambda *_: self.find_next())
        self.search_entry.connect("stop-search", lambda *_: self.hide_search())
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._on_search_key)
        self.search_entry.add_controller(key)

        self.search_label = Gtk.Label(css_classes=["dim-label", "numeric"], width_chars=7)
        prev_button = Gtk.Button(icon_name="go-up-symbolic", tooltip_text=_("Previous Match (Shift+Enter)"))
        prev_button.connect("clicked", lambda *_: self.find_prev())
        next_button = Gtk.Button(icon_name="go-down-symbolic", tooltip_text=_("Next Match (Enter)"))
        next_button.connect("clicked", lambda *_: self.find_next())
        nav = Gtk.Box(css_classes=["linked"])
        nav.append(prev_button)
        nav.append(next_button)

        self.replace_toggle = Gtk.ToggleButton(icon_name="edit-find-replace-symbolic", tooltip_text=_("Replace (Ctrl+H)"))
        self.case_toggle = Gtk.ToggleButton(label="Aa", tooltip_text=_("Match Case"))
        self.case_toggle.update_property([Gtk.AccessibleProperty.LABEL], [_("Match Case")])  # not "A a"
        self.case_toggle.connect("toggled", lambda b: self._set_case(b.get_active()))
        close_button = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular"], tooltip_text=_("Close Search (Esc)"))
        close_button.connect("clicked", lambda *_: self.hide_search())

        row = Gtk.Box(spacing=6)
        for widget in (self.search_entry, self.search_label, nav, self.case_toggle, self.replace_toggle, close_button):
            row.append(widget)

        self.replace_entry = Gtk.Entry(hexpand=True, placeholder_text=_("Replace with"))
        self.replace_entry.connect("activate", lambda *_: self.replace_one())
        replace_button = Gtk.Button(label=_("Replace"))
        replace_button.connect("clicked", lambda *_: self.replace_one())
        replace_all_button = Gtk.Button(label=_("Replace All"))
        replace_all_button.connect("clicked", lambda *_: self.replace_all())
        replace_row = Gtk.Box(spacing=6)
        for widget in (self.replace_entry, replace_button, replace_all_button):
            replace_row.append(widget)
        self.replace_revealer = Gtk.Revealer(child=replace_row)
        self.replace_toggle.bind_property("active", self.replace_revealer, "reveal-child", GObject.BindingFlags.SYNC_CREATE)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["verso-search"])
        box.append(row)
        box.append(self.replace_revealer)
        self.search_revealer = Gtk.Revealer(child=box, transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.append(self.search_revealer)

    # ---------- file ----------

    @property
    def title(self):
        if self.file is None:
            return _("New Document {number}").format(number=self.untitled_number) if self.untitled_number > 1 else _("New Document")
        return self.file.get_basename()

    @property
    def subtitle(self):
        if self.file is None:
            return _("Draft")
        parent = self.file.get_parent()
        path = parent.get_path() if parent else None
        if not path:
            return self.file.get_uri()
        return render.shorten_home(path)

    @property
    def modified(self):
        # While GtkSource.FileLoader fills the buffer it is marked modified but holds only part of the
        # file: there is nothing of the user's to save, keep as a draft or ask about.
        return self.buffer.get_modified() and not self._loading

    @property
    def _text_locked(self):
        """No edits: the buffer holds only part of the file (loading, or a reload that failed partway),
        or a text whose unreadable bytes were replaced (saving it would fail or change them)."""
        return self._loading or self._incomplete or self._lossy

    @property
    def loading(self):
        return self._loading

    @property
    def is_blank(self):
        return self.file is None and not self.modified and self.buffer.get_char_count() == 0

    def load(self, file, encoding=None):
        """Reads the file through GtkSource.FileLoader: detects encoding, line endings and compression."""
        if self._closed:
            return
        if self._loading:
            # Two loaders must not fill one buffer: stop the running one, start this when it has stopped.
            self._next_load = (file, encoding)
            if self._load_cancellable is not None:
                self._load_cancellable.cancel()
            return
        self._start_load(file, encoding, self.file)

    def _start_load(self, file, encoding, previous):
        self.file = file
        self._loading = True
        self._loads += 1
        # Like gedit: no typing into a buffer the loader is still filling.
        self.view.set_editable(False)
        self.emit("state-changed")
        # Without a language while loading: with one, GtkSourceView makes reading 20 MB of JSON (a
        # reload) take 40 s instead of 1.5 s. _finish_loading gives it back, in every outcome.
        self._load_language = self.buffer.get_language()
        self.buffer.set_language(None)
        self.source_file.set_location(file)
        loader = GtkSource.FileLoader.new(self.buffer, self.source_file)
        loader.set_candidate_encodings([encoding] if encoding else candidate_encodings())
        offset = self.buffer.get_property("cursor-position")
        self._load_cancellable = Gio.Cancellable()
        loader.load_async(GLib.PRIORITY_DEFAULT, self._load_cancellable, None, None, self._on_loaded, (previous, offset))

    def _on_loaded(self, loader, result, data):
        previous, offset = data
        file = loader.get_location()
        lossy = False
        try:
            loader.load_finish(result)
        except GLib.Error as error:
            if self._closed:
                return
            if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                pending = self._finish_loading()
                if pending is not None:
                    # The buffer holds part of a file: the next load must still know what to fall back to.
                    self._start_load(*pending, previous)
                else:
                    self.emit("state-changed")
                return
            if error.matches(GtkSource.FileLoaderError.quark(), GtkSource.FileLoaderError.CONVERSION_FALLBACK):
                lossy = True  # loaded, but some bytes did not fit the encoding and were replaced
            else:
                pending = self._finish_loading()
                if previous is None or not previous.equal(file):
                    # An empty buffer must not stay attached to a real file: saving would wipe it.
                    self.file = previous
                    self.source_file.set_location(previous)
                if pending is None:
                    self.emit("state-changed")
                if pending is None and previous is not None and previous.equal(file):
                    self._keep_incomplete(error)
                elif pending is None or not pending[0].equal(file):
                    # A reload of the same file asked for meanwhile reports its own errors (this one may
                    # only come from the interruption).
                    self._toast(_("Could not open the file: {error}").format(error=error.message))
                if pending is not None:
                    self._start_load(*pending, previous)
                return
        if self._closed:
            return  # the tab was closed while its file was loading
        self._etag = self._query_etag(file)
        self.buffer.place_cursor(self.buffer.get_iter_at_offset(min(offset, self.buffer.get_char_count())))
        pending = self._finish_loading()
        if pending is not None:
            # Asked for after the loader had already finished reading: run it now.
            GLib.idle_add(lambda: self.load(*pending) and False)
        self.banner.set_revealed(False)
        if lossy and pending is None:
            self._keep_lossy(loader.get_encoding())
        first_load = self.kind is None and self._monitor is None
        self._set_kind_from_file()
        self._detect_spell_language()
        if first_load:
            self.set_mode(self._default_mode())
            self.buffer.place_cursor(self.buffer.get_start_iter())
        self._watch_file()
        self._schedule_preview(immediate=True)
        self.emit("state-changed")

    def _keep_incomplete(self, error):
        """A reload of this file failed partway: the buffer holds only part of it. Saving that, or
        keeping it as a draft, would cut the file short, so it stays read-only until a reload works."""
        self._incomplete = True
        self.view.set_editable(False)
        self.buffer.set_modified(False)
        self._show_banner(_("Only part of the file could be read, so it cannot be edited: {error}").format(error=error.message),
                          _("_Reload"), self.reload)

    def _keep_lossy(self, encoding):
        """Some bytes of the file are not valid in the encoding it was read with and were replaced. Saving
        would fail or write the replacements, so the text stays read-only until it is reopened."""
        self._lossy = True
        self.view.set_editable(False)
        self.buffer.set_modified(False)
        self._show_banner(
            _("Some characters are not valid {encoding}, so the file cannot be edited. Reopen it with its encoding.").format(
                encoding=encoding.get_charset() if encoding else ""),
            _("_Choose Encoding…"), self.choose_reopen_encoding)

    def _show_changed_on_disk(self):
        self._show_banner(_("The file has changed on disk."), _("_Reload"), self.reload)

    def _finish_loading(self):
        """Ends the running load (in every outcome) and hands back the load queued meanwhile, if any."""
        self._loading = False
        self._incomplete = False
        self._lossy = False
        self._load_cancellable = None
        self.view.set_editable(True)
        language, self._load_language = self._load_language, None
        self.buffer.set_language(language)
        self._on_cursor_moved()  # typewriter scrolling centres the restored cursor
        pending, self._next_load = self._next_load, None
        return pending

    @staticmethod
    def _query_etag(file):
        try:
            return file.query_info("etag::value", Gio.FileQueryInfoFlags.NONE, None).get_etag()
        except GLib.Error:
            return None

    @property
    def encoding(self):
        return self._save_encoding or self.source_file.get_encoding() or GtkSource.Encoding.get_utf8()

    @property
    def newline_type(self):
        if self._save_newline is not None:
            return self._save_newline
        return self.source_file.get_newline_type() if self.file else GtkSource.NewlineType.LF

    def set_save_encoding(self, encoding):
        """Encoding for the next save (the document counts as changed until then)."""
        if self._text_locked:
            return  # the loader resets the modified flag: the choice would apply unseen
        if encoding.get_charset() != self.encoding.get_charset():
            self._save_encoding = encoding
            self.buffer.set_modified(True)
            self.emit("state-changed")

    def set_newline_type(self, newline):
        if self._text_locked:
            return
        if newline != self.newline_type:
            self._save_newline = newline
            self.buffer.set_modified(True)
            self.emit("state-changed")

    def reopen_with_encoding(self, encoding):
        if self.file is None:
            return

        def reopen():
            self._save_encoding = None
            self.load(self.file, encoding)

        if not self.modified:
            reopen()
            return
        dialog = Adw.AlertDialog(
            heading=_("Discard Changes and Reopen?"),
            body=_("Reopening “{title}” with another encoding replaces your unsaved changes with the file on disk.").format(title=self.title),
        )
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("reopen", _("_Discard and Reopen"))
        dialog.set_response_appearance("reopen", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: response == "reopen" and reopen())
        dialog.present(self.get_root())

    def choose_reopen_encoding(self):
        """Asks for the encoding to read the file again with (the banner of a file with unreadable bytes)."""
        names = {e.get_charset(): e for e in GtkSource.Encoding.get_all()}
        encodings = [names[charset] for charset in COMMON_ENCODINGS if charset in names]
        choice = Gtk.DropDown.new_from_strings([f"{e.get_name()} ({e.get_charset()})" for e in encodings])
        choice.update_property([Gtk.AccessibleProperty.LABEL], [_("Encoding")])
        dialog = Adw.AlertDialog(heading=_("Reopen With Encoding"), extra_child=choice,
                                 body=_("Choose the encoding “{title}” was written in.").format(title=self.title))
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("reopen", _("_Reopen"))
        dialog.set_response_appearance("reopen", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("reopen")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: response == "reopen"
                       and self.reopen_with_encoding(encodings[choice.get_selected()]))
        dialog.present(self.get_root())

    def reload(self):
        if self.file is not None:
            self.load(self.file)

    def _set_kind_from_file(self):
        name = self.file.get_basename() if self.file else None
        self.kind = render.kind_of(name)
        manager = GtkSource.LanguageManager.get_default()
        language = manager.guess_language(name, None) if name else None
        if language is None and self.kind:
            # Names GtkSourceView does not recognise: .env, .jsonl, .jsonc, .editorconfig.
            fallback = {"markdown": "markdown", "json": "json", "jsonl": "json", "ini": "ini"}.get(self.kind)
            language = manager.get_language(fallback) if fallback else None
        self.buffer.set_language(language)
        path = self.file.get_path() if self.file else None
        self._editorconfig = editorconfig.indentation(editorconfig.properties(path)) if path else (None, None)
        self._apply_editor_settings()
        self._update_outline()
        self._update_extra_menu()  # the Table submenu is only for Markdown

    def save(self, file=None, callback=None, overwrite=False):
        """Writes through GtkSource.FileSaver, keeping the file's encoding and line endings unless changed.
        A file changed on disk since it was read is overwritten only after asking (or with overwrite)."""
        target = file or self.file
        if target is None:
            return
        if self._text_locked:
            # The buffer holds only part of the file, or replacement characters: writing it would damage the file.
            if self._loading:
                self._toast(_("The file is still loading. Try saving again when it has loaded."))
            elif self._incomplete:
                self._toast(_("Only part of the file could be read. Reload it before saving."))
            else:
                self._toast(_("Reopen the file with its encoding before saving."))
            if callback:
                callback(False)
            return
        if not overwrite and self.file is not None and target.equal(self.file) and self._changed_on_disk():
            self._confirm_overwrite(lambda: self.save(file, callback, overwrite=True), callback)
            return
        if self.file is not None and target.equal(self.file):
            saver = GtkSource.FileSaver.new(self.buffer, self.source_file)
        else:
            saver = GtkSource.FileSaver.new_with_target(self.buffer, self.source_file, target)
        saver.set_encoding(self.encoding)
        saver.set_newline_type(self.newline_type)
        if overwrite:
            saver.set_flags(GtkSource.FileSaverFlags.IGNORE_MODIFICATION_TIME)
        serial = self._change_serial
        renamed = self.file is None or not target.equal(self.file)
        self._saving = True

        def done(saver, result, _data):
            self._saving = False
            try:
                saver.save_finish(result)
            except GLib.Error as error:
                if error.matches(GtkSource.FileSaverError.quark(), GtkSource.FileSaverError.EXTERNALLY_MODIFIED):
                    # Changed on disk between the check above and the write.
                    self._confirm_overwrite(lambda: self.save(file, callback, overwrite=True), callback)
                    return
                self._toast(_("Could not save the file: {error}").format(error=error.message))
                if callback:
                    callback(False)
                return
            self._etag = self._query_etag(target)
            self._save_encoding = None
            self._save_newline = None
            self.file = target
            # Text typed while saving did not reach the file, so the document stays modified (and keeps its draft).
            typed_meanwhile = self._change_serial != serial
            self.buffer.set_modified(typed_meanwhile)
            if typed_meanwhile:
                self.flush_draft()
            else:
                self.discard_draft()
            self.banner.set_revealed(False)
            if renamed:
                old_kind = self.kind
                self._set_kind_from_file()
                if self.kind != old_kind:
                    self.set_mode("split" if self.kind else "edit")
                self._watch_file()
            if not typed_meanwhile:
                self._detect_spell_language()  # a new document gets its language once saved; `lang:` may have changed
            Gtk.RecentManager.get_default().add_item(target.get_uri())
            self.emit("state-changed")
            if callback:
                callback(True)

        saver.save_async(GLib.PRIORITY_DEFAULT, None, None, None, done, None)

    def _changed_on_disk(self):
        """The file on disk is not the one this text was read from or last saved to (its etag changed).
        A file that is gone is not a conflict: saving writes it again."""
        if self._etag is None or self.file is None:
            return False
        current = self._query_etag(self.file)
        return current is not None and current != self._etag

    def _confirm_overwrite(self, overwrite, callback):
        dialog = Adw.AlertDialog(
            heading=_("File Changed on Disk"),
            body=_("“{title}” was changed by another program after Verso read it. Saving replaces those changes with yours.").format(
                title=self.title),
        )
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("overwrite", _("_Save Anyway"))
        dialog.set_response_appearance("overwrite", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response):
            if response == "overwrite":
                overwrite()
            elif callback:
                callback(False)

        dialog.connect("response", on_response)
        dialog.present(self.get_root())

    def _watch_file(self):
        if self._monitor is not None:
            self._monitor.cancel()
            self._monitor = None
        if self._closed or self.file is None:
            return  # a monitor would keep a closed tab alive and reload it on every change
        try:
            self._monitor = self.file.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        except GLib.Error:
            self._monitor = None
            return
        self._monitor.connect("changed", self._on_file_changed)

    def _on_file_changed(self, _monitor, file, other, event):
        events = Gio.FileMonitorEvent
        if self._saving or self._loading or self._closed:
            # Our own write can be reported before the save has finished and stored the new etag.
            return
        if event in (events.DELETED, events.MOVED_OUT) or (
                event == events.RENAMED and file.equal(self.file) and not (other is not None and other.equal(self.file))):
            # Some programs save by moving the old file away and writing a new one: look again in a moment.
            GLib.timeout_add(DELETE_CHECK_MS, self._check_deleted)
            return
        if event == events.RENAMED:
            # An atomic save (a temporary file renamed over ours) changes the text; renaming our file does not.
            if other is None or not other.equal(self.file):
                return
        elif event not in (events.CHANGES_DONE_HINT, events.CREATED, events.MOVED_IN):
            return
        try:
            info = self.file.query_info("etag::value", Gio.FileQueryInfoFlags.NONE, None)
        except GLib.Error:
            return
        if info.get_etag() == self._etag:
            return  # our own save
        if self.modified:
            self._show_changed_on_disk()
        else:
            self.reload()

    def _check_deleted(self):
        if self._closed or self._saving or self.file is None or self.file.query_exists(None):
            return GLib.SOURCE_REMOVE
        # The text is now the only copy: it counts as unsaved (kept as a draft, asked about on closing).
        self.buffer.set_modified(True)
        self._show_banner(_("The file was deleted or moved. Saving writes it again."))
        return GLib.SOURCE_REMOVE

    # ---------- settings ----------

    EDITOR_KEYS = {
        "show-line-numbers", "highlight-current-line", "show-map", "show-whitespace", "show-right-margin",
        "right-margin-position", "tab-width", "insert-spaces", "auto-indent", "wrap-lines", "spellcheck",
        "show-statusbar", "word-completion",
    }

    def _on_setting_changed(self, _settings, key):
        if key == "style-scheme":
            self._apply_theme()
        elif key in ("preview-theme", "preview-width"):
            self._apply_preview_options()
        elif key == "show-outline":
            self._update_outline()
        elif key == "vim-mode":
            self._apply_vim()
        elif key in self.EDITOR_KEYS:
            self._apply_editor_settings()
        elif key == "typewriter-scrolling":
            self._apply_typewriter()
        elif key == "focus-highlight":
            self._schedule_dim()

    def _apply_editor_settings(self):
        prefs = settings.get()
        view = self.view
        view.set_show_line_numbers(prefs.get_boolean("show-line-numbers") and not self._focus_mode)
        view.set_highlight_current_line(prefs.get_boolean("highlight-current-line"))
        view.set_show_right_margin(prefs.get_boolean("show-right-margin"))
        view.set_right_margin_position(prefs.get_uint("right-margin-position"))
        # The status bar choice wins, then the project's .editorconfig, then the preferences.
        ec_spaces, ec_width = self._editorconfig
        spaces, width = self._indent_override or (
            prefs.get_boolean("insert-spaces") if ec_spaces is None else ec_spaces,
            prefs.get_uint("tab-width") if ec_width is None else ec_width,
        )
        view.set_tab_width(width)
        view.set_indent_width(-1)  # = tab width
        view.set_insert_spaces_instead_of_tabs(spaces)
        view.set_auto_indent(prefs.get_boolean("auto-indent"))
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if prefs.get_boolean("wrap-lines") else Gtk.WrapMode.NONE)
        if prefs.get_boolean("show-map"):
            if self.map is None:
                self.map = GtkSource.Map(view=self.view, vexpand=True, focusable=False)
                self.editor_box.append(self.map)
        elif self.map is not None:
            self.editor_box.remove(self.map)
            self.map = None
        drawer = view.get_space_drawer()
        drawer.set_types_for_locations(GtkSource.SpaceLocationFlags.ALL, GtkSource.SpaceTypeFlags.NONE)
        if prefs.get_boolean("show-whitespace"):
            drawer.set_types_for_locations(
                GtkSource.SpaceLocationFlags.ALL,
                GtkSource.SpaceTypeFlags.SPACE | GtkSource.SpaceTypeFlags.TAB | GtkSource.SpaceTypeFlags.NBSP,
            )
        drawer.set_enable_matrix(prefs.get_boolean("show-whitespace"))
        self._apply_completion()
        self._update_spelling()
        self._update_statusbar_visibility()
        self.statusbar.update()

    def set_indent_override(self, insert_spaces, width):
        self._indent_override = (insert_spaces, width)
        self._apply_editor_settings()

    def _update_statusbar_visibility(self):
        self.statusbar.set_visible(
            settings.get().get_boolean("show-statusbar") and self.mode != "preview" and not self._focus_mode
        )

    # ---------- focus mode ----------

    FOCUS_COLUMNS = 76  # width of the text column in focus mode, in characters

    def set_focus_mode(self, active):
        """Focus mode (F11): no status bar or outline, the text in a centred column."""
        if active == self._focus_mode:
            return
        self._focus_mode = active
        self._update_statusbar_visibility()
        self._update_outline()
        self.view.set_show_line_numbers(settings.get().get_boolean("show-line-numbers") and not active)  # far from a centred text
        adjustment = self.source_scroller.get_hadjustment()
        if active:
            # The horizontal adjustment changes when the view is resized or its font re-wraps the text:
            # the only moments the column needs recomputing (GTK 4 has no resize signal).
            self._focus_layout = None
            # Later, not while the view is validating its layout: new margins then abort GTK.
            self._focus_handler = adjustment.connect("changed", lambda *_: self._schedule_center_text())
            self._schedule_center_text()
        else:
            if self._focus_handler:
                adjustment.disconnect(self._focus_handler)
                self._focus_handler = 0
            self.view.set_left_margin(6)
            self.view.set_right_margin(12)
        self._update_extra_menu()
        self._schedule_dim()
        self.statusbar.update()  # the word goal shows in the corner in focus mode

    def _schedule_center_text(self):
        if not self._center_idle and not self._closed:
            self._center_idle = GLib.idle_add(self._center_text)

    def _center_text(self):
        self._center_idle = 0
        if not self._focus_mode:
            return
        view = self.view
        metrics = view.get_pango_context().get_metrics(None, None)
        layout = (view.get_width(), metrics.get_approximate_char_width())
        if layout == self._focus_layout or not layout[0]:
            return
        self._focus_layout = layout
        column = self.FOCUS_COLUMNS * layout[1] / Pango.SCALE
        margin = max(24, int((layout[0] - column) / 2))
        view.set_left_margin(margin)
        view.set_right_margin(margin)

    def show_goto(self):
        if self.mode == "preview":
            self.set_mode("edit")
        self.statusbar.show_goto()

    def _default_mode(self):
        if not self.kind:
            return "edit"
        return settings.get().get_string(settings.default_mode_key(self.kind))

    # Automatic closing of brackets and quotes, and typing "over" a closing character.
    PAIRS = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'", "`": "`"}

    def _on_editor_key(self, _controller, keyval, _code, state):
        self._end_unshown_completion()
        if self._text_locked:
            return False  # the view is read-only meanwhile; these shortcuts edit the buffer directly
        if self._vim is not None or self._preedit:
            return False  # Vim keybindings: its modes decide what a key does (Enter, "(" in normal mode)
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self._completion_picks():
            return False  # the list asked for with Ctrl+Space takes Enter to pick its suggestion
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab) and self._table_tab(keyval, state):
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self._table_enter(state):
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self._continue_markdown(state):
            return True
        if not settings.get().get_boolean("auto-pair"):
            return False
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        char = chr(Gdk.keyval_to_unicode(keyval)) if Gdk.keyval_to_unicode(keyval) else ""
        buffer = self.buffer
        insert = buffer.get_iter_at_mark(buffer.get_insert())
        following = insert.get_char()

        if keyval == Gdk.KEY_BackSpace and not buffer.get_has_selection():
            before = insert.copy()
            if before.backward_char() and self.PAIRS.get(before.get_char()) == following and following:
                end = insert.copy()
                end.forward_char()
                buffer.begin_user_action()
                buffer.delete(before, end)
                buffer.end_user_action()
                return True
            return False

        if not char:
            return False
        if char in self.PAIRS.values() and following == char and not buffer.get_has_selection():
            # Already there: just step over it.
            insert.forward_char()
            buffer.place_cursor(insert)
            return True
        if char not in self.PAIRS:
            return False
        closing = self.PAIRS[char]
        if char in "\"'`" and not buffer.get_has_selection():
            # Quotes only pair at word boundaries, so apostrophes inside words stay single.
            previous = insert.copy()
            if previous.backward_char() and (previous.get_char().isalnum() or previous.get_char() == char):
                return False
            if following and following.isalnum():
                return False
        buffer.begin_user_action()
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            text = buffer.get_text(start, end, True)
            buffer.delete(start, end)
            buffer.insert_at_cursor(char + text + closing)
        else:
            buffer.insert_at_cursor(char + closing)
            cursor = buffer.get_iter_at_mark(buffer.get_insert())
            cursor.backward_char()
            buffer.place_cursor(cursor)
        buffer.end_user_action()
        return True

    # ---------- Markdown writing ----------

    def _continue_markdown(self, state):
        """Enter in a Markdown list or quote starts the next item; on an empty item it ends the list."""
        modifiers = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK
        if self.kind != "markdown" or state & modifiers or self.buffer.get_has_selection():
            return False
        buffer = self.buffer
        insert = buffer.get_iter_at_mark(buffer.get_insert())
        start = insert.copy()
        start.set_line_offset(0)
        end = insert.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        # Only the text before the cursor counts: Enter before or inside the marker is a plain newline.
        action, prefix = mdedit.continue_line(buffer.get_text(start, insert, True))
        if action == "end" and buffer.get_text(insert, end, True).strip():
            action = None
        if action is None:
            return False
        before = buffer.get_text(buffer.get_start_iter(), start, True).split("\n")[:-1]
        following = []
        if mdedit.front_matter_open(before):
            # Only an unclosed front matter needs the rest: its closing line decides whether it is one.
            following = buffer.get_text(end, buffer.get_end_iter(), True).split("\n")[1:]
        if mdedit.in_literal_block(before, following):
            return False
        buffer.begin_user_action()
        if action == "end":
            buffer.delete(start, end)
        else:
            buffer.insert_at_cursor("\n" + prefix)
        buffer.end_user_action()
        self.view.scroll_mark_onscreen(buffer.get_insert())
        return True

    def wrap_selection(self, marker):
        """Bold, italic or code: wraps (or unwraps) the selection or the word at the cursor;
        with neither, inserts the pair and puts the cursor inside."""
        if not self._writing_markdown():
            return
        buffer = self.buffer
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            # Emphasis cannot start or end with a space: leave the selection's outer spaces out.
            while start.compare(end) < 0 and start.get_char().isspace():
                start.forward_char()
            while end.compare(start) > 0 and self._char_before(end).isspace():
                end.backward_char()
        else:
            start = buffer.get_iter_at_mark(buffer.get_insert())
            end = start.copy()
            if start.inside_word() or start.ends_word():
                if not start.starts_word():
                    start.backward_word_start()
                if not end.ends_word():
                    end.forward_word_end()
                # A word that already is bold or italic: take its markers too, so the toggle removes them.
                outer_start, outer_end = start.copy(), end.copy()
                outer_start.backward_chars(len(marker))
                outer_end.forward_chars(len(marker))
                if (buffer.get_text(outer_start, start, True) == marker
                        and buffer.get_text(end, outer_end, True) == marker):
                    start, end = outer_start, outer_end
        text = buffer.get_text(start, end, True)
        new = mdedit.toggle_wrap(text, marker)
        buffer.begin_user_action()
        offset = start.get_offset()
        buffer.delete(start, end)
        buffer.insert(buffer.get_iter_at_offset(offset), new)
        if text:
            buffer.select_range(buffer.get_iter_at_offset(offset), buffer.get_iter_at_offset(offset + len(new)))
        else:
            buffer.place_cursor(buffer.get_iter_at_offset(offset + len(marker)))
        buffer.end_user_action()
        self.view.grab_focus()

    @staticmethod
    def _char_before(it):
        previous = it.copy()
        return previous.get_char() if previous.backward_char() else ""

    def _writing_markdown(self):
        """The formatting shortcuts act only while the Markdown text itself has the focus
        (not in Preview mode, not in the find bar)."""
        return self.kind == "markdown" and self.mode != "preview" and self.view.is_focus() and not self._text_locked

    def insert_link(self):
        """[selection]() with the cursor in the parentheses, or []() with it in the brackets."""
        if not self._writing_markdown():
            return
        buffer = self.buffer
        text = ""
        buffer.begin_user_action()
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            text = mdedit.escape_label(buffer.get_text(start, end, True))
            buffer.delete(start, end)
        offset = buffer.get_iter_at_mark(buffer.get_insert()).get_offset()
        buffer.insert_at_cursor(f"[{text}]()")
        buffer.place_cursor(buffer.get_iter_at_offset(offset + (len(text) + 3 if text else 1)))
        buffer.end_user_action()
        self.view.grab_focus()

    def _on_paste(self, view):
        """In Markdown: a URL pasted over selected text makes a link; an image is saved next to the file."""
        if self.kind != "markdown" or self._text_locked:
            return
        clipboard = view.get_clipboard()
        formats = clipboard.get_formats()
        # Other apps offer MIME types; content set in this process offers GTypes instead.
        mimes = formats.get_mime_types() or []
        gtypes = formats.get_gtypes() or []
        has_text = formats.contain_gtype(GObject.TYPE_STRING) or any(m.startswith("text/plain") for m in mimes)
        has_image = any(m.startswith("image/") for m in mimes) or any(t.is_a(Gdk.Texture) for t in gtypes)
        has_html = any(m.startswith("text/html") for m in mimes) and self._rich_paste_wanted(clipboard)
        if self.buffer.get_has_selection() and has_text:
            view.stop_emission_by_name("paste-clipboard")
            loads = self._loads
            clipboard.read_text_async(None, lambda c, r: self._paste_text(c, r, loads, rich=has_html))
        elif has_image and not has_text:
            view.stop_emission_by_name("paste-clipboard")
            if self.file is None or self.file.get_parent() is None:
                self._toast(_("Save the document first to paste images."))
                return
            clipboard.read_texture_async(None, self._paste_image, self._loads)
        elif has_html:
            view.stop_emission_by_name("paste-clipboard")
            self._read_html(clipboard, self._loads)

    def _can_paste(self, loads):
        """The clipboard is read asynchronously: by the time it answers, a reload (e.g. the file changed
        on disk) may be filling the buffer or have replaced the text, or the tab may be closed.
        loads: self._loads when the paste was asked for. Checked in the callbacks."""
        if self._closed:
            return False
        if self._loading:
            self._toast(_("The file is still loading. Try pasting again when it has loaded."))
            return False
        if self._incomplete:
            return False
        return loads == self._loads  # the selection the paste was meant for is gone with the old text

    def _paste_text(self, clipboard, result, loads, rich=False):
        try:
            text = clipboard.read_text_finish(result)
        except GLib.Error:
            return
        if not text or not self._can_paste(loads):
            return
        if rich and not mdedit.is_url(text):
            self._read_html(clipboard, loads)  # a URL over a selection still makes a link below
            return
        buffer = self.buffer
        buffer.begin_user_action()
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            selected = buffer.get_text(start, end, True)
            buffer.delete(start, end)
            if mdedit.is_url(text) and not mdedit.is_url(selected) and "\n" not in selected:
                text = mdedit.link(selected, text)
        buffer.insert_at_cursor(text)
        buffer.end_user_action()
        self.view.scroll_mark_onscreen(buffer.get_insert())

    def _paste_image(self, clipboard, result, loads):
        try:
            texture = clipboard.read_texture_finish(result)
        except GLib.Error as error:
            self._toast(_("Could not paste the image: {error}").format(error=error.message))
            return
        if texture is None or not self._can_paste(loads) or self.file is None or self.file.get_parent() is None:
            return
        folder = self.file.get_parent().get_child("images")
        # A name that needs no escaping in the link: letters, digits and dashes.
        stem = re.sub(r"[^\w-]+", "-", self.file.get_basename().rsplit(".", 1)[0]).strip("-") or "image"
        stamp = GLib.DateTime.new_now_local().format("%Y%m%d-%H%M%S")
        name = f"{stem}-{stamp}.png"
        number = 1
        while folder.get_child(name).query_exists(None):
            number += 1
            name = f"{stem}-{stamp}-{number}.png"
        try:
            folder.make_directory_with_parents(None)
        except GLib.Error as error:
            if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.EXISTS):
                self._toast(_("Could not paste the image: {error}").format(error=error.message))
                return
        # The link goes in right away, where the paste happened (replacing a selection); the file is
        # written in the background, through GIO so that remote folders work too.
        buffer = self.buffer
        buffer.begin_user_action()
        if buffer.get_has_selection():
            buffer.delete_selection(True, True)
        buffer.insert_at_cursor(f"![](images/{name})")
        buffer.end_user_action()

        def written(file, res):
            try:
                file.replace_contents_finish(res)
            except GLib.Error as error:
                self._toast(_("Could not paste the image: {error}").format(error=error.message))

        folder.get_child(name).replace_contents_bytes_async(
            texture.save_to_png_bytes(), None, False, Gio.FileCreateFlags.NONE, None, written
        )

    # ---------- clipboard: rich text and dropped files ----------

    _rich_copy = None  # the content Copy as Rich Text put on the clipboard last

    def _install_clipboard_extras(self):
        """Ctrl+Shift+V and the context menu items; dropping files onto Markdown text inserts links."""
        actions = Gio.SimpleActionGroup()
        paste_plain = Gio.SimpleAction.new("paste-plain", None)
        paste_plain.connect("activate", lambda *_: self.paste_plain())
        actions.add_action(paste_plain)
        self.view.insert_action_group("clipboard-extra", actions)
        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control><Shift>v"),
                                           Gtk.CallbackAction.new(lambda *_: self.paste_plain() or True)))
        self.view.add_controller(keys)
        self._clipboard_menu = Gio.Menu()
        self._clipboard_menu.append(_("Paste as Plain Text"), "clipboard-extra.paste-plain")
        item = Gio.MenuItem.new(_("Copy as Rich Text"), "win.copy-rich")
        item.set_attribute_value("hidden-when", GLib.Variant.new_string("action-disabled"))
        self._clipboard_menu.append_item(item)
        self._update_extra_menu()

        # In the capture phase: the text view's own target would take a browser link as plain text.
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drop.connect("accept", self._accept_drop)
        drop.connect("drop", self._on_drop)
        self.view.add_controller(drop)

    def _rich_paste_wanted(self, clipboard):
        """Pasted HTML becomes Markdown, except inside a code block or the front matter (where text stays
        as it is) and for Verso's own Copy as Rich Text, whose plain text already is the Markdown."""
        content = clipboard.get_content()
        if content is not None and content is Document._rich_copy:
            return False
        buffer = self.buffer
        bounds = buffer.get_selection_bounds()
        start = bounds[0] if bounds else buffer.get_iter_at_mark(buffer.get_insert())
        start.set_line_offset(0)
        before = buffer.get_text(buffer.get_start_iter(), start, True).split("\n")[:-1]
        following = []
        if mdedit.front_matter_open(before):
            end = start.copy()
            end.forward_to_line_end()
            following = buffer.get_text(end, buffer.get_end_iter(), True).split("\n")[1:]
        return not mdedit.in_literal_block(before, following)

    def _read_html(self, clipboard, loads):
        clipboard.read_async(["text/html"], GLib.PRIORITY_DEFAULT, None, self._on_html_stream, loads)

    def _on_html_stream(self, clipboard, result, loads):
        try:
            stream, _mime = clipboard.read_finish(result)
        except GLib.Error:
            clipboard.read_text_async(None, self._paste_text, loads)
            return
        target = Gio.MemoryOutputStream.new_resizable()
        flags = Gio.OutputStreamSpliceFlags.CLOSE_SOURCE | Gio.OutputStreamSpliceFlags.CLOSE_TARGET
        target.splice_async(stream, flags, GLib.PRIORITY_DEFAULT, None, self._on_html_read, (clipboard, loads))

    def _on_html_read(self, target, result, data):
        clipboard, loads = data
        try:
            target.splice_finish(result)
            raw = target.steal_as_bytes().get_data() or b""
        except GLib.Error:
            raw = b""
        formats = clipboard.get_formats()
        has_text = formats.contain_gtype(GObject.TYPE_STRING) or any(
            m.startswith("text/plain") for m in formats.get_mime_types() or [])
        if not raw or len(raw) > html2md.LIMIT:
            self._on_html_converted(clipboard, loads, "")
            return

        def convert():  # a copied web page can take a second or two: not on the main thread
            markdown = html2md.for_paste(html2md.decode(raw), has_text)
            GLib.idle_add(lambda: self._on_html_converted(clipboard, loads, markdown) and False)

        threading.Thread(target=convert, name="verso-html2md", daemon=True).start()

    def _on_html_converted(self, clipboard, loads, markdown):
        if not markdown:
            # Plain spans and breaks: the plain text keeps its own spacing and line breaks.
            clipboard.read_text_async(None, self._paste_text, loads)
        elif self._can_paste(loads):
            self._insert_pasted(markdown)

    def _insert_pasted(self, text):
        buffer = self.buffer
        buffer.begin_user_action()
        if buffer.get_has_selection():
            buffer.delete_selection(True, True)
        buffer.insert_at_cursor(text)
        buffer.end_user_action()
        self.view.scroll_mark_onscreen(buffer.get_insert())

    def paste_plain(self):
        """Ctrl+Shift+V: the clipboard's text as it is, without Markdown made from HTML or a link from a URL."""
        if self._text_locked or not self.view.get_editable():
            return
        self.view.get_clipboard().read_text_async(None, self._paste_plain_text, self._loads)

    def _paste_plain_text(self, clipboard, result, loads):
        try:
            text = clipboard.read_text_finish(result)
        except GLib.Error:
            return
        if text and self._can_paste(loads):
            self._insert_pasted(text)

    def copy_rich_text(self):
        """Copies the selection, or the whole Markdown document, as formatted text (HTML) for mail and
        office documents, with the Markdown itself as the plain text."""
        if self.kind != "markdown":
            return
        buffer = self.buffer
        bounds = buffer.get_selection_bounds() or (buffer.get_start_iter(), buffer.get_end_iter())
        text = buffer.get_text(*bounds, True)
        folder = self.file.get_parent() if self.file is not None else None
        base = folder.get_uri().rstrip("/") + "/" if folder is not None else None
        page = md.rich_html(text, base, folder.get_path() if folder is not None else None)
        provider = Gdk.ContentProvider.new_union([
            Gdk.ContentProvider.new_for_bytes("text/html", GLib.Bytes.new(page.encode())),
            Gdk.ContentProvider.new_for_value(text),
        ])
        Document._rich_copy = provider
        self.view.get_clipboard().set_content(provider)

    def _accept_drop(self, _target, drop):
        """Files dropped onto Markdown text become links; elsewhere the window opens them."""
        if self.kind != "markdown" or self._text_locked or not self.view.get_editable():
            return False
        return drop.get_formats().union_deserialize_gtypes().contain_gtype(Gdk.FileList)

    def _on_drop(self, _target, value, x, y):
        files = value.get_files() if value is not None else []
        if not files:
            return False
        bx, by = self.view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        _found, where = self.view.get_iter_at_location(bx, by)
        reserved = set()  # names of images copied in this drop, before their files exist
        links = [link for link in (self._dropped_link(file, reserved) for file in files) if link]
        if links:
            self.insert_links_at(where.get_offset(), links)
        return True

    def insert_links_at(self, offset, links):
        buffer = self.buffer
        buffer.begin_user_action()
        buffer.place_cursor(buffer.get_iter_at_offset(offset))
        buffer.insert_at_cursor("\n".join(links))
        buffer.end_user_action()
        self.view.grab_focus()

    def _dropped_link(self, file, reserved):
        """The Markdown for one dropped file or web link; None when nothing goes in (the reason is shown)."""
        uri = file.get_uri()
        if file.get_uri_scheme() in ("http", "https", "ftp"):
            return f"<{uri}>"  # a link dragged from a browser
        name = file.get_basename() or uri
        folder = self.file.get_parent() if self.file is not None else None
        image = mdedit.is_image_name(name)
        if folder is None:
            if image:
                self._toast(_("Save the document first to paste images."))
                return None
            return mdedit.file_link(name, uri)
        if folder.get_path() and file.get_path():
            if not image or mdedit.is_inside(file.get_path(), folder.get_path()):
                return mdedit.file_link(name, mdedit.path_url(mdedit.relative_path(file.get_path(), folder.get_path())))
        elif folder.get_relative_path(file):
            return mdedit.file_link(name, mdedit.path_url(folder.get_relative_path(file)))
        elif not image:
            return mdedit.file_link(name, uri)
        return self._copy_dropped_image(file, folder, name, reserved)

    def _copy_dropped_image(self, file, folder, name, reserved):
        """An image from outside the document's folder is copied into images/, as pasted images are."""
        images = folder.get_child("images")
        name = mdedit.unique_name(name, lambda candidate: candidate in reserved or images.get_child(candidate).query_exists(None))
        reserved.add(name)
        try:
            images.make_directory_with_parents(None)
        except GLib.Error as error:
            if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.EXISTS):
                self._toast(_("Could not copy the image: {error}").format(error=error.message))
                return None
        target = images.get_child(name)

        def written(dest, res):
            try:
                dest.replace_contents_finish(res)
            except GLib.Error as error:
                self._toast(_("Could not copy the image: {error}").format(error=error.message))

        def loaded(source, res):
            try:
                data, _etag = source.load_bytes_finish(res)
            except GLib.Error as error:
                self._toast(_("Could not copy the image: {error}").format(error=error.message))
                return
            target.replace_contents_bytes_async(data, None, False, Gio.FileCreateFlags.NONE, None, written)

        file.load_bytes_async(None, loaded)
        return mdedit.file_link(name, mdedit.path_url(f"images/{name}"))

    # ---------- view ----------

    def set_mode(self, mode):
        if mode != "edit" and not self.kind:
            mode = "edit"
        self.mode = mode
        self.editor_box.set_visible(mode in ("edit", "split"))
        self._update_statusbar_visibility()
        self.preview_box.set_visible(mode in ("split", "preview"))
        if mode != "edit" and self.get_mapped():
            self._ensure_preview()
        if mode == "split":
            GLib.idle_add(self._center_paned)
            self._schedule_preview(immediate=True)
        elif mode == "preview":
            self._schedule_preview(immediate=True)
        self._focus_main()
        self._retarget_search()
        self._update_outline_current()
        self.emit("state-changed")

    def _center_paned(self):
        width = self.paned.get_width()
        if width > 0:
            self.paned.set_position(width // 2)
        return GLib.SOURCE_REMOVE

    def cycle_mode(self):
        if not self.kind:
            return
        self.set_mode("preview" if self.mode == "edit" else "edit")

    def set_zoom(self, factor):
        self._zoom = factor
        if self.webview is not None:
            self.webview.set_zoom_level(factor)

    def _apply_theme(self):
        dark = Adw.StyleManager.get_default().get_dark()
        scheme = resolve_scheme(settings.get().get_string("style-scheme"), dark)
        if scheme is not None:
            self.buffer.set_style_scheme(scheme)
        if self.webview is not None:
            self.webview.set_background_color(_rgba("#1e1e1e" if dark else "#ffffff"))
        if self._preview_ready:
            self._run_js(f"window.verso.setDark({json.dumps(dark)})")
        self._schedule_dim()

    def format_document(self):
        """Ctrl+Shift+I: formats JSON, or in Markdown the table at the cursor (all tables when the
        cursor is in none)."""
        if self._text_locked:
            return
        if self.kind == "markdown":
            self.format_tables()
        else:
            self.format_json()

    def format_tables(self):
        buffer = self.buffer
        lines = buffer_lines(buffer)
        tables = mdedit.find_tables(lines)
        if not tables:
            self._toast(_("There is no table to format."))
            return
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        line, column = cursor.get_line(), cursor.get_line_offset()
        current = [(start, end) for start, end in tables if start <= line < end]
        cell = mdedit.cell_at(lines[line], column) if current else None  # the cursor stays in its cell
        changed = False
        buffer.begin_user_action()
        for start, end in reversed(current or tables):  # from the bottom, so earlier line numbers hold
            formatted = mdedit.format_table(lines[start:end])
            if formatted == lines[start:end]:
                continue
            changed = True
            _found, first = buffer.get_iter_at_line(start)
            _found, last = buffer.get_iter_at_line(end - 1)
            if not last.ends_line():
                last.forward_to_line_end()
            buffer.delete(first, last)
            buffer.insert(first, "\n".join(formatted))
        buffer.end_user_action()
        if changed:
            _found, it = buffer.get_iter_at_line(line)
            end = it.copy()
            if not end.ends_line():
                end.forward_to_line_end()
            text = buffer.get_text(it, end, True)
            it.set_line_offset(mdedit.column_of(text, *cell) if cell else min(column, len(text)))
            buffer.place_cursor(it)

    def format_json(self):
        if self.kind != "json":
            self._toast(_("Formatting is available only for JSON files."))
            return
        text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
        formatted, error = render.format_json(text)
        if formatted is None:
            self._toast(error)
            return
        if formatted == text:
            return
        # set_text cannot be undone; a delete and an insert in one user action undo with one Ctrl+Z.
        self.buffer.begin_user_action()
        self.buffer.delete(self.buffer.get_start_iter(), self.buffer.get_end_iter())
        self.buffer.insert(self.buffer.get_start_iter(), formatted)
        self.buffer.end_user_action()
        self.buffer.place_cursor(self.buffer.get_start_iter())

    # ---------- preview ----------

    def _load_page(self):
        self._preview_ready = False
        self._html_shown = False
        self.webview.get_settings().set_enable_javascript_markup(True)
        base = self.file.get_parent().get_uri() + "/" if self.file and self.file.get_parent() else "file:///"
        self._base_uri = base
        self.webview.load_html(render.build_page(), base)

    def _on_load_changed(self, _webview, event):
        if event != WebKit.LoadEvent.FINISHED:
            return
        self._preview_ready = True
        self._schedule_spelling()
        if self._html_shown:
            if self._html_scroll:
                self._run_js(f"window.scrollTo(0, {float(self._html_scroll)})")
            # An HTML file is shown as itself; reload only if it changed while this load ran.
            if self._change_serial != self._html_serial:
                self._schedule_preview()
            self._after_preview_update()
            return
        self._apply_theme()
        self._apply_preview_options()
        self._schedule_preview(immediate=True)

    def _apply_preview_options(self):
        if self._preview_ready and not self._html_shown:
            prefs = settings.get()
            options = {
                "theme": prefs.get_string("preview-theme"),
                "width": prefs.get_string("preview-width"),
                # The sidebar replaces the preview's own table of contents; focus mode shows neither.
                "outline": self.outline_visible or self._focus_mode,
            }
            self._run_js(f"window.verso.setOptions({json.dumps(options)})")

    def _show_html(self, text):
        """HTML files are rendered as real pages, with JavaScript off (opening a file must not run code)."""
        if self._html_shown and self._preview_ready:
            # Remember the scroll position first, then reload and restore it in _on_load_changed.
            self.webview.evaluate_javascript(
                "window.scrollY", -1, None, None, None, lambda w, r, _u: self._reload_html(text, w, r), None
            )
            self._preview_ready = False
            return
        self._reload_html(text)

    def _reload_html(self, text, webview=None, result=None):
        if result is not None:
            try:
                self._html_scroll = webview.evaluate_javascript_finish(result).to_double()
            except GLib.Error:
                self._html_scroll = 0
        self._preview_ready = False
        self._html_shown = True
        self._html_serial = self._change_serial
        self.webview.get_settings().set_enable_javascript_markup(False)  # page scripts off; our API calls still work
        base = self.file.get_parent().get_uri() + "/" if self.file and self.file.get_parent() else "file:///"
        self._base_uri = base
        self.webview.load_html(text, base)

    def _schedule_spelling(self, delay=0):
        """Makes the spell checker when the main loop is idle, after delay ms; an earlier request wins."""
        if self.spelling is not None:
            return
        if self._spelling_idle:
            if delay or self._spelling_delay == 0:
                return
            GLib.source_remove(self._spelling_idle)
        self._spelling_delay = delay
        if delay:
            self._spelling_idle = GLib.timeout_add(delay, self._create_spelling, priority=GLib.PRIORITY_LOW)
        else:
            self._spelling_idle = GLib.idle_add(self._create_spelling, priority=GLib.PRIORITY_LOW)

    def _create_spelling(self):
        self._spelling_idle = 0
        # Each document has its own checker: the shared default one would switch every tab's language.
        checker = Spelling.Checker.new(Spelling.Provider.get_default(), self.spell_language)
        self.spelling = Spelling.TextBufferAdapter.new(self.buffer, checker)
        checker.connect("notify::language", self._on_spelling_language)  # the adapter itself does not notify
        self.spelling.connect("notify::enabled", lambda *_: self.statusbar.update())
        self._update_extra_menu()
        self.view.insert_action_group("spelling", self.spelling)
        self._update_spelling()
        self.statusbar.update()
        return GLib.SOURCE_REMOVE

    def _update_spelling(self):
        # JSON and code need no dictionary; Markdown and plain text do.
        if self.spelling is not None:
            self.spelling.set_enabled(self.kind not in render.DATA_KINDS and settings.get().get_boolean("spellcheck"))

    def _on_buffer_changed(self, *_):
        self._change_serial += 1
        if not self._loading:
            self._schedule_autosave()
            self._schedule_preview()
            self._schedule_outline()

    def _schedule_preview(self, immediate=False):
        if self._preview_timer:
            GLib.source_remove(self._preview_timer)
            self._preview_timer = 0
        if immediate:
            self._push_preview()
        else:
            delay = worker.adaptive_delay(self.buffer.get_char_count(), PREVIEW_DELAY_MS)
            self._preview_timer = GLib.timeout_add(delay, self._push_preview)

    def _push_preview(self, force=False):
        self._preview_timer = 0
        if not self._preview_ready or not self.kind or (self.mode == "edit" and not force):
            return GLib.SOURCE_REMOVE
        text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
        if self.kind == "html":
            self._show_html(text)
            return GLib.SOURCE_REMOVE
        # Relative images and links resolve against the file's folder; leaving HTML mode needs our page back.
        expected = self.file.get_parent().get_uri() + "/" if self.file and self.file.get_parent() else "file:///"
        if expected != self._base_uri or self._html_shown:
            self._load_page()
            return GLib.SOURCE_REMOVE
        name = self.file.get_basename() if self.file else ""
        folder = self.file.get_parent().get_path() if self.file and self.file.get_parent() else None
        if worker.in_background(len(text)):
            self._preview_work.request(_preview_update, self.kind, text, name, folder)
        else:
            self._preview_work.cancel()  # an older, bigger text still rendering must not replace this one
            self._on_preview_result(_preview_update(self.kind, text, name, folder))
        return GLib.SOURCE_REMOVE

    def _on_preview_result(self, result):
        if self._closed or not self._preview_ready or self._html_shown:
            return  # the page is (re)loading; it asks for the current text once it is ready
        self._async_features, script, toc = result
        self._run_js(script)
        if toc is not None and self.outline_visible:
            # The render found the headings; an outline parse still waiting or running is older.
            if self._outline_timer:
                GLib.source_remove(self._outline_timer)
                self._outline_timer = 0
            self._outline_work.cancel()
            self._show_outline(toc)
        self._after_preview_update()

    # ---------- printing and PDF ----------

    def print_document(self, export_file=None, on_done=None):
        """Prints (or, with export_file, writes a PDF). Files with a preview print the rendered preview."""
        window = self.get_root()
        if not self.kind:
            self._print_source(window, export_file, on_done)
            return
        # Ctrl+P pressed twice while the preview loads gives one print, not two.
        print_preview = lambda: self._print_preview(window, export_file, on_done)  # noqa: E731
        self._with_settled_preview(lambda: self._before_print(print_preview), key="print")

    def export_html(self, target, on_done):
        """Writes the rendered Markdown preview as a standalone HTML file; on_done(True/False)."""
        if self.kind != "markdown":
            on_done(False)
            return
        self._with_settled_preview(lambda: self._write_html(target, on_done))

    def _with_settled_preview(self, callback, key=None):
        """Runs callback once the preview shows the current text, making the preview first if this tab
        never showed it. A request whose key is already waiting is dropped."""
        if key is not None:
            if key in self._pending:
                return
            self._pending.add(key)

        def run():
            self._pending.discard(key)
            if self.webview is not None:  # not after shutdown()
                callback()

        self._ensure_preview()
        self._push_preview(force=True)  # the preview may be stale while the editor alone is shown
        self._when_preview_settled(run)

    def _write_html(self, target, on_done):
        script = ("JSON.stringify({classes: document.documentElement.className,"
                  # <meta http-equiv="refresh"> in raw HTML would send the reader of the file elsewhere
                  # (its CSP cannot stop that): dropped from a copy, in the DOM, not by a regex.
                  " content: (function (c) { if (!c) return ''; c = c.cloneNode(true);"
                  " c.querySelectorAll('meta').forEach(function (m) { m.remove(); }); return c.outerHTML; })"
                  "(document.getElementById('content')),"
                  " toc: (document.getElementById('toc') || {}).outerHTML || '',"
                  " math: !!document.querySelector('#content .katex')})")

        def written(file, result):
            try:
                file.replace_contents_finish(result)
            except GLib.Error:
                on_done(False)
                return
            on_done(True)

        def rendered(webview, result, _data):
            try:
                data = json.loads(webview.evaluate_javascript_finish(result).to_string())
            except (GLib.Error, ValueError):
                on_done(False)
                return
            page = render.export_page(self.title.rsplit(".", 1)[0], data["classes"], data["content"], data["toc"], data["math"])
            target.replace_contents_bytes_async(
                GLib.Bytes.new(page.encode("utf-8")), None, False, Gio.FileCreateFlags.REPLACE_DESTINATION, None, written
            )

        self.webview.evaluate_javascript(script, -1, None, None, None, rendered, None)

    def _when_preview_settled(self, callback):
        """Runs callback once the preview shows the current text: after any page load in progress has
        finished (a new preview, an HTML reload, a new base folder), and with extra time when math
        or diagrams render asynchronously."""
        if self.webview is None:
            callback()  # the tab was closed meanwhile; callback knows to do nothing
            return
        if not self._preview_ready:
            handler = None

            def finished(_webview, event):
                if event == WebKit.LoadEvent.FINISHED:
                    _webview.disconnect(handler)
                    # The loaded page gets its content pushed next; wait for that as for a ready page.
                    GLib.timeout_add(100, lambda: self._when_preview_settled(callback) and False)

            handler = self.webview.connect("load-changed", finished)
            return
        if self._preview_work.busy:  # a big text is still rendering on the worker
            GLib.timeout_add(50, lambda: self._when_preview_settled(callback) and False)
            return
        delay = 900 if self._async_features else 200
        GLib.timeout_add(delay, lambda: callback() and False)

    @staticmethod
    def _file_printer_name():
        # GTK's file backend names its printer with the translated "Print to File"; asking for it by
        # name avoids enumerating printers, which blocks until network printers have answered.
        name = "Print to File"  # GTK's own string, translated with GTK's catalog (not ours)
        return gettext.dgettext("gtk40", name)

    def _print_settings(self, export_file, printer=None):
        print_settings = Gtk.PrintSettings()
        print_settings.set(Gtk.PRINT_SETTINGS_OUTPUT_BASENAME, self.title.rsplit(".", 1)[0])
        if export_file is not None:
            if printer:
                print_settings.set_printer(printer)
            print_settings.set(Gtk.PRINT_SETTINGS_OUTPUT_FILE_FORMAT, "pdf")
            print_settings.set(Gtk.PRINT_SETTINGS_OUTPUT_URI, export_file.get_uri())
        return print_settings

    def _print_preview(self, window, export_file, on_done):
        operation = WebKit.PrintOperation.new(self.webview)
        if export_file is None:
            operation.set_print_settings(self._print_settings(None))
            operation.run_dialog(window)
            return
        operation.set_print_settings(self._print_settings(export_file, self._file_printer_name()))
        state = {"failed": False}

        def failed(_op, _error):
            # No usable file printer: let the print dialog do it ("Print to File" is offered there).
            state["failed"] = True
            dialog_operation = WebKit.PrintOperation.new(self.webview)
            dialog_operation.set_print_settings(self._print_settings(export_file))
            if on_done is not None:
                on_done(None)
            dialog_operation.run_dialog(window)

        def finished(_op):
            # WebKit emits "finished" after "failed" too; report success only when nothing failed.
            if not state["failed"] and on_done is not None:
                on_done(export_file.query_exists(None))

        operation.connect("failed", failed)
        operation.connect("finished", finished)
        operation.print_()

    def _print_source(self, window, export_file, on_done):
        compositor = GtkSource.PrintCompositor.new_from_view(self.view)
        compositor.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        compositor.set_print_line_numbers(1 if settings.get().get_boolean("show-line-numbers") else 0)
        compositor.set_print_header(True)
        compositor.set_header_format(True, self.title, None, _("Page %N of %Q"))
        operation = Gtk.PrintOperation(allow_async=True)
        operation.set_print_settings(self._print_settings(export_file))

        state = {"begun": False, "done": False}

        def begin(op, context):
            # The compositor prints the buffer's tags too: focus mode's dimmed text must not come out grey.
            state["begun"] = True
            self._printing += 1
            if self._dim_timer:
                GLib.source_remove(self._dim_timer)
                self._dim_timer = 0
            self._update_dim()
            while not compositor.paginate(context):
                pass
            op.set_n_pages(compositor.get_n_pages())

        operation.connect("begin-print", begin)
        operation.connect("draw-page", lambda _op, context, page: compositor.draw_page(context, page))

        def done(_op, result):
            if state["done"]:
                return
            state["done"] = True
            if state["begun"]:
                self._printing -= 1
                self._schedule_dim()
            if on_done is not None:
                on_done(result == Gtk.PrintOperationResult.APPLY)

        operation.connect("done", done)
        try:
            if export_file is not None:
                operation.set_export_filename(export_file.get_path())
                operation.run(Gtk.PrintOperationAction.EXPORT, window)
            else:
                operation.run(Gtk.PrintOperationAction.PRINT_DIALOG, window)
        except GLib.Error:
            done(operation, Gtk.PrintOperationResult.ERROR)  # no "done" comes after a failed run

    # ---------- synchronized scrolling (split view, Markdown) ----------

    def _sync_active(self):
        return self.mode == "split" and self.kind == "markdown" and settings.get().get_boolean("sync-scroll") and self._preview_ready

    def _lock_scroll(self):
        self._scroll_lock_until = GLib.get_monotonic_time() + 150_000

    def _on_editor_scroll(self, adjustment):
        self._update_outline_current()
        if not self._sync_active() or GLib.get_monotonic_time() < self._scroll_lock_until:
            return
        y = adjustment.get_value()
        it, _top = self.view.get_line_at_y(int(y))
        line_y, height = self.view.get_line_yrange(it)
        line = it.get_line() + (min(max((y - line_y) / height, 0.0), 1.0) if height else 0.0)
        if adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - 1:
            line = -1  # at the very bottom: show the end of the preview too
        self._lock_scroll()
        self._run_js(f"window.verso.scrollToLine({line:.3f})")

    def _on_preview_message(self, _manager, value):
        try:
            message = json.loads(value.to_string())  # the page posts a JSON string
        except (TypeError, ValueError):
            return
        if isinstance(message, dict) and message.get("type") in ("copy", "goto"):
            self._on_data_tool_message(message)
            return
        if not isinstance(message, dict) or message.get("type") != "scroll":
            return
        line = message.get("line", 0)
        # Only a finite number: json.loads takes NaN and Infinity, and int() of them raises below.
        if not isinstance(line, (int, float)) or isinstance(line, bool) or not math.isfinite(line):
            return
        self._preview_line = float(line)
        if self.mode == "preview":
            self._update_outline_current()
        if not self._sync_active():
            return
        if GLib.get_monotonic_time() < self._scroll_lock_until:
            return
        adjustment = self.source_scroller.get_vadjustment()
        if line < 0:
            target = adjustment.get_upper() - adjustment.get_page_size()
        else:
            whole = int(line)
            _found, it = self.buffer.get_iter_at_line(min(whole, self.buffer.get_line_count() - 1))
            line_y, height = self.view.get_line_yrange(it)
            target = line_y + (line - whole) * height
        self._lock_scroll()
        adjustment.set_value(max(0, target))

    def _on_data_tool_message(self, message):
        """Data previews: "copy" puts text on the clipboard; "goto" (a click on a tree node in Side by
        Side mode) moves the editor to the node's source line."""
        if message["type"] == "copy":
            text = message.get("text")
            if isinstance(text, str):
                self.get_clipboard().set(text)
            return
        if self.mode != "split" or self.kind not in render.TREE_KINDS:
            return
        text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
        name = self.file.get_basename() if self.file else ""
        line = render.source_line(self.kind, text, name, message.get("path"))
        if line is None:
            return
        _found, it = self.buffer.get_iter_at_line(min(line, self.buffer.get_line_count() - 1))
        self.buffer.place_cursor(it)
        self.view.scroll_to_mark(self.buffer.get_insert(), 0.0, True, 0.0, 0.3)

    def _before_print(self, callback):
        """Lets the page get ready for printing (a long table draws all of its rows), then runs callback."""
        self.webview.evaluate_javascript(
            "window.versoBeforePrint && window.versoBeforePrint(); 0", -1, None, None, None, lambda *_args: callback(), None
        )

    # ---------- outline sidebar (Markdown) ----------

    @property
    def outline_visible(self):
        return self.kind == "markdown" and settings.get().get_boolean("show-outline") and not self._focus_mode

    def _update_outline(self):
        visible = self.outline_visible
        self.split_view.set_show_sidebar(visible)
        if visible:
            self._refresh_outline()
        self._apply_preview_options()

    def _schedule_outline(self):
        if self._outline_timer or not self.outline_visible:
            return
        if self.mode != "edit":
            return  # the preview renders this change too and brings the headings (_on_preview_result)
        delay = worker.adaptive_delay(self.buffer.get_char_count(), OUTLINE_DELAY_MS)
        self._outline_timer = GLib.timeout_add(delay, self._refresh_outline)

    def _refresh_outline(self):
        self._outline_timer = 0
        if self.outline_visible:
            text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
            if worker.in_background(len(text)):
                self._outline_work.request(md.outline, text)
            else:
                self._outline_work.cancel()
                self._show_outline(md.outline(text))
        return GLib.SOURCE_REMOVE

    def _show_outline(self, entries):
        if self._closed or not self.outline_visible:
            return
        self.outline.set_entries(entries)
        self._update_outline_current()

    def _update_outline_current(self):
        """Highlights the section at the top of the editor, or of the preview when only the preview is shown."""
        if not self.outline_visible:
            return
        if self.mode == "preview":
            line = self.buffer.get_line_count() if self._preview_line < 0 else self._preview_line
        else:
            adjustment = self.source_scroller.get_vadjustment()
            it, _top = self.view.get_line_at_y(int(adjustment.get_value()) + 8)
            line = it.get_line()
            if adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - 1:
                # At the end the last headings cannot reach the top: follow the cursor when it is in view.
                cursor = self.buffer.get_iter_at_mark(self.buffer.get_insert())
                cursor_y, _height = self.view.get_line_yrange(cursor)
                if cursor_y >= adjustment.get_value():
                    line = max(line, cursor.get_line())
        self.outline.set_current_line(int(line))

    def focus_outline(self):
        """Keyboard access to the sidebar: the highlighted heading (or the first) takes the focus."""
        if self.outline_visible:
            row = self.outline.list.get_selected_row() or self.outline.list.get_row_at_index(0)
            if row is not None:
                row.grab_focus()

    def focus_text(self):
        self._focus_main()
        return True

    def _focus_main(self):
        if getattr(self.get_root(), "current", self) is not self:
            return  # a document loading in the other pane of a split view must not take the focus
        (self.webview if self.mode == "preview" and self.webview is not None else self.view).grab_focus()

    def go_to_heading(self, line):
        if self.mode in ("edit", "split"):
            _found, it = self.buffer.get_iter_at_line(min(line, self.buffer.get_line_count() - 1))
            self.buffer.place_cursor(it)
            self.view.scroll_to_mark(self.buffer.get_insert(), 0.0, True, 0.0, 0.0)
            self.view.grab_focus()
        if self.mode == "preview" or (self.mode == "split" and not self._sync_active()):
            self._preview_line = float(line)  # the page does not report scrolls it was told to make
            self._run_js(f"window.verso.scrollToLine({int(line)})")
        if self.mode == "preview":
            self._focus_main()

    def _run_js(self, script):
        if self.webview is None:
            return
        self.webview.evaluate_javascript(script, -1, None, None, None, None, None)

    def _on_decide_policy(self, _webview, decision, decision_type):
        if decision_type not in (WebKit.PolicyDecisionType.NAVIGATION_ACTION, WebKit.PolicyDecisionType.NEW_WINDOW_ACTION):
            return False
        action = decision.get_navigation_action()
        uri = action.get_request().get_uri()
        page = uri.split("#", 1)[0]
        if page in (self._base_uri, "about:blank") and ("#" in uri or not self._preview_ready):
            return False  # loading our page or the HTML file itself, or an anchor in it
        decision.ignore()
        if not action.is_user_gesture():
            return True  # iframes, redirects and meta refresh from a file are simply blocked
        where = links.link_target(uri)
        if where == "tab":
            self.emit("open-file", Gio.File.new_for_uri(page))
        elif where == "file":
            Gtk.FileLauncher.new(Gio.File.new_for_uri(page)).launch(self.get_root(), None, self._on_launched)
        elif where == "uri":
            Gtk.UriLauncher.new(uri).launch(self.get_root(), None, self._on_launched)
        else:
            self._toast(_("Verso does not open this kind of link: {link}").format(link=uri[:80]))
        return True

    def _on_launched(self, launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error as error:
            if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                self._toast(_("Could not open the link: {error}").format(error=error.message))

    # ---------- find ----------

    def show_search(self, replace=False):
        surface = self._surface_for_search()
        selection = self.buffer.get_selection_bounds()
        if selection and surface == "buffer":
            start, end = selection
            text = self.buffer.get_text(start, end, False)
            if "\n" not in text:
                self.search_entry.set_text(text)
        if surface == "preview" and self.kind in render.DATA_KINDS:
            # The tree and the table have their own search box, which also finds collapsed or filtered entries.
            if self.search_revealer.get_reveal_child():
                self.hide_search()
            self._search_surface = "buffer"
            self.focus_page_search()
            return
        self._open_find_bar(surface, replace)

    def _open_find_bar(self, surface, replace=False):
        if surface != self._search_surface:
            self._clear_search()
            self._search_surface = surface
        self.replace_toggle.set_visible(surface == "buffer")  # the preview cannot be edited
        self.replace_toggle.set_active(replace and surface == "buffer")
        self.search_revealer.set_reveal_child(True)
        # hide_search cleared the search but kept the entry's text: search for it again.
        if self.search_entry.get_text():
            self._on_search_changed(self.search_entry)
        self.search_entry.grab_focus()
        self.search_entry.select_region(0, -1)

    def hide_search(self):
        self.search_revealer.set_reveal_child(False)
        self._clear_search()
        self._focus_main()

    def _clear_search(self):
        """Removes the highlights of both surfaces; the text stays in the entry for the next Ctrl+F."""
        self.search_settings.set_search_text(None)
        if self.webview is not None:
            self.webview.get_find_controller().search_finish()
        self._preview_matches = self._preview_match = 0
        self._preview_search_stale = False
        self.search_label.set_text("")

    def _search_in_preview(self):
        return self._search_surface == "preview" and self.webview is not None and self.mode != "edit"

    def _on_search_changed(self, entry):
        text = entry.get_text()
        if self._search_in_preview():
            self._search_preview(text)
            return
        self.search_settings.set_search_text(text or None)
        if text:
            self._select_match(forward=True, from_selection_start=True)
        self._update_search_label()

    def _set_case(self, active):
        self.search_settings.set_case_sensitive(active)
        self._on_search_changed(self.search_entry)

    def _on_search_key(self, _controller, keyval, _code, state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.SHIFT_MASK:
            self.find_prev()
            return True
        return False

    def _select_match(self, forward, from_selection_start=False):
        bounds = self.buffer.get_selection_bounds()
        if bounds:
            start, end = bounds
            anchor = start if (from_selection_start or not forward) else end
        else:
            anchor = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        if forward:
            found, match_start, match_end, _wrapped = self.search_context.forward(anchor)
        else:
            found, match_start, match_end, _wrapped = self.search_context.backward(anchor)
        if found:
            self.buffer.select_range(match_start, match_end)
            self.view.scroll_to_iter(match_start, 0.2, False, 0, 0)
        self._update_search_label()

    def find_next(self):
        if self._search_in_preview():
            self._step_preview_match(1)
        else:
            self._select_match(forward=True)

    def find_prev(self):
        if self._search_in_preview():
            self._step_preview_match(-1)
        else:
            self._select_match(forward=False)

    def _update_search_label(self):
        if self._search_in_preview():
            self._update_preview_search_label()
            return
        if not self.search_entry.get_text():
            self.search_label.set_text("")
            return
        total = self.search_context.get_occurrences_count()
        if total < 0:
            return  # still counting
        bounds = self.buffer.get_selection_bounds()
        position = self.search_context.get_occurrence_position(*bounds) if bounds else 0
        self.search_label.set_text(_("{position} of {total}").format(position=max(position, 0), total=total) if total else _("No matches"))

    def replace_one(self):
        if self._text_locked:
            return
        bounds = self.buffer.get_selection_bounds()
        replacement = self.replace_entry.get_text()
        if bounds and self.search_context.get_occurrence_position(*bounds) > 0:
            start, end = bounds
            self.search_context.replace(start, end, replacement, -1)
        self._select_match(forward=True)

    def replace_all(self):
        if self.search_entry.get_text() and not self._text_locked:
            count = self.search_context.replace_all(self.replace_entry.get_text(), -1)
            self._toast(ngettext("Replaced {count} match", "Replaced {count} matches", count).format(count=count))

    # ---------- find in the preview ----------

    def _surface_for_search(self):
        """What Ctrl+F searches: the preview in Preview mode, in Side by Side the side that has the focus."""
        if self.mode == "edit" or self.webview is None:
            return "buffer"
        if self.mode == "preview":
            return "preview"
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        if focus is None:
            return "buffer"
        if focus is self.webview or focus.is_ancestor(self.webview):
            return "preview"
        if focus.is_ancestor(self.search_revealer) and self.search_revealer.get_reveal_child():
            return self._search_surface  # Ctrl+F again from the find bar keeps its side
        return "buffer"

    def _retarget_search(self):
        """After a mode change an open find bar searches the side that is now shown."""
        if not self.search_revealer.get_reveal_child():
            return
        surface = {"edit": "buffer", "preview": "preview"}.get(self.mode, self._search_surface)
        if surface == "preview" and self.kind in render.DATA_KINDS:
            query = self.search_entry.get_text()
            self.search_revealer.set_reveal_child(False)
            self._clear_search()
            self._search_surface = "buffer"
            self.focus_page_search(query)
            return
        if surface != self._search_surface:
            self._open_find_bar(surface)

    def _search_preview(self, text):
        """WebKit find: highlights every match, selects the first and counts them for the label."""
        finder = self.webview.get_find_controller()
        self._preview_matches = self._preview_match = 0
        self._preview_search_stale = False
        self.search_label.set_text("")
        if not text:
            finder.search_finish()
            return
        if not self._preview_ready:
            self._preview_search_stale = True  # searched again in _after_preview_update
            return
        options = WebKit.FindOptions.WRAP_AROUND
        if not self.case_toggle.get_active():
            options |= WebKit.FindOptions.CASE_INSENSITIVE
        finder.search(text, options, PREVIEW_FIND_MAX)
        finder.count_matches(text, options, PREVIEW_FIND_MAX)

    def _step_preview_match(self, step):
        if not self.search_entry.get_text() or self._preview_search_stale:
            return
        finder = self.webview.get_find_controller()
        if step > 0:
            finder.search_next()
        else:
            finder.search_previous()
        # WebKit does not say which match is selected; with wrap around it is easy to follow.
        total = min(self._preview_matches, PREVIEW_FIND_MAX)
        if total and self._preview_match:
            self._preview_match = (self._preview_match - 1 + step) % total + 1
        self._update_preview_search_label()

    def _on_preview_matches_counted(self, _finder, count):
        self._preview_matches = count
        if count and not self._preview_match:
            self._preview_match = 1
        self._update_search_label()

    def _on_preview_text_found(self, _finder, _count):
        if not self._preview_match:
            self._preview_match = 1

    def _on_preview_text_not_found(self, _finder):
        self._preview_matches = self._preview_match = 0
        self._update_search_label()

    def _update_preview_search_label(self):
        if not self.search_entry.get_text() or self._preview_search_stale:
            self.search_label.set_text("")
        elif not self._preview_matches:
            self.search_label.set_text(_("No matches"))
        else:
            total = str(self._preview_matches) if self._preview_matches <= PREVIEW_FIND_MAX else f"{PREVIEW_FIND_MAX}+"
            self.search_label.set_text(_("{position} of {total}").format(position=self._preview_match, total=total))

    def _after_preview_update(self):
        """The page shows the current text: run the searches that waited for it."""
        if self._page_search_pending is not None:
            query, self._page_search_pending = self._page_search_pending, None
            self.focus_page_search(query)
        if self._preview_search_stale and self._search_in_preview() and self.search_revealer.get_reveal_child():
            self._search_preview(self.search_entry.get_text())

    def focus_page_search(self, query=None):
        """Data previews (tree, table): Ctrl+F goes to the page's own search box, which opens collapsed
        nodes and filters rows; WebKit find would only see what is expanded. query replaces its text."""
        if self.webview is None or not self._preview_ready:
            self._page_search_pending = query or ""
            return
        self.webview.grab_focus()
        script = (
            "(function (q) { const box = document.getElementById('json-search'); if (!box) return false;"
            " if (q && box.value !== q) { box.value = q; box.dispatchEvent(new Event('input')); }"
            " box.focus(); box.select(); return true; })(" + json.dumps(query or "") + ")"
        )
        self.webview.evaluate_javascript(script, -1, None, None, None, self._on_page_search_focused, query)

    def _on_page_search_focused(self, webview, result, query):
        try:
            found = webview.evaluate_javascript_finish(result).to_boolean()
        except GLib.Error:
            found = False
        if not found and not self._closed and self.mode != "edit":
            # No search box (the file does not parse): fall back to WebKit find in the page.
            if query:
                self.search_entry.set_text(query)
            self._open_find_bar("preview")

    # ---------- drafts ----------

    def _on_modified_changed(self, *_):
        if not self.buffer.get_modified() and not self._saving:
            self.discard_draft()  # reverted or reloaded: the draft is no longer needed (saves decide in done())
        self.emit("state-changed")

    def _schedule_autosave(self):
        if not settings.get().get_boolean("restore-session"):
            return  # drafts would be deleted unread at the next start
        if self._autosave_timer:
            GLib.source_remove(self._autosave_timer)
        self._autosave_timer = GLib.timeout_add(AUTOSAVE_DELAY_MS, self._autosave)

    def _autosave(self):
        self._autosave_timer = 0
        self.flush_draft()
        return GLib.SOURCE_REMOVE

    def flush_draft(self):
        """Writes the unsaved text to the drafts folder right now (or removes a draft that is not needed)."""
        if self._autosave_timer:
            GLib.source_remove(self._autosave_timer)
            self._autosave_timer = 0
        if self._loading:
            return  # a part of the file is no draft; the file itself is reopened from the session
        if not self.modified:
            self.discard_draft()
            return
        if self.draft_id is None:
            self.draft_id = session.new_draft_id()
            self.emit("state-changed")  # the session has to learn about the new draft
        text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
        session.write_draft_async(self.draft_id, text, self._on_draft_error)

    def _on_draft_error(self, error):
        self._toast(_("Could not keep a backup of unsaved changes: {error}").format(error=error))

    def discard_draft(self):
        if self.draft_id is not None:
            session.delete_draft(self.draft_id)
            self.draft_id = None

    def restore_draft(self, file, text, draft_id, encoding=None, newline=None, etag=None):
        """Brings back a document from the last session together with its unsaved text."""
        self.file = file
        if file is not None:
            self.source_file.set_location(file)
        if encoding:
            self._save_encoding = GtkSource.Encoding.get_from_charset(encoding)
        if newline in ("LF", "CR_LF", "CR"):
            self._save_newline = getattr(GtkSource.NewlineType, newline)
        self._loading = True
        self.buffer.begin_irreversible_action()
        self.buffer.set_text(text)
        self.buffer.end_irreversible_action()
        self._loading = False
        self.draft_id = draft_id
        self.buffer.set_modified(True)
        self.buffer.place_cursor(self.buffer.get_start_iter())
        self._set_kind_from_file()
        self._detect_spell_language()
        self.set_mode(self._default_mode())
        if file is not None:
            # Compare with the file as it was when the draft was written: changes made on disk in
            # the meantime must be reported, not silently overwritten by the next save.
            current = self._query_etag(file)
            self._etag = etag or current
            if etag is not None and current != etag:
                self._show_changed_on_disk()
            self._watch_file()
        self._schedule_preview(immediate=True)
        self.emit("state-changed")

    def session_entry(self):
        """What session.json needs to bring this document back; None for an empty, untouched draft."""
        if self.file is None and not self.modified:
            return None
        if self.modified and self.draft_id is None:
            self.flush_draft()
        newline = {GtkSource.NewlineType.LF: "LF", GtkSource.NewlineType.CR_LF: "CR_LF", GtkSource.NewlineType.CR: "CR"}[self.newline_type]
        return {
            "uri": self.file.get_uri() if self.file else None,
            "draft": self.draft_id if self.modified else None,
            "encoding": self.encoding.get_charset(),
            "newline": newline,
            "etag": self._etag if self.file else None,
            "goal": self.word_goal or None,
            "spell": self._spell_user,
        }

    def shutdown(self):
        """Cleans up after the tab is closed: the running load, the file monitor, timers and the web process."""
        self._closed = True
        self._next_load = None
        if self._load_cancellable is not None:
            self._load_cancellable.cancel()
            self._load_cancellable = None
        if self._autosave_timer:
            GLib.source_remove(self._autosave_timer)
            self._autosave_timer = 0
        if self._spelling_idle:
            GLib.source_remove(self._spelling_idle)
            self._spelling_idle = 0
        if self._table_idle:
            GLib.source_remove(self._table_idle)
            self._table_idle = 0
        if self._focus_handler:
            self.source_scroller.get_hadjustment().disconnect(self._focus_handler)
            self._focus_handler = 0
        self._stop_writing()
        settings.get().disconnect(self._settings_handler)
        completion.shared_words().unregister(self.buffer)
        self.statusbar.shutdown()
        Adw.StyleManager.get_default().disconnect(self._style_handler)
        if self._monitor is not None:
            self._monitor.cancel()
            self._monitor = None
        if self._preview_timer:
            GLib.source_remove(self._preview_timer)
            self._preview_timer = 0
        if self._outline_timer:
            GLib.source_remove(self._outline_timer)
            self._outline_timer = 0
        self._preview_work.close()
        self._outline_work.close()
        if self.webview is not None:
            self.webview.terminate_web_process()
            self.webview = None  # waiting prints and exports see the tab is gone

    # ---------- completion and snippets ----------

    def _build_completion(self):
        """Words from all open documents and, in Markdown, Verso's snippets."""
        completion.install_snippets()
        completion.shared_words().register(self.buffer)
        self.view.connect("push-snippet", completion.on_push_snippet)
        # Ctrl+Space lists words even with interactive word completion off; they go again when the list closes.
        self.view.connect("show-completion", self._on_show_completion)
        self._completion_list = None  # GtkSourceView's list of suggestions, once it has been created
        self._completion_watched = False
        self._completion_asked = 0  # monotonic time of the last Ctrl+Space; 0 when none is pending
        self._snippet_provider = GtkSource.CompletionSnippets()
        self._providers = set()

    def _on_show_completion(self, _view):
        self._completion_asked = GLib.get_monotonic_time()
        self._set_providers(True)
        # A list asked for is a choice to make: Enter takes its first suggestion.
        self.view.get_completion().set_property("select-on-show", True)
        GLib.idle_add(self._watch_completion_list)

    def _completion_shown(self):
        """The list of suggestions is on screen (GtkSourceCompletion tells this only through its widget)."""
        if self._completion_list is None:
            child = self.view.get_first_child()
            while child is not None and type(child).__name__ != "GtkSourceCompletionList":
                child = child.get_next_sibling()
            self._completion_list = child
        return self._completion_list is not None and self._completion_list.get_visible()

    def _completion_picks(self):
        """Enter goes to the completion list: it is on screen with a suggestion selected from the start."""
        return self._completion_shown() and self.view.get_completion().get_property("select-on-show")

    def _watch_completion_list(self):
        """Once the list exists, its closing puts the providers and the selection back to typing mode."""
        self._completion_shown()
        if self._completion_list is not None and not self._completion_watched:
            self._completion_watched = True
            self._completion_list.connect("notify::visible", self._on_completion_visible)
        return False

    def _on_completion_visible(self, completion_list, _pspec):
        if not completion_list.get_visible():
            self._end_completion_request()

    def _end_completion_request(self):
        """Back to typing mode: the providers of the preference, and Enter is a new line again."""
        self._completion_asked = 0
        self.view.get_completion().set_property("select-on-show", False)
        self._set_providers(False)

    def _end_unshown_completion(self):
        """Ctrl+Space with nothing to suggest never shows the list, so its closing cannot end the request:
        the next key does, once the list has had time to appear."""
        if (self._completion_asked and GLib.get_monotonic_time() - self._completion_asked > COMPLETION_WAIT_US
                and not self._completion_shown()):
            self._end_completion_request()

    def _apply_completion(self):
        markdown = self.kind == "markdown"
        self.view.set_enable_snippets(markdown)  # Tab after a snippet's name expands it
        self._set_providers(False)

    def _set_providers(self, on_demand):
        """Attaches the completion providers this document wants now; words and snippets pop up while
        typing only with the Word Completion preference, but always on Ctrl+Space (on_demand)."""
        wanted = set()
        if on_demand or settings.get().get_boolean("word-completion"):
            wanted.add(completion.shared_words())
            if self.kind == "markdown":
                wanted.add(self._snippet_provider)
        view_completion = self.view.get_completion()
        for provider in self._providers - wanted:
            view_completion.remove_provider(provider)
        for provider in wanted - self._providers:
            view_completion.add_provider(provider)
        self._providers = wanted

    # ---------- helpers ----------

    def _toast(self, message):
        window = self.get_root()
        if hasattr(window, "toast"):
            window.toast(message)

    # ---------- Vim keybindings ----------

    VIM_QUIT = {"q", "quit", "q!", "quit!", "close"}
    VIM_SAVE_QUIT = {"wq", "x", "xit", "exit"}

    def _apply_vim(self):
        """Vim keybindings as in GNOME Text Editor: GtkSourceView's Vim input method on a key controller
        that sees the keys before the view (and before the bracket pairing and list continuation)."""
        on = settings.get().get_boolean("vim-mode")
        if on == (self._vim is not None):
            return
        if on:
            im = GtkSource.VimIMContext()
            im.set_client_widget(self.view)
            controller = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            controller.set_im_context(im)
            self.view.add_controller(controller)
            # Left: the mode or the command being typed (":w"); next to it the pending keys ("d2").
            bar = Gtk.Label(css_classes=["caption", "monospace"], margin_start=6, xalign=0)
            keys = Gtk.Label(css_classes=["caption", "monospace", "dim-label"], margin_start=6, margin_end=6)
            im.bind_property("command-bar-text", bar, "label", GObject.BindingFlags.SYNC_CREATE)
            im.bind_property("command-text", keys, "label", GObject.BindingFlags.SYNC_CREATE)
            self.statusbar.prepend(keys)
            self.statusbar.prepend(bar)
            im.connect("execute-command", self._on_vim_command)
            im.connect("write", lambda _im, _view, path: self._vim_write(path))
            im.connect("edit", lambda _im, _view, path: path and self.emit("open-file", self._vim_file(path)))
            if self.view.has_focus():
                im.focus_in()
            # Vim's normal mode edits the buffer itself ("x", "dd"), past the read-only view: while the buffer
            # holds only part of the file its keys stop at the scroller, before the view (Ctrl and Alt pass).
            lock = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            lock.connect("key-pressed", lambda _c, _k, _code, state: self._text_locked
                         and not state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK))
            self.source_scroller.add_controller(lock)
            self._vim = (controller, im, bar, keys, lock)
        else:
            controller, im, bar, keys, lock = self._vim
            self.source_scroller.remove_controller(lock)
            self._vim = None
            im.reset()
            im.set_client_widget(None)
            self.view.remove_controller(controller)
            self.statusbar.remove(bar)
            self.statusbar.remove(keys)
            self.view.set_overwrite(False)  # normal mode draws a block cursor through overwrite mode

    def _vim_file(self, path):
        """The file a path typed after ":w" or ":e" names: relative to this document's folder, as in Vim."""
        path = os.path.expanduser(path)
        if not os.path.isabs(path) and self.file is not None and self.file.get_parent() is not None:
            return self.file.get_parent().resolve_relative_path(path)
        return Gio.File.new_for_path(path)

    def _vim_write(self, path):
        window = self.get_root()
        if path:
            target = self._vim_file(path)
            if target.query_exists(None) and not (self.file is not None and self.file.equal(target)):
                self._toast(_("The file already exists: {name}").format(name=target.get_basename()))
                return
            self.save(target)
        elif hasattr(window, "save_document"):
            window.save_document(self)

    def _on_vim_command(self, _im, command):
        """Commands that close the tab; everything else (":w", ":e", ":s/…/…/", ":42") is GtkSourceView's."""
        name = command.lstrip(":").strip()
        window = self.get_root()
        if not hasattr(window, "tab_view") or name not in self.VIM_QUIT | self.VIM_SAVE_QUIT:
            return False

        def close(ok=True):
            view = window.view_of(self)
            if ok and view is not None:
                view.close_page(view.get_page(self))

        if name.endswith("!"):
            self.buffer.set_modified(False)  # ":q!" drops the changes instead of asking about them
            close()
        elif name in self.VIM_SAVE_QUIT and (self.modified or (name == "wq" and self.file is None)):
            window.save_document(self, close)
        else:
            close()  # a modified document asks first, as when its tab is closed
        return True

    # ---------- typewriter scrolling and dimmed text ----------

    def _build_writing(self):
        """Typewriter scrolling (the cursor line stays in the middle) and, in focus mode, the text
        outside the current sentence or paragraph drawn dimmed."""
        self._typewriter_height = 0  # page height the typewriter margins were computed for
        self._typewriter_idle = 0
        self._margins_idle = 0
        self._center_idle = 0  # focus mode's side margins, recomputed after a resize
        self._typewriter_tick = 0
        self._typewriter_layout = None  # (page height, line height) the margins were computed for
        self._typewriter_from = self._typewriter_to = self._typewriter_start = 0
        self._dim_timer = 0
        self._dimmed = False  # the dim tag is on some text
        self._printing = 0  # source prints running: no dimmed text meanwhile
        self._dim_tag = self.buffer.create_tag(None)
        self.buffer.connect("notify::cursor-position", lambda *_: self._on_cursor_moved())
        vadjustment = self.source_scroller.get_vadjustment()
        vadjustment.connect("changed", lambda *_: self._schedule_typewriter_margins())
        vadjustment.connect("value-changed", lambda *_: self._schedule_dim())
        actions = Gio.SimpleActionGroup()
        for key in ("typewriter-scrolling", "focus-highlight"):
            actions.add_action(settings.get().create_action(key))
        self.insert_action_group("writing", actions)
        self._apply_typewriter()

    def _update_extra_menu(self):
        """The editor's context menu: spelling suggestions, and in focus mode the writing options."""
        menu = Gio.Menu()
        if getattr(self, "spelling", None) is not None:  # made after the first page is shown
            menu.append_section(None, self.spelling.get_menu_model())
        if getattr(self, "_clipboard_menu", None) is not None:
            menu.append_section(None, self._clipboard_menu)
        if self.kind == "markdown" and getattr(self, "_table_menu", None) is not None:
            menu.append_submenu(_("Table"), self._table_menu)
        if getattr(self, "_focus_mode", False):
            section = Gio.Menu()
            section.append(_("Typewriter Scrolling"), "writing.typewriter-scrolling")
            highlight = Gio.Menu()
            for value, label in (("none", _("Nothing")), ("sentence", _("Sentence")), ("paragraph", _("Paragraph"))):
                item = Gio.MenuItem.new(label, None)
                item.set_action_and_target_value("writing.focus-highlight", GLib.Variant.new_string(value))
                highlight.append_item(item)
            section.append_submenu(_("Highlight Current"), highlight)
            menu.append_section(None, section)
        self.view.set_extra_menu(menu)

    def _pointer_pressed(self):
        """A mouse button is down: a click or a drag moves the cursor, and scrolling under the
        pointer would select the wrong text."""
        native, seat = self.view.get_native(), self.view.get_display().get_default_seat()
        pointer = seat.get_pointer() if seat is not None else None
        if native is None or pointer is None or native.get_surface() is None:
            return False
        mask = native.get_surface().get_device_position(pointer)[3]
        return bool(mask & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK | Gdk.ModifierType.BUTTON3_MASK))

    def _on_cursor_moved(self):
        self._schedule_dim()
        if self._typewriter_height and not self._loading and not self._typewriter_idle and not self._pointer_pressed():
            # After GtkTextView has laid out the new text (its validation runs at a higher priority).
            self._typewriter_idle = GLib.idle_add(self._center_cursor)

    def _apply_typewriter(self):
        self._typewriter_layout = None  # recompute the margins
        self._update_typewriter_margins()
        self._on_cursor_moved()

    def _schedule_typewriter_margins(self):
        # "changed" comes while the view is being allocated; new margins then would break its layout.
        if not self._margins_idle and not self._closed:
            self._margins_idle = GLib.idle_add(self._update_typewriter_margins)

    def _update_typewriter_margins(self):
        """With typewriter scrolling, half a page above the first line and below the last one,
        so either can reach the middle of the view."""
        self._margins_idle = 0
        page = int(self.source_scroller.get_vadjustment().get_page_size())
        height = page if settings.get().get_boolean("typewriter-scrolling") else 0
        metrics = self.view.get_pango_context().get_metrics(None, None)
        line = (metrics.get_ascent() + metrics.get_descent()) / Pango.SCALE
        if (height, line) == self._typewriter_layout:  # also changes with the font and the zoom
            return GLib.SOURCE_REMOVE
        self._typewriter_layout = (height, line)
        self._typewriter_height = height
        if height:
            margin = max(10, int((height - line) / 2))
            self.view.set_top_margin(margin)
            self.view.set_bottom_margin(margin)
            self._on_cursor_moved()  # the window was resized or went full screen
        else:
            self.view.set_top_margin(10)
            self.view.set_bottom_margin(120)
        return GLib.SOURCE_REMOVE

    def _center_cursor(self):
        self._typewriter_idle = 0
        view = self.view
        if not self._typewriter_height or not view.get_mapped():
            return GLib.SOURCE_REMOVE
        adjustment = self.source_scroller.get_vadjustment()
        rect = view.get_iter_location(self.buffer.get_iter_at_mark(self.buffer.get_insert()))
        _x, y = view.buffer_to_window_coords(Gtk.TextWindowType.TEXT, rect.x, rect.y)
        # Where the cursor line is now on screen, relative to an animation that may still be running.
        current = adjustment.get_value()
        target = current + y + rect.height / 2 - adjustment.get_page_size() / 2
        target = max(adjustment.get_lower(), min(target, adjustment.get_upper() - adjustment.get_page_size()))
        if self._typewriter_tick:
            target_now = self._typewriter_to
            if abs(target - target_now) < 1:
                return GLib.SOURCE_REMOVE
        elif abs(target - current) < 1:
            return GLib.SOURCE_REMOVE
        clock = view.get_frame_clock()
        if clock is None or not view.get_settings().get_property("gtk-enable-animations"):
            adjustment.set_value(target)
            return GLib.SOURCE_REMOVE
        self._typewriter_from, self._typewriter_to = current, target
        self._typewriter_start = clock.get_frame_time()
        if not self._typewriter_tick:
            self._typewriter_tick = view.add_tick_callback(self._typewriter_step)
        return GLib.SOURCE_REMOVE

    def _typewriter_step(self, _view, clock):
        progress = min(1.0, (clock.get_frame_time() - self._typewriter_start) / (TYPEWRITER_MS * 1000))
        eased = 1 - (1 - progress) ** 3
        self.source_scroller.get_vadjustment().set_value(
            self._typewriter_from + (self._typewriter_to - self._typewriter_from) * eased
        )
        if progress >= 1:
            self._typewriter_tick = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _dim_unit(self):
        unit = settings.get().get_string("focus-highlight")
        return unit if self._focus_mode and not self._printing and unit in ("sentence", "paragraph") else None

    def _schedule_dim(self):
        if not self._dim_timer and not self._closed and (self._dimmed or self._dim_unit()):
            self._dim_timer = GLib.timeout_add(DIM_DELAY_MS, self._update_dim)

    def _dim_color(self):
        """The scheme's text colour (or the view's), faded: readable as text in light and dark schemes alike."""
        scheme = self.buffer.get_style_scheme()
        style = scheme.get_style("text") if scheme is not None else None
        color = None
        if style is not None and style.props.foreground_set:
            color = _rgba(style.props.foreground)
        if color is None:
            color = self.view.get_color()
        color.alpha *= DIM_ALPHA
        return color

    def _update_dim(self):
        """Dims the visible text outside the current sentence or paragraph. Tags change neither the
        text, the modified flag nor the undo history; only the visible lines are tagged."""
        self._dim_timer = 0
        buffer = self.buffer
        if self._dimmed:
            buffer.remove_tag(self._dim_tag, *buffer.get_bounds())
            self._dimmed = False
        unit = self._dim_unit()
        if unit is None or self._loading:
            return GLib.SOURCE_REMOVE
        self._dimmed = True
        visible = self.view.get_visible_rect()
        top = self.view.get_iter_at_location(visible.x, visible.y)[1]
        bottom = self.view.get_iter_at_location(visible.x, visible.y + visible.height)[1]
        top.set_line_offset(0)
        if not bottom.ends_line():
            bottom.forward_to_line_end()
        color = self._dim_color()
        if not color.equal(self._dim_tag.props.foreground_rgba or Gdk.RGBA()):
            self._dim_tag.props.foreground_rgba = color
        # Above the highlighting tags of the language, which are made later and would win.
        top_priority = buffer.get_tag_table().get_size() - 1
        if self._dim_tag.get_priority() != top_priority:
            self._dim_tag.set_priority(top_priority)
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        if not top.compare(cursor) <= 0 <= bottom.compare(cursor):
            buffer.apply_tag(self._dim_tag, top, bottom)  # the cursor is off screen: nothing visible is current
            return GLib.SOURCE_REMOVE
        base = top.get_offset()
        # get_slice keeps one character per embedded object, so offsets match the buffer's.
        start, end = focus.current_range(buffer.get_slice(top, bottom, True), cursor.get_offset() - base, unit)
        buffer.apply_tag(self._dim_tag, top, buffer.get_iter_at_offset(base + start))
        buffer.apply_tag(self._dim_tag, buffer.get_iter_at_offset(base + end), bottom)
        return GLib.SOURCE_REMOVE

    def _stop_writing(self):
        for name in ("_typewriter_idle", "_margins_idle", "_center_idle", "_dim_timer"):
            if getattr(self, name):
                GLib.source_remove(getattr(self, name))
                setattr(self, name, 0)
        if self._typewriter_tick:
            self.view.remove_tick_callback(self._typewriter_tick)
            self._typewriter_tick = 0

    def set_word_goal(self, goal):
        """Word goal of this document (0: none); shown in the status bar and in focus mode."""
        goal = max(0, int(goal or 0))
        if goal == self.word_goal:
            return
        self.word_goal = goal
        self.statusbar.update()
        self.emit("state-changed")  # saved with the session

    # ---------- Markdown tables ----------

    def _build_tables(self):
        """Table editing in Markdown: Tab and Shift+Tab between cells, Enter adds a row, and the
        Table submenu of the context menu (its items show only where they apply)."""
        self._snippet = None  # the last snippet pushed: while it runs, Tab is for its fields
        self.view.connect("push-snippet", lambda _view, snippet, _location: setattr(self, "_snippet", snippet))
        self._table_idle = 0
        self._table_actions = Gio.SimpleActionGroup()
        self._table_menu = Gio.Menu()
        section = None
        for name, label, edit in (*self._table_commands(), ("insert-table", _("Insert Table"), None)):
            action = Gio.SimpleAction(name=name, enabled=False)
            action.connect("activate", lambda *_a, edit=edit: self._edit_table(edit) if edit else self.insert_table())
            self._table_actions.add_action(action)
            if section is None or name in ("insert-column-left", "align-left", "insert-table"):
                section = Gio.Menu()
                self._table_menu.append_section(None, section)
            item = Gio.MenuItem.new(label, f"table.{name}")
            item.set_attribute_value("hidden-when", GLib.Variant.new_string("action-disabled"))
            section.append_item(item)
        self.view.insert_action_group("table", self._table_actions)
        self.buffer.connect("notify::cursor-position", lambda *_: self._schedule_table_actions())
        self.view.connect("notify::editable", lambda *_: self._schedule_table_actions())  # after loading
        # A right click acts on the cell under the pointer: the cursor goes there first.
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._on_secondary_click)
        self.view.add_controller(click)

    def _table_commands(self):
        """(action name, label, edit) of the table commands; edit is a tables function."""
        return (
            ("insert-row-above", _("Insert Row Above"), partial(tables.insert_row, below=False)),
            ("insert-row-below", _("Insert Row Below"), partial(tables.insert_row, below=True)),
            ("delete-row", _("Delete Row"), tables.delete_row),
            ("insert-column-left", _("Insert Column Left"), partial(tables.insert_column, right=False)),
            ("insert-column-right", _("Insert Column Right"), partial(tables.insert_column, right=True)),
            ("delete-column", _("Delete Column"), tables.delete_column),
            ("align-left", _("Align Column Left"), partial(tables.align_column, align="left")),
            ("align-center", _("Align Column Center"), partial(tables.align_column, align="center")),
            ("align-right", _("Align Column Right"), partial(tables.align_column, align="right")),
        )

    def table_commands(self):
        """(label, callback) of the table commands that apply at the cursor, for the command palette:
        the row, column and alignment ones in a table, Insert Table elsewhere."""
        if not self._tables_editable() or self.mode == "preview":
            return []
        if self._table_at_cursor() is None:
            return [] if self._in_literal_block() else [(_("Insert Table"), self.insert_table)]
        return [(label, partial(self._edit_table, edit)) for _name, label, edit in self._table_commands()]

    def _tables_editable(self):
        return self.kind == "markdown" and not self._text_locked and self.view.get_editable()

    def _table_at_cursor(self):
        """(first line, table lines, row, cell, characters of the cell before the cursor) of the
        Markdown table the cursor is in, or None."""
        if not self._tables_editable():
            return None
        buffer = self.buffer
        insert = buffer.get_iter_at_mark(buffer.get_insert())
        start, end = insert.copy(), insert.copy()
        start.set_line_offset(0)
        if not end.ends_line():
            end.forward_to_line_end()
        if "|" not in buffer.get_text(start, end, True):
            return None  # every table line has one: no need to look at the whole document
        line = insert.get_line()
        lines = buffer_lines(buffer)
        for first, last in mdedit.find_tables(lines):
            if first <= line < last:
                cell, offset = mdedit.cell_at(lines[line], insert.get_line_offset())
                return first, lines[first:last], line - first, cell, offset
        return None

    def _replace_lines(self, first, last, new):
        """Lines first to last (exclusive) replaced by the new ones; with none, removed with their line break."""
        buffer = self.buffer
        _found, begin = buffer.get_iter_at_line(first)
        _found, finish = buffer.get_iter_at_line(last - 1)
        if not finish.ends_line():
            finish.forward_to_line_end()
        if not new:
            finish.forward_line()
        buffer.delete(begin, finish)
        if new:
            buffer.insert(begin, "\n".join(new))

    def _edit_table(self, edit, select=False, context=None):
        """Runs edit (a tables function) on the table at the cursor as one undo step and puts the cursor
        in the cell it returns; select: select that cell's text (Tab). False outside a table."""
        context = context or self._table_at_cursor()
        if context is None:
            return False
        first, lines, row, cell, offset = context
        new, (row_to, cell_to) = edit(lines, row, cell)
        buffer = self.buffer
        buffer.begin_user_action()
        if new != lines:
            self._replace_lines(first, first + len(lines), new)
        if new:
            text = new[row_to]
            start, end = tables.cell_range(text, cell_to)
            _found, it = buffer.get_iter_at_line(first + row_to)
            if select:
                bound = it.copy()
                it.set_line_offset(end)
                bound.set_line_offset(start)
                buffer.select_range(it, bound)
            else:
                # Still in the same cell (aligning a column): the cursor keeps its place in the text.
                same = (row_to, cell_to) == (row, cell) and offset and mdedit.split_row(text)[cell_to:cell_to + 1] \
                    == mdedit.split_row(lines[row])[cell:cell + 1]
                it.set_line_offset(mdedit.column_of(text, cell_to, offset) if same else start)
                buffer.place_cursor(it)
        else:
            _found, it = buffer.get_iter_at_line(first)
            buffer.place_cursor(it)
        buffer.end_user_action()
        self.view.scroll_mark_onscreen(buffer.get_insert())
        return True

    def _snippet_running(self):
        """A snippet's fields are still active (GtkSourceView lets go of its buffer when it ends)."""
        return self._snippet is not None and self._snippet.get_property("buffer") is not None

    def _table_tab(self, keyval, state):
        """Tab and Shift+Tab in a table: the next or previous cell, its text selected; Tab in the last
        cell adds a row. A snippet's fields and the completion list keep Tab. In a table a snippet's
        name before the cursor is just a cell's word (table, code, link): Ctrl+Space inserts snippets there."""
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if self._completion_shown() or self._snippet_running():
            return False
        buffer = self.buffer
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            if start.get_line() != end.get_line():
                return False  # several lines: Tab indents them
        step = -1 if keyval == Gdk.KEY_ISO_Left_Tab or state & Gdk.ModifierType.SHIFT_MASK else 1
        return self._edit_table(partial(tables.move, step=step), select=True)

    def _table_enter(self, state):
        """Enter in a table row adds a row below with the cursor in its first cell; on an empty last
        row it leaves the table (the row becomes an empty line), as Enter does in a list."""
        modifiers = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK
        if state & modifiers or self.buffer.get_has_selection() or self._snippet_running():
            return False
        context = self._table_at_cursor()
        if context is None:
            return False
        first, lines, row, _cell, _offset = context
        buffer = self.buffer
        insert = buffer.get_iter_at_mark(buffer.get_insert())
        text = lines[row]
        if row == 0 and insert.get_line_offset() <= len(text) - len(text.lstrip()):
            return False  # before the header: a plain new line moves the table down
        if row >= 2 and row == len(lines) - 1 and tables.is_empty_row(text):
            start = insert.copy()
            start.set_line_offset(0)
            end = start.copy()
            end.forward_to_line_end()
            buffer.begin_user_action()
            buffer.delete(start, end)
            buffer.end_user_action()
            return True
        return self._edit_table(lambda table, at, _cell: tables.insert_row(table, at, 0), context=context)

    def insert_table(self):
        """An empty table of three columns and two rows on the cursor's line, the cursor in its first cell."""
        if not self._tables_editable() or self._table_at_cursor() is not None or self._in_literal_block():
            return
        buffer = self.buffer
        line = buffer.get_iter_at_mark(buffer.get_insert()).get_line()
        lines = buffer_lines(buffer)
        new, header = tables.insertion(lines[line], lines[line - 1] if line else None,
                                       lines[line + 1] if line + 1 < len(lines) else None)
        buffer.begin_user_action()
        self._replace_lines(line, line + 1, new)
        _found, it = buffer.get_iter_at_line(line + header)
        it.set_line_offset(tables.cell_range(new[header], 0)[0])
        buffer.place_cursor(it)
        buffer.end_user_action()
        self.view.scroll_mark_onscreen(buffer.get_insert())

    def _schedule_table_actions(self):
        if self.kind == "markdown" and not self._table_idle:
            self._table_idle = GLib.idle_add(self._update_table_actions)

    def _update_table_actions(self, literal=False):
        """The Table submenu shows the row and column commands in a table and Insert Table elsewhere;
        literal: also hide Insert Table in code blocks (a whole-document scan, so only for a right click)."""
        self._table_idle = 0
        editable = self._tables_editable()
        inside = editable and self._table_at_cursor() is not None
        for name in self._table_actions.list_actions():
            action = self._table_actions.lookup_action(name)
            if name == "insert-table":
                action.set_enabled(editable and not inside and not (literal and self._in_literal_block()))
            else:
                action.set_enabled(inside)
        return False

    def _in_literal_block(self):
        """The cursor's line is in a fenced code block or the front matter."""
        line = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_line()
        return mdedit.literal_lines(buffer_lines(self.buffer))[line]

    def _on_secondary_click(self, _gesture, _presses, x, y):
        """A right click outside the selection puts the cursor where it is, so the Table submenu acts on that cell."""
        if self.kind != "markdown":
            return
        bx, by = self.view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        _found, it = self.view.get_iter_at_location(bx, by)
        buffer = self.buffer
        if buffer.get_has_selection():
            start, end = buffer.get_selection_bounds()
            if it.in_range(start, end):
                return  # Copy and Cut act on the selection
        buffer.place_cursor(it)
        self._update_table_actions(literal=True)

    # ---------- spell check language ----------

    @property
    def spell_language(self):
        """Dictionary code used for this document: the user's choice, else the front matter's `lang:` or the
        detected language when a dictionary for it is installed, else the default for the user's locale."""
        if self._spell_user in (code for code, _name in spellcheck.installed_dictionaries()):
            return self._spell_user
        return self.automatic_spell_language

    @property
    def spell_language_chosen(self):
        """True when the user picked this document's dictionary (False: automatic)."""
        return self._spell_user is not None

    @property
    def automatic_spell_language(self):
        """The dictionary picked without the user: front matter or detected language, else the locale's."""
        codes = [code for code, _name in spellcheck.installed_dictionaries()]
        return spellcheck.match_dictionary(self._spell_hint, codes) or spellcheck.default_dictionary()

    def set_spell_language(self, code):
        """Dictionary for this document (kept in the session); None goes back to the automatic choice."""
        if code == self._spell_user:
            return
        self._spell_user = code
        if code is None:
            self._detect_spell_language()
        self._apply_spell_language()
        self.emit("state-changed")

    def _detect_spell_language(self):
        """Reads the language from Markdown front matter or guesses it from the text; code and data are left alone."""
        prose = self.kind == "markdown" or (self.kind is None and self.buffer.get_language() is None)
        if not prose:
            self._spell_hint, self._spell_hint_front = None, False
        else:
            text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_iter_at_offset(spellcheck.SAMPLE_CHARS), False)
            front = spellcheck.front_matter_language(text) if self.kind == "markdown" else None
            detected = None if front else spellcheck.detect_language(markdown_prose(text) if self.kind == "markdown" else text)
            # Unsure: keep the last guess, so saving a half-written page does not flip the language back
            # (but not a `lang:` that has been removed).
            previous = None if self._spell_hint_front else self._spell_hint
            self._spell_hint, self._spell_hint_front = front or detected or previous, bool(front)
        self._apply_spell_language()

    def _apply_spell_language(self):
        if self.spelling is not None and self.spelling.get_language() != self.spell_language:
            self.spelling.set_language(self.spell_language)
        self.statusbar.update()

    def _on_spelling_language(self, checker, _pspec):
        # Picked in the context menu's Languages submenu: remember it like a choice in the status bar.
        language = checker.get_language()
        if language and language != self.spell_language:
            self._spell_user = language
            self.emit("state-changed")
