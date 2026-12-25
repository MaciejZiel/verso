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


class Glide:
    """The biggest move of the list in 16 ms of frame time. A busy computer draws fewer frames, and
    the list then rightly moves further in each."""

    def __init__(self, outline):
        self.outline = outline
        self.adjustment = outline._scroller.get_vadjustment()
        self.jump = 0.0
        self.place, self.frame = self.adjustment.get_value(), outline.get_frame_clock().get_frame_time()

    def sample(self):
        frame = self.outline.get_frame_clock().get_frame_time()
        if frame == self.frame:
            return
        place = self.adjustment.get_value()
        self.jump = max(self.jump, abs(place - self.place) / max(1.0, (frame - self.frame) / 16_000))
        self.place, self.frame = place, frame


def record(doc, ticks):
    """Yields for some frames; returns the highlighted rows and the biggest move of the list."""
    seen, glide = [current(doc)], Glide(doc.outline)
    for _ in range(ticks):
        yield 16
        glide.sample()
        if current(doc) != seen[-1]:
            seen.append(current(doc))
    return seen, glide.jump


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
    heading, glide = 0, Glide(doc.outline)
    row, place, still = current(doc), side.get_value(), 0
    for _ in range(2000):
        if not preview:
            editor.set_value(editor.get_value() + 40)
        yield 16
        heading = max(heading, abs(current(doc) - row))
        glide.sample()
        still = still + 1 if (current(doc), side.get_value()) == (row, place) else 0
        row, place = current(doc), side.get_value()
        if still > 40 and row == SECTIONS:
            break
    return heading, glide.jump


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
    outline.search.set_text("rozdział 14")
    outline.search.emit("activate")  # before the search caught up with the last key
    yield 500
    check("Enter in the search goes to the heading", doc.buffer.get_iter_at_mark(doc.buffer.get_insert()).get_line() == outline.entries[14][3])
    outline.search.emit("stop-search")
    yield 300
    check("Escape shows all headings again", all(row.get_child_visible() for row in outline._rows)
          and not outline._search_revealer.get_reveal_child())

    # moving sections
    before = text_of(doc)
    outline.focus_current()
    yield 100
    row = outline.list.get_focus_child()
    at = current(doc)
    keys = next(c for c in outline.list.observe_controllers() if isinstance(c, Gtk.EventControllerKey) and c.get_name() == "verso-outline-keys")
    keys.emit("key-pressed", Gdk.KEY_Down, 0, Gdk.ModifierType.ALT_MASK)
    yield 500
    moved = text_of(doc)
    check("Alt+Down moves the section", row is not None and moved.index("## Rozdział 15\n") < moved.index("## Rozdział 14\n") and len(moved) == len(before))
    check("the outline follows the moved section", outline.entries[15][2] == "Rozdział 14" and current(doc) == at + 1 == 15, current(doc))
    focus = outline.list.get_focus_child()
    check("the moved section keeps the keyboard focus", focus is not None and focus.get_index() == 15)
    keys.emit("key-pressed", Gdk.KEY_z, 0, Gdk.ModifierType.CONTROL_MASK)
    yield 500
    check("one Ctrl+Z in the outline puts it back", text_of(doc) == before and outline.list.get_focus_child() is not None)
    doc.set_mode("preview")
    yield 1200
    outline.emit("move-section", 20, 1)
    yield 1200
    where = {}
    doc.webview.evaluate_javascript(
        "String(Math.round([...document.querySelectorAll('#content h2')].find((h) => h.textContent === 'Rozdział 20').getBoundingClientRect().top))",
        -1, None, None, None, lambda w, r, _u: where.setdefault("top", w.evaluate_javascript_finish(r).to_string()), None)
    yield 300
    check("the preview shows the moved section", 0 <= float(where.get("top", -1)) < 60 and current(doc) == 21, (where, current(doc)))
    keys.emit("key-pressed", Gdk.KEY_z, 0, Gdk.ModifierType.CONTROL_MASK)
    yield 500
    check("Ctrl+Z works in preview mode too", text_of(doc) == before)
    doc.set_mode("edit")
    yield 500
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
    doc.view.scroll_to_mark(doc.buffer.get_insert(), 0.0, False, 0.0, 0.0)
    yield 1200
    doc.buffer.insert(end, "\n## Dopisany\n")
    doc.view.scroll_mark_onscreen(doc.buffer.get_insert())  # as typing does
    yield 1200
    check("typing a heading adds one row", outline._rows[:-1] == rows and len(outline._rows) == len(rows) + 1)
    check("the section being written is highlighted", current(doc) == SECTIONS + 1, current(doc))
    side = outline._scroller.get_vadjustment()
    bottom = sum(outline.list.row_span(outline._rows[-1]))
    check("and scrolled into view", bottom <= side.get_value() + side.get_page_size() + 1, (bottom, side.get_value(), side.get_page_size()))
    place = doc.buffer.get_iter_at_line(outline.entries[10][3] + 2)[1]
    doc.buffer.place_cursor(place)
    doc.view.scroll_to_mark(doc.buffer.get_insert(), 0.0, True, 0.0, 0.3)
    yield 900
    doc.buffer.insert(doc.buffer.get_iter_at_mark(doc.buffer.get_insert()), "Wiersz\n\n" * 30)
    doc.view.scroll_mark_onscreen(doc.buffer.get_insert())
    seen, _jump = yield from record(doc, 60)
    check("pasted lines do not light up later sections", seen == [10], seen)

    # the button in the header bar
    window = doc.get_root()
    button = window.outline_button
    check("the header button shows that the outline is open", button.get_visible() and button.get_active())
    button.emit("clicked")
    yield 400
    check("the button closes the outline", not doc.split_view.get_show_sidebar() and not button.get_active()
          and not settings.get().get_boolean("show-outline"))
    button.emit("clicked")
    yield 600
    check("the button opens it again", doc.split_view.get_show_sidebar() and button.get_active())

    # opening and closing lays the text out once, at its final width and place
    doc.set_mode("split")
    yield 900
    for name in ("closing", "opening"):
        places, edges = [], []

        def note(_clock):
            boxes = [box.compute_bounds(win)[1] for box in (doc.editor_box, doc.preview_box)]
            places.append(tuple(round(edge) for box in boxes for edge in (box.get_x(), box.get_width())))
            edges.append((doc.steady.compute_bounds(win)[1].get_x(), places[-1]))

        frames = win.get_frame_clock().connect("after-paint", note)
        button.emit("clicked")
        yield 900
        win.get_frame_clock().disconnect(frames)
        check(f"{name} the outline does not lay the text out again and again", len(places) > 2 and len(set(places)) <= 2,
              list(dict.fromkeys(places)))
        moving = [place for (edge, place), (after, _place) in zip(edges, edges[1:]) if edge != after]
        check(f"{name} the panel waits for the new layout", moving and set(moving[1:]) == {places[-1]}, moving[:4])
        check(f"{name} it leaves nothing behind", not doc.steady.held and doc.steady._picture is None and not doc.steady._tick)
    for pause in (60, 0):  # turned back half way, and before the first frame
        button.emit("clicked")
        if pause:
            yield pause
        button.emit("clicked")
        yield 400
        check(f"F9 twice within {pause} ms ends open", doc.split_view.get_show_sidebar() and not doc.steady.held
              and doc.paned.get_width() == doc.steady.get_width())
    for width in (1001, 1002, 1003):  # a quarter of these is not a whole number
        win.set_default_size(width, 700)
        yield 500
        button.emit("clicked")
        yield 450
        button.emit("clicked")
        yield 60
        early = doc.paned.get_width()
        yield 500
        check(f"the width is right from the start in a window {width} wide", early == doc.paned.get_width() == doc.steady.get_width(),
              (early, doc.paned.get_width()))
    win.lookup_action("focus-mode").activate(None)
    yield 600
    check("focus mode gives the text the whole new width", not doc.steady.held and doc.paned.get_width() == doc.steady.get_width())
    win.lookup_action("focus-mode").activate(None)
    yield 900
    check("and gives it back", not doc.steady.held and doc.paned.get_width() == doc.steady.get_width()
          and doc.split_view.get_show_sidebar())

    # a closed tab comes back at its place; zooming shows one toast
    other = Path(FOLDER) / "other.md"
    other.write_text(TEXT)
    closing = win.open_file(Gio.File.new_for_path(str(other)))
    while closing.loading:
        yield 50
    closing.buffer.place_cursor(closing.buffer.get_iter_at_line(40)[1])
    win.lookup_action("close-tab").activate(None)
    yield 400
    count = len(win.documents)
    win.lookup_action("reopen-tab").activate(None)
    yield 600
    again = win.current
    check("Ctrl+Shift+T reopens the closed tab", len(win.documents) == count + 1 and again.file.get_path() == str(other))
    check("with the cursor where it was", again.buffer.get_iter_at_mark(again.buffer.get_insert()).get_line() == 40)
    # the preview comes back to the line that was being read, though the cursor stayed at the top
    again.buffer.place_cursor(again.buffer.get_start_iter())
    again.set_mode("preview")
    yield 1500
    again.go_to_heading(60)
    yield 600
    place = again.place
    read = place[1]
    settings.get().set_string("default-mode-markdown", "preview")
    win.lookup_action("close-tab").activate(None)
    yield 400
    win.lookup_action("reopen-tab").activate(None)
    check("closing a tab that still loads keeps its place", win.current.loading and win.current.place == place, (win.current.place, place))
    yield 2500
    again = win.current
    seen = []
    again.webview.evaluate_javascript("window.scrollY", -1, None, None, None,
                                      lambda view, result: seen.append(view.evaluate_javascript_finish(result).to_double()))
    yield 300
    check("the reopened preview is at the line read before", again.mode == "preview" and read > 0 and seen and seen[0] > 100, (read, seen))
    settings.get().reset("default-mode-markdown")
    win.lookup_action("close-tab").activate(None)
    yield 400
    other.unlink()
    win.lookup_action("reopen-tab").activate(None)
    yield 300
    check("a deleted file is not reopened", len(win.documents) == count and win.current is doc)
    win.lookup_action("zoom-in").activate(None)
    toast = win._zoom_toast
    win.lookup_action("zoom-in").activate(None)
    check("zooming on changes the same toast", toast is not None and win._zoom_toast is toast)
    win.lookup_action("zoom-reset").activate(None)

    class Wheel:
        def __init__(self, state, unit=Gdk.ScrollUnit.WHEEL):
            self.get_current_event_state = lambda: state
            self.get_unit = lambda: unit

    control = Gdk.ModifierType.CONTROL_MASK
    before = app.zoom
    passed_on = not win._on_zoom_scroll(Wheel(Gdk.ModifierType(0)), 0, -1)
    check("the wheel alone scrolls", passed_on and app.zoom == before)
    win._on_zoom_scroll(Wheel(control), 0, -1)
    larger = app.zoom
    win._on_zoom_scroll(Wheel(control), 0, 1)
    check("Ctrl and the wheel zoom in and out", larger > before == app.zoom, (before, larger, app.zoom))
    pad = Wheel(control, Gdk.ScrollUnit.SURFACE)
    win._on_zoom_scroll(pad, 0, -15)
    small = app.zoom
    win._on_zoom_scroll(pad, 0, -30)
    check("a touchpad zooms by steps, not at every touch", small == before < app.zoom, (small, app.zoom))
    win.lookup_action("zoom-reset").activate(None)
    yield 300

    # a narrow window
    win.set_default_size(520, 700)
    yield 900
    check("a narrow window hides the outline", doc.split_view.get_collapsed() and not doc.split_view.get_show_sidebar())
    check("and the button says so", not button.get_active())
    check("the file name gets the room of Open's label", window.open_icon.get_visible() and not window.open_label.get_visible())
    needed = window.toolbar.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    check("nothing is cut off in the smallest window", needed <= window.get_size_request()[0], needed)
    button.emit("clicked")
    yield 500
    check("the button opens the outline over the text", doc.split_view.get_show_sidebar() and button.get_active())
    button.emit("clicked")
    yield 500
    check("and closes it", not doc.split_view.get_show_sidebar() and not button.get_active())
    win.lookup_action("outline").activate(None)
    yield 500
    check("F9 opens it over the text", doc.split_view.get_show_sidebar() and settings.get().get_boolean("show-outline"))
    outline.emit("move-section", 4, 1)
    yield 500
    check("moving a section keeps it open", doc.split_view.get_show_sidebar() and outline.list.get_focus_child() is not None)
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
    check("a missing picture shows its description", found.get("text") == "Opis zdjęcia1", found)
    page = Path(FOLDER) / "page.html"
    done = []
    doc._write_html(Gio.File.new_for_path(str(page)), lambda *args: done.append(args))
    yield 1500
    html = page.read_text() if page.exists() else ""
    body = html[html.find("<article"):]
    check("the exported page has its own contents list", "exported" in html[:200] and 'id="toc"' in html)
    check("the exported page keeps the picture", 'alt="Opis zdjęcia"' in body and "missing-image" not in body and "not-shown" not in body, body[:300])

    # an unclosed code block would swallow the section put after it
    doc.set_mode("edit")
    doc.buffer.set_text("## A\n\na\n\n## B\n\n```\nkod")
    yield 700
    check("a section with an unclosed code block stays", not outline.can_move(1, -1) and not outline.can_move(0, 1))

    # other files have no outline to swipe in
    settings.get().set_boolean("show-outline", False)
    yield 200
    check("no swipe opens a hidden outline", not doc.split_view.get_enable_show_gesture())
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
sys.stdout.flush()
for name, ok, detail in results:
    print("OK  " if ok else "FAIL", name, "" if ok else detail)
if not finished:
    print("FAIL the scenario stopped before its end")
sys.exit(0 if finished and all(ok for _name, ok, _detail in results) else 1)
