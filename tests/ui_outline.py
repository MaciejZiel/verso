"""UI test of the outline: drives a real Verso window (needs a display), as ui_smoke.py does.

Run: GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_outline.py
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="verso-ui-data-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk

from verso import settings
from verso.app import Application

FOLDER = tempfile.mkdtemp(prefix="verso-ui-")
SECTIONS = 60
TEXT = "# Instrukcja\n\n" + "".join(
    f"## Rozdział {i}\n\n" + "Akapit z odrobiną tekstu, który zajmuje trochę miejsca. " * (4 if i < SECTIONS - 6 else 1) + "\n\n"
    for i in range(1, SECTIONS + 1))
results = []
finished = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


def text_of(doc):
    return doc.buffer.get_property("text")


def current(doc):
    row = doc.outline.list.get_selected_row()
    return row.get_index() if row is not None else -1


def record(doc, ticks):
    """Yields for some frames; returns the highlighted rows and the biggest move of the list in one."""
    adjustment = doc.outline._scroller.get_vadjustment()
    seen, jump, before = [current(doc)], 0.0, adjustment.get_value()
    for _ in range(ticks):
        yield 16
        jump = max(jump, abs(adjustment.get_value() - before))
        before = adjustment.get_value()
        if current(doc) != seen[-1]:
            seen.append(current(doc))
    return seen, jump


def scroll_through(doc, preview):
    """Scrolls to the end in small steps; returns the biggest step of the highlight and of the list."""
    side = doc.outline._scroller.get_vadjustment()
    editor = doc.source_scroller.get_vadjustment()
    if preview:
        doc.webview.evaluate_javascript("window.scrollTo(0, 0)", -1, None, None, None, None, None)
    else:
        editor.set_value(0)
    yield 900
    if preview:
        doc.webview.evaluate_javascript(
            "(() => { const f = () => { const y = scrollY; scrollBy(0, 40); if (scrollY !== y) requestAnimationFrame(f); }; f(); })()",
            -1, None, None, None, None, None)
    heading = jump = 0
    row, place, still = current(doc), side.get_value(), 0
    for _ in range(2000):
        if not preview:
            editor.set_value(editor.get_value() + 40)
        yield 16
        heading, jump = max(heading, abs(current(doc) - row)), max(jump, abs(side.get_value() - place))
        still = still + 1 if (current(doc), side.get_value()) == (row, place) else 0
        row, place = current(doc), side.get_value()
        if still > 40 and row == SECTIONS:
            break
    return heading, jump


def steps(win):
    settings.get().set_boolean("spellcheck", False)
    settings.get().set_boolean("show-outline", True)
    path = Path(FOLDER) / "long.md"
    path.write_text(TEXT)
    doc = win.open_file(Gio.File.new_for_path(str(path)))
    while doc.loading:
        yield 50
    for mode in ("edit", "split", "preview"):
        doc.set_mode(mode)
        yield 1500
        heading, jump = yield from scroll_through(doc, mode == "preview")
        check(f"{mode}: the highlight passes every heading up to the last", heading <= 2 and current(doc) == SECTIONS, (heading, current(doc)))
        check(f"{mode}: the list glides", jump < 25, jump)
        for target in (30, 3, SECTIONS - 2):
            doc.outline.list.emit("row-activated", doc.outline._rows[target])
            seen, jump = yield from record(doc, 60)
            check(f"{mode}: choosing heading {target} lights up no other", seen == [target], seen)
    doc.set_mode("edit")

    # search
    outline = doc.outline
    check("a long outline offers a search", outline.search_button.get_visible())
    outline.search_button.set_active(True)
    yield 300
    outline.search.set_text("rozdzial 12")
    yield 400
    shown = [row.get_index() for row in outline._rows if row.get_child_visible()]
    check("search finds headings without accents", shown == [12], shown)
    outline.search.emit("activate")
    yield 500
    check("Enter in the search goes to the heading", doc.buffer.get_iter_at_mark(doc.buffer.get_insert()).get_line() == outline.entries[12][3])
    outline.search.emit("stop-search")
    yield 300
    check("Escape shows all headings again", all(row.get_child_visible() for row in outline._rows)
          and not outline._search_revealer.get_reveal_child())

    # moving sections
    before = text_of(doc)
    outline.focus_current()
    yield 100
    row = outline.list.get_focus_child()
    keys = next(c for c in outline.list.observe_controllers() if isinstance(c, Gtk.EventControllerKey) and c.get_name() == "verso-outline-keys")
    keys.emit("key-pressed", Gdk.KEY_Down, 0, Gdk.ModifierType.ALT_MASK)
    yield 500
    moved = text_of(doc)
    check("Alt+Down moves the section", row is not None and moved.index("## Rozdział 13\n") < moved.index("## Rozdział 12\n") and len(moved) == len(before))
    check("the outline follows the moved section", outline.entries[13][2] == "Rozdział 12" and current(doc) == 13, current(doc))
    focus = outline.list.get_focus_child()
    check("the moved section keeps the keyboard focus", focus is not None and focus.get_index() == 13)
    doc.buffer.undo()
    yield 500
    check("one undo puts it back", text_of(doc) == before)
    check("the title cannot be moved", not outline.can_move(0, 1) and outline.can_move(1, 1) and not outline.can_move(1, -1))

    # table of contents
    doc.buffer.place_cursor(doc.buffer.get_iter_at_line(1)[1])
    win.lookup_action("table-of-contents").activate(None)
    yield 500
    with_contents = text_of(doc)
    check("a table of contents is inserted", with_contents.count("](#rozdział-") == SECTIONS and "<!-- /toc -->" in with_contents)
    win.lookup_action("table-of-contents").activate(None)
    check("a current table of contents stays as it is", text_of(doc) == with_contents)
    doc.buffer.insert(doc.buffer.get_end_iter(), "## Nowy\n")
    win.lookup_action("table-of-contents").activate(None)
    check("it is renewed", "- [Nowy](#nowy)" in text_of(doc) and text_of(doc).count("<!-- toc -->") == 1)
    doc.buffer.undo()
    doc.buffer.undo()
    doc.buffer.undo()
    check("undo removes it", text_of(doc) == before)

    # writing keeps the rows and highlights the section with the cursor
    rows = list(outline._rows)
    end = doc.buffer.get_end_iter()
    doc.buffer.place_cursor(end)
    doc.buffer.insert(end, "\n## Dopisany\n")
    doc.view.scroll_mark_onscreen(doc.buffer.get_insert())  # as typing does
    yield 900
    check("typing a heading adds one row", outline._rows[:-1] == rows and len(outline._rows) == len(rows) + 1)
    check("the section being written is highlighted", current(doc) == SECTIONS + 1, current(doc))

    # a narrow window
    win.set_default_size(520, 700)
    yield 900
    check("a narrow window hides the outline", doc.split_view.get_collapsed() and not doc.split_view.get_show_sidebar())
    win.lookup_action("outline").activate(None)
    yield 500
    check("F9 opens it over the text", doc.split_view.get_show_sidebar() and settings.get().get_boolean("show-outline"))
    outline.list.emit("row-activated", outline._rows[5])
    yield 500
    check("choosing a heading closes it", not doc.split_view.get_show_sidebar())
    win.set_default_size(1100, 700)
    yield 900
    check("a wide window shows it again", not doc.split_view.get_collapsed() and doc.split_view.get_show_sidebar())

    # pictures the preview cannot show
    doc.buffer.set_text("# A\n\n![Opis zdjęcia](brak.png)\n")
    doc.set_mode("preview")
    yield 1200
    found = {}
    doc.webview.evaluate_javascript(
        "document.querySelector('.missing-image').textContent + document.querySelectorAll('#content img').length", -1, None, None, None,
        lambda w, r, _u: found.setdefault("text", w.evaluate_javascript_finish(r).to_string()), None)
    yield 400
    check("a missing picture shows its description", found.get("text") == "Opis zdjęcia0", found)
    doc.buffer.set_modified(False)
    finished.append(True)
    app.quit()


app = Application()
app.set_application_id("io.github.maciejziel.VersoOutlineTest")
errors = []
sys.excepthook = lambda kind, value, tb: (errors.append(repr(value)), traceback.print_exception(kind, value, tb))


def start(application):
    state = {}

    def tick():
        try:
            if "steps" not in state:
                state["steps"] = steps(application.get_active_window())
            delay = next(state["steps"])
        except StopIteration:
            return False
        except Exception:
            traceback.print_exc()
            app.quit()
            return False
        GLib.timeout_add(delay, tick)
        return False

    GLib.timeout_add(500, tick)


app.connect("activate", start)
GLib.timeout_add_seconds(150, lambda: (check("finished within the time limit", False), app.quit(), False)[-1])
app.run([])
check("no errors in callbacks", not errors, errors)
for name, ok, detail in results:
    print("OK  " if ok else "FAIL", name, "" if ok else detail)
if not finished:
    print("FAIL the scenario stopped before its end")
sys.exit(0 if finished and all(ok for _name, ok, _detail in results) else 1)
