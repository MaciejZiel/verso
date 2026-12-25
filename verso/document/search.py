"""The find bar: find and replace in the text, WebKit find in the preview, and the search box of the
data previews (tree and table)."""

import json
from gettext import gettext as _
from gettext import ngettext

from gi.repository import Gdk, GLib, GObject, Gtk, WebKit

from .. import render, shortcuts

PREVIEW_FIND_MAX = 1000  # matches WebKit counts in the preview; more show as "1000+"


class SearchMixin:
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

        self.replace_toggle = Gtk.ToggleButton(icon_name="edit-find-replace-symbolic")
        shortcuts.hint(self.replace_toggle, _("Find and Replace"), "win.replace")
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

    def show_search(self, replace=False):
        if replace and self.mode == "preview":
            self.set_mode("edit")  # the preview cannot be edited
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
        self._entry_opened = surface == "preview"

    def _select_entry_again(self):
        """The match WebKit selects takes the primary selection, and with it the one in the entry: without
        this the next word typed would be added to the old one."""
        if self._entry_opened:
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
        self._entry_opened = False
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
        GLib.idle_add(self._select_entry_again)

    def _on_preview_text_found(self, _finder, _count):
        if not self._preview_match:
            self._preview_match = 1
        GLib.idle_add(self._select_entry_again)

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
