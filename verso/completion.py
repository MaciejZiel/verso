"""Completion in the editor: words from the open documents, the built-in snippets and file paths in Markdown links."""

import os
import re
from datetime import date
from pathlib import Path
from urllib.parse import unquote

import gi

gi.require_version("GtkSource", "5")
from gi.repository import Gio, GLib, GObject, GtkSource  # noqa: E402

SNIPPETS_DIR = Path(__file__).parent / "data" / "snippets"
PATH_LIMIT = 200  # proposals listed from one folder

# The destination being typed in [text]( or ![alt]( up to the cursor: no spaces, brackets or angle brackets yet.
_LINK_TARGET = re.compile(r"\]\((?P<target>[^\s()<>]*)$")
_LINK_ESCAPES = {char: f"%{ord(char):02X}" for char in " ()<>%\t"}
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def link_target(line_before_cursor):
    """The relative path typed so far in a Markdown link or image destination, or None outside one
    (also for URLs, anchors and absolute paths, which have nothing to complete from the document's folder)."""
    match = _LINK_TARGET.search(line_before_cursor)
    if match is None:
        return None
    target = match["target"]
    if target.startswith(("#", "/", "~")) or _SCHEME.match(target):
        return None
    return target


def path_suggestions(folder, typed, limit=PATH_LIMIT):
    """Entries for completing typed (a link destination, relative to folder): a sorted list of
    (name, is_dir) whose names start with the part after the last slash, folders first.
    Hidden entries are listed only once a dot has been typed."""
    head, _slash, prefix = typed.rpartition("/")
    directory = Path(folder) / unquote(head) if head else Path(folder)
    prefix = unquote(prefix).casefold()
    found = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.startswith(".") and not prefix.startswith("."):
                    continue
                if not entry.name.casefold().startswith(prefix):
                    continue
                try:
                    is_dir = entry.is_dir()
                except OSError:
                    is_dir = False
                found.append((entry.name, is_dir))
                if len(found) >= limit:
                    break
    except OSError:
        return []
    found.sort(key=lambda item: (not item[1], item[0].casefold()))
    return found


def link_text(name, is_dir):
    """A file name as it goes into a link destination: characters that would end it percent-encoded
    (other letters stay readable), folders end with a slash."""
    return "".join(_LINK_ESCAPES.get(char, char) for char in name) + ("/" if is_dir else "")


# ---------- snippets ----------

_snippets_ready = False


def install_snippets():
    """Adds Verso's snippets to GtkSourceView's search path; it must happen before the first snippet lookup."""
    global _snippets_ready
    if _snippets_ready:
        return
    _snippets_ready = True
    manager = GtkSource.SnippetManager.get_default()
    manager.set_search_path([str(SNIPPETS_DIR), *manager.get_search_path()])


def on_push_snippet(_view, snippet, _location):
    """Variables GtkSourceView lacks: $VERSO_DATE is today as YYYY-MM-DD ($CURRENT_DATE is only the day)."""
    context = snippet.get_context()
    if context is not None:
        context.set_constant("VERSO_DATE", date.today().isoformat())


# ---------- words ----------

_words = None


def shared_words():
    """One word provider for every document, so each buffer is scanned once and words come from all open tabs."""
    global _words
    if _words is None:
        _words = GtkSource.CompletionWords.new(None)
        _words.set_property("minimum-word-size", 3)
    return _words


# ---------- paths in Markdown links ----------


class PathProposal(GObject.Object, GtkSource.CompletionProposal):
    def __init__(self, name, is_dir):
        super().__init__()
        self.name = name
        self.is_dir = is_dir


class PathProvider(GObject.Object, GtkSource.CompletionProvider):
    """Proposes the files next to the document while a link or image destination is typed."""

    def __init__(self, folder_func):
        super().__init__()
        self._folder = folder_func  # returns the document's folder, or None while it is unsaved

    def _typed(self, context):
        """(folder, typed destination) at the cursor, or None outside a link."""
        folder = self._folder()
        if folder is None:
            return None
        _begin, end = context.get_bounds()
        start = end.copy()
        start.set_line_offset(0)
        typed = link_target(start.get_text(end))
        return None if typed is None else (folder, typed)

    def do_get_title(self):
        return None

    def do_get_priority(self, _context):
        return 100  # above words and snippets: inside a link a path is what is wanted

    def do_is_trigger(self, iter_, char):
        if char not in "(/":
            return False
        start = iter_.copy()
        start.set_line_offset(0)
        return link_target(start.get_text(iter_)) is not None

    def do_key_activates(self, _context, _proposal, keyval, _state):
        return keyval == ord("/")

    def do_populate(self, context):
        store = Gio.ListStore.new(PathProposal)
        typed = self._typed(context)
        if typed is not None:
            for name, is_dir in path_suggestions(*typed):
                store.append(PathProposal(name, is_dir))
        return store

    def do_refilter(self, context, model):
        typed = self._typed(context)
        prefix = unquote(typed[1].rpartition("/")[2]).casefold() if typed else None
        if prefix is None:
            model.remove_all()
            return
        keep = [item for item in model if item.name.casefold().startswith(prefix)]
        model.splice(0, model.get_n_items(), keep)

    def do_display(self, _context, proposal, cell):
        column = cell.get_column()
        if column == GtkSource.CompletionColumn.TYPED_TEXT:
            cell.set_text(proposal.name + ("/" if proposal.is_dir else ""))
        elif column == GtkSource.CompletionColumn.ICON:
            cell.set_icon_name("folder-symbolic" if proposal.is_dir else "text-x-generic-symbolic")
        else:
            cell.set_text(None)

    def do_activate(self, context, proposal):
        buffer = context.get_buffer()
        _begin, end = context.get_bounds()
        start = end.copy()
        start.set_line_offset(0)
        typed = link_target(start.get_text(end)) or ""
        start = end.copy()
        start.backward_chars(len(typed.rpartition("/")[2]))
        buffer.begin_user_action()
        buffer.delete(start, end)
        buffer.insert(start, link_text(proposal.name, proposal.is_dir))
        buffer.end_user_action()
        if proposal.is_dir:
            # Go on into the folder.
            view = context.get_view()
            GLib.idle_add(lambda: view.emit("show-completion") and False)
