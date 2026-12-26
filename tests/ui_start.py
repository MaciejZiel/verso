"""UI test of starting with a saved session: the window comes first, everything it can wait for after it.

Run: GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_start.py
"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="verso-ui-data-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gi.repository import Gio, GLib

from verso import session, window
from verso.app import Application

FOLDER = Path(tempfile.mkdtemp(prefix="verso-start-"))
NAMES = ["first.md", "shown.md", "gone.md", "data.csv", "last.md"]
results, errors, finished = [], [], []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


for name in NAMES:
    (FOLDER / name).write_text(f"# {name}\n\nSome text to read.\n" if name.endswith(".md") else "a,b\n1,2\n")
session.save_session([{"uri": (FOLDER / name).as_uri(), "draft": None, "encoding": "UTF-8", "newline": "LF", "etag": None, "goal": 300 if name == "last.md" else None}
                      for name in NAMES], NAMES.index("shown.md"))
(FOLDER / "gone.md").unlink()
app = Application()
restore = app._restore_session


def slow_restore(win):
    restore(win)
    time.sleep(window.FIRST_FRAME_MS / 1000 + 0.2)  # a slow disk or dozens of tabs: the window still comes first


app._restore_session = slow_restore
app.set_application_id("io.github.maciejziel.VersoStartTest")
sys.excepthook = lambda kind, value, tb: (errors.append(repr(value)), traceback.print_exception(kind, value, tb))


def named(win):
    return {doc.title: doc for doc in win.documents}


def at_first_frame(win):
    docs = named(win)
    check("the tabs are there in their order", [doc.title for doc in win.documents] == ["first.md", "shown.md", "data.csv", "last.md"], list(docs))
    check("the chosen tab is shown", win.current is docs["shown.md"])
    check("no web process holds up the window", all(doc.webview is None for doc in docs.values()))
    check("no dictionary holds up the window", all(doc.spelling is None for doc in docs.values()))
    check("the place of the preview shows, not an empty editor",
          docs["shown.md"].preview_box.get_visible() and not docs["shown.md"].editor_box.get_visible())
    check("the other tabs are read later", all(docs[name].loading for name in ("first.md", "data.csv", "last.md")))
    app.save_session_now()
    check("a session saved now has every tab", [Path(entry["uri"]).name for entry in session.load_session()["documents"]] == list(docs))


def until(condition):
    """Waits for the condition, on a busy computer for up to 10 s."""
    for _wait in range(200):
        if condition():
            return
        yield 50


def steps(win):
    docs = named(win)
    shown, last = docs["shown.md"], docs["last.md"]
    yield from until(lambda: shown._preview_ready and shown.spelling is not None and not any(doc.loading for doc in docs.values()))
    check("the preview of the chosen tab works", shown.mode == "preview" and shown.webview is not None and shown._preview_ready)
    check("every tab has its text", all(doc.text == (FOLDER / name).read_text().rstrip("\n") for name, doc in docs.items()),
          [(name, doc.text, doc.loading) for name, doc in docs.items()])
    check("tabs not shown have no preview and no dictionary", all(doc.webview is None and doc.spelling is None for doc in docs.values() if doc is not shown))
    check("a tab keeps its word goal", last.word_goal == 300)
    win.select_document(last)
    yield from until(lambda: last._preview_ready and last.spelling is not None)
    check("a tab chosen later gets both", last._preview_ready and last.spelling is not None)

    missing = win.open_file(Gio.File.new_for_path(str(FOLDER / "missing.md")))
    yield from until(lambda: not missing.loading)
    check("a file that cannot be read leaves an empty tab ready to type in",
          missing.file is None and missing.mode == "edit" and missing.editor_box.get_visible() and not missing.preview_box.get_visible())

    # A reload that fails leaves the view alone.
    win.select_document(shown)
    shown.set_mode("split")
    yield 300
    shown.paned.set_position(400)
    shown.load(Gio.File.new_for_path(str(FOLDER / "shown.md")))
    (FOLDER / "shown.md").unlink()
    yield from until(lambda: not shown.loading)
    yield 300
    check("a failed reload keeps the divider where it was", shown.mode == "split" and shown.paned.get_position() == 400, shown.paned.get_position())

    # Of several files opened at once only the last is shown.
    win.new_document()  # the empty tab may already have started its preview for the missing file
    win.tab_view.close_page(win.tab_view.get_page(missing))
    few = []
    for index in range(3):
        (FOLDER / f"few{index}.md").write_text("Text.\n")
        few.append(win.open_file(Gio.File.new_for_path(str(FOLDER / f"few{index}.md"))))
    yield from until(lambda: few[-1]._preview_ready and not any(doc.loading for doc in few))
    check("files opened together start one web process", [doc.webview is not None for doc in few] == [False, False, True],
          [(doc.webview is not None, doc.get_mapped(), doc.loading, doc.mode) for doc in few])

    # Closed before its file was read.
    other = window.Window(app)
    early = other.open_file(Gio.File.new_for_path(str(FOLDER / "first.md")), background=True)
    other.present()
    other.close()
    yield 1800
    check("a window closed before its first frame reads nothing", early._closed and early.webview is None and early._monitor is None)
    finished.append(True)
    app.quit()


def activated(_app):
    win = app.get_active_window()

    def painted(clock):
        clock.disconnect(handler)
        at_first_frame(win)
        state = steps(win)

        def tick():
            try:
                GLib.timeout_add(next(state), tick)
            except StopIteration:
                pass
            except Exception:
                traceback.print_exc()
                app.quit()
            return False

        tick()

    handler = win.get_frame_clock().connect("after-paint", painted)


app.connect_after("activate", activated)
GLib.timeout_add_seconds(70, lambda: (check("finished within the time limit", False), app.quit(), False)[-1])
app.run([])
check("no errors in callbacks", not errors, errors)
for name, ok, detail in results:
    print("OK  " if ok else "FAIL", name, "" if ok else detail)
if not finished:
    print("FAIL the scenario stopped before its end")
sys.exit(0 if finished and all(ok for _name, ok, _detail in results) else 1)
