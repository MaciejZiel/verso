"""One tab: a GtkSourceView editor with its file, the preview beside it, and the outline.

Document holds the state of the tab and its file (loading, saving, watching it on disk, drafts); the
rest is split by concern into mixins in this package, which use the widgets and fields made in
Document.__init__."""

import json
from gettext import gettext as _
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
gi.require_version("GtkSource", "5")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, GtkSource  # noqa: E402

from .. import completion, editorconfig, history, md, mdedit, render, session, settings, worker  # noqa: E402
from ..outline import Outline, reading_offset  # noqa: E402
from ..preferences import resolve_scheme  # noqa: E402
from ..statusbar import COMMON_ENCODINGS, StatusBar  # noqa: E402
from ..steady import Steady, content_width  # noqa: E402
from .clipboard import ClipboardMixin  # noqa: E402
from .editing import EditingMixin  # noqa: E402
from .focusmode import FocusModeMixin  # noqa: E402
from .preview import PreviewMixin, _preview_accent, _preview_background  # noqa: E402
from .printing import PrintingMixin  # noqa: E402
from .search import SearchMixin  # noqa: E402
from .spelling import SpellingMixin  # noqa: E402
from .table_editing import TablesMixin  # noqa: E402
from .vim import VimMixin  # noqa: E402

OUTLINE_DELAY_MS = 300
NARROW = "max-width: 680sp"  # of one document
CURSOR_SCROLL_US = 400_000  # a scroll this soon after a cursor move keeps the cursor in view
AUTOSAVE_DELAY_MS = 1500
DELETE_CHECK_MS = 500  # a file reported deleted is looked for again after this (some saves replace it)

# Windows code pages first: they are supersets of the ISO ones for printable text, and files from
# Windows are far more common. GtkSourceView's own order makes cp1250 Polish text look broken.
_WINDOWS_FIRST = {"ISO-8859-1": "WINDOWS-1252", "ISO-8859-15": "WINDOWS-1252", "ISO-8859-2": "WINDOWS-1250",
                  "ISO-8859-5": "WINDOWS-1251", "ISO-8859-7": "WINDOWS-1253", "ISO-8859-9": "WINDOWS-1254"}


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


class Document(EditingMixin, TablesMixin, ClipboardMixin, SearchMixin, PreviewMixin, PrintingMixin, SpellingMixin, FocusModeMixin, VimMixin, Gtk.Box):

    __gsignals__ = {
        # The title, path, modified state or view mode changed.
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # A link in the preview to another file with a preview (.md, .json…): open it in a new tab.
        "open-file": (GObject.SignalFlags.RUN_FIRST, None, (Gio.File,)),
    }

    _untitled_counter = 0

    def __init__(self):
        Gtk.Box.__init__(self, orientation=Gtk.Orientation.VERTICAL)  # the mixins have no __init__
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
        self._match = None  # the search result to select once the file is read
        self.open_at = (0, 0)  # the place to come back to once the file is read, see `place`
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
        self._preview_line = 0.0  # line being read in the preview, as reported by the page
        self._outline_stale = False  # the text changed and its headings are not read again yet
        self._heading_after_render = None  # line the preview scrolls to once it shows the changed text
        self._cursor_moved = 0  # monotonic µs; the outline follows the cursor until the text is scrolled
        self._outline_by_cursor = False
        self._outline_wants_focus = False
        self._zoom = 1.0
        self._focus_mode = False
        self._focus_handler = 0
        self._focus_layout = None  # (width, character width) the margins were computed for
        self.word_goal = 0  # words the writer aims for in this document; 0: none (kept in the session)
        self._entry_opened = False  # the find bar was just opened: its text is selected, to be typed over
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
        self.preview_box = Gtk.Box(hexpand=True, vexpand=True, visible=False, css_classes=["view"])  # the color of the page to come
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
        self.outline.connect("move-section", lambda _o, index, step: self.move_section(index, step))
        self.outline.connect("undo", lambda _o, redo: self._undo_from_outline(redo))
        self.outline.can_move = lambda index, step: self._section_move(index, step) is not None
        outline_keys = Gtk.EventControllerKey()
        outline_keys.connect("key-pressed", lambda _c, keyval, _code, _state: keyval == Gdk.KEY_Escape and self._leave_outline())
        self.outline.add_controller(outline_keys)
        self.steady = Steady(self.paned)
        self.split_view = Adw.OverlaySplitView(
            sidebar=self.outline, content=self.steady, show_sidebar=False, min_sidebar_width=180, max_sidebar_width=280
        )
        # In a narrow window the outline lies over the text, opened with F9, instead of squeezing it.
        width = Adw.BreakpointBin(child=self.split_view, width_request=200, height_request=100, hexpand=True, vexpand=True)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(NARROW))
        narrow.add_setter(self.split_view, "collapsed", True)
        width.add_breakpoint(narrow)
        self.append(width)
        self.split_view.connect("notify::collapsed", lambda *_: self._show_outline_sidebar(steady=False))
        self.split_view.connect("notify::show-sidebar", lambda *_: self.emit("state-changed"))  # the header button
        self.statusbar = StatusBar(self)
        self.append(self.statusbar)
        self._vim = None  # (key controller, Vim input method, status labels, lock controller) while Vim keybindings are on
        self._apply_vim()
        self.editor_overlay.add_overlay(self.statusbar.goal_badge)

        style = Adw.StyleManager.get_default()
        self._style_handlers = [style.connect(f"notify::{name}", lambda *_: self._apply_theme())
                                for name in ("dark", "accent-color-rgba")]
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
        self.buffer.connect("notify::cursor-position", self._on_cursor_for_outline)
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
        # The preview's web process and the dictionaries take longer to start than the whole window.
        self._when_drawn(self._on_shown)

    def _when_drawn(self, callback):
        window = self.get_root()
        window.when_drawn(callback) if hasattr(window, "when_drawn") else callback()

    def _on_shown(self):
        if not self.get_mapped():
            return  # another tab was chosen meanwhile
        if self.mode != "edit" and self.webview is None:
            self._ensure_preview()
            self._focus_main()  # set_mode could not focus the preview while it did not exist
        # Normally once the preview has loaded (_on_load_changed); this is the fallback.
        self._schedule_spelling(delay=0 if self.mode == "edit" else 2000)

    # ---------- file ----------

    @property
    def title(self):
        if self.file is None:
            return _("New Document {number}").format(number=self.untitled_number) if self.untitled_number > 1 else _("New Document")
        return render.readable(self.file.get_basename())

    @property
    def subtitle(self):
        if self.file is None:
            return _("Draft")
        parent = self.file.get_parent()
        path = parent.get_path() if parent else None
        if not path:
            return self.file.get_uri()
        return render.shorten_home(render.readable(path))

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
    def text_locked(self):
        return self._text_locked or not self.view.get_editable()

    @property
    def text(self):
        return self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)

    def replace_text(self, text):
        """Another text for the whole document, as one step that can be undone; the cursor stays on its line."""
        line = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_line()
        self._replace_range(0, self.buffer.get_char_count(), text)
        self.buffer.place_cursor(self.buffer.get_iter_at_line(min(line, self.buffer.get_line_count() - 1))[1])
        self.view.scroll_to_mark(self.buffer.get_insert(), 0.1, False, 0.0, 0.0)

    def show_match(self, match):
        """Goes to a folder.Match; a file still loading opens there."""
        if self._loading:
            self.open_at, self._match = (match.offset, match.line), match
            return
        # The search read the file on disk: the text here may have changes that are not saved.
        found, text, offset = match.text[match.start:match.start + match.length], self.text, match.offset
        if text[offset:offset + len(found)] != found:
            places = [place for place in (text.rfind(found, 0, offset), text.find(found, offset)) if place >= 0]
            if not places:
                return
            offset = min(places, key=lambda place: abs(place - offset))
        start = self.buffer.get_iter_at_offset(offset)
        line = start.get_line()
        self.buffer.select_range(self.buffer.get_iter_at_offset(offset + len(found)), start)
        self.view.scroll_to_mark(self.buffer.get_insert(), 0.0, True, 0.0, 0.3)
        if self.kind == "markdown" and self.mode == "preview":
            self._preview_line = float(line)
            self._heading_after_render = line
            self._schedule_preview(immediate=True)

    @property
    def loading(self):
        return self._loading

    @property
    def is_blank(self):
        return self.file is None and not self.modified and self.buffer.get_char_count() == 0

    def load(self, file, encoding=None, start=None):
        """Reads the file through GtkSource.FileLoader: detects encoding, line endings and compression.
        start(read): calls read() when the time has come; until then the tab counts as loading."""
        if self._closed:
            return
        if self._loading:
            # Two loaders must not fill one buffer: stop the running one, start this when it has stopped.
            self._next_load = (file, encoding)
            if self._load_cancellable is not None:
                self._load_cancellable.cancel()
            return
        if self.kind is not None:
            self.open_at = self.place  # a reload: closing the tab before its end must not lose the place
        self._start_load(file, encoding, self.file, start)

    @property
    def place(self):
        """(cursor offset, line being read): what a reopened tab needs to look as it did."""
        if self._loading:
            return self.open_at  # the buffer holds only a part of the file
        cursor = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        return cursor.get_offset(), int(self._preview_line) if self.mode == "preview" else cursor.get_line()

    def _start_load(self, file, encoding, previous, start=None):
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
        self._load_cancellable = cancellable = Gio.Cancellable()

        def read():  # cancelled before it began: ends in _on_loaded all the same
            loader.load_async(GLib.PRIORITY_DEFAULT, cancellable, None, None, self._on_loaded, (previous, offset))

        start(read) if start is not None else read()
        if previous is None:
            self._expect_preview(file)

    def _expect_preview(self, file):
        """The name already tells that the file opens as a preview: shows the empty page, not an empty editor,
        and starts the web process while the file is being read. _on_loaded sets the mode itself."""
        kind = render.kind_of(file.get_basename() or "")
        mode = settings.get().get_string(settings.default_mode_key(kind)) if kind else "edit"
        self.editor_box.set_visible(mode != "preview")
        self.preview_box.set_visible(mode != "edit")
        if mode != "edit":
            # Not at once: of several files opened together only the last one is shown.
            self._when_drawn(lambda: GLib.idle_add(self._start_expected_preview, priority=GLib.PRIORITY_DEFAULT))

    def _start_expected_preview(self):
        if self._loading and self.webview is None and self.get_mapped():
            self._ensure_preview()
        return GLib.SOURCE_REMOVE

    def _nothing_loaded(self, previous):
        if previous is None:
            self.set_mode(self.mode)  # not the preview that _expect_preview made room for
        else:
            self.emit("state-changed")  # a failed reload leaves the view alone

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
                    self._nothing_loaded(previous)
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
                    self.open_at, self._match = (0, 0), None  # an empty tab is used again for the next file
                    self._nothing_loaded(previous)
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
            offset, line = self.open_at
            self.buffer.place_cursor(self.buffer.get_iter_at_offset(min(offset, self.buffer.get_char_count())))
            if offset:
                self.view.scroll_to_mark(self.buffer.get_insert(), 0.0, True, 0.0, 0.3)
            if line and self.kind == "markdown":
                self._preview_line = float(line)
                self._heading_after_render = line
        match, self.open_at, self._match = self._match, (0, 0), None
        if match is not None and pending is None:
            self.show_match(match)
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
        self._keep_version_on_disk(target)
        saved_text = self.text if self._keeps_history(target) else None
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
            if saved_text is not None:
                history.add_later(target.get_uri(), saved_text)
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

    @staticmethod
    def _keeps_history(target):
        return settings.get().get_boolean("file-history") and target.get_path() is not None

    def _keep_version_on_disk(self, target):
        """The file as it is before Verso writes to it: the start of its history, or what another program wrote."""
        if not self._keeps_history(target):
            return
        path = Path(target.get_path())
        try:
            stat = path.stat()
            data = path.read_bytes() if stat.st_size <= history.MAX_BYTES else None
        except OSError:
            return  # a new file
        own = self.source_file.get_encoding()  # not always the one of a file it is saved over
        charsets = [encoding.get_charset() for encoding in ([own] if own else []) + candidate_encodings()]
        text = history.text_of_file(data, charsets) if data else None
        if text:
            history.add_later(target.get_uri(), text, when=stat.st_mtime, before_save=True)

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
        # The text is now the only copy: it counts as unsaved (kept as a draft, asked about on closing),
        # unless it is a damaged reading (cut short or with replaced characters) that must not reach the disk.
        if not self._text_locked:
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
        elif key == "accent-color":
            self._apply_theme()
        elif key in ("preview-theme", "preview-width", "preview-use-style-font", "preview-font"):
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

    # ---------- view ----------

    def show_goto(self):
        if self.mode == "preview":
            self.set_mode("edit")
        self.statusbar.show_goto()

    def _default_mode(self):
        if not self.kind:
            return "edit"
        return settings.get().get_string(settings.default_mode_key(self.kind))

    def set_mode(self, mode):
        if mode != "edit" and not self.kind:
            mode = "edit"
        self.mode = mode
        self.editor_box.set_visible(mode in ("edit", "split"))
        self._update_statusbar_visibility()
        self.preview_box.set_visible(mode in ("split", "preview"))
        if mode != "edit" and self.webview is None and self.get_mapped():
            self._when_drawn(self._on_shown)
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
            self.webview.set_background_color(_preview_background(dark))
        if self._preview_ready:
            self._run_js(f"window.verso.setDark({json.dumps(dark)}); window.verso.setAccent({json.dumps(_preview_accent(dark))})")
        self._schedule_dim()

    def _on_buffer_changed(self, *_):
        self._change_serial += 1
        self._outline_stale = True
        if not self._loading:
            self._schedule_autosave()
            self._schedule_preview()
            self._schedule_outline()

    # ---------- outline sidebar (Markdown) ----------

    @property
    def outline_visible(self):
        return self.kind == "markdown" and settings.get().get_boolean("show-outline") and not self._focus_mode

    def _update_outline(self):
        visible = self.outline_visible
        self._show_outline_sidebar()
        if visible:
            self._refresh_outline()
        self._apply_preview_options()

    def _show_outline_sidebar(self, steady=True):
        shown = self.outline_visible and not self.split_view.get_collapsed()
        if self.steady.waiting:
            if shown != self.split_view.get_show_sidebar():
                return  # it is on its way there
            self.steady.settle()  # turned back before it started
        moves = shown != self.split_view.get_show_sidebar() and not self.split_view.get_collapsed()

        def move():
            self.split_view.set_show_sidebar(shown)
            focus, self._outline_wants_focus = self._outline_wants_focus, False
            if shown and focus:
                self.outline.focus_current()

        if moves and steady:
            panes = self.text_panes()
            self.steady.slide(lambda: content_width(self.split_view, shown), move, panes, self.measure_text)
        else:
            move()
        self.split_view.set_enable_show_gesture(self.outline_visible)

    def text_panes(self):
        return [pane for pane in (self.editor_box, self.preview_box) if pane.get_visible()]

    def measure_text(self, pane, width, done):
        """For Steady: where the text starts in a pane, once it is laid out for this width (None: now)."""
        if pane is self.preview_box and self.webview is not None and self._preview_ready:
            self.measure_preview(width, done)
        else:
            done(0)

    def toggle_narrow_outline(self):
        """F9 in a narrow window with the outline turned on: opens or closes it over the text.
        False when the window has room for it, so there is nothing to open."""
        if not self.outline_visible or not self.split_view.get_collapsed():
            return False
        shown = not self.split_view.get_show_sidebar()
        self.split_view.set_show_sidebar(shown)
        if shown:
            self.focus_outline()
        else:
            self.focus_text()
        return True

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
        self._outline_stale = False
        self.outline.set_entries(entries)
        self._update_outline_current()

    def _update_outline_current(self, scrolled=False):
        """Highlights the section being read, or the one being written in after the cursor moved."""
        if not self.outline_visible or self._outline_stale:
            return  # _show_outline calls again with headings that match the text
        if self.mode == "preview":
            self.outline.set_current_line(int(self._preview_line))
            return
        if scrolled and GLib.get_monotonic_time() - self._cursor_moved > CURSOR_SCROLL_US:
            self._outline_by_cursor = False  # not a scroll that only keeps the cursor in view
        adjustment = self.source_scroller.get_vadjustment()
        value, page = adjustment.get_value(), adjustment.get_page_size()
        end = adjustment.get_upper() - page
        if self._outline_by_cursor or end < 1:
            cursor = self.buffer.get_iter_at_mark(self.buffer.get_insert())
            cursor_y, height = self.view.get_line_yrange(cursor)
            if value - height <= cursor_y <= value + page:
                self.outline.set_current_line(cursor.get_line())
                return
        it, _top = self.view.get_line_at_y(int(value + reading_offset(value, page, end)))
        self.outline.set_current_line(it.get_line())

    def _on_cursor_for_outline(self, *_):
        self._cursor_moved = GLib.get_monotonic_time()
        self._outline_by_cursor = True
        self._update_outline_current()

    def _section_move(self, index, step):
        """The edit that moves a section (mdedit.move_section), or None when it cannot move there."""
        if self._text_locked or not self.view.get_editable() or not 0 <= index < len(self.outline.entries):
            return None
        text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
        headings, top_level = md.sections(text)
        shown = self.outline.entries
        if index >= len(headings) or headings[index][:3] != tuple(shown[index][:3]):
            return None  # the outline is a moment behind the text
        edit = mdedit.move_section(text, headings, top_level, index, step)
        if edit is None:
            return None
        start, end, replacement, _offset = edit
        after = md.outline(text[:start] + replacement + text[end:])

        def names(entries):
            return sorted((level, title) for level, _anchor, title, _line in entries)

        # An unclosed code block, for one, would swallow the section that comes to stand after it.
        return edit if names(after) == names(headings) else None

    def move_section(self, index, step):
        """Swaps a heading and everything under it with the section before or after it, as one undo step."""
        edit = self._section_move(index, step)
        if edit is None:
            return
        self._replace_range(*edit[:3])
        self._after_outline_edit(self.buffer.get_iter_at_offset(edit[3]))

    def _undo_from_outline(self, redo):
        """Ctrl+Z and Ctrl+Shift+Z with the focus in the outline, as after moving a section there."""
        if self._text_locked or not (self.buffer.get_can_redo() if redo else self.buffer.get_can_undo()):
            return
        if redo:
            self.buffer.redo()
        else:
            self.buffer.undo()
        self._after_outline_edit(self.buffer.get_iter_at_mark(self.buffer.get_insert()))

    def _after_outline_edit(self, place):
        """Shows the place of an edit made from the outline and keeps the focus there, for the next one."""
        line = place.get_line()
        self.buffer.place_cursor(place)
        self._refresh_outline_now()
        self.view.scroll_to_mark(self.buffer.get_insert(), 0.0, True, 0.0, 0.0)
        if self.mode == "preview" or (self.mode == "split" and not self._sync_active()):
            self._preview_line = float(line)
            self._heading_after_render = line
            self._schedule_preview(immediate=True)
        self.outline.choose_line(line)

    def insert_toc(self):
        """Puts a table of contents at the cursor, or brings the one in the document up to date."""
        if self.kind != "markdown" or self._text_locked or not self.view.get_editable():
            return
        text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
        line = md.line_after_block(text, self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_line())
        edit = mdedit.table_of_contents(text, md.outline(text), line, md.toc_marks(text))
        if edit is not None:
            self._replace_range(*edit)
        else:
            self._toast(_("Nothing to change in the table of contents"))

    def _replace_range(self, start, end, text):
        self.buffer.begin_user_action()
        self.buffer.delete(self.buffer.get_iter_at_offset(start), self.buffer.get_iter_at_offset(end))
        self.buffer.insert(self.buffer.get_iter_at_offset(start), text)
        self.buffer.end_user_action()

    def _refresh_outline_now(self):
        if self.outline_visible:
            self._outline_work.cancel()
            text = self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)
            self._show_outline(md.outline(text))

    def focus_outline(self):
        """Keyboard access to the sidebar: the highlighted heading (or the first) takes the focus."""
        if self.outline_visible:
            if self.steady.held and not self.split_view.get_show_sidebar():
                self._outline_wants_focus = True  # it is about to slide in
            else:
                self.outline.focus_current()

    def _leave_outline(self):
        if self.split_view.get_collapsed():
            self.split_view.set_show_sidebar(False)
        return self.focus_text()

    def focus_text(self):
        self._focus_main()
        return True

    def _focus_main(self):
        if getattr(self.get_root(), "current", self) is not self:
            return  # a document loading in the other pane of a split view must not take the focus
        (self.webview if self.mode == "preview" and self.webview is not None else self.view).grab_focus()

    def go_to_heading(self, line):
        if self.split_view.get_collapsed():
            self.split_view.set_show_sidebar(False)  # it covers the text
        if self.mode in ("edit", "split"):
            _found, it = self.buffer.get_iter_at_line(min(line, self.buffer.get_line_count() - 1))
            self.buffer.place_cursor(it)
            self.view.scroll_to_mark(self.buffer.get_insert(), 0.0, True, 0.0, 0.0)
            self.view.grab_focus()
        if self.mode == "preview" or (self.mode == "split" and not self._sync_active()):
            self._preview_line = float(line)  # the page does not report scrolls it was told to make
            self._run_js(f"window.verso.scrollToLine({int(line)}, true)")
        if self.mode == "preview":
            self._focus_main()

    # ---------- drafts and session ----------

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
        for handler in self._style_handlers:
            Adw.StyleManager.get_default().disconnect(handler)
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

    # ---------- helpers ----------

    def toast(self, message):
        self._toast(message)

    def _toast(self, message):
        window = self.get_root()
        if hasattr(window, "toast"):
            window.toast(message)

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
            for value, label in (("none", _("Whole Text")), ("sentence", _("Current Sentence")), ("paragraph", _("Current Paragraph"))):
                item = Gio.MenuItem.new(label, None)
                item.set_action_and_target_value("writing.focus-highlight", GLib.Variant.new_string(value))
                highlight.append_item(item)
            section.append_submenu(_("Focus On"), highlight)
            menu.append_section(None, section)
        self.view.set_extra_menu(menu)
