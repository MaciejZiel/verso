"""Spell checking with libspelling: the checker of each document and its dictionary, picked by the user
or from the front matter's `lang:` or the language of the text."""

from gi.repository import GLib, Spelling

from .. import render, settings, spellcheck
from ..statusbar import markdown_prose


class SpellingMixin:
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
        if not self.get_mapped():
            return GLib.SOURCE_REMOVE  # the tab is no longer shown; _on_map asks again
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
