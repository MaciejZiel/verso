"""Runs inside the installed snap (see check_snap.sh): what the confinement could break with files."""

import struct
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(1, "/snap/verso/current/usr/share/verso")
from gi.repository import Gio, GLib  # noqa: E402

from verso.app import Application  # noqa: E402

FOLDER = Path(sys.argv[1])
results, answers = [], {}


def check(name, ok, detail=""):
    results.append(ok)
    print("OK  " if ok else "FAIL", name, "" if ok else detail, flush=True)


def wait(condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        yield 100


def steps(app):
    win = app.get_active_window()
    note = FOLDER / "note.md"
    note.write_text("# Note\n\n![vector](picture.svg)\n\n![pixels](picture.png)\n\nText.\n")
    row = b"\0" + b"\x20\x60\xc0" * 120
    parts = (b"IHDR", struct.pack(">IIBBBBB", 120, 80, 8, 2, 0, 0, 0)), (b"IDAT", zlib.compress(row * 80)), (b"IEND", b"")
    (FOLDER / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data)) for kind, data in parts))
    (FOLDER / "picture.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80"><rect width="120" height="80" fill="red"/></svg>')
    doc = win.open_file(Gio.File.new_for_path(str(note)))
    yield from wait(lambda: not doc.loading)
    doc.set_mode("split")

    # Weston's invisible screen says 25.4 dots per inch, and WebKit sizes the SVG for it (31 = 120 × 25.4 / 96).
    good = ("120x80,120x80", "31x21,120x80")

    def shown():
        doc.webview.evaluate_javascript(
            "[...document.querySelectorAll('.markdown img')].map((i) => `${i.naturalWidth}x${i.naturalHeight}${i.className}`).join()",
            -1, None, None, None,
            lambda view, result: answers.update(pictures=view.evaluate_javascript_finish(result).to_string()))
        return answers.get("pictures") in good

    yield 2000
    yield from wait(shown, 10)
    check("pictures next to the file are shown", answers.get("pictures") in good, answers)

    doc.buffer.insert(doc.buffer.get_end_iter(), "Zażółć.\n")
    win.save_document(doc)
    yield from wait(lambda: not doc.buffer.get_modified())
    check("the file is saved", "Zażółć." in note.read_text(), note.read_text())

    doc.export_html(Gio.File.new_for_path(str(FOLDER / "note.html")), lambda ok: answers.update(html=ok))
    yield from wait(lambda: "html" in answers)
    check("export to HTML", answers.get("html") and "<h1" in (FOLDER / "note.html").read_text(), answers)
    doc.print_document(export_file=Gio.File.new_for_path(str(FOLDER / "note.pdf")), on_done=lambda ok: answers.update(pdf=ok))
    pdf = FOLDER / "note.pdf"
    yield from wait(lambda: "pdf" in answers)
    check("export to PDF", pdf.exists() and pdf.read_bytes().startswith(b"%PDF"), answers)

    # check_snap.sh starts Verso again with this file: it has to open here
    print("READY", flush=True)
    yield from wait(lambda: any(d.file and d.file.get_basename() == "cities.csv" for d in win.documents), 40)
    check("a second start opens its file in the same window",
          any(d.file and d.file.get_basename() == "cities.csv" for d in win.documents) and len(app.get_windows()) == 1)
    app.quit()


def start(app):
    if hasattr(app, "steps"):
        return
    app.steps = steps(app)

    def tick():
        try:
            GLib.timeout_add(next(app.steps), tick)
        except StopIteration:
            pass
        except Exception:
            results.append(False)
            app.quit()
            raise
        return False

    GLib.timeout_add(1000, tick)


app = Application()
app.connect_after("activate", start)
GLib.timeout_add_seconds(150, lambda: (results.append(False), app.quit()) and False)
app.run([])
sys.exit(0 if len(results) == 5 and all(results) else 1)
