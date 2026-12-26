"""The WebKit preview of a document: the page, rendering updates (big texts on the worker thread), HTML
files shown as pages, synchronized scrolling with the editor, and links clicked in the preview."""

import json
import math
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango, WebKit

from .. import fonts, links, md, render, settings, worker

PREVIEW_DELAY_MS = 250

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


def _preview_background(dark):
    """The page's background before its style sheet applies: no white flash in dark mode."""
    color = Gdk.RGBA()
    color.parse("#1e1e1e" if dark else "#ffffff")
    return color


def _preview_accent(dark):
    """The accent colour (the chosen one or the system's) for the page: as a fill (check boxes, the current heading) and in the
    shade that stays readable as text on the page's background (links)."""
    style = Adw.StyleManager.get_default()
    own = settings.own_accent()
    return {"accent": (own.to_rgba() if own is not None else style.get_accent_color_rgba()).to_string(),
            "link": (own if own is not None else style.get_accent_color()).to_standalone_rgba(dark).to_string()}


def preview_font():
    """The CSS variables of the font chosen for the preview, or None for the font of its style."""
    prefs = settings.get()
    if prefs.get_boolean("preview-use-style-font"):
        return None
    desc = Pango.FontDescription.from_string(prefs.get_string("preview-font"))
    family = (desc.get_family() or "Sans").split(",")[0].replace("\\", "").replace('"', "")
    return {
        "--own-font": f'"{family}", system-ui, sans-serif',
        "--own-size": f"{round((desc.get_size() / Pango.SCALE or 11) * 4 / 3, 1)}px",
        "--own-weight": str(int(desc.get_weight())),
        "--own-style": desc.get_style().value_nick,
    }


class PreviewMixin:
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
        self.webview.set_background_color(_preview_background(Adw.StyleManager.get_default().get_dark()))
        self._load_page()
        if self.file is not None and render.kind_of(self.file.get_basename()) == "markdown":
            GLib.idle_add(lambda: md.prepare() and False)  # while the web process starts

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
                "font": preview_font(),
            }
            self._run_js(f"window.verso.setOptions({json.dumps(options)})")

    def measure_preview(self, width, done):
        """done(x): where the text starts in the preview, once the page is drawn `width` pixels wide (None: now).
        WebKit draws in another process, some frames after the widget got its size."""
        zoom = self.webview.get_zoom_level()

        def finished(webview, result):
            try:
                done(webview.call_async_javascript_function_finish(result).to_double() * zoom)
            except GLib.Error:
                done(0)

        self.webview.call_async_javascript_function(
            """if (width > 0) {
                 const frame = () => new Promise(requestAnimationFrame), end = performance.now() + 400;
                 while (Math.abs(innerWidth - width) > 1 && performance.now() < end) await frame();
                 await frame(); await frame();
               }
               const text = document.querySelector("#content");
               return text ? text.getBoundingClientRect().left : 0;""",
            -1, GLib.Variant("a{sv}", {"width": GLib.Variant("d", (width or 0) / zoom)}), "verso", None, None, finished)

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
        if self._heading_after_render is not None:
            self._run_js(f"window.verso.scrollToLine({self._heading_after_render})")
            self._heading_after_render = None
        if toc is None:
            self._outline_stale = False  # the headings are unknown: the outline keeps the ones it has
        if toc is not None and self.outline_visible:
            # The render found the headings; an outline parse still waiting or running is older.
            if self._outline_timer:
                GLib.source_remove(self._outline_timer)
                self._outline_timer = 0
            self._outline_work.cancel()
            self._show_outline(toc)
        self._after_preview_update()

    def _sync_active(self):
        return self.mode == "split" and self.kind == "markdown" and settings.get().get_boolean("sync-scroll") and self._preview_ready

    def _lock_scroll(self):
        self._scroll_lock_until = GLib.get_monotonic_time() + 150_000

    def _on_editor_scroll(self, adjustment):
        self._update_outline_current(scrolled=True)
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
        reading = message.get("reading", line)
        self._preview_line = float(reading) if isinstance(reading, (int, float)) and math.isfinite(reading) else float(line)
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
