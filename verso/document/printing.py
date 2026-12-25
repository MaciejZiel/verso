"""Printing and export: the rendered preview (or the source of a file without one) to a printer or a
PDF, and the Markdown preview to a standalone HTML file."""

import gettext
import json
from gettext import gettext as _

from gi.repository import Gio, GLib, Gtk, GtkSource, WebKit

from .. import pdfpages, render, settings
from .preview import preview_font


PAGE_MARGINS = {"narrow": 13, "normal": 20, "wide": 32}  # millimetres; the page number needs 13


class PrintingMixin:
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
                  " c.querySelectorAll('.missing-image').forEach((e) => e.remove());"
                  " c.querySelectorAll('img.not-shown').forEach((e) => { e.classList.remove('not-shown'); if (!e.className) e.removeAttribute('class'); });"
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
            page = render.export_page(self.title.rsplit(".", 1)[0], data["classes"], data["content"], data["toc"], data["math"], preview_font())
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

    @staticmethod
    def _page_setup():
        setup = Gtk.PageSetup()  # the paper size of the locale
        margin = PAGE_MARGINS[settings.get().get_string("page-margins")]
        for side in ("top", "bottom", "left", "right"):
            getattr(setup, f"set_{side}_margin")(margin, Gtk.Unit.MM)
        return setup

    @staticmethod
    def _number_pages(file):
        """Page numbers, which WebKit cannot print; the PDF stays without them if anything is in the way."""
        if not settings.get().get_boolean("page-numbers"):
            return
        try:
            _ok, data, _etag = file.load_contents(None)
            file.replace_contents(pdfpages.number_pages(data), None, False, Gio.FileCreateFlags.NONE, None)
        except (GLib.Error, pdfpages.Unsupported):
            pass

    def _print_preview(self, window, export_file, on_done):
        operation = WebKit.PrintOperation.new(self.webview)
        operation.set_page_setup(self._page_setup())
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
            dialog_operation.set_page_setup(self._page_setup())
            dialog_operation.set_print_settings(self._print_settings(export_file))
            if on_done is not None:
                on_done(None)
            dialog_operation.run_dialog(window)

        def finished(_op):
            # WebKit emits "finished" after "failed" too; report success only when nothing failed.
            if not state["failed"] and on_done is not None:
                self._number_pages(export_file)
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

    def _before_print(self, callback):
        """Lets the page get ready for printing (a long table draws all of its rows), then runs callback."""
        self.webview.evaluate_javascript(
            "window.versoBeforePrint && window.versoBeforePrint(); 0", -1, None, None, None, lambda *_args: callback(), None
        )
