"""The application: a single instance (D-Bus), keyboard shortcuts and the zoom shared by all windows."""

import os
from gettext import gettext as _
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk, Pango  # noqa: E402

from . import compat, defaultapp, fonts, history, session, settings, shortcuts  # noqa: E402
from .window import Window  # noqa: E402

APP_ID = settings.APP_ID
VERSION = "1.5.0"  # the installed launcher sets the version from meson.build
ZOOM_STEPS = (0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0)
ACCENTS = ("blue", "teal", "green", "yellow", "orange", "red", "pink", "purple", "slate")
ACCENT_CSS = (  # the swatches of the preferences
    ".verso-accent { padding: 3px; border-radius: 99px; }\n"
    ".verso-accent > radio { min-width: 22px; min-height: 22px; margin: 0; border: none; box-shadow: none; -gtk-icon-size: 16px; color: white; }\n"
    ".verso-accent:checked { box-shadow: inset 0 0 0 2px alpha(currentColor, 0.45); }\n"
    ".verso-accent-system > radio { background: linear-gradient(135deg, #3584e4 50%, #d56199 50%); }\n"
    + "".join(f".verso-accent-{name} > radio {{ background: {compat.accent(name).to_rgba().to_string()}; }}\n" for name in ACCENTS)
)
THEME_CSS = """
.verso-theme { padding: 0; min-width: 44px; min-height: 44px; border-radius: 99px; box-shadow: inset 0 0 0 1px alpha(currentColor, 0.2); }
.verso-theme:checked { box-shadow: inset 0 0 0 2px var(--accent-bg-color); }
.verso-theme-system { background: linear-gradient(to bottom right, #fff 49.9%, #202020 50.1%); }
.verso-theme-light { background: #fff; }
.verso-theme-dark { background: #202020; }
.verso-theme > radio { min-width: 12px; min-height: 12px; margin: 0; padding: 2px; border: none; box-shadow: none; background: none;
  -gtk-icon-source: none; -gtk-icon-size: 12px; transform: translate(28px, 14px); }
.verso-theme:checked > radio { color: var(--accent-fg-color); background: var(--accent-bg-color); -gtk-icon-source: -gtk-icontheme("object-select-symbolic"); }
"""  # the round buttons of the main menu
COLOR_SCHEMES = {"system": Adw.ColorScheme.DEFAULT, "light": Adw.ColorScheme.FORCE_LIGHT, "dark": Adw.ColorScheme.FORCE_DARK}


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        GLib.set_application_name("Verso")
        self.zoom = 1.0
        self.closed_tabs = []  # (file, Document.place) of tabs closed in any window, the last one at the end
        self._css = Gtk.CssProvider()
        self._accent_css = Gtk.CssProvider()
        self.add_main_option("new-window", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, _("Open a new window"), None)
        self.connect("handle-local-options", self._on_local_options)

    def _on_local_options(self, _app, options):
        if options.contains("new-window"):
            # Also works while Verso is running: the action goes to the first instance.
            self.register(None)
            if self.get_is_remote():
                self.activate_action("new-window", None)
                return 0
        return -1  # a normal start: do_activate opens the window

    def do_startup(self):
        Adw.Application.do_startup(self)
        Gtk.Window.set_default_icon_name(APP_ID)
        self.zoom = settings.get().get_double("zoom")
        settings.get().connect("changed::shortcuts", lambda *_: self._on_shortcuts_changed())
        GLib.timeout_add_seconds(60, lambda: history.limit_total_later() and False)
        for key in ("color-scheme", "accent-color"):
            settings.get().connect(f"changed::{key}", lambda *_: self._apply_colors())
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self._apply_colors())
        self._apply_colors()
        for key in ("use-system-font", "custom-font", "line-height"):
            settings.get().connect(f"changed::{key}", lambda *_: self._apply_css())
        for provider in (self._css, self._accent_css):
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._apply_css()
        for name, callback in (
            ("new-window", self._new_window),
            ("quit", self._quit),
            ("about", self._about),
            ("shortcuts", self._shortcuts),
            ("preferences", self._preferences),
            ("appearance", self._preferences),  # their first page
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_a, cb=callback: cb())
            self.add_action(action)
        self.add_action(settings.get().create_action("color-scheme"))
        shortcuts.apply(self)

    def do_activate(self):
        first_window = self.get_active_window() is None
        window = self.get_active_window() or self._new_window()
        if first_window:
            self._restore_session(window)
        if not window.documents:
            window.new_document()
        window.present()
        self._ask_default_app(window)
        self._maybe_screenshot(window)

    def do_open(self, files, _n_files, _hint):
        first_window = self.get_active_window() is None
        window = self.get_active_window() or self._new_window()
        if first_window:
            # Opening a file must not drop the last session: its drafts may hold the only copy of unsaved text.
            self._restore_session(window)
        for file in files:
            window.open_file(file)
        window.present()
        self._ask_default_app(window)
        self._maybe_screenshot(window)

    def _ask_default_app(self, window):
        if not (os.environ.get("VERSO_SCREENSHOT") or os.environ.get("VERSO_HEADLESS_INNER")):  # not in pictures and tests
            window.when_drawn(lambda: defaultapp.ask_once(window) and False)

    def _restore_session(self, window):
        if not settings.get().get_boolean("restore-session"):
            session.prune_drafts(set())
            return
        data = session.load_session()
        keep, restored = set(), []
        shown = (data["selected"], data.get("other_selected"))
        for index, entry in enumerate(data["documents"]):
            uri, draft_id = entry["uri"], entry["draft"]
            file = Gio.File.new_for_uri(uri) if uri else None
            text = session.read_draft(draft_id) if draft_id else None
            doc = None
            if text is not None:
                doc = window.restore_draft(file, text, draft_id, entry["encoding"], entry["newline"], entry["etag"])
                keep.add(draft_id)
            elif file is not None and file.query_exists(None):
                doc = window.open_file(file, check=False, background=index not in shown)
            if doc is not None and entry.get("goal"):
                doc.set_word_goal(entry["goal"])
            if doc is not None and entry.get("spell"):
                doc.set_spell_language(entry["spell"])
            restored.append(doc)
        session.prune_drafts(keep)
        panes = session.pane_layout([entry.get("pane", 0) if doc is not None else None for entry, doc in zip(data["documents"], restored)])
        second = [doc for doc, pane in zip(restored, panes) if pane == 1]
        if second:
            window.restore_split(second)
        # The pane without focus first: selecting the focused document last makes its pane the active one.
        for selected in (data.get("other_selected"), data["selected"]):
            if selected is not None and 0 <= selected < len(restored) and restored[selected] is not None:
                window.select_document(restored[selected])

    def schedule_session_save(self):
        if getattr(self, "_session_timer", 0):
            return
        self._session_timer = GLib.timeout_add(1000, self._save_session_timeout)

    def _save_session_timeout(self):
        self._session_timer = 0
        self.save_session_now()
        return GLib.SOURCE_REMOVE

    def save_session_now(self, closing=None):
        """Writes session.json (and pending drafts) for all open windows, plus `closing` if given."""
        if getattr(self, "_session_timer", 0):
            GLib.source_remove(self._session_timer)
            self._session_timer = 0
        windows = [w for w in self.get_windows() if isinstance(w, Window) and (w is closing or not w.is_closing())]
        if not settings.get().get_boolean("restore-session") or not windows:
            # No open windows means the last one already wrote the session while closing;
            # writing now would replace it with an empty list and lose the drafts.
            return
        documents, selected, other_selected = [], 0, None
        active = self.get_active_window()
        for window in windows:
            for doc in window.documents:
                entry = doc.session_entry()
                if entry is None:
                    continue
                if window is active and doc is window.current:
                    selected = len(documents)
                if window is active and doc is window.other_current:
                    other_selected = len(documents)
                if window is active and window.pane_of(doc):  # restore makes one window: keep the active one's split
                    entry["pane"] = 1
                documents.append(entry)
        session.save_session(documents, selected, other_selected)

    def _quit(self):
        windows = list(self.get_windows())
        if settings.get().get_boolean("restore-session"):
            # One session for all windows, written before any of them closes: closed one by one, only
            # the last would count as last, the others would ask and drop out of the session.
            for window in windows:
                if isinstance(window, Window):
                    for doc in window.documents:
                        doc.flush_draft()
            self.save_session_now()
            for window in windows:
                if isinstance(window, Window):
                    window.close_for_quit()
                else:
                    window.close()
            return
        # Through close(), so that every window asks about unsaved changes (quit() alone skips that).
        for window in windows:
            window.close()

    def _new_window(self):
        window = Window(self)
        window.present()
        if not window.documents:
            window.new_document()
        return window

    # ---------- appearance ----------

    def _on_shortcuts_changed(self):
        shortcuts.apply(self)
        for window in self.get_windows():
            if isinstance(window, Window):
                window.refresh_key_hints()

    def _apply_colors(self):
        Adw.StyleManager.get_default().set_color_scheme(COLOR_SCHEMES[settings.get().get_string("color-scheme")])
        accent = settings.own_accent()
        css = ""
        if accent is not None:
            fill = accent.to_rgba().to_string()
            text = accent.to_standalone_rgba(Adw.StyleManager.get_default().get_dark()).to_string()  # readable on the background
            css = f"@define-color accent_bg_color {fill};\n@define-color accent_color {text};"
            if compat.GTK_VARIABLES:
                css = f":root {{ --accent-bg-color: {fill}; --accent-color: {text}; }}\n{css}"
        self._accent_css.load_from_string(css)

    def _preferences(self):
        from .preferences import PreferencesDialog

        PreferencesDialog().present(self.get_active_window())

    def _monospace_font(self):
        if not settings.get().get_boolean("use-system-font"):
            desc = Pango.FontDescription.from_string(settings.get().get_string("custom-font"))
            return desc.get_family() or "Monospace", (desc.get_size() / Pango.SCALE) or 11
        # Gio.Settings.new aborts the process when the schema is missing, so check for it first.
        name = "Monospace 11"
        if settings.schema_exists("org.gnome.desktop.interface"):
            name = Gio.Settings.new("org.gnome.desktop.interface").get_string("monospace-font-name")
        desc = Pango.FontDescription.from_string(name or "Monospace 11")
        size = desc.get_size() / Pango.SCALE or 11
        return desc.get_family() or "Monospace", size

    def _apply_css(self):
        family, size = self._monospace_font()
        self._css.load_from_string(compat.css(
            f'.verso-source {{ font-family: "{family}", monospace; font-size: {size * self.zoom:.1f}pt; line-height: {settings.get().get_double("line-height"):.2f}; }}\n'
            f"{ACCENT_CSS}{THEME_CSS}"
            ".verso-search { padding: 6px 8px; border-bottom: 1px solid alpha(currentColor, 0.12); }\n"
            ".verso-statusbar { border-top: 1px solid alpha(currentColor, 0.1); padding: 1px 4px; }\n"
            ".verso-status-button > button { padding: 2px 8px; min-height: 22px; }\n"
            "GtkSourceStyleSchemePreview { border-radius: 9px; box-shadow: 0 0 0 1px alpha(currentColor, 0.15); }\n"
            "GtkSourceStyleSchemePreview.selected { box-shadow: 0 0 0 2px var(--accent-bg-color); }\n"
            ".verso-match { color: alpha(currentColor, 0.75); font-size: 0.92em; }\n"
            ".verso-folder row { min-height: 24px; }\n"
            ".verso-outline-header { padding: 6px 6px 2px 6px; min-height: 34px; }\n"
            ".verso-outline-search { margin: 4px 6px 6px 6px; }\n"
            ".verso-outline list { padding: 0 6px 12px 6px; }\n"
            ".verso-outline row { min-height: 22px; padding: 4px 12px; margin: 1px 0; border-radius: 6px; }\n"
            # The list draws the highlight itself, so it can glide between rows (outline.py).
            ".verso-outline row:selected:not(:hover):not(:active) { background: none; }\n"
            ".verso-outline row label { color: alpha(currentColor, 0.7); transition: color 150ms ease-out; }\n"
            ".verso-outline row.in-path label { color: currentColor; }\n"
            ".verso-outline row:selected label { font-weight: 600; }"
        ))

    def change_zoom(self, direction):
        if direction == 0:
            self.zoom = 1.0
        else:
            index = min(range(len(ZOOM_STEPS)), key=lambda i: abs(ZOOM_STEPS[i] - self.zoom))
            index = max(0, min(len(ZOOM_STEPS) - 1, index + direction))
            self.zoom = ZOOM_STEPS[index]
        settings.get().set_double("zoom", self.zoom)
        self._apply_css()
        for window in self.get_windows():
            if isinstance(window, Window):
                for doc in window.documents:
                    doc.set_zoom(self.zoom)
                window.toast_zoom(_("Zoom: {percent}%").format(percent=round(self.zoom * 100)))

    # ---------- about and shortcuts ----------

    def _about(self):
        dialog = Adw.AboutDialog(
            application_name="Verso",
            application_icon=APP_ID,
            developer_name="Maciej Zieliński",
            developers=["Maciej Zieliński"],
            version=VERSION,
            comments=_("Text editor with live previews for Markdown, JSON and more"),
            website="https://github.com/MaciejZiel/verso",
            issue_url="https://github.com/MaciejZiel/verso/issues",
            copyright="© 2026 Maciej Zieliński",
            # Translators: your names, one per line, shown in About Verso → Credits.
            translator_credits=_("translator-credits"),
            license_type=Gtk.License.MIT_X11,
        )
        dialog.present(self.get_active_window())

    def _shortcuts(self):
        sections = [(_(title), [(_(name), accel) for name, accel in items]) for title, items in shortcuts.shortcut_sections()]
        compat.shortcuts_dialog(sections, self.get_active_window())

    # ---------- screenshots for tests ----------

    def _maybe_screenshot(self, window):
        """VERSO_SCREENSHOT=file.png: saves a picture of the window after a moment and quits."""
        path = os.environ.get("VERSO_SCREENSHOT")
        if not path or getattr(self, "_shot_scheduled", False):
            return
        self._shot_scheduled = True
        mode = os.environ.get("VERSO_MODE")
        if mode:
            GLib.timeout_add(800, lambda: window.current and window.current.set_mode(mode) and False)
        action = os.environ.get("VERSO_ACTION")  # e.g. app.preferences: open a dialog before the screenshot
        if action:
            group, _sep, name = action.partition(".")
            target = self if group == "app" else window
            found = target.lookup_action(name)
            if found is None:
                print(f"VERSO_ACTION: no action {action!r}", file=sys.stderr)
            else:
                GLib.timeout_add(int(os.environ.get("VERSO_ACTION_DELAY", "900")), lambda: found.activate(None) and False)
        dark = os.environ.get("VERSO_DARK")  # 1: dark, 0: light, unset: follow the system
        if dark:
            scheme = Adw.ColorScheme.FORCE_LIGHT if dark == "0" else Adw.ColorScheme.FORCE_DARK
            Adw.StyleManager.get_default().set_color_scheme(scheme)

        def shoot():
            width, height = window.get_width(), window.get_height()
            paintable = Gtk.WidgetPaintable.new(window)
            snapshot = Gtk.Snapshot()
            paintable.snapshot(snapshot, width, height)
            _paint_popovers(snapshot, window)
            node = snapshot.to_node()
            if node is not None:
                texture = window.get_renderer().render_texture(node, None)
                texture.save_to_png(path)
            self.quit()
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(int(os.environ.get("VERSO_DELAY", "2500")), shoot)


def _paint_popovers(snapshot, window):
    """Screenshots: open popovers (the command palette) are surfaces of their own, so the window's
    paintable misses them; paint each one where it appears over the window."""
    stack = [window]
    while stack:
        widget = stack.pop()
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
        if widget is window or not isinstance(widget, Gtk.Popover) or not widget.get_mapped():
            continue
        surface, (wx, wy), (px, py) = widget.get_surface(), window.get_surface_transform(), widget.get_surface_transform()
        snapshot.save()
        snapshot.translate(Graphene.Point().init(surface.get_position_x() + px - wx, surface.get_position_y() + py - wy))
        Gtk.WidgetPaintable.new(widget).snapshot(snapshot, widget.get_width(), widget.get_height())
        snapshot.restore()


def main():
    fonts.setup()
    return Application().run(sys.argv)
