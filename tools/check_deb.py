"""Run by check_deb.sh: the first start of the installed application, not of this source tree."""

import os
import sys
import tempfile
import traceback
from pathlib import Path

sys.path[0] = "/usr/share/verso"
from verso import app, defaultapp  # noqa: E402

from gi.repository import GLib, Graphene, Gtk  # noqa: E402

PICTURES = Path(sys.argv[1])
NOTE = Path(tempfile.mkdtemp()) / "note.md"
NOTE.write_text("# Title\n\nSome **bold** text.\n\n- [x] done\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
errors, finished = [], []
sys.excepthook = lambda kind, value, tb: (errors.append(value), traceback.print_exception(kind, value, tb))


def picture(window, name):
    snapshot, size = Gtk.Snapshot(), (window.get_width(), window.get_height())
    Gtk.WidgetPaintable(widget=window).snapshot(snapshot, *size)
    window.get_renderer().render_texture(snapshot.to_node(), Graphene.Rect().init(0, 0, *size)).save_to_png(str(PICTURES / f"{name}.png"))


def steps():
    yield 3000
    window = application.get_active_window()
    question = window.get_visible_dialog()
    assert question is not None, "the first start did not ask which files to open"
    picture(window, "question")
    question.emit("response", "set")
    question.force_close()
    yield 500
    assert defaultapp.is_default("markdown") and not defaultapp.is_default("csv")
    doc = window.current
    assert doc.spelling is not None, "no spell checker"
    doc.set_mode("split")
    yield 2500
    found = []
    doc.webview.evaluate_javascript("document.querySelector('h1').innerText + document.querySelectorAll('td').length", -1, None, None, None,
                                    lambda view, result: found.append(view.evaluate_javascript_finish(result).to_string()))
    yield 500
    assert found == ["Title2"], f"the preview shows {found}"
    picture(window, "split")
    for action in ("preferences", "shortcuts"):
        application.activate_action(action, None)
        yield 1200
        shown = [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.ShortcutsWindow)] or [window]
        picture(shown[0], action)
        if window.get_visible_dialog():
            window.get_visible_dialog().force_close()
            yield 300
    finished.append(True)


def run(scenario):
    try:
        GLib.timeout_add(next(scenario), run, scenario)
    except StopIteration:
        application.quit()
    except Exception as error:
        errors.append(error)
        traceback.print_exc()
        application.quit()
    return False


application = app.Application()
run(steps())
application.run(["verso", str(NOTE)])
print("OK" if finished and not errors else "FAIL")
sys.stdout.flush()
os._exit(0 if finished and not errors else 1)
