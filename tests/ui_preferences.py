"""UI test of the preferences: colours, fonts and own shortcuts in a real Verso window (needs a display).

Run: GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_preferences.py [folder for pictures]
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
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk

from verso import defaultapp, settings, shortcuts
from verso.app import Application
from verso.preferences import PreferencesDialog, ShortcutDialog

PICTURES = Path(sys.argv[1]) if len(sys.argv) > 1 else None
FOLDER = tempfile.mkdtemp(prefix="verso-preferences-")
CONTROL, SHIFT, NONE = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK, Gdk.ModifierType(0)
results, finished = [], []
# The choice of files goes to a file of this test, never to the real mimeapps.list.
MIMEAPPS = Path(FOLDER) / "mimeapps.list"
defaultapp.config_path = lambda: str(MIMEAPPS)
defaultapp.available = lambda: True


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


def picture(win, name):
    if PICTURES is None:
        return
    paintable = Gtk.WidgetPaintable(widget=win)
    snapshot = Gtk.Snapshot()
    paintable.snapshot(snapshot, win.get_width(), win.get_height())
    node = snapshot.to_node()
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


def steps(win):
    app = win.get_application()
    prefs = settings.get()
    note = Path(FOLDER) / "note.md"
    note.write_text("# Title\n\nSome text with a [link](https://example.org) and `code`.\n\n- [x] done\n")
    doc = win.open_file(Gio.File.new_for_path(str(note)))
    while doc.loading:
        yield 50
    doc.set_mode("split")
    yield 1500
    style = Adw.StyleManager.get_default()

    # colours
    prefs.set_string("color-scheme", "dark")
    yield 400
    dark = yield from page_value(doc, "document.documentElement.classList.contains('dark')")
    check("dark is dark in the window and the preview", style.get_dark() and dark == "true", dark)
    prefs.set_string("color-scheme", "light")
    yield 400
    dark = yield from page_value(doc, "document.documentElement.classList.contains('dark')")
    check("light is light in both", not style.get_dark() and dark == "false", dark)
    prefs.set_string("accent-color", "green")
    yield 300
    green = Adw.AccentColor.GREEN.to_rgba().to_string()
    accent = yield from page_value(doc, "document.documentElement.style.getPropertyValue('--sys-accent')")
    check("the accent colour reaches the preview", accent == green, (accent, green))
    probe = Gtk.Label(css_classes=["accent"])
    doc.statusbar.append(probe)
    yield 100
    color = probe.get_color()
    check("and the window", color.green > color.red and color.green > color.blue, color.to_string())
    doc.statusbar.remove(probe)

    # fonts
    before = doc.view.get_line_yrange(doc.buffer.get_start_iter())[1]
    prefs.set_double("line-height", 2.0)
    yield 300
    after = doc.view.get_line_yrange(doc.buffer.get_start_iter())[1]
    check("line spacing changes the editor", after > before * 1.4, (before, after))
    prefs.reset("line-height")
    size_before = yield from page_value(doc, "getComputedStyle(document.body).fontSize")
    prefs.set_boolean("preview-use-style-font", False)
    prefs.set_string("preview-font", "DejaVu Serif Bold Italic 18")
    yield 300
    font = yield from page_value(doc, "getComputedStyle(document.body).fontFamily + '|' + [getComputedStyle(document.body).fontWeight, getComputedStyle(document.body).fontStyle, getComputedStyle(document.body).fontSize]")
    check("the preview takes the chosen font", "DejaVu Serif" in font and font.endswith("|700,italic,24px"), font)
    from verso import render
    from verso.document.preview import preview_font
    page = render.export_page("t", "theme-github own-font", "<p>x</p>", "", font=preview_font())
    check("an exported page carries the font", "DejaVu Serif" in page.split("<head>")[0] and "--own-size: 24.0px" in page.split("<head>")[0], page[:300])
    prefs.reset("preview-use-style-font")
    yield 300
    size_after = yield from page_value(doc, "getComputedStyle(document.body).fontSize")
    check("and gives it back", size_before == size_after, (size_before, size_after))

    # the colours at the top of the main menu
    def inside(widget, found):
        child = widget.get_first_child()
        while child is not None:
            if isinstance(child, found):
                yield child
            yield from inside(child, found)
            child = child.get_next_sibling()

    menu_button = next(b for b in inside(win, Gtk.MenuButton) if b.get_primary())
    menu = menu_button.get_popover()
    menu_button.popup()
    yield 700
    themes = [b for b in inside(menu, Gtk.CheckButton) if b.has_css_class("verso-theme")]
    check("the menu shows the colours in use", [b.get_active() for b in themes] == [False, True, False], [b.get_active() for b in themes])
    picture(menu, "menu-light")
    themes[2].activate()
    yield 500
    check("a click makes the window dark and leaves the menu open", prefs.get_string("color-scheme") == "dark" and style.get_dark()
          and menu.get_mapped() and [b.get_active() for b in themes] == [False, False, True], prefs.get_string("color-scheme"))
    picture(menu, "menu-dark")
    prefs.set_string("color-scheme", "light")
    yield 300
    check("the menu follows the preferences", themes[1].get_active())
    menu_button.popdown()
    yield 300
    win.get_application().activate_action("appearance", None)
    yield 700
    opened = win.get_visible_dialog()
    check("Appearance opens the preferences there", isinstance(opened, PreferencesDialog) and opened.get_visible_page().get_title() in ("Appearance", "Wygląd"))
    opened.force_close()
    yield 400

    # the dialog
    dialog = PreferencesDialog()
    dialog.present(win)
    yield 900
    picture(win, "appearance")
    prefs.set_string("color-scheme", "dark")
    yield 500
    picture(win, "appearance-dark")
    prefs.set_string("color-scheme", "light")
    pages = {"preview": None, "shortcuts": None}
    row = dialog.shortcut_rows["win.bold"]
    pages["shortcuts"] = row.get_ancestor(Adw.PreferencesPage)
    dialog.set_visible_page(pages["shortcuts"])
    yield 500
    picture(win, "shortcuts")

    # a new shortcut
    row.activate()
    yield 500
    capture = win.get_visible_dialog()
    check("a row asks for its shortcut", isinstance(capture, ShortcutDialog), capture)
    picture(win, "capture")
    check("no shortcut runs meanwhile", app.get_accels_for_action("win.bold") == [] and app.get_accels_for_action("app.quit") == [])
    capture.press(Gdk.KEY_j, NONE)
    check("a letter alone is refused", shortcuts.own() == {} and "Super" in capture.status.get_description(), capture.status.get_description())
    capture.press(Gdk.KEY_c, CONTROL)
    check("a key of the editor is refused", shortcuts.own() == {} and not capture.take.get_visible())
    capture.press(Gdk.KEY_t, CONTROL)
    check("a used key asks first", shortcuts.own() == {} and capture.take.get_visible())
    yield 300
    picture(win, "capture-taken")
    capture.press(Gdk.KEY_J, CONTROL | SHIFT, SHIFT)
    yield 500
    check("a free key is set at once", shortcuts.own() == {"win.bold": ["<Shift><Control>j"]}, shortcuts.own())
    check("and works", app.get_accels_for_action("win.bold") == ["<Shift><Control>j"] and app.get_accels_for_action("app.quit") == ["<Control>q"],
          app.get_accels_for_action("win.bold"))
    check("the row shows it, with a way back", row.keys.get_accelerator() == "<Shift><Control>j" and row.reset.get_visible())

    # taking the key of another command
    dialog.shortcut_rows["win.code"].activate()
    yield 500
    capture = win.get_visible_dialog()
    capture.press(Gdk.KEY_o, CONTROL)
    capture.take.emit("clicked")
    yield 500
    check("the key moves to the new command", shortcuts.accels_for("win.code") == ["<Control>o"] and shortcuts.accels_for("win.open") == [])
    check("the tooltip no longer names it", "Ctrl" not in find_open(win).get_tooltip_text(), find_open(win).get_tooltip_text())
    dialog.shortcut_rows["win.open"].reset.emit("clicked")
    yield 200
    check("the default takes its key back", shortcuts.accels_for("win.open") == ["<Control>o"] and shortcuts.accels_for("win.code") == [])
    check("and the tooltip names it again", "Ctrl+O" in find_open(win).get_tooltip_text(), find_open(win).get_tooltip_text())

    dialog.shortcut_rows["win.italic"].activate()
    yield 500
    win.get_visible_dialog().press(Gdk.KEY_BackSpace, NONE)
    yield 500
    check("Backspace turns a shortcut off", shortcuts.accels_for("win.italic") == [] and app.get_accels_for_action("win.italic") == [])
    dialog.shortcut_rows["win.link"].activate()
    yield 500
    win.get_visible_dialog().press(Gdk.KEY_Escape, NONE)
    yield 500
    check("Esc changes nothing and brings the shortcuts back", shortcuts.accels_for("win.link") == ["<Control>k"]
          and app.get_accels_for_action("win.link") == ["<Control>k"])
    picture(win, "shortcuts-changed")
    dialog.reset_all.emit("activated")
    yield 200
    check("everything can be reset", shortcuts.own() == {} and app.get_accels_for_action("win.bold") == ["<Control>b"])

    win.set_default_size(400, 640)
    dialog.set_visible_page(dialog.scheme_box.get_ancestor(Adw.PreferencesPage))
    yield 700
    picture(win, "narrow")
    dialog.close()
    yield 500
    for key in ("color-scheme", "accent-color", "preview-font"):
        prefs.reset(key)

    win.set_default_size(900, 700)
    question = defaultapp.ask_once(win)
    yield 600
    check("the first start asks which files to open", question is not None and win.get_visible_dialog() is question)
    check("it asks once, also when another file is opened meanwhile", defaultapp.ask_once(win) is None)
    picture(win, "question")
    question.emit("response", "set")
    question.force_close()
    yield 400
    check("the suggested kinds open in Verso now", [kind[0] for kind in defaultapp.KINDS if defaultapp.is_default(kind[0])]
          == ["markdown", "json", "config", "text"], MIMEAPPS.read_text() if MIMEAPPS.exists() else "no file")
    check("the answer is remembered", prefs.get_boolean("asked-default-app"))
    dialog = PreferencesDialog()
    dialog.present(win)
    row = find_row(dialog, "JSON")
    dialog.set_visible_page(row.get_ancestor(Adw.PreferencesPage))
    yield 600
    check("the preferences show the choice", row.get_active())
    row.grab_focus()
    yield 400
    picture(win, "open-with")
    row.set_active(False)
    check("and turn it off", not defaultapp.is_default("json") and defaultapp.is_default("markdown"))
    dialog.close()
    yield 400
    doc.buffer.set_modified(False)
    finished.append(True)
    app.quit()


def find_row(widget, title):
    if isinstance(widget, Adw.SwitchRow) and widget.get_title() == title:
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = find_row(child, title)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def find_open(win):
    return win.open_label.get_ancestor(Gtk.MenuButton)


app = Application()
app.set_application_id("io.github.maciejziel.VersoPreferencesTest")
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
