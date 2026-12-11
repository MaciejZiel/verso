"""Completion in the editor: words from the open documents and the built-in snippets."""

from datetime import date
from pathlib import Path

import gi

gi.require_version("GtkSource", "5")
from gi.repository import GtkSource  # noqa: E402

SNIPPETS_DIR = Path(__file__).parent / "data" / "snippets"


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
