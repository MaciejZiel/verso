"""Typing in the editor: bracket pairing, Markdown list continuation, the bold/italic/code/link
shortcuts, Format (JSON), and word completion with snippets."""

from gettext import gettext as _

from gi.repository import Gdk, GLib, GtkSource

from .. import completion, mdedit, render, settings

COMPLETION_WAIT_US = 500_000  # Ctrl+Space: time the list has to appear before a key ends the request


class EditingMixin:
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
            buffer.insert_at_cursor("\n" + (prefix or ""))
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

    def format_document(self):
        """Ctrl+Shift+I: formats JSON, or in Markdown the table at the cursor (all tables when the
        cursor is in none)."""
        if self._text_locked:
            return
        if self.kind == "markdown":
            self.format_tables()
        else:
            self.format_json()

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
            self._toast(_("Already formatted"))
            return
        # set_text cannot be undone; a delete and an insert in one user action undo with one Ctrl+Z.
        self.buffer.begin_user_action()
        self.buffer.delete(self.buffer.get_start_iter(), self.buffer.get_end_iter())
        self.buffer.insert(self.buffer.get_start_iter(), formatted)
        self.buffer.end_user_action()
        self.buffer.place_cursor(self.buffer.get_start_iter())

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
