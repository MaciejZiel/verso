"""Vim keybindings through GtkSourceView's Vim input method, with the commands that save or close the tab."""

import os
from gettext import gettext as _

from gi.repository import Gdk, Gio, GObject, Gtk, GtkSource

from .. import settings


class VimMixin:
    VIM_QUIT = {"q", "quit", "q!", "quit!", "close"}

    VIM_SAVE_QUIT = {"wq", "x", "xit", "exit"}

    def _apply_vim(self):
        """Vim keybindings as in GNOME Text Editor: GtkSourceView's Vim input method on a key controller
        that sees the keys before the view (and before the bracket pairing and list continuation)."""
        on = settings.get().get_boolean("vim-mode")
        if on == (self._vim is not None):
            return
        if on:
            im = GtkSource.VimIMContext()
            im.set_client_widget(self.view)
            controller = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            controller.set_im_context(im)
            self.view.add_controller(controller)
            # Left: the mode or the command being typed (":w"); next to it the pending keys ("d2").
            bar = Gtk.Label(css_classes=["caption", "monospace"], margin_start=6, xalign=0)
            keys = Gtk.Label(css_classes=["caption", "monospace", "dim-label"], margin_start=6, margin_end=6)
            im.bind_property("command-bar-text", bar, "label", GObject.BindingFlags.SYNC_CREATE)
            im.bind_property("command-text", keys, "label", GObject.BindingFlags.SYNC_CREATE)
            self.statusbar.prepend(keys)
            self.statusbar.prepend(bar)
            im.connect("execute-command", self._on_vim_command)
            im.connect("write", lambda _im, _view, path: self._vim_write(path))
            im.connect("edit", lambda _im, _view, path: path and self.emit("open-file", self._vim_file(path)))
            if self.view.has_focus():
                im.focus_in()
            # Vim's normal mode edits the buffer itself ("x", "dd"), past the read-only view: while the buffer
            # holds only part of the file its keys stop at the scroller, before the view (Ctrl and Alt pass).
            lock = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            lock.connect("key-pressed", lambda _c, _k, _code, state: self._text_locked
                         and not state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK))
            self.source_scroller.add_controller(lock)
            self._vim = (controller, im, bar, keys, lock)
        elif self._vim is not None:
            controller, im, bar, keys, lock = self._vim
            self.source_scroller.remove_controller(lock)
            self._vim = None
            im.reset()
            im.set_client_widget(None)
            self.view.remove_controller(controller)
            self.statusbar.remove(bar)
            self.statusbar.remove(keys)
            self.view.set_overwrite(False)  # normal mode draws a block cursor through overwrite mode

    def _vim_file(self, path):
        """The file a path typed after ":w" or ":e" names: relative to this document's folder, as in Vim."""
        path = os.path.expanduser(path)
        if not os.path.isabs(path) and self.file is not None and self.file.get_parent() is not None:
            return self.file.get_parent().resolve_relative_path(path)
        return Gio.File.new_for_path(path)

    def _vim_write(self, path):
        window = self.get_root()
        if path:
            target = self._vim_file(path)
            if target.query_exists(None) and not (self.file is not None and self.file.equal(target)):
                self._toast(_("The file already exists: {name}").format(name=target.get_basename()))
                return
            self.save(target)
        elif hasattr(window, "save_document"):
            window.save_document(self)

    def _on_vim_command(self, _im, command):
        """Commands that close the tab; everything else (":w", ":e", ":s/…/…/", ":42") is GtkSourceView's."""
        name = command.lstrip(":").strip()
        window = self.get_root()
        if not hasattr(window, "tab_view") or name not in self.VIM_QUIT | self.VIM_SAVE_QUIT:
            return False

        def close(ok=True):
            view = window.view_of(self)
            if ok and view is not None:
                view.close_page(view.get_page(self))

        if name.endswith("!"):
            self.buffer.set_modified(False)  # ":q!" drops the changes instead of asking about them
            close()
        elif name in self.VIM_SAVE_QUIT and (self.modified or (name == "wq" and self.file is None)):
            window.save_document(self, close)
        else:
            close()  # a modified document asks first, as when its tab is closed
        return True
