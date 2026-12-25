"""UI test of the keyboard: real key presses, sent through the compositor, in a real Verso window.

Run: GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_keys.py [folder for pictures]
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
from gi.repository import Gdk, Gio, GLib, Graphene, Gtk

from verso import settings
from verso.app import Application
from verso.historydialog import HistoryDialog

PICTURES = Path(sys.argv[1]) if len(sys.argv) > 1 else None
FOLDER = tempfile.mkdtemp(prefix="verso-keys-")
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


class Keyboard:
    """The compositor's own remote control, so a press takes the same way as one from a keyboard."""
    NAME = "org.gnome.Mutter.RemoteDesktop"
    MODS = {"Ctrl": Gdk.KEY_Control_L, "Shift": Gdk.KEY_Shift_L, "Alt": Gdk.KEY_Alt_L}

    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.session = self.call("/org/gnome/Mutter/RemoteDesktop", self.NAME, "CreateSession")[0]
        self.call(self.session, f"{self.NAME}.Session", "Start")

    def call(self, path, interface, method, args=None):
        return self.bus.call_sync(self.NAME, path, interface, method, args, None, 0, 3000, None).unpack()

    def key(self, value, down):
        self.call(self.session, f"{self.NAME}.Session", "NotifyKeyboardKeysym", GLib.Variant("(ub)", (value, down)))

    def press(self, combination, wait=350):
        """"Ctrl+Shift+f"; yields until the window has had time to react."""
        *mods, name = combination.split("+")
        keys = [self.MODS[mod] for mod in mods] + [Gdk.keyval_from_name(name)]
        for value in keys:
            self.key(value, True)
            yield 15
        for value in reversed(keys):
            self.key(value, False)
        yield wait

    def type(self, text, wait=350):
        for char in text:
            value = Gdk.unicode_to_keyval(ord(char))
            self.key(value, True)
            yield 8
            self.key(value, False)
            yield 8
        yield wait


def steps(win):
    prefs = settings.get()
    for key in ("vim-mode", "show-folder", "folder"):
        prefs.reset(key)
    root = Path(FOLDER) / "Notes"
    root.mkdir()
    (root / "garden.md").write_text("# Garden\n\nTomatoes go outside in May.\n\n## Beds\n\nCarrots and onions.\n" * 12)
    (root / "bread.md").write_text("# Bread\n\nFlour, water, salt.\n")
    doc = win.open_file(Gio.File.new_for_path(str(root / "garden.md")))
    while doc.loading:
        yield 50
    keyboard = Keyboard()
    press, type_ = keyboard.press, keyboard.type
    doc.set_mode("edit")
    yield 600
    for _attempt in range(10):  # GNOME Shell starts in the overview, which Esc closes
        if win.is_active():
            break
        yield from press("Escape", 700)
    doc.view.grab_focus()
    yield 200
    check("the window has the keyboard", win.is_active() and doc.view.is_focus(), win.get_focus())

    # ---------- focus mode ----------
    for mode in ("edit", "split", "preview"):
        doc.set_mode(mode)
        yield 900
        yield from press("F11", 700)
        check(f"F11 turns focus mode on ({mode})", win.focus_mode and win.is_fullscreen())
        yield from press("Escape", 700)
        check(f"Esc leaves it ({mode})", not win.focus_mode and not win.is_fullscreen())
        check(f"and the text has the focus again ({mode})", (doc.webview if mode == "preview" else doc.view).is_focus(), win.get_focus())
    doc.set_mode("edit")
    yield 300
    yield from press("F11", 600)
    yield from press("Ctrl+f")
    yield from type_("on")
    yield from press("Escape")
    check("with the find bar open the first Esc closes only that", win.focus_mode and not doc.search_revealer.get_reveal_child())
    yield from press("Escape", 600)
    check("and the next one leaves focus mode", not win.focus_mode)
    yield from press("F11", 600)
    yield from press("F11", 600)
    check("F11 leaves it too", not win.focus_mode)
    prefs.set_boolean("vim-mode", True)
    yield 300
    yield from press("F11", 600)
    yield from press("i", 150)
    yield from press("Escape")
    check("with Vim keys Esc stays with Vim", win.focus_mode)
    yield from press("F11", 600)
    check("and F11 leaves", not win.focus_mode)
    prefs.set_boolean("vim-mode", False)
    yield 300

    # ---------- find ----------
    yield from press("Ctrl+Home")
    yield from press("Ctrl+f")
    yield from type_("onions")
    check("Ctrl+F finds while typing", doc.search_label.get_text().startswith("1 "), doc.search_label.get_text())
    yield from press("Return")
    check("Enter goes to the next match", doc.search_label.get_text().startswith("2 "), doc.search_label.get_text())
    yield from press("Shift+Return")
    check("Shift+Enter goes back", doc.search_label.get_text().startswith("1 "), doc.search_label.get_text())
    yield from press("Escape")
    bounds = doc.buffer.get_selection_bounds()
    check("Esc leaves the match selected in the text", doc.view.is_focus() and bounds and doc.buffer.get_text(*bounds, True) == "onions")
    yield from press("Ctrl+b")
    check("Ctrl+B makes the selection bold", "**onions**" in doc.text)
    yield from press("Ctrl+z")
    check("Ctrl+Z takes it back", "**" not in doc.text)
    doc.set_mode("preview")
    yield 900
    yield from press("Ctrl+f")
    yield from type_("onions", 600)
    check("Ctrl+F works in the preview", doc.search_revealer.get_reveal_child() and doc.search_label.get_text()[:1].isdigit(),
          (doc.search_label.get_text(), doc.search_entry.get_text(), doc._search_surface))
    yield from press("Escape")
    check("Esc closes it there", not doc.search_revealer.get_reveal_child() and doc.webview.is_focus())
    yield from press("Ctrl+h", 600)
    check("Ctrl+H switches to the text to replace in", doc.mode != "preview" and doc.search_revealer.get_reveal_child(), doc.mode)
    yield from press("Escape")

    # ---------- moving around ----------
    doc.set_mode("edit")
    yield 200
    yield from press("Ctrl+e", 700)
    check("Ctrl+E shows the preview", doc.mode == "preview")
    yield from press("Ctrl+e", 500)
    check("and the text again", doc.mode == "edit" and doc.view.is_focus())
    yield from press("Ctrl+l", 500)
    yield from type_("5")
    yield from press("Return", 500)
    line = doc.buffer.get_iter_at_mark(doc.buffer.get_insert()).get_line()
    check("Ctrl+L goes to a line", line == 4 and doc.view.is_focus(), (line, win.get_focus()))
    outline = prefs.get_boolean("show-outline")
    if doc.split_view.get_show_sidebar():
        yield from press("F9", 800)
    yield from press("F9", 800)
    check("F9 opens the outline with the keyboard in it", win.get_focus().is_ancestor(doc.outline), win.get_focus())
    yield from press("Down", 200)
    yield from press("Escape")
    check("Esc goes back to the text", doc.view.is_focus(), win.get_focus())
    yield from press("F9", 800)
    check("F9 closes the outline", not doc.split_view.get_show_sidebar())
    yield from press("Ctrl+Shift+p", 500)
    yield from type_("bread")
    yield from press("Escape", 500)
    check("Esc closes the command palette", doc.view.is_focus(), win.get_focus())
    yield from press("Ctrl+Shift+p", 500)
    yield from type_("focus mode")
    yield from press("Return", 800)
    check("Enter in the palette runs the command", win.focus_mode)
    yield from press("Escape", 700)
    check("Esc leaves focus mode after the palette", not win.focus_mode)

    # ---------- folder ----------
    prefs.set_string("folder", str(root))
    yield from press("Shift+F9", 900)
    check("Shift+F9 opens the folder", win.folder_split.get_show_sidebar())
    yield from press("Ctrl+Shift+f", 500)
    yield from type_("flour", 800)
    yield from press("Down", 200)
    check("Down goes from the search to the results", win.get_focus().is_ancestor(win.folder_panel.results), win.get_focus())
    yield from press("Down", 200)
    yield from press("Return", 900)
    check("Enter opens the result", win.current.title == "bread.md", win.current.title)
    focus = win.get_focus()
    check("and the keyboard is in the text", focus is not None and focus.is_ancestor(win.current), focus)
    yield from press("Ctrl+Shift+f", 400)
    yield from press("Escape", 300)
    check("Esc clears the search and shows the files", win.folder_panel.entry.get_text() == "" and win.folder_panel.stack.get_visible_child_name() == "tree")
    yield from press("Escape", 300)
    focus = win.get_focus()
    check("another Esc goes back to the text", focus is not None and focus.is_ancestor(win.current), focus)
    yield from press("Shift+F9", 900)
    check("Shift+F9 closes the folder", not win.folder_split.get_show_sidebar())

    # ---------- tabs and history ----------
    yield from press("Ctrl+Tab", 500)
    focus = win.get_focus()
    check("Ctrl+Tab goes to the next tab, the keyboard too", win.current is doc and focus is not None and focus.is_ancestor(doc), (win.current.title, focus))
    yield from press("Ctrl+End")
    check("Ctrl+End goes to the end of the text, not to the last tab", win.current is doc and doc.buffer.get_iter_at_mark(doc.buffer.get_insert()).is_end(),
          win.current.title)
    yield from type_(" and leeks")
    yield from press("Ctrl+s", 700)
    check("Ctrl+S saves", not doc.modified and "leeks" in (root / "garden.md").read_text(),
          (doc.modified, doc.mode, doc.text[-30:], win.get_focus(), [(d.title, d.mode, d.webview is win.get_focus()) for d in win.documents]))
    yield from press("Ctrl+Alt+h", 900)
    check("Ctrl+Alt+H opens the history", win.get_visible_dialog() is not None)
    picture(win, "keys-history")
    yield from press("Escape", 700)
    check("Esc closes it", win.get_visible_dialog() is None and doc.view.is_focus(), win.get_focus())
    count = len(win.documents)
    yield from press("Ctrl+w", 500)
    check("Ctrl+W closes the tab", len(win.documents) == count - 1)
    yield from press("Ctrl+Shift+t", 900)
    check("Ctrl+Shift+T brings it back", len(win.documents) == count)
    prefs.set_boolean("show-outline", outline)
    for key in ("vim-mode", "show-folder", "folder"):
        prefs.reset(key)
    for each in win.documents:
        each.buffer.set_modified(False)
    finished.append(True)
    win.get_application().quit()


app = Application()
app.set_application_id("io.github.maciejziel.VersoKeysTest")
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
GLib.timeout_add_seconds(90, lambda: (check("finished within the time limit", False), app.quit(), False)[-1])
app.run([])
check("no errors in callbacks", not errors, errors)
for name, ok, detail in results:
    print("OK  " if ok else "FAIL", name, "" if ok else detail)
if not finished:
    print("FAIL the scenario stopped before its end")
sys.exit(0 if finished and all(ok for _name, ok, _detail in results) else 1)
