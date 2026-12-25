"""UI test of the file history, the folder panel, the preview styles and PDF export in a real Verso window.

Run: GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_features.py [folder for pictures]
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
from gi.repository import Gio, GLib, Graphene, Gtk

from verso import history, settings
from verso.app import Application
from verso.historydialog import HistoryDialog

PICTURES = Path(sys.argv[1]) if len(sys.argv) > 1 else None
FOLDER = tempfile.mkdtemp(prefix="verso-features-")
results, finished = [], []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


def picture(win, name):
    if PICTURES is None:
        return
    paintable = Gtk.WidgetPaintable(widget=win)
    snapshot = Gtk.Snapshot()
    paintable.snapshot(snapshot, win.get_width(), win.get_height())
    node = snapshot.to_node()
    if node is None:  # being laid out
        GLib.timeout_add(60, picture, win, name)
        return
    size = Graphene.Rect().init(0, 0, win.get_width(), win.get_height())
    win.get_native().get_renderer().render_texture(node, size).save_to_png(str(PICTURES / f"{name}.png"))


def page_value(doc, script):
    """Runs a script in the preview; yields until its value is in the returned list."""
    values = []
    doc.webview.evaluate_javascript(script, -1, None, None, None,
                                    lambda view, result: values.append(view.evaluate_javascript_finish(result).to_string()))
    while not values:
        yield 30
    return values[0]


TEXT = "# Garden\n\nTomatoes go outside in the middle of May.\n\n## Beds\n\n" + "".join(
    f"### Bed {i}\n\nCarrots, onions and a row of beans that climb the fence behind them.\n\n" for i in range(1, 30))


def label_texts(box, kind=Gtk.Label):
    found, waiting = [], [box]
    while waiting:
        widget = waiting.pop(0)
        if isinstance(widget, kind):
            found.append(widget)
        child = widget.get_first_child()
        while child is not None:
            waiting.append(child)
            child = child.get_next_sibling()
    return found


def saved(doc):
    done = []
    doc.save(callback=done.append)
    while not done:
        yield 20
    return done[0]


def tree_rows(panel):
    model = panel.selection.get_model()
    return [model.get_item(i).get_item().path.name for i in range(model.get_n_items())]


def steps(win):
    prefs = settings.get()
    win.set_default_size(1280, 800)
    root = Path(FOLDER) / "Notes"
    (root / "Recipes" / "Soups").mkdir(parents=True)
    note = root / "garden.md"
    note.write_text(TEXT)
    (root / "Recipes" / "bread.md").write_text("# Bread\n\nFlour, water, salt.\n" + "\nKnead it.\n" * 60 + "\nBake with TOMATOES on top.\n")
    (root / "Recipes" / "Soups" / "gazpacho.md").write_text("# Gazpacho\n\nCold tomatoes & <b>bread</b>.\n")
    (root / "todo.txt").write_text("buy seeds\n")
    doc = win.open_file(Gio.File.new_for_path(str(note)))
    while doc.loading:
        yield 50
    doc.set_mode("edit")
    yield 300

    # ---------- history ----------
    uri = doc.file.get_uri()
    doc.buffer.insert(doc.buffer.get_end_iter(), "\nThe first change.")
    check("the file is saved", (yield from saved(doc)))
    doc.buffer.insert(doc.buffer.get_end_iter(), "\nThe second change.")
    yield from saved(doc)
    history.wait()
    versions = [history.read(v) for v in history.versions(uri)]
    check("the text from before the first save and both saves are kept", [v.count("change.") for v in versions] == [2, 1, 0], len(versions))
    win.lookup_action("history").activate(None)
    yield 700
    dialog = win.get_visible_dialog()
    check("File History opens", isinstance(dialog, HistoryDialog), dialog)
    shown = dialog.buffer.get_text(dialog.buffer.get_start_iter(), dialog.buffer.get_end_iter(), True)
    check("it starts at the version before the last save, with what differs", dialog.text == versions[1] and "− The second change." in shown, shown[-200:])
    picture(win, "history")
    dialog.list.select_row(dialog.list.get_row_at_index(0))
    yield 300
    check("the version that is the text now has nothing to restore", dialog.stack.get_visible_child_name() == "same" and not dialog.restore.get_sensitive())
    dialog.list.select_row(dialog.list.get_row_at_index(2))
    dialog.modes.set_active_name("text")
    yield 300
    check("the whole text can be read", dialog.buffer.get_property("text") == versions[2])
    dialog.restore.emit("clicked")
    yield 500
    check("restoring puts the text back, not saved yet", doc.text == versions[2] and doc.modified and "second" in note.read_text())
    doc.buffer.undo()
    check("and one undo takes it back", doc.text == versions[0], doc.text[-60:])
    prefs.set_boolean("file-history", False)
    doc.buffer.insert(doc.buffer.get_end_iter(), "!")
    yield from saved(doc)
    history.wait()
    check("turned off, nothing is kept", len(history.versions(uri)) == 3)
    prefs.reset("file-history")
    crlf = root / "windows.txt"
    crlf.write_bytes("\ufeffa\r\nb\r\n".encode())
    other = win.open_file(Gio.File.new_for_path(str(crlf)))
    while other.loading:
        yield 50
    other.buffer.insert(other.buffer.get_end_iter(), "c")
    yield from saved(other)
    history.wait()
    check("the text before a save is the one the editor shows", [history.read(v) for v in history.versions(other.file.get_uri())] == ["\ufeffa\r\nbc", "\ufeffa\r\nb"],
          [history.read(v) for v in history.versions(other.file.get_uri())])

    # ---------- folder ----------
    win.select_document(doc)
    doc.set_mode("preview")
    yield 1200
    check("without a folder there is no button", not win.folder_button.get_visible() and win.folder_panel is None)
    win.set_default_size(620, 700)
    yield 700
    win.lookup_action("folder").activate(None)
    yield 700
    check("opened for the first time in a narrow window it is not empty", win.folder_split.get_show_sidebar()
          and win.folder_panel is not None and win.folder_panel.get_mapped())
    win.lookup_action("folder").activate(None)
    win.set_default_size(1280, 800)
    yield 900
    win.lookup_action("folder").activate(None)
    yield 900
    panel = win.folder_panel
    check("the empty panel offers to choose one", panel.get_mapped() and panel.stack.get_visible_child_name() == "none")
    picture(win, "folder-none")
    prefs.set_string("folder", str(root))
    yield 500
    check("the files are listed, folders first", tree_rows(panel) == ["Recipes", "garden.md", "todo.txt", "windows.txt"], tree_rows(panel))
    check("the open one is marked", panel.selection.get_selected() == 1)
    picture(win, "folder")
    bread = win.open_file(Gio.File.new_for_path(str(root / "Recipes" / "bread.md")))
    while bread.loading:
        yield 50
    yield 300
    check("opening a file deeper down opens its folder in the tree", tree_rows(panel)[:3] == ["Recipes", "Soups", "bread.md"]
          and panel.selection.get_selected() == 2, (tree_rows(panel), panel.selection.get_selected()))
    (root / "new.md").write_text("new")
    (root / "todo.txt").unlink()
    (root / ".hidden").write_text("")
    yield 900
    check("changes in the folder show by themselves", tree_rows(panel) == ["Recipes", "Soups", "bread.md", "garden.md", "new.md", "windows.txt"], tree_rows(panel))

    win.lookup_action("find-in-folder").activate(None)
    yield 100
    focus = win.get_focus()
    check("Search in All Files takes the focus", focus is not None and focus.is_ancestor(panel.entry), focus)
    panel.entry.set_text("tomatoes")
    yield 800
    texts = [label.get_text() for label in label_texts(panel.results)]
    check("the search lists files with their lines", {"garden.md", "bread.md", "gazpacho.md", "Cold tomatoes & <b>bread</b>."} <= set(texts), texts)
    picture(win, "folder-search")
    row = next(r for r in iter_rows(panel.results) if r.path.name == "bread.md" and r.match)
    bread.set_mode("edit")
    panel.results.emit("row-activated", row)
    yield 400
    bounds = bread.buffer.get_selection_bounds()
    check("a result opens at its place, selected", win.current is bread and bounds and bread.buffer.get_text(*bounds, True) == "TOMATOES", bounds)
    row = next(r for r in iter_rows(panel.results) if r.path.name == "gazpacho.md" and r.match)
    panel.results.emit("row-activated", row)
    yield 1200
    bounds = win.current.buffer.get_selection_bounds()
    check("also in a file that was not open", win.current.title == "gazpacho.md" and bounds and win.current.buffer.get_text(*bounds, True) == "tomatoes")
    panel.entry.set_text("nothing like this")
    yield 700
    check("an empty result says so", panel.stack.get_visible_child_name() == "nothing")
    panel.entry.emit("stop-search")
    yield 300
    check("Esc brings the files back", panel.stack.get_visible_child_name() == "tree" and panel.entry.get_text() == "")

    # places in files that are open and changed
    doc.buffer.insert(doc.buffer.get_start_iter(), "A new paragraph, not saved yet.\n\n")
    panel.entry.set_text("middle of May")
    panel._open_first()
    yield 900
    bounds = doc.buffer.get_selection_bounds()
    check("Enter waits for the results, and unsaved changes do not shift the place", win.current is doc and bounds
          and doc.buffer.get_text(*bounds, True) == "middle of May", (win.current.title, bounds))
    doc.buffer.undo()
    panel.entry.set_text("tomatoes")
    yield 800
    row = next(r for r in iter_rows(panel.results) if r.path.name == "bread.md" and r.match)
    gone = root / "gone.md"
    panel.open_file(gone, row.match)
    yield 700
    empty = win.current
    plain = win.open_file(Gio.File.new_for_path(str(root / "new.md")))
    while plain.loading:
        yield 50
    check("a result that is gone leaves no selection for the next file", plain is empty and not plain.buffer.get_selection_bounds(),
          (plain is empty, plain.buffer.get_selection_bounds()))
    panel.entry.set_text("")

    # the tree while files come and go
    win.select_document(win.open_file(Gio.File.new_for_path(str(root / "garden.md"))))
    (root / "Zoo").mkdir()
    (root / "Zoo" / "lion.md").write_text("lion")
    yield 800
    rows = tree_rows(panel)
    for name in ("Zoo", "Recipes"):
        row = panel.selection.get_model().get_item(tree_rows(panel).index(name))
        row.set_expanded(True)
    (root / "Attic").mkdir()
    (root / "zz.md").write_text("last")
    (Path(os.fsdecode(os.fsencode(root) + b"/caf\xe9.md"))).write_text("coffee and tomatoes")
    yield 900
    rows = tree_rows(panel)
    check("open folders stay open when files appear on both sides of them", "lion.md" in rows and "bread.md" in rows and "Attic" in rows
          and "zz.md" in rows, [os.fsencode(r) for r in rows])
    panel.entry.set_text("coffee")
    yield 800
    texts = [label.get_text() for label in label_texts(panel.results)]
    check("a name that is not UTF-8 is found and shown", "caf\ufffd.md" in texts, texts)
    panel.results.emit("row-activated", next(iter_rows(panel.results)))
    yield 700
    check("and opens", win.current.text == "coffee and tomatoes", win.current.text)
    panel.entry.set_text("")
    bread = win.open_file(Gio.File.new_for_path(str(root / "Recipes" / "bread.md")))
    win.select_document(bread)
    yield 300
    panel.selection.get_model().get_item(tree_rows(panel).index("Recipes")).set_expanded(False)
    (root / "zzz.md").write_text("")
    yield 800
    check("a folder closed by hand stays closed", "zzz.md" in tree_rows(panel) and "bread.md" not in tree_rows(panel))

    # the text glides with the panel
    win.select_document(doc)
    doc.set_mode("split")
    yield 1200
    for name, end in (("closing", False), ("opening", True)):
        seen = []
        handler = win.get_frame_clock().connect("after-paint", lambda _c: seen.append(
            (round(win.folder_steady.compute_bounds(win)[1].get_x()), round(win.panes.compute_bounds(win)[1].get_width()))))
        win.lookup_action("folder").activate(None)
        yield 900
        win.get_frame_clock().disconnect(handler)
        moving = [width for (edge, width), (after, _w) in zip(seen, seen[1:]) if edge != after]
        check(f"{name} the folder lays the text out once", len(moving) > 2 and len(set(moving[1:])) == 1 and win.folder_split.get_show_sidebar() is end,
              moving)
        check(f"{name} it leaves nothing behind", not win.folder_steady.held and win.panes.get_width() == win.folder_steady.get_width())
    win.lookup_action("outline").activate(None)
    yield 800
    picture(win, "folder-outline")
    win.lookup_action("folder").activate(None)
    yield 90
    picture(win, "folder-moving")
    yield 700
    win.lookup_action("folder").activate(None)
    yield 700
    win.lookup_action("focus-mode").activate(None)
    yield 700
    check("focus mode hides the folder", not win.folder_split.get_show_sidebar())
    win.lookup_action("focus-mode").activate(None)
    yield 900
    check("and brings it back", win.folder_split.get_show_sidebar())
    win.lookup_action("outline").activate(None)
    win.set_default_size(620, 700)
    yield 900
    check("a narrow window closes it", win.folder_split.get_collapsed() and not win.folder_split.get_show_sidebar())
    win.lookup_action("folder").activate(None)
    yield 600
    check("Shift+F9 opens it over the text", win.folder_split.get_show_sidebar() and prefs.get_boolean("show-folder"))
    picture(win, "folder-narrow")
    win.set_default_size(1280, 800)
    yield 900
    win.lookup_action("folder").activate(None)
    yield 700

    # ---------- styles and PDF ----------
    doc.set_mode("preview")
    for theme in ("book", "newspaper", "technical"):
        prefs.set_string("preview-theme", theme)
        yield 500
        classes = yield from page_value(doc, "document.documentElement.className")
        check(f"the {theme} style applies alone", classes.split().count(f"theme-{theme}") == 1 and classes.count("theme-") == 1, classes)
        picture(win, f"style-{theme}")
        for numbers in ((True, False) if theme == "book" else (True,)):
            prefs.set_boolean("page-numbers", numbers)
            target, done = Path(FOLDER) / f"{theme}-{numbers}.pdf", []
            doc.print_document(export_file=Gio.File.new_for_path(str(target)), on_done=done.append)
            while not done:
                yield 50
            data = target.read_bytes()
            check(f"{theme} PDF, numbers {numbers}", done == [True] and data.startswith(b"%PDF") and (b"(1 / " in data) is numbers, (done, len(data)))
            if PICTURES is not None:
                (PICTURES / target.name).write_bytes(data)
    for key in ("preview-theme", "page-numbers", "folder", "show-folder"):
        prefs.reset(key)
    for each in win.documents:
        each.buffer.set_modified(False)
    finished.append(True)
    win.get_application().quit()


def iter_rows(box):
    index = 0
    while (row := box.get_row_at_index(index)) is not None:
        yield row
        index += 1


app = Application()
app.set_application_id("io.github.maciejziel.VersoFeaturesTest")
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
GLib.timeout_add_seconds(95, lambda: (check("finished within the time limit", False), app.quit(), False)[-1])
app.run([])
check("no errors in callbacks", not errors, errors)
for name, ok, detail in results:
    print("OK  " if ok else "FAIL", name, "" if ok else detail)
if not finished:
    print("FAIL the scenario stopped before its end")
sys.exit(0 if finished and all(ok for _name, ok, _detail in results) else 1)
