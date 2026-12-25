"""Status bar under the editor: word count (document statistics), cursor position (go to line), spell check
language, language, indentation, encoding and line endings. Every item is a button with a popover or menu for this document."""

import re
from gettext import gettext as _
from gettext import ngettext

from gi.repository import Gio, GLib, Gtk, GtkSource, Pango

from . import md, mdedit, render, shortcuts, spellcheck, worker

COUNT_DELAY_MS = 300
COUNT_LIMIT = 2_000_000  # characters; above this the word count would slow typing down
READING_WPM = 230  # average silent reading speed, words per minute
_WORD = re.compile(r"\w+(?:[-'’]\w+)*")
_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n")
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)\]]*(?=\s|$)")

# Encodings offered in the menus; the full list would be overwhelming for most people.
COMMON_ENCODINGS = (
    "UTF-8", "UTF-16", "WINDOWS-1250", "ISO-8859-2", "WINDOWS-1252", "ISO-8859-1", "ISO-8859-15",
    "WINDOWS-1251", "KOI8-R", "WINDOWS-1253", "WINDOWS-1254", "SHIFT_JIS", "EUC-JP", "GB18030", "BIG5", "EUC-KR",
)
NEWLINES = (
    (GtkSource.NewlineType.LF, "LF", lambda: _("Unix and macOS (LF)")),
    (GtkSource.NewlineType.CR_LF, "CRLF", lambda: _("Windows (CRLF)")),
    (GtkSource.NewlineType.CR, "CR", lambda: _("Classic Mac OS (CR)")),
)


_SPACE = re.compile(r"\s")
COUNT_CHUNK = 1 << 16  # characters per regex call: one call over 2 MB holds the GIL for ~180 ms


def count_words(text):
    """Words in text, counted in pieces cut at whitespace (no word contains any), so that a
    count on the worker thread never keeps the main loop from the GIL for long."""
    total, start = 0, 0
    while start < len(text):
        cut = _SPACE.search(text, start + COUNT_CHUNK) if start + COUNT_CHUNK < len(text) else None
        end = cut.start() if cut else len(text)
        total += len(_WORD.findall(text, start, end))
        start = end
    return total


def _count(text, markdown, chars):
    """(words, chars) for the status bar; pure, so big texts are counted on the worker thread."""
    return count_words(markdown_prose(text) if markdown else text), chars


def markdown_prose(text):
    """Markdown without the front matter and fenced code blocks, which are not read as prose."""
    if "```" not in text and "~~~" not in text and not text.startswith("---"):
        return text  # nothing to leave out: skip the line-by-line scan while typing in long documents
    lines = md._split_front_matter(text)[1].split("\n")
    # The leading empty line keeps a "---" rule at the top from being taken for unclosed front matter.
    literal = mdedit.literal_lines(["", *lines])[1:]
    return "\n".join("" if code else line for line, code in zip(lines, literal))


def document_stats(text, markdown=False):
    """Words, characters, lines, paragraphs, sentences and reading time (minutes) of this text.
    For Markdown, words, paragraphs and sentences skip the front matter and fenced code."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    prose = markdown_prose(text) if markdown else text
    paragraphs = [p for p in _PARAGRAPH_BREAK.split(prose) if p.strip()]
    sentences = 0
    for paragraph in paragraphs:
        # Each run of . ! ? ends a sentence; words after the last one (a heading, a list item) count as one more.
        ends = list(_SENTENCE_END.finditer(paragraph))
        sentences += len(ends) + bool(_WORD.search(paragraph, ends[-1].end() if ends else 0))
    words = count_words(prose)
    return {
        "words": words,
        "characters": len(text),
        "characters_no_spaces": len("".join(text.split())),
        "lines": text.count("\n") + 1 if text else 0,
        "paragraphs": len(paragraphs),
        "sentences": sentences,
        "reading_minutes": round(words / READING_WPM),
    }


def format_reading_time(minutes):
    return _("< 1 min") if minutes < 1 else _("{minutes} min").format(minutes=minutes)


def _flat_button(tooltip):
    button = Gtk.MenuButton(css_classes=["flat", "verso-status-button"], tooltip_text=tooltip, always_show_arrow=False)
    button.set_child(Gtk.Label(css_classes=["caption", "numeric"]))
    return button


def _set_label(button, text):
    button.get_child().set_text(text)


class StatusBar(Gtk.Box):
    def __init__(self, document):
        super().__init__(css_classes=["verso-statusbar"], spacing=2)
        self.doc = document
        self._count_timer = 0
        self._syncing_goal = False  # the goal spin button is being set from the document
        self._count_work = worker.Latest(self._show_count)  # counts of big texts run on the worker thread

        self.words = _flat_button(_("Document Statistics"))
        self.words.set_popover(self._stats_popover())
        # Computed only when opened (the full statistics are too slow to redo on every change), and before
        # the popover is shown: changing its contents while it maps makes GTK close it again at once.
        self.words.set_create_popup_func(lambda _button: self._fill_stats())
        self.append(self.words)
        # Word goal: a thin bar here, and in focus mode (no status bar) a quiet count in the editor's corner.
        self.goal_bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=56, visible=False)
        self.goal_bar.update_property([Gtk.AccessibleProperty.LABEL], [_("Word Goal")])
        self.append(self.goal_bar)
        self.goal_badge = Gtk.Label(css_classes=["caption", "numeric", "dim-label"], halign=Gtk.Align.END,
                                    valign=Gtk.Align.END, margin_end=18, margin_bottom=12, visible=False, can_target=False)
        self.append(Gtk.Box(hexpand=True))

        self.position = shortcuts.hint(_flat_button(""), _("Go to Line"), "win.goto-line")
        self.position.set_popover(self._goto_popover())
        self.language = _flat_button(_("Syntax Highlighting"))
        # Built on first use: ~150 rows per document would slow down restoring many tabs.
        self.language.set_create_popup_func(lambda button: button.get_popover() or button.set_popover(self._language_popover()))
        self.indent = _flat_button(_("Indentation"))
        self.indent.set_popover(self._indent_popover())
        self.encoding = _flat_button(_("Encoding"))
        self.encoding.set_menu_model(self._encoding_menu())
        self.newline = _flat_button(_("Line Endings"))
        self.newline.set_menu_model(self._newline_menu())
        for widget in (self.position, self.language, self.indent, self.encoding, self.newline):
            self.append(widget)
        # Shown once the document's spell checker exists (Enchant is slow to start, see Document._schedule_spelling).
        self.spell = _flat_button(_("Spell Check Language"))
        self.spell.set_visible(False)
        self.spell.set_create_popup_func(lambda _button: self._prepare_spell_popover())
        self.insert_child_after(self.spell, self.position)

        self._install_actions()
        buffer = document.buffer
        buffer.connect("notify::cursor-position", lambda *_: self._update_position())
        self._had_selection = False
        buffer.connect("mark-set", self._on_mark_set)
        buffer.connect("changed", lambda *_: self._schedule_count())
        buffer.connect("notify::language", lambda *_: self.update())
        document.connect("state-changed", lambda *_: self.update())
        self.update()

    # ---------- updates ----------

    def update(self):
        self._update_position()
        language = self.doc.buffer.get_language()
        if not self.doc.loading:  # a load takes the language away until it ends (Document._start_load)
            _set_label(self.language, language.get_name() if language else _("Plain Text"))
        view = self.doc.view
        if view.get_insert_spaces_instead_of_tabs():
            label = _("Spaces: {width}").format(width=view.get_tab_width())
        else:
            label = _("Tab Width: {width}").format(width=view.get_tab_width())
        _set_label(self.indent, label)
        _set_label(self.encoding, self.doc.encoding.get_charset())
        newline = self.doc.newline_type
        _set_label(self.newline, next(short for kind, short, _label in NEWLINES if kind == newline))
        self.newline_action.set_state(GLib.Variant.new_string(next(short for kind, short, _l in NEWLINES if kind == newline)))
        # The loader sets the encoding, line endings and modified flag when it finishes: a choice made
        # before that would be lost (reopening with another encoding is queued, so it stays available).
        self.save_encoding_action.set_enabled(not self.doc.loading)
        self.newline_action.set_enabled(not self.doc.loading)
        self._update_spell()
        self._schedule_count()

    def _update_position(self):
        if self.doc.loading:
            return  # the loader moves the cursor with every block it inserts; update() follows at the end
        buffer = self.doc.buffer
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        line = cursor.get_line() + 1
        column = self.doc.view.get_visual_column(cursor) + 1
        _set_label(self.position, _("Ln {line}, Col {column}").format(line=line, column=column))

    def _on_mark_set(self, buffer, _iter, mark):
        # Plain cursor movement does not change the word count; only selections do.
        if mark.get_name() in ("insert", "selection_bound"):
            has_selection = buffer.get_has_selection()
            if has_selection or self._had_selection:
                self._schedule_count()
            self._had_selection = has_selection

    def _schedule_count(self, immediate=False):
        if self._count_timer:
            GLib.source_remove(self._count_timer)
            self._count_timer = 0
        if self.doc.loading:
            return  # counting a part of the file is wasted work; update() counts it when it has loaded
        if immediate:
            self._update_count()
        else:
            delay = worker.adaptive_delay(self.doc.buffer.get_char_count(), COUNT_DELAY_MS)
            self._count_timer = GLib.timeout_add(delay, self._update_count)

    def _countable(self):
        return self.doc.buffer.get_char_count() <= COUNT_LIMIT and self.doc.kind not in render.DATA_KINDS

    def _update_count(self):
        self._count_timer = 0
        buffer = self.doc.buffer
        if not self._countable():
            self._count_work.cancel()
            self.words.popdown()
            self.words.set_visible(False)
            self.goal_bar.set_visible(False)
            self.goal_badge.set_visible(False)
            return GLib.SOURCE_REMOVE
        bounds = buffer.get_selection_bounds()
        chars = bounds[1].get_offset() - bounds[0].get_offset() if bounds else None
        text = buffer.get_text(*(bounds or buffer.get_bounds()), False)
        markdown = self.doc.kind == "markdown"
        if worker.in_background(len(text)):
            self._count_work.request(_count, text, markdown, chars)
        else:
            self._count_work.cancel()
            self._show_count(_count(text, markdown, chars))
        return GLib.SOURCE_REMOVE

    def _show_count(self, result):
        """result: (words, selected characters or None for the whole document)."""
        words, chars = result
        if chars is not None:
            text = ngettext("{count} word selected", "{count} words selected", words).format(count=words)
            text += " · " + ngettext("{count} character", "{count} characters", chars).format(count=chars)
            self._update_goal(None)  # the bar and the corner count keep the last total
        else:
            text = ngettext("{count} word", "{count} words", words).format(count=words)
            self._update_goal(words)
            if self.doc.word_goal:
                text = goal_text(words, self.doc.word_goal)
        _set_label(self.words, text)
        self.words.set_visible(True)

    def _update_goal(self, total):
        """The goal bar, and in focus mode the count in the editor's corner; total None: only which are shown."""
        goal = self.doc.word_goal
        self.goal_bar.set_visible(bool(goal))
        self.goal_badge.set_visible(bool(goal) and self.doc._focus_mode)
        if goal and total is not None:
            self.goal_bar.set_fraction(min(1.0, total / goal))
            self.goal_badge.set_text(goal_text(total, goal))

    def shutdown(self):
        self._count_work.close()
        if self._count_timer:
            GLib.source_remove(self._count_timer)
            self._count_timer = 0

    # ---------- document statistics ----------

    def _stats_popover(self):
        self.stats_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.stats_list.update_property([Gtk.AccessibleProperty.LABEL], [_("Document Statistics")])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        self.stats_header = Gtk.Box(spacing=12, margin_start=12, margin_end=12)
        box.append(self.stats_header)
        box.append(self.stats_list)
        self.goal_spin = Gtk.SpinButton.new_with_range(0, 1_000_000, 100)
        self.goal_spin.set_tooltip_text(_("0 means no goal"))
        self.goal_spin.update_property([Gtk.AccessibleProperty.LABEL], [_("Word Goal")])
        self.goal_spin.connect("value-changed", self._on_goal_changed)
        goal_row = Gtk.Box(spacing=12, margin_top=6, margin_start=12, margin_end=6)
        goal_row.append(Gtk.Label(label=_("Word Goal"), xalign=0, hexpand=True))
        goal_row.append(self.goal_spin)
        box.append(goal_row)
        popover = Gtk.Popover(child=box)
        return popover

    def _on_goal_changed(self, spin):
        if not self._syncing_goal:
            self.doc.set_word_goal(int(spin.get_value()))

    def _fill_stats(self):
        self._syncing_goal = True
        self.goal_spin.set_value(self.doc.word_goal)
        self._syncing_goal = False
        buffer = self.doc.buffer
        markdown = self.doc.kind == "markdown"
        whole = document_stats(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False), markdown)
        bounds = buffer.get_selection_bounds()
        columns = [whole, document_stats(buffer.get_text(*bounds, False), markdown)] if bounds else [whole]
        names = [_("Document"), _("Selection")][:len(columns)]
        value_sizes = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _c in columns]
        name_size = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        def cells(box, first, values, css):
            label = Gtk.Label(label=first, xalign=0, hexpand=True, css_classes=css)
            name_size.add_widget(label)
            box.append(label)
            for value, size in zip(values, value_sizes):
                label = Gtk.Label(label=value, xalign=1, css_classes=[*css, "numeric"])
                size.add_widget(label)
                box.append(label)

        while child := self.stats_header.get_first_child():
            self.stats_header.remove(child)
        cells(self.stats_header, "", names, ["caption-heading", "dim-label"])
        self.stats_list.remove_all()
        rows = (
            (_("Words"), "words"), (_("Characters"), "characters"), (_("Characters without spaces"), "characters_no_spaces"),
            (_("Lines"), "lines"), (_("Paragraphs"), "paragraphs"), (_("Sentences"), "sentences"), (_("Reading time"), "reading_minutes"),
        )
        for title, key in rows:
            if key == "reading_minutes":
                values = [format_reading_time(stats[key]) for stats in columns]
            else:
                values = [str(stats[key]) for stats in columns]
            box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
            cells(box, title, values, [])
            # Rows are focusable, so the arrow keys and a screen reader go through the numbers.
            row = Gtk.ListBoxRow(child=box, activatable=False)
            row.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [", ".join([title, *(f"{name} {value}" for name, value in zip(names, values))])],
            )
            self.stats_list.append(row)

    # ---------- go to line ----------

    def _goto_popover(self):
        self.goto_entry = Gtk.Entry(placeholder_text=_("Line or line:column"), width_chars=18, input_purpose=Gtk.InputPurpose.DIGITS)
        self.goto_entry.connect("activate", self._on_goto)
        box = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        box.append(self.goto_entry)
        go = Gtk.Button(label=_("Go"), css_classes=["suggested-action"])
        go.connect("clicked", self._on_goto)
        box.append(go)
        popover = Gtk.Popover(child=box)
        popover.connect("show", lambda *_: (self.goto_entry.set_text(""), self.goto_entry.grab_focus()))
        return popover

    def show_goto(self):
        if not self.get_visible():
            # Ctrl+L works with the status bar turned off: show it just while the popover is open.
            self.set_visible(True)
            popover = self.position.get_popover()
            handler = None

            def restore(*_):
                popover.disconnect(handler)
                self.doc._update_statusbar_visibility()

            handler = popover.connect("closed", restore)
        self.position.popup()

    def _on_goto(self, *_):
        line, column = parse_goto(self.goto_entry.get_text(), self.doc.buffer.get_line_count())
        if line is None:
            self.goto_entry.add_css_class("error")
            return
        self.goto_entry.remove_css_class("error")
        self.position.popdown()
        buffer = self.doc.buffer
        _found, target = buffer.get_iter_at_line(line - 1)
        if column:
            # Columns count visually (tabs expand), like the status label.
            while not target.ends_line() and self.doc.view.get_visual_column(target) < column - 1:
                target.forward_char()
        buffer.place_cursor(target)
        self.doc.view.scroll_to_iter(target, 0.25, True, 0, 0.5)
        self.doc.view.grab_focus()

    # ---------- language ----------

    def _language_popover(self):
        self.language_search = Gtk.SearchEntry(placeholder_text=_("Search Languages"))
        self.language_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
        manager = GtkSource.LanguageManager.get_default()
        languages = [manager.get_language(i) for i in manager.get_language_ids()]
        languages = sorted((lang for lang in languages if lang and not lang.get_hidden()), key=lambda l: l.get_name().lower())
        for language in [None, *languages]:
            row = Gtk.ListBoxRow()
            row.set_child(Gtk.Label(label=language.get_name() if language else _("Plain Text"), xalign=0, margin_start=6))
            row.language = language
            row.search_text = (f"{language.get_name()} {language.get_id()} {language.get_section()}" if language else _("Plain Text")).lower()
            self.language_list.append(row)
        self.language_list.set_filter_func(
            lambda row: self.language_search.get_text().lower() in row.search_text
        )
        self.language_search.connect("search-changed", lambda *_: self.language_list.invalidate_filter())
        self.language_search.connect("activate", lambda *_: self._pick_first_language())
        self.language_list.connect("row-activated", lambda _l, row: self._set_language(row.language))
        scroller = Gtk.ScrolledWindow(min_content_height=320, min_content_width=240, child=self.language_list)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.language_search)
        box.append(scroller)
        popover = Gtk.Popover(child=box)
        popover.connect("show", lambda *_: (self.language_search.set_text(""), self.language_search.grab_focus()))
        return popover

    def _pick_first_language(self):
        child = self.language_list.get_first_child()
        while child is not None:
            if child.get_child_visible():
                self._set_language(child.language)
                return
            child = child.get_next_sibling()

    def _set_language(self, language):
        self.language.popdown()
        self.doc.buffer.set_language(language)

    # ---------- spell check language ----------

    def _update_spell(self):
        spelling = self.doc.spelling
        # No dictionary at all (no code to show): libspelling checks nothing, so there is nothing to choose.
        code = self.doc.spell_language if spelling is not None and spelling.get_enabled() else None
        if not code:
            self.spell.popdown()
        self.spell.set_visible(bool(code))
        if code:
            _set_label(self.spell, code)

    def _spell_popover(self):
        self.spell_search = Gtk.SearchEntry(placeholder_text=_("Search Dictionaries"))
        self.spell_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["navigation-sidebar"])
        self.spell_list.update_property([Gtk.AccessibleProperty.LABEL], [_("Spell Check Language")])
        names = dict(spellcheck.installed_dictionaries())
        codes = sorted(spellcheck.main_dictionaries(list(names)), key=lambda code: (names[code].lower(), code))
        for code in [None, *codes]:
            name = names[code] if code else _("Automatic")
            box = Gtk.Box(spacing=6, margin_start=6)
            check = Gtk.Image(icon_name="object-select-symbolic")
            box.append(check)
            box.append(Gtk.Label(label=name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            code_label = Gtk.Label(label=code or "", css_classes=["caption", "dim-label"])
            box.append(code_label)
            row = Gtk.ListBoxRow(child=box)
            row.code, row.check, row.code_label = code, check, code_label
            row.search_text = f"{name} {code or ''}".lower()
            self.spell_list.append(row)
        self.spell_list.set_filter_func(lambda row: self.spell_search.get_text().lower() in row.search_text)
        self.spell_search.connect("search-changed", lambda *_: self.spell_list.invalidate_filter())
        self.spell_search.connect("activate", lambda *_: self._pick_first_spell())
        self.spell_list.connect("row-activated", lambda _l, row: self._set_spell(row.code))
        scroller = Gtk.ScrolledWindow(max_content_height=320, propagate_natural_height=True, min_content_width=300,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.spell_list)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.spell_search)
        box.append(scroller)
        popover = Gtk.Popover(child=box)
        popover.connect("show", lambda *_: self.spell_search.grab_focus())
        return popover

    def _prepare_spell_popover(self):
        """Marks the current choice before the popover opens (built on first use)."""
        if self.spell.get_popover() is None:
            self.spell.set_popover(self._spell_popover())
        self.spell_search.set_text("")
        current = self.doc.spell_language if self.doc.spell_language_chosen else None
        row = self.spell_list.get_first_child()
        while row is not None:
            row.check.set_opacity(1 if row.code == current else 0)
            if row.code is None:
                row.code_label.set_text(self.doc.automatic_spell_language or "")
            row = row.get_next_sibling()

    def _pick_first_spell(self):
        row = self.spell_list.get_first_child()
        while row is not None:
            if row.get_child_visible():
                self._set_spell(row.code)
                return
            row = row.get_next_sibling()

    def _set_spell(self, code):
        self.spell.popdown()
        self.doc.set_spell_language(code)

    # ---------- indentation ----------

    def _indent_popover(self):
        self.spaces_toggle = Gtk.CheckButton(label=_("Spaces"))
        self.tabs_toggle = Gtk.CheckButton(label=_("Tabs"), group=self.spaces_toggle)
        self.width_spin = Gtk.SpinButton.new_with_range(1, 16, 1)
        width_row = Gtk.Box(spacing=12)
        width_row.append(Gtk.Label(label=_("Width"), hexpand=True, xalign=0))
        width_row.append(self.width_spin)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        for widget in (self.spaces_toggle, self.tabs_toggle, Gtk.Separator(), width_row):
            box.append(widget)
        popover = Gtk.Popover(child=box)
        popover.connect("show", self._sync_indent_popover)
        self.spaces_toggle.connect("toggled", self._on_indent_changed)
        self.width_spin.connect("value-changed", self._on_indent_changed)
        return popover

    def _sync_indent_popover(self, *_):
        self._syncing = True
        view = self.doc.view
        (self.spaces_toggle if view.get_insert_spaces_instead_of_tabs() else self.tabs_toggle).set_active(True)
        self.width_spin.set_value(view.get_tab_width())
        self._syncing = False

    def _on_indent_changed(self, *_):
        if getattr(self, "_syncing", False):
            return
        self.doc.set_indent_override(self.spaces_toggle.get_active(), int(self.width_spin.get_value()))
        self.update()

    # ---------- encoding and line endings ----------

    def _install_actions(self):
        group = Gio.SimpleActionGroup()
        self.save_encoding_action = save_as = Gio.SimpleAction.new("save-encoding", GLib.VariantType.new("s"))
        save_as.connect("activate", lambda _a, value: self.doc.set_save_encoding(GtkSource.Encoding.get_from_charset(value.get_string())))
        reopen = Gio.SimpleAction.new("reopen-encoding", GLib.VariantType.new("s"))
        reopen.connect("activate", lambda _a, value: self.doc.reopen_with_encoding(GtkSource.Encoding.get_from_charset(value.get_string())))
        self.newline_action = Gio.SimpleAction.new_stateful("newline", GLib.VariantType.new("s"), GLib.Variant.new_string("LF"))
        self.newline_action.connect("change-state", self._on_newline)
        for action in (save_as, reopen, self.newline_action):
            group.add_action(action)
        self.insert_action_group("status", group)

    def _encoding_menu(self):
        menu = Gio.Menu()
        names = {e.get_charset(): e for e in GtkSource.Encoding.get_all()}
        for title, action in ((_("Save With Encoding"), "status.save-encoding"), (_("Reopen With Encoding"), "status.reopen-encoding")):
            section = Gio.Menu()
            for charset in COMMON_ENCODINGS:
                encoding = names.get(charset)
                if encoding is None:
                    continue
                item = Gio.MenuItem.new(f"{encoding.get_name()} ({charset})", None)
                item.set_action_and_target_value(action, GLib.Variant.new_string(charset))
                section.append_item(item)
            menu.append_section(title, section)
        return menu

    def _newline_menu(self):
        menu = Gio.Menu()
        for _kind, short, label in NEWLINES:
            item = Gio.MenuItem.new(label(), None)
            item.set_action_and_target_value("status.newline", GLib.Variant.new_string(short))
            menu.append_item(item)
        return menu

    def _on_newline(self, action, value):
        kind = next(kind for kind, short, _l in NEWLINES if short == value.get_string())
        self.doc.set_newline_type(kind)
        # The state follows the document, which may have refused the change.
        current = self.doc.newline_type
        action.set_state(GLib.Variant.new_string(next(short for k, short, _l in NEWLINES if k == current)))


def goal_text(count, goal):
    """'512 / 1000 words': progress towards the word goal of the document."""
    return ngettext("{count} / {goal} word", "{count} / {goal} words", goal).format(count=count, goal=goal)


def parse_goto(text, line_count):
    """'12' or '12:5' → (line, column); clamps the line to the document; (None, None) if invalid."""
    match = re.fullmatch(r"\s*(\d+)\s*(?:[:,.]\s*(\d+))?\s*", text or "")
    if not match:
        return None, None
    line = max(1, min(int(match.group(1)), line_count))
    column = int(match.group(2)) if match.group(2) else 0
    return line, column

