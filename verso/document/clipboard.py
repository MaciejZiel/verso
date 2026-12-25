"""The clipboard and drag and drop: a URL pasted over text makes a link, images are saved next to the
document, HTML is pasted as Markdown, Copy as Rich Text, and dropped files become links."""

import re
import threading
from gettext import gettext as _

from gi.repository import Gdk, Gio, GLib, GObject, Gtk

from .. import html2md, md, mdedit


class ClipboardMixin:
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
        if content is not None and content is ClipboardMixin._rich_copy:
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
        ClipboardMixin._rich_copy = provider
        self.view.get_clipboard().set_content(provider)
        self._toast(_("Copied as rich text"))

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
