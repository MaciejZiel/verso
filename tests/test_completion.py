import gi

gi.require_version("GtkSource", "5")
from gi.repository import GtkSource  # noqa: E402

from verso.completion import SNIPPETS_DIR, install_snippets  # noqa: E402

TRIGGERS = ("table", "code", "link", "img", "task", "details", "front", "callout", "date", "time")


def test_snippets_file_is_in_the_package():
    assert (SNIPPETS_DIR / "verso.snippets").is_file()


def test_every_markdown_snippet_is_found_by_its_trigger():
    install_snippets()
    manager = GtkSource.SnippetManager.get_default()
    for trigger in TRIGGERS:
        snippet = manager.get_snippet("Verso", "markdown", trigger)
        assert snippet is not None, trigger
        assert snippet.get_trigger() == trigger


def test_snippets_are_markdown_only():
    install_snippets()
    assert GtkSource.SnippetManager.get_default().get_snippet("Verso", "python", "table") is None
