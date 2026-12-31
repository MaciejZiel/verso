"""Preferences dialog. Every control is bound straight to GSettings, so changes apply immediately."""

from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GObject, Gtk, GtkSource, Pango

from . import compat, defaultapp, history, settings, shortcuts
from .settings import MODES


def resolve_scheme(scheme_id, dark):
    """The light or dark variant of a style scheme, using the variant metadata that schemes ship."""
    manager = GtkSource.StyleSchemeManager.get_default()
    scheme = manager.get_scheme(scheme_id) or manager.get_scheme("Adwaita")
    if scheme is None:
        return None
    variant = scheme.get_metadata("variant")
    other = scheme.get_metadata("dark-variant" if dark else "light-variant")
    if other and variant == ("light" if dark else "dark"):
        return manager.get_scheme(other) or scheme
    return scheme


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self):
        super().__init__(title=_("Preferences"), search_enabled=True)
        self.prefs = settings.get()
        self.add(self._editor_page())
        self.add(self._behavior_page())
        self.add(self._preview_page())
        self.add(self._shortcuts_page())

    # ---------- helpers ----------

    def _switch(self, key, title, subtitle=None):
        row = Adw.SwitchRow(title=title)
        if subtitle:
            row.set_subtitle(subtitle)
        self.prefs.bind(key, row, "active", Gio.SettingsBindFlags.DEFAULT)
        return row

    def _spin(self, key, title, lower, upper):
        row = Adw.SpinRow.new_with_range(lower, upper, 1)
        row.set_title(title)
        self.prefs.bind(key, row, "value", Gio.SettingsBindFlags.DEFAULT)
        return row

    def _mode_row(self, key, title):
        labels = {"edit": _("Edit"), "split": _("Side by Side"), "preview": _("Preview")}
        return self._choice_row(key, title, [(mode, labels[mode]) for mode in MODES])

    # ---------- pages ----------

    def _editor_page(self):
        page = Adw.PreferencesPage(title=_("Appearance"), icon_name="applications-graphics-symbolic")

        colors = Adw.PreferencesGroup(title=_("Colors"))
        colors.add(self._choice_row("color-scheme", _("Color Scheme"), [
            ("system", _("Follow System")), ("light", _("Light")), ("dark", _("Dark")),
        ]))
        colors.add(self._accent_row())
        page.add(colors)

        schemes = Adw.PreferencesGroup(title=_("Editor Style"))
        self.scheme_box = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            column_spacing=12,
            row_spacing=12,
            min_children_per_line=2,
            max_children_per_line=4,
        )
        schemes.add(self.scheme_box)
        # Global objects outlive the dialog: disconnect when it closes, or closed dialogs stay alive.
        style = Adw.StyleManager.get_default()
        dark_handler = style.connect("notify::dark", lambda *_: self._fill_schemes())
        scheme_handler = self.prefs.connect("changed::style-scheme", lambda *_: self._mark_scheme())
        self.connect("closed", lambda *_: (style.disconnect(dark_handler), self.prefs.disconnect(scheme_handler)))
        self._fill_schemes()
        page.add(schemes)

        font = Adw.PreferencesGroup(title=_("Font"))
        use_system = self._switch("use-system-font", _("Use System Font"))
        font.add(use_system)
        font.add(self._font_row("custom-font", _("Editor Font"), use_system, self._monospace_filter()))
        spacing = Adw.SpinRow.new_with_range(1.0, 2.5, 0.05)
        spacing.set_title(_("Line Spacing"))
        spacing.set_digits(2)
        self.prefs.bind("line-height", spacing, "value", Gio.SettingsBindFlags.DEFAULT)
        font.add(spacing)
        page.add(font)

        display = Adw.PreferencesGroup(title=_("Display"))
        display.add(self._switch("show-line-numbers", _("Line Numbers")))
        display.add(self._switch("highlight-current-line", _("Highlight Current Line")))
        display.add(self._switch("show-map", _("Overview Map"), _("A miniature of the document next to the scrollbar")))
        display.add(self._switch("show-whitespace", _("Show Spaces and Tabs")))
        display.add(self._switch("show-statusbar", _("Status Bar"), _("Word count, cursor position, language, indentation and encoding")))
        display.add(self._switch("show-outline", _("Outline"), shortcuts.with_key(_("Sidebar with the headings of Markdown documents"), "win.outline")))
        margin = Adw.ExpanderRow(title=_("Right Margin"), show_enable_switch=True)
        self.prefs.bind("show-right-margin", margin, "enable-expansion", Gio.SettingsBindFlags.DEFAULT)
        margin.add_row(self._spin("right-margin-position", _("Margin Position"), 20, 250))
        display.add(margin)
        page.add(display)
        return page

    def _behavior_page(self):
        page = Adw.PreferencesPage(title=_("Behavior"), icon_name="document-edit-symbolic")

        indent = Adw.PreferencesGroup(title=_("Indentation"))
        indent.add(self._spin("tab-width", _("Tab Width"), 1, 16))
        indent.add(self._switch("insert-spaces", _("Insert Spaces Instead of Tabs")))
        indent.add(self._switch("auto-indent", _("Automatic Indentation")))
        page.add(indent)

        editing = Adw.PreferencesGroup(title=_("Editing"))
        editing.add(self._switch("auto-pair", _("Close Brackets and Quotes"), _("Typing ( [ { \" ' inserts the closing character")))
        editing.add(self._switch("word-completion", _("Word Completion"),
                                 _("Suggest words and snippets while typing; Ctrl+Space shows them at any time")))
        editing.add(self._switch("wrap-lines", _("Wrap Lines")))
        editing.add(self._switch("spellcheck", _("Check Spelling")))
        editing.add(self._switch("vim-mode", _("Vim Keybindings"), _("Modal editing with normal, insert and command modes")))
        page.add(editing)

        page.add(self._writing_group())

        session = Adw.PreferencesGroup(title=_("Session"))
        session.add(self._switch("restore-session", _("Restore Session"), _("Reopen the documents from last time")))
        page.add(session)

        versions = Adw.PreferencesGroup(title=_("File History"))
        versions.add(self._switch("file-history", _("Keep Earlier Versions"),
                                  _("A copy each time you save a file, stored only on this computer")))
        page.add(versions)
        delete = compat.ButtonRow(title=_("Delete All Earlier Versions…"))
        delete.add_css_class("destructive-action")
        delete.connect("activated", lambda *_: self._confirm_clear_history())
        clearing = Adw.PreferencesGroup()
        clearing.add(delete)
        page.add(clearing)
        opening = defaultapp.preferences_group(lambda text: self.add_toast(Adw.Toast(title=text)))
        if opening is not None:
            page.add(opening)
        return page

    def _confirm_clear_history(self):
        dialog = Adw.AlertDialog(heading=_("Delete All Earlier Versions?"),
                                 body=_("Your files stay as they are, but you can no longer go back to how they were. This cannot be undone."))
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("delete", _("_Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: response == "delete" and history.clear())
        dialog.present(self)

    def _choice_row(self, key, title, choices):
        """ComboRow over a GSettings <choices> key; choices is a list of (value, label)."""
        values = [value for value, _label in choices]
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new([label for _value, label in choices]))
        current = self.prefs.get_string(key)
        row.set_selected(values.index(current) if current in values else 0)
        row.connect("notify::selected", lambda r, _p: self.prefs.set_string(key, values[r.get_selected()]))
        return row

    def _preview_page(self):
        page = Adw.PreferencesPage(title=_("Preview"), icon_name="view-reveal-symbolic")
        look = Adw.PreferencesGroup(title=_("Appearance"))
        look.add(self._choice_row("preview-theme", _("Style"), [
            ("github", _("GitHub")), ("document", _("Document")), ("reader", _("Reader")),
            ("book", _("Book")), ("newspaper", _("Newspaper")), ("technical", _("Technical")),
        ]))
        look.add(self._choice_row("preview-width", _("Text Width"), [
            ("narrow", _("Narrow")), ("normal", _("Normal")), ("wide", _("Wide")), ("full", _("Full Width")),
        ]))
        style_font = self._switch("preview-use-style-font", _("Use the Font of the Style"))
        look.add(style_font)
        look.add(self._font_row("preview-font", _("Preview Font"), style_font))
        page.add(look)
        key = shortcuts.label("win.toggle-view")
        modes = Adw.PreferencesGroup(
            title=_("Default View"),
            description=_("How files open; {key} switches at any time").format(key=key) if key else "",
        )
        modes.add(self._mode_row("default-mode-markdown", _("Markdown")))
        modes.add(self._mode_row("default-mode-data", _("JSON and Data Files")))
        modes.add(self._mode_row("default-mode-web", _("HTML and SVG")))
        page.add(modes)
        pages = Adw.PreferencesGroup(title=_("Printing and PDF"))
        pages.add(self._choice_row("page-margins", _("Page Margins"), [
            ("narrow", _("Small")), ("normal", _("Medium")), ("wide", _("Large")),
        ]))
        pages.add(self._switch("page-numbers", _("Page Numbers"), _("At the bottom of exported PDF files")))
        page.add(pages)
        split = Adw.PreferencesGroup(title=_("Side by Side"))
        split.add(self._switch("sync-scroll", _("Synchronized Scrolling"), _("The preview follows the editor and the other way round")))
        page.add(split)
        return page

    # ---------- style schemes ----------

    def _fill_schemes(self):
        self.scheme_box.remove_all()
        dark = Adw.StyleManager.get_default().get_dark()
        manager = GtkSource.StyleSchemeManager.get_default()
        seen = set()
        for scheme_id in manager.get_scheme_ids():
            scheme = resolve_scheme(scheme_id, dark)
            if scheme is None or scheme.get_id() in seen:
                continue
            seen.add(scheme.get_id())
            preview = GtkSource.StyleSchemePreview.new(scheme)
            preview.connect("activate", self._on_scheme_activated)
            self.scheme_box.append(preview)
        self._mark_scheme()

    def _mark_scheme(self):
        dark = Adw.StyleManager.get_default().get_dark()
        current = resolve_scheme(self.prefs.get_string("style-scheme"), dark)
        child = self.scheme_box.get_first_child()
        while child is not None:
            preview = child.get_child()
            preview.set_selected(current is not None and preview.get_scheme().get_id() == current.get_id())
            child = child.get_next_sibling()

    def _on_scheme_activated(self, preview):
        self.prefs.set_string("style-scheme", preview.get_scheme().get_id())

    # ---------- font ----------

    @staticmethod
    def _monospace_filter():
        return Gtk.CustomFilter.new(lambda family: isinstance(family, Pango.FontFamily) and family.is_monospace())

    def _font_row(self, key, title, unless, font_filter=None):
        """A font to choose while the switch `unless` is off."""
        row = Adw.ActionRow(title=title)
        dialog = Gtk.FontDialog(title=title)
        if font_filter is not None:
            dialog.set_filter(font_filter)
        button = Gtk.FontDialogButton(dialog=dialog, valign=Gtk.Align.CENTER, level=Gtk.FontLevel.FONT)
        button.set_font_desc(Pango.FontDescription.from_string(self.prefs.get_string(key)))

        def chosen(*_args):
            desc = button.get_font_desc()
            if desc is not None:
                self.prefs.set_string(key, desc.to_string())

        button.connect("notify::font-desc", chosen)
        row.add_suffix(button)
        row.set_activatable_widget(button)
        unless.bind_property("active", row, "sensitive", GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.INVERT_BOOLEAN)
        return row

    # ---------- colours ----------

    def _accent_row(self):
        names = {
            "system": _("Follow System"), "blue": _("Blue"), "teal": _("Teal"), "green": _("Green"), "yellow": _("Yellow"),
            "orange": _("Orange"), "red": _("Red"), "pink": _("Pink"), "purple": _("Purple"), "slate": _("Slate"),
        }
        row = Adw.PreferencesRow(title=_("Accent Color"), activatable=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(Gtk.Label(label=_("Accent Color"), xalign=0))
        swatches = compat.WrapBox(child_spacing=8, line_spacing=8)
        current, first = self.prefs.get_string("accent-color"), None
        for name, title in names.items():
            swatch = Gtk.CheckButton(css_classes=["verso-accent", f"verso-accent-{name}"], tooltip_text=title, active=name == current)
            swatch.update_property([Gtk.AccessibleProperty.LABEL], [title])
            swatch.set_group(first)
            first = first or swatch
            swatch.connect("toggled", lambda s, name=name: s.get_active() and self.prefs.set_string("accent-color", name))
            swatches.append(swatch)
        box.append(swatches)
        row.set_child(box)
        return row

    # ---------- shortcuts ----------

    def _shortcuts_page(self):
        page = Adw.PreferencesPage(title=_("Shortcuts"), icon_name="input-keyboard-symbolic")
        self.shortcut_rows, groups = {}, {}
        for section, title, _accels, action in shortcuts.SHORTCUTS:
            if action is None:
                continue
            if section not in groups:
                groups[section] = Adw.PreferencesGroup(title=_(section))
                page.add(groups[section])
            row = Adw.ActionRow(title=_(title), activatable=True)
            row.reset = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text=_("Use the Default Shortcut"),
                                   valign=Gtk.Align.CENTER, css_classes=["flat"])
            row.reset.connect("clicked", lambda _b, action=action: self._reset_shortcut(action))
            row.keys = compat.ShortcutLabel(disabled_text=_("Off"), valign=Gtk.Align.CENTER)
            row.add_suffix(row.reset)
            row.add_suffix(row.keys)
            row.connect("activated", lambda _r, action=action: ShortcutDialog(action).present(self))
            self.shortcut_rows[action] = row
            groups[section].add(row)
        self.reset_all = compat.ButtonRow(title=_("Reset All Shortcuts"))
        self.reset_all.connect("activated", lambda _r: shortcuts.set_own(dict.fromkeys(shortcuts.DEFAULTS)))
        group = Adw.PreferencesGroup()
        group.add(self.reset_all)
        page.add(group)
        handler = self.prefs.connect("changed::shortcuts", lambda *_: self._show_shortcuts())
        self.connect("closed", lambda *_: self.prefs.disconnect(handler))
        self._show_shortcuts()
        return page

    def _show_shortcuts(self):
        own = shortcuts.own()
        for action, row in self.shortcut_rows.items():
            accels = shortcuts.accels_for(action)
            row.keys.set_accelerator(accels[0] if accels else "")
            row.reset.set_visible(action in own)
        self.reset_all.set_sensitive(bool(own))

    def _reset_shortcut(self, action):
        """Back to the built-in keys; a command that took one of them meanwhile loses it."""
        changes: dict[str, list[str] | None] = {action: None}
        for accel in shortcuts.DEFAULTS[action]:
            other = shortcuts.taken_by(accel, action)
            if other:
                changes[other] = shortcuts.without(other, accel)
        shortcuts.set_own(changes)

    # ---------- writing ----------

    def _writing_group(self):
        group = Adw.PreferencesGroup(title=_("Writing"))
        group.add(self._switch("typewriter-scrolling", _("Typewriter Scrolling"), _("Keep the line with the cursor in the middle of the editor")))
        row = self._choice_row("focus-highlight", _("Focus On"), [
            ("none", _("Whole Text")), ("sentence", _("Current Sentence")), ("paragraph", _("Current Paragraph")),
        ])
        key = shortcuts.label("win.focus-mode")
        row.set_subtitle(_("In focus mode ({key}) the rest of the text is dimmed").format(key=key) if key else "")
        group.add(row)
        return group


class ShortcutDialog(Adw.Dialog):
    """Waits for the new shortcut of one command."""

    def __init__(self, action):
        super().__init__(title=_("Set Shortcut"), content_width=380, content_height=300)
        self.action, self.accel = action, None
        self.app = Gio.Application.get_default()
        self.status = Adw.StatusPage(title=_(shortcuts.TITLES[action]), css_classes=["compact"])
        self.keys = compat.ShortcutLabel(halign=Gtk.Align.CENTER, visible=False)
        self.take = Gtk.Button(label=_("Use It Here"), halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"], visible=False)
        self.take.connect("clicked", lambda _b: self._set())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(self.keys)
        box.append(self.take)
        self.status.set_child(box)
        view = Adw.ToolbarView(content=self.status)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self._say(_("Press the new shortcut. Backspace turns the shortcut off, Esc cancels."))
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        shortcuts.suspend(self.app)
        self.connect("closed", lambda *_: shortcuts.apply(self.app))

    def _say(self, text):
        self.status.set_description(text)

    def _on_key(self, controller, keyval, code, state):
        found, _keys, keyvals = self.get_display().map_keycode(code)
        keyval = shortcuts.latin_key(keyval, keyvals if found else [])
        event = controller.get_current_event()
        consumed = event.get_consumed_modifiers() if event is not None else Gdk.ModifierType(0)
        return self.press(keyval, state, consumed)

    def press(self, keyval, state, consumed=Gdk.ModifierType(0)):
        plain = not state & Gtk.accelerator_get_default_mod_mask()
        if plain and keyval == Gdk.KEY_Escape:
            self.close()
            return True
        if plain and keyval == Gdk.KEY_BackSpace:
            shortcuts.set_own({self.action: []})
            self.close()
            return True
        if self.take.get_visible() and plain and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space, Gdk.KEY_Tab):
            return False  # for the button
        accel = shortcuts.from_key(keyval, state, consumed)
        if accel is None:
            if plain and Gdk.keyval_to_unicode(keyval):
                self._say(_("A shortcut needs Ctrl, Alt or Super, or a function key."))
            return True
        other = shortcuts.taken_by(accel, self.action)
        self.accel = accel
        self.keys.set_accelerator(accel)
        self.keys.set_visible(True)
        self.take.set_visible(bool(other))
        if other is None:
            self._set()
        elif other:
            self._say(_("Already used by “{command}”.").format(command=_(shortcuts.TITLES[other])))
            self.take.grab_focus()
        else:
            self._say(_("The text editor needs this shortcut. Try another one."))
        return True

    def _set(self):
        changes = {self.action: [self.accel]}
        other = shortcuts.taken_by(self.accel, self.action)
        if other:
            changes[other] = shortcuts.without(other, self.accel)
        shortcuts.set_own(changes)
        self.close()
