"""UI smoke test: drives a real Verso window (needs a display).

Run: GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_smoke.py
(bin/verso creates .dev/schemas on first start.)
"""
import os, sys, tempfile
# Drafts and session.json go to a throwaway folder, never to the real ~/.local/share/verso.
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix="verso-ui-data-")
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, GtkSource
import traceback
from verso.app import Application

S = tempfile.mkdtemp(prefix="verso-ui-")
os.makedirs(f"{S}/e2e")
Path(f"{S}/e2e/test.md").write_text("# Test\n\nAla ma kota.\n\n- [ ] zadanie\n")
Path(f"{S}/e2e/data.json").write_text('{"a":1,"b":[1,2,{"c":"ala"}]}')
results = []
finished = []  # set at the very end of the scenario
app = Application()
app.set_application_id("io.github.maciejziel.VersoTest")  # does not clash with a running instance

def check(name, cond):
    results.append((name, bool(cond)))

# Exceptions raised in GTK callbacks only reach sys.excepthook; keep them so checks can see them.
callback_errors = []
_default_hook = sys.excepthook
def _record_hook(kind, value, tb):
    callback_errors.append(f"{kind.__name__}: {value}")
    _default_hook(kind, value, tb)
sys.excepthook = _record_hook

def wait_loaded(doc, limit=400):
    """Yields until doc has finished loading, at most limit × 50 ms."""
    for _ in range(limit):
        if not doc.loading:
            return
        yield 50

def shot(win, path):
    paintable = Gtk.WidgetPaintable.new(win)
    snap = Gtk.Snapshot()
    paintable.snapshot(snap, win.get_width(), win.get_height())
    win.get_renderer().render_texture(snap.to_node(), None).save_to_png(path)

def unlabeled_buttons(widget):
    """Icon-only buttons without a tooltip (GTK reads the tooltip to screen readers when there is no label)."""
    found = []
    if isinstance(widget, (Gtk.SpinButton, Gtk.PopoverMenu)) or type(widget).__name__ == "AdwBackButton":
        return found  # GTK and libadwaita label the buttons inside these themselves
    if isinstance(widget, (Gtk.Button, Gtk.MenuButton)) and widget.get_icon_name() and not widget.get_tooltip_text():
        chain, node = [], widget
        while node is not None:
            chain.append(type(node).__name__)
            node = node.get_parent()
        found.append(widget.get_icon_name() + " in " + ">".join(chain[:6]))
    child = widget.get_first_child()
    while child is not None:
        found += unlabeled_buttons(child)
        child = child.get_next_sibling()
    return found

def click_response(dialog, label):
    """Clicks the button of an Adw.AlertDialog response, as the user would (emitting "response" by hand
    would be followed by the close response when the dialog closes)."""
    stack = [dialog]
    while stack:
        widget = stack.pop()
        if isinstance(widget, Gtk.Button) and widget.get_label() == label:
            widget.emit("clicked")
            return True
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return False

def steps(win):
    md = win.open_file(Gio.File.new_for_path(f"{S}/e2e/test.md"))
    yield 1200
    check("md opens in preview", md.mode == "preview" and md.kind == "markdown")
    check("title", win.window_title.get_title() == "test.md")
    md.set_mode("split")
    md.buffer.insert(md.buffer.get_end_iter(), "\n## Nowa sekcja\n")
    yield 600
    check("modified marker", win.window_title.get_title().startswith("• "))
    res = {}
    # The first render can lag on a slow machine (the dictionary loads with the first document): ask until it is there.
    for _ in range(30):  # at most 30 × 200 ms
        res.clear()
        md.webview.evaluate_javascript("document.querySelector('#content h2') ? document.querySelector('#content h2').textContent : ''", -1, None, None, None,
            lambda w, r, _u: res.setdefault("h2", w.evaluate_javascript_finish(r).to_string()), None)
        yield 200
        if res.get("h2") == "Nowa sekcja":
            break
    check("live preview shows new heading", res.get("h2") == "Nowa sekcja")
    md.show_search(replace=True)
    yield 300
    missing = unlabeled_buttons(win)
    check("icon buttons have descriptions", not missing)
    if missing:
        print("unlabeled:", missing)
    md.search_entry.set_text("kota")
    yield 400
    check("search count", md.search_label.get_text() == "1 of 1")
    md.replace_entry.set_text("psa")
    md.replace_all()
    yield 200
    win.lookup_action("save").activate(None)
    yield 600
    text = open(f"{S}/e2e/test.md").read()
    check("saved with replacement", "Ala ma psa." in text and "## Nowa sekcja" in text)
    check("not modified after save", not md.modified)
    md.hide_search()
    # a change on disk while the buffer is unmodified: reloaded automatically
    with open(f"{S}/e2e/test.md", "a") as f:
        f.write("\nDopisane z zewnątrz.\n")
    yield 1500
    check("external change reloaded", "Dopisane z zewnątrz." in md.buffer.get_property("text"))
    # another program's atomic save: a temporary file renamed over ours
    import os as _os
    tmp = f"{S}/e2e/.test.md.tmp"
    with open(tmp, "w") as f:
        f.write("# Test\n\nPodmienione atomowo.\n")
    _os.replace(tmp, f"{S}/e2e/test.md")
    yield 1500
    check("atomic replace reloaded", "Podmienione atomowo." in md.buffer.get_property("text"))
    md.set_mode("edit")
    md.show_search()
    md.search_entry.set_text("atomowo")
    yield 300
    md.hide_search()
    md.buffer.place_cursor(md.buffer.get_start_iter())
    md.show_search()
    md.find_next()
    yield 300
    check("search works after reopen", md.buffer.get_has_selection())
    md.hide_search()
    # saving over a change made on disk asks first: Cancel keeps the other program's text, Save Anyway writes ours
    conflict_path = f"{S}/e2e/konflikt.md"
    Path(conflict_path).write_text("pierwotny\n")
    conflict = win.open_file(Gio.File.new_for_path(conflict_path))
    yield from wait_loaded(conflict)
    yield 300
    conflict.buffer.insert(conflict.buffer.get_end_iter(), "\nmoje zmiany")  # the loader drops the last line break
    Path(conflict_path).write_text("z innego programu\n")
    _os.utime(conflict_path, (1_900_000_000, 1_900_000_000))  # a new modification time even within the same second
    yield 1200
    saved = {}
    conflict.save(callback=lambda ok: saved.setdefault("first", ok))
    yield 600
    dialog = win.get_visible_dialog()
    check("saving over a change on disk asks first", dialog is not None and Path(conflict_path).read_text() == "z innego programu\n")
    if dialog:
        click_response(dialog, "_Cancel")
    yield 300
    check("cancel keeps the file on disk", saved.get("first") is False and Path(conflict_path).read_text() == "z innego programu\n"
          and conflict.modified)
    conflict.save(callback=lambda ok: saved.setdefault("second", ok))
    yield 600
    dialog = win.get_visible_dialog()
    check("the dialog offers to save anyway", dialog is not None and click_response(dialog, "_Save Anyway"))
    yield 600
    check("save anyway writes our text", saved.get("second") is True and Path(conflict_path).read_text() == "pierwotny\nmoje zmiany\n"
          and not conflict.modified)
    # the file deleted on disk: a banner, the text counts as unsaved, and saving writes the file again
    Path(conflict_path).unlink()
    yield 1500
    check("deleted file shows a banner and keeps the text as unsaved", conflict.banner.get_revealed() and conflict.modified
          and conflict.buffer.get_property("text") == "pierwotny\nmoje zmiany")
    conflict.save(callback=lambda ok: saved.setdefault("deleted", ok))
    yield 600
    check("saving a deleted file writes it again", saved.get("deleted") is True and Path(conflict_path).exists()
          and Path(conflict_path).read_text() == "pierwotny\nmoje zmiany\n" and not conflict.banner.get_revealed())
    # bytes that do not fit the encoding: read-only (saving would fail or change them), with a way to reopen
    lossy_path = f"{S}/e2e/kodowanie.txt"
    Path(lossy_path).write_bytes(b"Za\xbf\xf3\xb3\xe6 g\xea\xb6l\xb1 ja\xbc\xf1\n")  # ISO-8859-2
    conflict.load(Gio.File.new_for_path(lossy_path), GtkSource.Encoding.get_utf8())
    yield from wait_loaded(conflict)
    yield 300
    conflict.save(callback=lambda ok: saved.setdefault("lossy", ok))
    yield 400
    check("a file read with replaced characters is read-only", not conflict.view.get_editable() and conflict.banner.get_revealed()
          and saved.get("lossy") is False and Path(lossy_path).read_bytes().startswith(b"Za\xbf"))
    conflict.reopen_with_encoding(GtkSource.Encoding.get_from_charset("ISO-8859-2"))
    yield from wait_loaded(conflict)
    yield 300
    check("reopening in the right encoding makes it editable", conflict.view.get_editable() and not conflict.banner.get_revealed()
          and conflict.buffer.get_property("text") == "Zażółć gęślą jaźń")
    # a read-only file deleted on disk is not turned into an editable draft (saving it would write the damage)
    Path(f"{S}/e2e/kodowanie2.txt").write_bytes(b"Za\xbf\xf3\xb3\xe6\n")
    conflict.load(Gio.File.new_for_path(f"{S}/e2e/kodowanie2.txt"), GtkSource.Encoding.get_utf8())
    yield from wait_loaded(conflict)
    yield 300
    Path(f"{S}/e2e/kodowanie2.txt").unlink()
    yield 1500
    check("a deleted read-only file stays read-only and out of the drafts", not conflict.modified
          and not conflict.view.get_editable() and conflict.banner.get_revealed())
    win.tab_view.close_page(win.tab_view.get_page(conflict))
    yield 200
    # binary data asks before opening; Open Anyway opens it
    Path(f"{S}/e2e/program.bin").write_bytes(b"\x7fELF\x02\x01\x01\x00\x00\x00" * 50)
    tabs_before = len(win.documents)
    binary = win.open_file(Gio.File.new_for_path(f"{S}/e2e/program.bin"))
    yield 300
    dialog = win.get_visible_dialog()
    check("binary file asks before opening", binary is None and dialog is not None and len(win.documents) == tabs_before)
    check("binary file opens anyway on request", dialog is not None and click_response(dialog, "_Open Anyway"))
    yield 600
    binary = next((d for d in win.documents if d.file and d.file.get_basename() == "program.bin"), None)
    check("binary file opened after the question", binary is not None)
    if binary is not None:
        yield from wait_loaded(binary)
        binary.buffer.set_modified(False)
        win.tab_view.close_page(win.tab_view.get_page(binary))
    yield 200
    # synchronized scrolling in Side by Side mode
    long_md = "".join(f"## Sekcja {i}\n\nAkapit numer {i} z odrobiną tekstu.\n\n" for i in range(120))
    md.buffer.set_text(long_md)
    md.set_mode("split")
    yield 1200
    _found, it = md.buffer.get_iter_at_line(200)  # around "Sekcja 50"
    y, _h = md.view.get_line_yrange(it)
    md.source_scroller.get_vadjustment().set_value(y)
    yield 600
    top = {}
    md.webview.evaluate_javascript(
        "(() => { const b = [...document.querySelectorAll('#content h2')].find(e => e.getBoundingClientRect().bottom > 0); return b ? b.textContent : ''; })()",
        -1, None, None, None, lambda w, r, _u: top.setdefault("h", w.evaluate_javascript_finish(r).to_string()), None)
    yield 300
    check("editor scroll moves preview", top.get("h") in ("Sekcja 49", "Sekcja 50", "Sekcja 51"))
    yield 300
    md.webview.evaluate_javascript("document.querySelectorAll('#content h2')[90].scrollIntoView()", -1, None, None, None, None, None)
    yield 700
    adj = md.source_scroller.get_vadjustment()
    it, _t = md.view.get_line_at_y(int(adj.get_value()))
    check("preview scroll moves editor", 355 <= it.get_line() <= 365)
    # outline (F9): the sections, the current one, jumping to a section
    win.lookup_action("outline").activate(None)
    yield 600
    rows = len(md.outline._rows)
    check("outline shows headings", md.split_view.get_show_sidebar() and rows == 120)
    focus = win.get_focus()
    check("F9 moves keyboard focus to the outline", focus is not None and focus.is_ancestor(md.outline))
    for controller in md.outline.observe_controllers():
        if isinstance(controller, Gtk.EventControllerKey):
            controller.emit("key-pressed", Gdk.KEY_Escape, 0, 0)
    check("Escape returns to the editor", win.get_focus() is md.view)
    md.focus_outline()
    win.lookup_action("outline").activate(None)
    yield 300
    check("hiding the focused outline returns focus to the editor", win.get_focus() is md.view)
    win.lookup_action("outline").activate(None)
    yield 300
    selected = md.outline.list.get_selected_row()
    check("outline highlights section in view", selected is not None and 88 <= selected.get_index() <= 92)
    md.outline.list.emit("row-activated", md.outline.list.get_row_at_index(10))
    yield 700
    cursor = md.buffer.get_iter_at_mark(md.buffer.get_insert())
    js_top = {}
    md.webview.evaluate_javascript(
        "[getComputedStyle(document.getElementById('toc')).display === 'none', [...document.querySelectorAll('#content h2')].find(e => e.getBoundingClientRect().bottom > 0).textContent].join('|')",
        -1, None, None, None, lambda w, r, _u: js_top.setdefault("v", w.evaluate_javascript_finish(r).to_string()), None)
    yield 300
    check("outline jumps editor to heading", cursor.get_line() == 40)
    md.outline.list.emit("row-activated", md.outline.list.get_row_at_index(119))
    yield 700
    selected = md.outline.list.get_selected_row()
    check("last heading stays highlighted at the end", selected is not None and selected.get_index() == 119)
    check("outline: preview follows and hides its toc", js_top.get("v") in ("true|Sekcja 9", "true|Sekcja 10"))
    md.set_mode("preview")
    md.outline.list.emit("row-activated", md.outline.list.get_row_at_index(70))
    yield 700
    selected = md.outline.list.get_selected_row()
    check("outline in preview mode", selected is not None and selected.get_index() in (69, 70))
    md.buffer.set_text(long_md + "# Koniec\n")
    yield 700
    check("outline updates while typing", len(md.outline._rows) == 121)
    win.lookup_action("outline").activate(None)
    yield 300
    check("outline hides", not md.split_view.get_show_sidebar())
    md.buffer.set_text("[skok](#sekcja-100)\n\n" + long_md)
    yield 700
    jump = {}
    md.webview.evaluate_javascript("window.scrollTo(0, 0); document.querySelector('#content a').click()", -1, None, None, None, None, None)
    yield 1200
    md.webview.evaluate_javascript(
        "String(Math.round(document.getElementById('sekcja-100').getBoundingClientRect().top))",
        -1, None, None, None, lambda w, r, _u: jump.setdefault("top", w.evaluate_javascript_finish(r).to_string()), None)
    yield 300
    check("link to a heading scrolls the preview", jump.get("top") is not None and 0 <= int(jump["top"]) <= 40)
    md.set_mode("split")
    md.buffer.set_modified(False)
    # previews of other formats: CSV, YAML, XML, HTML (without scripts), SVG
    def js_value(view, script, store, key):
        view.evaluate_javascript(script, -1, None, None, None,
                                 lambda w, r, _u: store.setdefault(key, w.evaluate_javascript_finish(r).to_string()), None)
    # The previews must stay offline: a local server records any request the pages make.
    import http.server, threading
    remote_hits = []
    class Recorder(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            remote_hits.append(self.path)
            self.send_response(404)
            self.end_headers()
        def log_message(self, *_args):
            pass
    remote = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=remote.serve_forever, daemon=True).start()
    remote_url = f"http://127.0.0.1:{remote.server_address[1]}"
    files = {
        "zdalne.html": (f"<link rel='stylesheet' href='{remote_url}/style.css'><h1>Zdalne</h1>"
                        f"<img src='{remote_url}/html.png'><img id='local' src='ikona.svg'>"
                        f"<div style='background: url({remote_url}/bg.png)'>tło</div>"),
        "zdalne.md": f"# Zdalne\n\n![obraz]({remote_url}/md.png)\n\n<img src='{remote_url}/raw.png'>\n",
        "dane.csv": "miasto;ludność\nKraków;800000\nŁódź;650000\nGdańsk;480000\n",
        "konf.yaml": "serwer:\n  port: 8080\n  hosty: [a, b]\n",
        "feed.xml": "<rss><channel><title>Wiadomości</title></channel></rss>",
        "strona.html": "<h1 id='t'>Nagłówek</h1><script>document.getElementById('t').textContent='SKRYPT'</script><iframe id='f' src='inna.html'></iframe>",
        "rss.xml": "<rss><channel><item><t>A</t></item><item><t>B</t></item></channel></rss>",
        "liczby.csv": "nazwa;kwota\na;1,500\nb;20\nc;300\n",
        "mieszane.csv": "miasto,rok\nMadryt,865\nPorto,300 BC\n",
        "ikona.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'><rect width='10' height='10'/></svg>",
        "tsconfig.json": '{\n  // komentarz\n  "strict": true,\n}\n',
        "zdarzenia.jsonl": '{"id": 1}\n{"id": 2}\n',
        ".env": "export TOKEN='abc'\nDEBUG=1\n",
    }
    opened = {}
    Path(f"{S}/e2e/inna.html").write_text("<p>RAMKA</p>")
    probe = win.open_file(Gio.File.new_for_path(f"{S}/e2e/inna.html"))
    yield 300
    check("html opens in the editor by default", probe.mode == "edit")
    win.tab_view.close_page(win.tab_view.get_page(probe))
    from verso import settings as _web
    _web.get().set_string("default-mode-web", "preview")  # the checks below read the HTML and SVG previews
    for name, content in files.items():
        Path(f"{S}/e2e/{name}").write_text(content)
        opened[name] = win.open_file(Gio.File.new_for_path(f"{S}/e2e/{name}"))
    yield 600
    check("background tabs start no web process", opened["dane.csv"].webview is None and opened[".env"].webview is not None)
    for doc in opened.values():
        win.tab_view.set_selected_page(win.tab_view.get_page(doc))
        yield 150
    yield 1200
    out = {}
    csv_doc = opened["dane.csv"]
    js_value(csv_doc.webview, "document.getElementById('json-count').textContent", out, "rows")
    js_value(csv_doc.webview, "document.querySelector('.data-table th:nth-child(2)').click(); document.querySelector('.data-table tbody td').textContent", out, "sorted")
    js_value(opened["konf.yaml"].webview, "[...document.querySelectorAll('.jkey')].map(e => e.textContent).join(',')", out, "yaml")
    js_value(opened["feed.xml"].webview, "document.querySelector('#json-tree').textContent", out, "xml")
    js_value(opened["strona.html"].webview, "document.getElementById('t').textContent", out, "html")
    js_value(opened["ikona.svg"].webview, "document.querySelector('.image-preview img') ? 'img' : ''", out, "svg")
    js_value(opened["strona.html"].webview, "(() => { const d = document.getElementById('f').contentDocument; return d && d.body ? d.body.textContent : ''; })()", out, "iframe")
    js_value(opened["rss.xml"].webview,
             "(() => { const items = [...document.querySelectorAll('.jnode')].filter(n => n.querySelector(':scope > .jrow .jkey')?.textContent === '\"item\"');"
             " items[0].querySelector('.jtoggle').click(); return items.map(n => n.classList.contains('jopen')).join(','); })()", out, "xml_items")
    js_value(opened["liczby.csv"].webview,
             "document.querySelector('.data-table th:nth-child(2)').click(); [...document.querySelectorAll('.data-table tbody td:nth-child(2)')].map(td => td.textContent).join(' ')", out, "numbers")
    js_value(opened["mieszane.csv"].webview,
             "[...document.querySelectorAll('.data-table th, .data-table td')].map(c => c.classList.contains('num') ? 'n' : '-').join('')", out, "mixed")
    js_value(opened["liczby.csv"].webview,
             "[...document.querySelectorAll('.data-table th, .data-table tbody td')].map(c => c.classList.contains('num') ? 'n' : '-').join('')", out, "numcol")
    js_value(opened["tsconfig.json"].webview, "[...document.querySelectorAll('.jkey')].map(e => e.textContent).join(',') + (document.querySelector('.error') ? ' ERR' : '')", out, "jsonc")
    js_value(opened["zdarzenia.jsonl"].webview, "[...document.querySelectorAll('.jkey')].filter(e => e.textContent === '\"id\"').length + ':' + !document.querySelector('.error')", out, "jsonl")
    js_value(opened[".env"].webview, "[...document.querySelectorAll('.jkey')].map(e => e.textContent).join(',')", out, "env")
    yield 800
    check("json with comments shows a tree", out.get("jsonc") == '"strict"')
    check("json lines show every record", out.get("jsonl") == "2:true")
    check(".env shows its keys", out.get("env") == '"TOKEN","DEBUG"')
    check("mixed column is not numeric", out.get("mixed") == "------")
    check("numeric column aligned as a whole", out.get("numcol") == "-n-n-n-n")
    check("html iframe blocked", out.get("iframe") == "")
    check("xml repeated tags open separately", out.get("xml_items") in ("false,true", "true,false"))
    check("thousands separator sorts as number", out.get("numbers") == "20 300 1,500")
    check("csv table", out.get("rows") == "Rows: 3" and out.get("sorted") == "Gdańsk")
    check("yaml tree", out.get("yaml") == '"serwer","port","hosty",0,1')
    check("xml tree", "Wiadomości" in out.get("xml", ""))
    check("html preview without scripts", out.get("html") == "Nagłówek")
    check("svg preview", out.get("svg") == "img")
    js_value(opened["zdalne.html"].webview, "String(document.getElementById('local').naturalWidth)", out, "local_img")
    yield 300
    check("html preview shows local images", out.get("local_img") == "10")
    check("previews make no network requests", not remote_hits)
    if remote_hits:
        print("requests:", remote_hits)
    remote.shutdown()
    win.tab_view.set_selected_page(win.tab_view.get_page(csv_doc))
    for _wait in range(40):
        if csv_doc.spelling is not None:
            break
        yield 50
    check("no spell check in data files", csv_doc.spelling is not None and not csv_doc.spelling.get_enabled() and not csv_doc.statusbar.words.get_visible())
    for doc in opened.values():
        win.tab_view.close_page(win.tab_view.get_page(doc))
    yield 400
    # PDF export: from the preview (Markdown) and from the source (plain text)
    pdf_results = {}
    md.print_document(export_file=Gio.File.new_for_path(f"{S}/e2e/preview.pdf"), on_done=lambda ok: pdf_results.setdefault("md", ok))
    Path(f"{S}/e2e/hidden.md").write_text("# Ukryty\n\nTekst.\n")
    hidden = win.open_file(Gio.File.new_for_path(f"{S}/e2e/hidden.md"))
    hidden_page = win.tab_view.get_page(hidden)
    win.tab_view.set_selected_page(win.tab_view.get_page(md))
    yield 300
    hidden.mode = "edit"  # as if restored in edit mode, never shown
    check("unshown tab has no preview yet", hidden.webview is None)
    hidden.print_document(export_file=Gio.File.new_for_path(f"{S}/e2e/hidden.pdf"), on_done=lambda ok: pdf_results.setdefault("hidden", ok))
    hidden.print_document(export_file=Gio.File.new_for_path(f"{S}/e2e/hidden.pdf"), on_done=lambda ok: pdf_results.setdefault("hidden2", ok))
    plain = win.new_document()
    plain.buffer.set_text("def f():\n    return 42\n" * 30)
    plain.print_document(export_file=Gio.File.new_for_path(f"{S}/e2e/source.pdf"), on_done=lambda ok: pdf_results.setdefault("plain", ok))
    yield 3000
    def is_pdf(path):
        return Path(path).exists() and Path(path).read_bytes()[:5] == b"%PDF-" and Path(path).stat().st_size > 1000
    # With a "Print to File" printer the PDF is written directly; without one the print dialog opens.
    direct = pdf_results.get("md") and is_pdf(f"{S}/e2e/preview.pdf")
    check("export preview to pdf (direct or via dialog)", direct or pdf_results.get("md", "missing") is None)
    for dialog_window in [w for w in Gtk.Window.list_toplevels() if w is not win and isinstance(w, Gtk.Window) and w.get_visible()]:
        dialog_window.close()
    check("export source to pdf", pdf_results.get("plain") and is_pdf(f"{S}/e2e/source.pdf"))
    check("export of a never shown preview waits for it, once", ("hidden" in pdf_results) and "hidden2" not in pdf_results
          and (pdf_results["hidden"] is None or is_pdf(f"{S}/e2e/hidden.pdf")))
    win.tab_view.close_page(hidden_page)
    # HTML export: a standalone file of the rendered preview, without scripts
    Path(f"{S}/e2e/wzory.md").write_text("# Wzory\n\n$$E = mc^2$$\n\n```python\nprint(1)\n```\n")
    formulas = win.open_file(Gio.File.new_for_path(f"{S}/e2e/wzory.md"))
    yield 1500
    html_result = {}
    formulas.export_html(Gio.File.new_for_path(f"{S}/e2e/wzory.html"), lambda ok: html_result.setdefault("ok", ok))
    yield 2500
    exported = Path(f"{S}/e2e/wzory.html").read_text() if Path(f"{S}/e2e/wzory.html").exists() else ""
    check("export to html writes a standalone page", html_result.get("ok") and "<h1" in exported and "class=\"katex" in exported
          and "data:font/woff2" in exported and "<script" not in exported and "<title>wzory</title>" in exported)
    win.tab_view.close_page(win.tab_view.get_page(formulas))
    plain.buffer.set_modified(False)
    win.tab_view.close_page(win.tab_view.get_page(plain))
    # preview themes
    from verso import settings as _s0
    _s0.get().set_string("preview-theme", "reader")
    yield 200
    theme = {}
    md.webview.evaluate_javascript("document.documentElement.className", -1, None, None, None,
                                   lambda w, r, _u: theme.setdefault("c", w.evaluate_javascript_finish(r).to_string()), None)
    yield 300
    check("preview theme applies", "theme-reader" in theme.get("c", ""))
    _s0.get().set_string("preview-theme", "github")
    # the preview takes the system accent colour: links in its readable (standalone) shade
    style = Adw.StyleManager.get_default()
    def css_rgb(rgba):
        return f"rgb({round(rgba.red * 255)}, {round(rgba.green * 255)}, {round(rgba.blue * 255)})"
    expected = {"accent": css_rgb(style.get_accent_color_rgba()),
                "link": css_rgb(style.get_accent_color().to_standalone_rgba(style.get_dark()))}
    accent = {}
    md.webview.evaluate_javascript(
        "(() => { const a = document.createElement('a'); a.href = '#x'; a.textContent = 'x';"
        " document.getElementById('content').append(a); const box = document.createElement('div');"
        " box.style.color = 'var(--accent)'; document.body.append(box);"
        " const r = JSON.stringify({link: getComputedStyle(a).color, accent: getComputedStyle(box).color});"
        " a.remove(); box.remove(); return r; })()", -1, None, None, None,
        lambda w, r, _u: accent.setdefault("v", w.evaluate_javascript_finish(r).to_string()), None)
    yield 300
    import json as _json
    check("preview follows the accent colour", _json.loads(accent.get("v", "{}")) == expected)
    if _json.loads(accent.get("v", "{}")) != expected:
        print("accent:", accent.get("v"), expected)
    # status bar: word count, position, go to line, language, indentation
    md.set_mode("edit")
    sb = md.statusbar
    md.buffer.set_text("jeden dwa trzy\ncztery\npięć sześć")
    yield 500
    check("word count", sb.words.get_child().get_text() == "6 words")
    md.buffer.select_range(md.buffer.get_start_iter(), md.buffer.get_iter_at_offset(9))
    yield 500
    check("selection word count", sb.words.get_child().get_text().startswith("2 words selected"))
    sb.words.popup()
    yield 600
    stats_rows = []
    row = sb.stats_list.get_first_child()
    while row is not None:
        stats_rows.append(row)
        row = row.get_next_sibling()
    # the popover used to close again at once because it was filled while it was being shown
    check("statistics popover stays open", sb.words.get_popover().get_visible() and len(stats_rows) == 7)
    sb.words.popdown()
    yield 200
    win.lookup_action("goto-line").activate(None)
    yield 300
    sb.goto_entry.set_text("3:6")
    sb.goto_entry.emit("activate")
    yield 200
    cursor = md.buffer.get_iter_at_mark(md.buffer.get_insert())
    check("go to line", cursor.get_line() == 2 and cursor.get_line_offset() == 5 and sb.position.get_child().get_text() == "Ln 3, Col 6")
    from gi.repository import GtkSource as _GS
    sb._set_language(_GS.LanguageManager.get_default().get_language("python3"))
    yield 100
    check("language from status bar", md.buffer.get_language().get_id() == "python3" and sb.language.get_child().get_text() == "Python")
    sb._syncing = True; sb.tabs_toggle.set_active(True); sb.width_spin.set_value(8); sb._syncing = False
    sb._on_indent_changed()
    check("indent override", not md.view.get_insert_spaces_instead_of_tabs() and md.view.get_tab_width() == 8
          and sb.indent.get_child().get_text() == "Tab Width: 8")
    md.set_mode("preview")
    check("status bar hidden in preview", not sb.get_visible())
    md.set_mode("edit")
    md.buffer.set_modified(False)
    # files from Windows: cp1250 + CRLF read correctly and saved without changing the encoding or line endings
    cp = f"{S}/e2e/windows.txt"
    Path(cp).write_bytes("Zażółć gęślą jaźń\r\ndruga linia\r\n".encode("cp1250"))
    win_doc = win.open_file(Gio.File.new_for_path(cp))
    yield 800
    check("cp1250 decoded", win_doc.buffer.get_property("text").startswith("Zażółć gęślą jaźń") and win_doc.encoding.get_charset() == "WINDOWS-1250")
    win_doc.buffer.insert(win_doc.buffer.get_end_iter(), "\ntrzecia")
    win.lookup_action("save").activate(None)
    yield 600
    check("save keeps cp1250 and CRLF", Path(cp).read_bytes() == "Zażółć gęślą jaźń\r\ndruga linia\r\ntrzecia\r\n".encode("cp1250"))
    win_doc.set_newline_type(GtkSource.NewlineType.LF)
    win_doc.set_save_encoding(GtkSource.Encoding.get_utf8())
    check("changing line endings marks modified", win_doc.modified)
    win.lookup_action("save").activate(None)
    yield 600
    check("save as UTF-8 + LF", Path(cp).read_bytes() == "Zażółć gęślą jaźń\ndruga linia\ntrzecia\n".encode("utf-8"))
    win.tab_view.close_page(win.tab_view.get_page(win_doc))
    yield 300
    # a big file: while loading, the buffer holds part of the file and GtkSourceView marks it modified
    errors_before = len(callback_errors)
    big_path = Path(f"{S}/e2e/duzy.txt")
    big_path.write_text("".join(f"Wiersz {i:07d}: lorem ipsum dolor sit amet, consectetur adipiscing elit\n" for i in range(110_000)))
    original = big_path.read_bytes()  # about 8 MB
    big = win.open_file(Gio.File.new_for_path(str(big_path)))
    for _ in range(200):  # until the loader has written its first part (before that the buffer is not modified)
        if big.buffer.get_char_count():
            break
        yield 5
    check("large file is still loading", big.loading and big.buffer.get_char_count() < len(original))
    check("loading view is read-only", not big.view.get_editable())
    bar = big.statusbar
    check("encoding and line endings unavailable while loading", not bar.save_encoding_action.get_enabled()
          and not bar.newline_action.get_enabled())
    bar._on_newline(bar.newline_action, GLib.Variant.new_string("CRLF"))
    check("line ending menu shows only what the document took", bar.newline_action.get_state().get_string() == "LF"
          and big.newline_type == GtkSource.NewlineType.LF)
    check("partly loaded buffer does not count as modified", big.buffer.get_modified() and not big.modified
          and not win.window_title.get_title().startswith("• "))
    win.lookup_action("save").activate(None)
    entry = big.session_entry()
    big.flush_draft()
    check("session keeps only the file of a loading document", entry is not None and entry["draft"] is None
          and entry["uri"] == big.file.get_uri() and big.draft_id is None)
    yield from wait_loaded(big)
    yield 300
    check("saving during load does not truncate the file", big_path.read_bytes() == original)
    check("large file loads completely", not big.loading and not big.modified and big.view.get_editable()
          and big.buffer.get_char_count() == len(original) - 1)  # the final newline is implicit in GtkSourceView
    check("encoding and line endings available after loading", big.statusbar.save_encoding_action.get_enabled()
          and big.statusbar.newline_action.get_enabled())
    win.tab_view.close_page(win.tab_view.get_page(big))
    yield 200
    # Ctrl+W while loading: no question, the load stops, the closed tab stops watching the file
    closing = win.open_file(Gio.File.new_for_path(str(big_path)))
    yield 20
    was_loading = closing.loading
    win.lookup_action("close-tab").activate(None)
    yield 300
    check("closing a loading tab does not ask", was_loading and win.get_visible_dialog() is None and closing not in win.documents)
    yield 4000  # longer than the whole load takes
    check("closed loading tab stops loading and watches nothing", closing._monitor is None and closing.webview is None
          and big_path.read_bytes() == original)
    # our own save reported by the monitor before the save finished: no reload (which would lose the undo history)
    Path(f"{S}/e2e/own.txt").write_text("pierwsza wersja\n")
    own = win.open_file(Gio.File.new_for_path(f"{S}/e2e/own.txt"))
    yield 400
    Path(f"{S}/e2e/own.txt").write_text("druga wersja\n")
    own._saving = True
    own._on_file_changed(None, own.file, None, Gio.FileMonitorEvent.CHANGES_DONE_HINT)
    own._saving = False
    check("file change during own save does not reload", not own.loading)
    yield from wait_loaded(own)
    # Reopen With Encoding queued during a load that then fails with an I/O error (not CANCELLED): it runs at once
    Path(f"{S}/e2e/own.txt").write_text("zażółć\n")
    class FailedLoader:
        def get_location(self):
            return own.file
        def load_finish(self, _result):
            raise GLib.Error.new_literal(Gio.io_error_quark(), "read failed", Gio.IOErrorEnum.FAILED)
    own._loading = True
    own._next_load = (own.file, GtkSource.Encoding.get_from_charset("ISO-8859-2"))
    own._on_loaded(FailedLoader(), None, (own.file, 0))
    started = own.loading and own._next_load is None
    yield from wait_loaded(own)
    check("reopen queued during a failed load runs right after it", started
          and own.encoding.get_charset() == "ISO-8859-2" and own.buffer.get_property("text") not in ("", "zażółć"))
    # a reload of the same file that fails partway: the partial text must not be saved over the file
    Path(f"{S}/e2e/own.txt").write_text("cały plik\n")
    yield 1500  # the file monitor reloads the unmodified document first
    yield from wait_loaded(own)
    own.buffer.set_text("część")
    own.buffer.set_modified(True)
    own._loading = True
    own._on_loaded(FailedLoader(), None, (own.file, 0))
    saved = []
    own.save(callback=saved.append)
    check("failed reload keeps the partial text read-only and unsaved", not own.modified and not own.view.get_editable()
          and saved == [False] and own.banner.get_revealed() and Path(f"{S}/e2e/own.txt").read_text() == "cały plik\n")
    own.reload()
    yield from wait_loaded(own)
    check("reloading after a failed reload makes it editable", own.view.get_editable() and own.buffer.get_property("text") == "cały plik"
          and not own.banner.get_revealed())
    win.tab_view.close_page(win.tab_view.get_page(own))
    # a paste the clipboard answers after a reload started: nothing goes into the loading buffer
    paste_path = Path(f"{S}/e2e/wklej.md")
    paste_path.write_text("".join(f"Wiersz {i:06d} lorem ipsum dolor sit amet\n" for i in range(40_000)))
    pasting = win.open_file(Gio.File.new_for_path(str(paste_path)))
    yield from wait_loaded(pasting)
    yield 200
    pasting.buffer.select_range(*pasting.buffer.get_bounds())
    pasting.view.get_clipboard().set("https://gnome.org")
    pasting.view.emit("paste-clipboard")
    pasting.reload()
    reloading = pasting.loading
    yield from wait_loaded(pasting)
    yield 300
    check("paste answered during a reload leaves the buffer alone", reloading and not pasting.modified
          and pasting.buffer.get_property("text") + "\n" == paste_path.read_text())
    win.tab_view.close_page(win.tab_view.get_page(pasting))
    win.tab_view.set_selected_page(win.tab_view.get_page(md))
    yield 200
    check("no errors in callbacks while loading and closing", len(callback_errors) == errors_before)
    if len(callback_errors) != errors_before:
        print("callback errors:", callback_errors[errors_before:])
    # Format Table: a stray \r above the table does not shift the line numbers
    tbl = win.new_document()
    tbl.kind = "markdown"
    tbl.buffer.set_text("Tekst\rdalej\n\n|a|b|\n|-|-|\n|1|2|\n")
    tbl.buffer.place_cursor(tbl.buffer.get_start_iter())
    tbl.format_tables()
    check("format table after a lone CR", tbl.buffer.get_property("text") == "Tekst\rdalej\n\n| a   | b   |\n| --- | --- |\n| 1   | 2   |\n")
    tbl.buffer.set_modified(False)
    win.tab_view.close_page(win.tab_view.get_page(tbl))
    yield 200
    js = win.open_file(Gio.File.new_for_path(f"{S}/e2e/data.json"))
    yield 1200
    check("json in second tab", win.tab_view.get_n_pages() == 2 and js.kind == "json")
    js.format_json()
    check("format json", js.buffer.get_property("text").startswith('{\n  "a": 1'))
    js.buffer.undo()
    check("format json undo", js.buffer.get_property("text") == '{"a":1,"b":[1,2,{"c":"ala"}]}')
    js.format_json()
    js.set_mode("edit")
    win.lookup_action("toggle-view").activate(None)
    check("ctrl+e toggles", js.mode == "preview")
    yield 300
    win.lookup_action("close-tab").activate(None)  # modified: has to ask
    yield 500
    check("unsaved dialog shown", win.get_visible_dialog() is not None)
    dialog = win.get_visible_dialog()
    if dialog:
        dialog.close()  # Anuluj
    yield 400
    check("cancel keeps tab", win.tab_view.get_n_pages() == 2)
    from verso import settings as _settings
    _settings.get().set_boolean("restore-session", False)  # without drafts, quitting must ask
    app.activate_action("quit", None)
    yield 500
    check("ctrl+q asks about unsaved", win.get_visible_dialog() is not None and win.get_visible())
    if win.get_visible_dialog():
        win.get_visible_dialog().close()
    yield 300
    _settings.get().set_boolean("restore-session", True)
    js.buffer.set_modified(False)
    # bracket pairing: "(" inserts "()", ")" steps over, Backspace removes the pair
    scratch = win.new_document()
    scratch._on_editor_key(None, Gdk.KEY_parenleft, 0, 0)
    check("auto-pair inserts pair", scratch.buffer.get_property("text") == "()")
    scratch._on_editor_key(None, Gdk.KEY_parenright, 0, 0)
    check("auto-pair steps over", scratch.buffer.get_property("text") == "()" and scratch.buffer.get_property("cursor-position") == 2)
    scratch.buffer.place_cursor(scratch.buffer.get_iter_at_offset(1))
    scratch._on_editor_key(None, Gdk.KEY_BackSpace, 0, 0)
    check("backspace removes pair", scratch.buffer.get_property("text") == "")
    scratch.buffer.insert_at_cursor("don")
    scratch._on_editor_key(None, Gdk.KEY_apostrophe, 0, 0)
    check("apostrophe inside word stays single", scratch.buffer.get_property("text") == "don")
    scratch.buffer.set_text("hello")
    scratch.buffer.select_range(scratch.buffer.get_start_iter(), scratch.buffer.get_end_iter())
    scratch._on_editor_key(None, Gdk.KEY_quotedbl, 0, 0)
    check("quote wraps selection", scratch.buffer.get_property("text") == '"hello"')
    # settings apply at once
    _settings.get().set_boolean("show-map", True)
    _settings.get().set_uint("tab-width", 2)
    _settings.get().set_string("style-scheme", "solarized-light")
    yield 200
    dark = Adw.StyleManager.get_default().get_dark()
    check("settings apply live", scratch.map is not None and scratch.view.get_tab_width() == 2
          and scratch.buffer.get_style_scheme().get_id() == ("solarized-dark" if dark else "solarized-light"))
    scratch.buffer.set_text("alfa beta alfa")
    scratch.buffer.place_cursor(scratch.buffer.get_start_iter())
    scratch.show_search()
    scratch.search_entry.set_text("alfa")
    yield 400
    scratch.find_next()
    yield 300
    check("search keeps selection with map shown", scratch.buffer.get_has_selection())
    scratch.hide_search()
    scratch.buffer.set_modified(False)
    # the JSON tree keeps the key order of the file
    js.buffer.set_text('{"z": 1, "10": [true], "a": {}}')
    js.set_mode("preview")
    yield 600
    raw = {}
    js.webview.evaluate_javascript(
        "[...document.querySelectorAll('#json-bar button')].pop().click(); document.getElementById('json-raw').textContent",
        -1, None, None, None, lambda w, r, _u: raw.setdefault("text", w.evaluate_javascript_finish(r).to_string()), None)
    yield 400
    check("raw json keeps order", raw.get("text") == '{\n  "z": 1,\n  "10": [\n    true\n  ],\n  "a": {}\n}')
    # drafts: closing a window with unsaved changes does not ask, and the session comes back with the text
    import json as _json
    from verso import session as _session
    win.tab_view.set_selected_page(win.tab_view.get_page(js))
    scratch.buffer.set_text("niezapisany szkic")  # a new document without a file
    yield 1800  # autozapis
    _session.wait_for_writes()
    check("draft written", scratch.draft_id is not None and _session.read_draft(scratch.draft_id) == "niezapisany szkic")
    app.hold()
    win.close()
    yield 1500  # longer than the session save delay: a late timer must not wipe the session
    check("closing last window does not ask", win.get_visible_dialog() is None and not win.get_visible())
    data = _json.loads((_session.data_dir() / "session.json").read_text())
    entries = data["documents"]
    js_entry = next((e for e in entries if e["uri"] and e["uri"].endswith("data.json")), None)
    check("session has drafts", js_entry is not None and js_entry["draft"] and any(e["uri"] is None and e["draft"] for e in entries))
    new_win = app._new_window()
    app._restore_session(new_win)
    yield 800
    docs = new_win.documents
    restored_js = next((d for d in docs if d.file and d.file.get_basename() == "data.json"), None)
    restored_draft = next((d for d in docs if d.file is None), None)
    check("drafts restored", restored_js is not None and restored_js.modified
          and restored_js.buffer.get_property("text") == '{"z": 1, "10": [true], "a": {}}'
          and restored_draft is not None and restored_draft.buffer.get_property("text") == "niezapisany szkic")
    check("selected tab restored", new_win.current is restored_js)
    # saving a draft removes the draft file
    restored_js.save()
    yield 600
    check("saving removes draft", restored_js.draft_id is None and not restored_js.modified
          and Path(f"{S}/e2e/data.json").read_text().startswith('{"z": 1'))
    # a draft of a file changed on disk meanwhile: a banner instead of a silent overwrite
    stale = new_win.restore_draft(Gio.File.new_for_path(f"{S}/e2e/test.md"), "stary szkic", _session.new_draft_id(), etag="0:0")
    check("draft of changed file shows banner", stale.banner.get_revealed())
    # reopening with another encoding asks when there are unsaved changes
    stale.reopen_with_encoding(GtkSource.Encoding.get_utf8())
    yield 300
    dialog = new_win.get_visible_dialog()
    check("reopen with encoding asks", dialog is not None)
    if dialog:
        dialog.force_close()
    yield 200
    check("cancel keeps unsaved text", stale.buffer.get_property("text") == "stary szkic")
    # Ctrl+L works with the status bar hidden
    _settings.get().set_boolean("show-statusbar", False)
    stale.set_mode("edit")
    check("status bar off", not stale.statusbar.get_visible())
    new_win.lookup_action("goto-line").activate(None)
    yield 300
    popover = stale.statusbar.position.get_popover()
    check("go to line with status bar off", popover.get_visible())
    popover.popdown()
    yield 300
    check("status bar hidden again", not stale.statusbar.get_visible())
    _settings.get().set_boolean("show-statusbar", True)
    # Markdown writing: lists, formatting, a link from a pasted URL, a pasted image
    Path(f"{S}/e2e/notatki.md").write_text("")
    notes = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/notatki.md"))
    yield 600
    notes.set_mode("edit")
    buf = notes.buffer

    def enter():
        notes.view.grab_focus()
        return notes._continue_markdown(Gdk.ModifierType(0))

    buf.set_text("- [x] chleb")
    buf.place_cursor(buf.get_end_iter())
    enter()
    buf.insert_at_cursor("mleko")
    enter()
    ended = enter()  # Enter on the empty "- [ ] " item ends the list
    check("list continues and ends", ended and buf.get_property("text") == "- [x] chleb\n- [ ] mleko\n")
    buf.set_text("ważne słowo")
    buf.place_cursor(buf.get_iter_at_offset(2))
    new_win.lookup_action("bold").activate(None)
    new_win.lookup_action("bold").activate(None)
    new_win.lookup_action("italic").activate(None)
    check("bold toggles, italic wraps the word", buf.get_property("text") == "*ważne* słowo")
    buf.set_text("**gruby** tekst")
    buf.place_cursor(buf.get_iter_at_offset(4))
    new_win.lookup_action("bold").activate(None)
    check("bold off inside a bold word without selection", buf.get_property("text") == "gruby tekst")
    buf.set_text("- punkt")
    buf.place_cursor(buf.get_start_iter())
    check("enter before the marker is a plain newline", not enter())
    buf.set_text("```\n- kod")
    buf.place_cursor(buf.get_end_iter())
    check("no list continuation in code blocks", not enter())
    buf.set_text("Tekst\n\n|a|bb|\n|-|-:|\n|ccc|1|\n")
    cursor = buf.get_iter_at_line(4)[1]
    cursor.set_line_offset(5)  # before the "1"
    buf.place_cursor(cursor)
    new_win.lookup_action("format-json").activate(None)
    after = buf.get_iter_at_mark(buf.get_insert())
    check("ctrl+shift+i aligns the markdown table", buf.get_property("text")
          == "Tekst\n\n| a   |  bb |\n| --- | --: |\n| ccc |   1 |\n" and after.get_line() == 4 and after.get_char() == "1")
    # .editorconfig: the project's indentation, and the status bar choice still wins
    Path(f"{S}/e2e/ec").mkdir(exist_ok=True)
    Path(f"{S}/e2e/ec/.editorconfig").write_text("root = true\n[*.py]\nindent_style = tab\nindent_size = 3\n")
    Path(f"{S}/e2e/ec/a.py").write_text("x = 1\n")
    ec_doc = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/ec/a.py"))
    yield 500
    check(".editorconfig sets the indentation", ec_doc.view.get_tab_width() == 3 and not ec_doc.view.get_insert_spaces_instead_of_tabs())
    ec_doc.set_indent_override(True, 5)
    check("status bar choice beats .editorconfig", ec_doc.view.get_tab_width() == 5 and ec_doc.view.get_insert_spaces_instead_of_tabs())
    new_win.tab_view.close_page(new_win.tab_view.get_page(ec_doc))
    yield 200
    # focus mode: no bars, the text in a centred column, F11 goes back
    new_win.lookup_action("focus-mode").activate(None)
    yield 600
    check("focus mode hides the bars and centres the text", not new_win.toolbar.get_reveal_top_bars()
          and not notes.statusbar.get_visible() and notes.view.get_left_margin() > 24
          and notes.view.get_left_margin() == notes.view.get_right_margin() and not notes.view.get_show_line_numbers())
    new_win.lookup_action("focus-mode").activate(None)
    yield 400
    check("leaving focus mode restores the window", new_win.toolbar.get_reveal_top_bars()
          and notes.statusbar.get_visible() and notes.view.get_left_margin() == 6 and not new_win.is_fullscreen())
    notes.set_mode("preview")
    buf.set_text("x")
    new_win.lookup_action("bold").activate(None)
    check("formatting does nothing in preview mode", buf.get_property("text") == "x")
    notes.set_mode("edit")
    buf.set_text("GNOME")
    buf.select_range(buf.get_start_iter(), buf.get_end_iter())
    notes.view.get_clipboard().set("https://gnome.org")
    notes.view.emit("paste-clipboard")
    yield 300
    check("pasting a url over text makes a link", buf.get_property("text") == "[GNOME](https://gnome.org)")
    buf.set_text("")
    pixels = GLib.Bytes.new(bytes([255, 0, 0, 255] * 4))
    texture = Gdk.MemoryTexture.new(2, 2, Gdk.MemoryFormat.R8G8B8A8, pixels, 8)
    notes.view.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(texture))
    notes.view.emit("paste-clipboard")
    yield 400
    pasted = buf.get_property("text")
    image = Path(f"{S}/e2e") / pasted[len("![]("):-1] if pasted.startswith("![](images/notatki-") else None
    check("pasted image saved next to the file", image is not None and image.read_bytes()[:4] == b"\x89PNG")
    # --- clipboard: rich text paste, plain paste, copy as rich text, dropped files ---
    def html_content(html, text=None):
        html_provider = Gdk.ContentProvider.new_for_bytes("text/html", GLib.Bytes.new(html.encode()))
        if text is None:
            return html_provider
        return Gdk.ContentProvider.new_union([html_provider, Gdk.ContentProvider.new_for_value(text)])
    clipboard = notes.view.get_clipboard()
    notes.set_mode("edit")
    # Real key presses through the headless shell's remote desktop API, so they pass every key controller.
    clip_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def clip_remote(path, method, args=None, iface="org.gnome.Mutter.RemoteDesktop.Session"):
        return clip_bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, method, args, None, 0, -1, None)
    clip_session = clip_remote("/org/gnome/Mutter/RemoteDesktop", "CreateSession", iface="org.gnome.Mutter.RemoteDesktop").unpack()[0]
    clip_remote(clip_session, "Start")
    def clip_press(*keyvals):
        for keyval in keyvals:
            clip_remote(clip_session, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, True)))
        for keyval in reversed(keyvals):
            clip_remote(clip_session, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, False)))
    new_win.present()
    notes.view.grab_focus()
    yield 300
    clip_press(Gdk.KEY_Shift_L)  # the first key after the session starts only sets up the keyboard
    yield 200
    buf.set_text("")
    clipboard.set_content(html_content("<meta charset='utf-8'><h2>Plan</h2><p><b>Bold</b> and "
                                       "<a href='https://gnome.org'>link</a></p><ul><li>one<ul><li>two</li></ul></li></ul>"))
    notes.view.emit("paste-clipboard")
    yield 400
    check("pasted html becomes markdown", buf.get_property("text") == "## Plan\n\n**Bold** and [link](https://gnome.org)\n\n- one\n  - two")
    buf.set_text("```\n\n```")
    buf.place_cursor(buf.get_iter_at_line(1)[1])
    clipboard.set_content(html_content("<p><b>x</b></p><p>y</p>", "x\ny"))
    notes.view.emit("paste-clipboard")
    yield 400
    check("pasted html stays plain text in a code block", buf.get_property("text") == "```\nx\ny\n```")
    buf.set_text("")
    clipboard.set_content(html_content("<p><b>x</b></p>", "plain *x*"))
    notes.view.grab_focus()
    clip_press(Gdk.KEY_Control_L, Gdk.KEY_Shift_L, Gdk.KEY_v)
    yield 400
    check("ctrl+shift+v pastes the plain text", buf.get_property("text") == "plain *x*")
    buf.set_text("GNOME")
    buf.select_range(buf.get_start_iter(), buf.get_end_iter())
    clipboard.set_content(html_content("<a href='https://gnome.org'>https://gnome.org</a>", "https://gnome.org"))
    notes.view.emit("paste-clipboard")
    yield 400
    check("pasting a url with html over text makes a link", buf.get_property("text") == "[GNOME](https://gnome.org)")
    buf.set_text("# T\n\n**b** `c`")
    clip_press(Gdk.KEY_Control_L, Gdk.KEY_Shift_L, Gdk.KEY_c)
    yield 200
    formats = clipboard.get_formats()
    copied = {}
    def html_read(c, result):
        stream, _mime = c.read_finish(result)
        copied["html"] = stream.read_bytes(65536, None).get_data().decode()
    clipboard.read_async(["text/html"], GLib.PRIORITY_DEFAULT, None, html_read)
    clipboard.read_text_async(None, lambda c, r: copied.setdefault("text", c.read_text_finish(r)))
    yield 300
    check("copy as rich text offers html and markdown", formats.contain_mime_type("text/html")
          and "<strong>b</strong>" in copied.get("html", "") and 'style="' in copied.get("html", "")
          and "<script" not in copied.get("html", "") and copied.get("text") == "# T\n\n**b** `c`")
    buf.set_text("")
    notes.view.emit("paste-clipboard")
    yield 400
    check("own rich copy pastes back as markdown", buf.get_property("text") == "# T\n\n**b** `c`")
    outside = Path(S) / "outside"
    outside.mkdir()
    (outside / "photo shot.png").write_bytes(texture.save_to_png_bytes().get_data())
    Path(f"{S}/e2e/sub").mkdir()
    Path(f"{S}/e2e/sub/inside.jpg").write_bytes(b"jpg")
    buf.set_text("")
    dropped = Gdk.FileList.new_from_list([Gio.File.new_for_path(str(outside / "photo shot.png")),
                                          Gio.File.new_for_path(f"{S}/e2e/sub/inside.jpg"),
                                          Gio.File.new_for_path(str(outside.parent / "report.pdf")),
                                          Gio.File.new_for_uri("https://gnome.org/a")])
    notes._on_drop(None, dropped, 0, 0)
    yield 400
    check("dropped files become relative links", buf.get_property("text") == (
        "![photo shot](<images/photo shot.png>)\n![inside](sub/inside.jpg)\n[report.pdf](../report.pdf)\n<https://gnome.org/a>"))
    check("dropped image from outside is copied into images", Path(f"{S}/e2e/images/photo shot.png").read_bytes()[:4] == b"\x89PNG")
    other = Path(S) / "outside2"
    other.mkdir()
    (other / "photo shot.png").write_bytes(texture.save_to_png_bytes().get_data())
    buf.set_text("")
    notes._on_drop(None, Gdk.FileList.new_from_list([Gio.File.new_for_path(str(outside / "photo shot.png")),
                                                     Gio.File.new_for_path(str(other / "photo shot.png"))]), 0, 0)
    yield 400
    check("images with the same name dropped together get their own copies", buf.get_property("text") == (
        "![photo shot-2](<images/photo shot-2.png>)\n![photo shot-3](<images/photo shot-3.png>)")
          and Path(f"{S}/e2e/images/photo shot-3.png").exists())
    unsaved = new_win.new_document()
    unsaved._on_drop(None, Gdk.FileList.new_from_list([Gio.File.new_for_path(str(outside / "photo shot.png"))]), 0, 0)
    yield 200
    check("dropping an image on an unsaved document asks to save first", unsaved.buffer.get_property("text") == "")
    new_win.tab_view.close_page(new_win.tab_view.get_page(unsaved))
    buf.set_text("")
    clipboard.set_content(html_content("<p>" + "<b>bulk</b> " * 200000 + "</p>"))
    notes.view.emit("paste-clipboard")
    yield 100
    check("a large html paste is converted off the main thread", buf.get_property("text") == "")
    for _ in range(100):
        if buf.get_property("text"):
            break
        yield 100
    check("a large html paste arrives", buf.get_property("text").startswith("**bulk** **bulk**"))
    buf.set_text("")
    clip_remote(clip_session, "Stop")
    # --- Markdown extras: alerts, wiki links, heading anchors ---
    Path(f"{S}/e2e/wiki/sub").mkdir(parents=True, exist_ok=True)
    Path(f"{S}/e2e/wiki/sub/Cel notatki.md").write_text("# Cel\n")
    Path(f"{S}/e2e/wiki/start.md").write_text(
        "# Start\n\n> [!WARNING]\n> Uwaga ==ważne== :tada:\n\n[[Cel notatki|do celu]] i [[Brak]]\n")
    wiki = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/wiki/start.md"))
    yield 1500
    extras = {}
    js_value(wiki.webview, "[document.querySelector('#content div.markdown-alert-warning[data-line=\"2\"][dir=auto]')"
             " ? document.querySelector('.markdown-alert-title').textContent : '',"
             " !!document.querySelector('#content mark'), document.querySelector('#content a.wikilink').getAttribute('href'),"
             " !!document.querySelector('#content a.wikilink-missing:not([href])'),"
             " !!document.querySelector('#content h1 > a.heading-anchor[href=\"#start\"]'),"
             " document.querySelector('#content h1').textContent].join('|')", extras, "page")
    yield 400
    check("alert renders with its class and title", extras.get("page", "").startswith("Warning|true|"))
    check("wiki link points at the note in a subfolder, missing one is marked",
          extras.get("page", "").split("|")[2:5] == ["sub/Cel%20notatki.md", "true", "true"])
    check("heading anchor leaves the heading text alone", extras.get("page", "").endswith("|Start"))
    wiki.webview.evaluate_javascript("document.querySelector('#content a.heading-anchor').click()", -1, None, None, None, None, None)
    yield 400
    wiki.webview.get_clipboard().read_text_async(
        None, lambda c, r, _u: extras.setdefault("clip", c.read_text_finish(r)), None)
    yield 300
    check("heading anchor copies #anchor", extras.get("clip") == "#start")
    pages = new_win.tab_view.get_n_pages()
    wiki.webview.evaluate_javascript("document.querySelector('#content a.wikilink').click()", -1, None, None, None, None, None)
    yield 1200
    target = new_win.current
    check("wiki link opens the note in a new tab", new_win.tab_view.get_n_pages() == pages + 1 and target is not wiki
          and target.file is not None and target.file.get_path() == f"{S}/e2e/wiki/sub/Cel notatki.md")
    for doc in (target, wiki):
        new_win.tab_view.close_page(new_win.tab_view.get_page(doc))
    yield 300
    # --- find in the preview ---
    Path(f"{S}/e2e/szukaj.md").write_text("# Szukaj\n\nKot pierwszy.\n\nDrugi kot.\n\nTrzeci KOT.\n")
    found = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/szukaj.md"))
    yield 1200
    found.set_mode("preview")
    yield 400
    new_win.lookup_action("find").activate(None)
    yield 200
    check("find in preview opens the bar without replace", found.search_revealer.get_reveal_child()
          and not found.replace_toggle.get_visible() and found._search_surface == "preview")
    found.search_entry.set_text("kot")
    yield 600
    check("find in preview counts matches", found.search_label.get_text() == "1 of 3")
    found.find_next()
    yield 300
    picked = {}
    js_value(found.webview, "window.getSelection().toString()", picked, "sel")
    yield 200
    check("find next in preview moves", found.search_label.get_text() == "2 of 3" and picked.get("sel", "").lower() == "kot")
    found.find_prev()
    found.find_prev()
    yield 300
    check("find previous in preview wraps", found.search_label.get_text() == "3 of 3")
    found.search_entry.emit("stop-search")
    yield 200
    check("esc closes the preview search", not found.search_revealer.get_reveal_child()
          and found.search_label.get_text() == "" and found._preview_matches == 0)
    found.set_mode("edit")
    new_win.lookup_action("find").activate(None)
    it = found.buffer.get_iter_at_mark(found.buffer.get_insert())
    r = found.search_context.forward(it)
    found.buffer.select_range(r[1], r[2])
    yield 50
    yield 350
    check("edit mode still searches the text", found._search_surface == "buffer" and found.replace_toggle.get_visible()
          and found.buffer.get_has_selection() and found.search_label.get_text().endswith("of 3"))
    found.set_mode("preview")
    yield 600
    check("switching to preview moves the search there", found._search_surface == "preview"
          and found.search_label.get_text() == "1 of 3" and not found.replace_toggle.get_visible())
    found.hide_search()
    found.set_mode("split")
    yield 400
    found.webview.grab_focus()
    new_win.lookup_action("find").activate(None)
    yield 400
    check("side by side searches the focused preview", found._search_surface == "preview" and found.search_label.get_text() == "1 of 3")
    found.hide_search()
    found.view.grab_focus()
    new_win.lookup_action("find").activate(None)
    yield 300
    check("side by side searches the focused editor", found._search_surface == "buffer")
    found.hide_search()
    found.buffer.set_modified(False)
    Path(f"{S}/e2e/strona2.html").write_text("<p>Pierwszy akapit</p><p>Drugi akapit</p><script>document.body.append('akapit')</script>")
    page = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/strona2.html"))
    yield 600
    page.set_mode("preview")
    yield 600
    new_win.lookup_action("find").activate(None)
    page.search_entry.set_text("akapit")
    yield 600
    check("find in html preview, scripts still off", page.search_label.get_text() == "1 of 2")
    page.hide_search()
    Path(f"{S}/e2e/szukaj.json").write_text('{"imie": "Ala", "lista": [1, 2]}')
    data = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/szukaj.json"))
    yield 1200
    data.set_mode("preview")
    yield 600
    new_win.lookup_action("find").activate(None)
    yield 400
    active = {}
    js_value(data.webview, "document.activeElement ? document.activeElement.id : ''", active, "id")
    yield 200
    check("find in a data preview focuses its search box", active.get("id") == "json-search"
          and not data.search_revealer.get_reveal_child() and new_win.get_focus() is data.webview)
    # --- performance: big files ---
    import threading as _threading
    from verso.document import preview as _document
    big_path = Path(f"{S}/e2e/big.md")
    big_path.write_text("# Big\n\n" + "Some words in a paragraph.\n\n" * 2000)  # ~56k characters
    big = new_win.open_file(Gio.File.new_for_path(str(big_path)))
    yield from wait_loaded(big)
    big.set_mode("split")
    for _ in range(100):
        if big._preview_ready and not big._preview_work.busy:
            break
        yield 50
    render_threads, updates = [], []
    real_update = _document._preview_update
    def recording_update(*args):
        render_threads.append(_threading.current_thread().name)
        return real_update(*args)
    _document._preview_update = recording_update
    real_run_js = big._run_js
    big._run_js = lambda script: (updates.append(script) if script.startswith("window.verso.update(") else None, real_run_js(script))
    big.buffer.insert(big.buffer.get_end_iter(), "\n## First edit\n")
    big._schedule_preview(immediate=True)  # also drops the typing timer, which would render once more
    big.buffer.insert(big.buffer.get_end_iter(), "\n## Second edit\n")
    big._schedule_preview(immediate=True)
    pushed_at_once = bool(updates)
    for _ in range(100):
        if not big._preview_work.busy:
            break
        yield 50
    yield 100
    check("big file: render runs off the main thread", not pushed_at_once and render_threads
          and _threading.main_thread().name not in render_threads)
    check("big file: the stale render is dropped, the newest shown once", len(updates) == 1 and "Second edit" in updates[0])
    # With the outline shown, Side by Side takes the headings from the preview's render, without a second parse.
    from verso import md as _md, settings as _perf_settings
    outline_parses = []
    real_outline = _md.outline
    _md.outline = lambda text: outline_parses.append(1) or real_outline(text)
    _perf_settings.get().set_boolean("show-outline", True)
    for _ in range(100):
        if not big._preview_work.busy and not big._outline_work.busy:
            break
        yield 50
    outline_parses.clear()
    big.buffer.insert(big.buffer.get_end_iter(), "\n## Outline edit\n")
    for _ in range(100):
        yield 100
        if big._preview_work.busy or big._preview_timer:
            continue
        if any(entry[2] == "Outline edit" for entry in big.outline._entries):
            break
    check("big file: outline follows the preview's render", not outline_parses and not big._outline_timer
          and any(entry[2] == "Outline edit" for entry in big.outline._entries))
    _perf_settings.get().set_boolean("show-outline", False)
    _md.outline = real_outline
    big.set_mode("edit")
    big.buffer.set_text("# Small\n")
    updates.clear()
    big._push_preview(force=True)
    check("small file: preview still renders at once", len(updates) == 1 and "Small" in updates[0])
    _document._preview_update = real_update
    # An export waiting for a big render must not fail when its tab is closed meanwhile.
    big.buffer.set_text("# Big again\n\n" + "Some words in a paragraph.\n\n" * 2000)
    errors_before, exported = len(callback_errors), []
    big.export_html(Gio.File.new_for_path(f"{S}/e2e/big-export.html"), exported.append)
    check("big file: export waits for the worker's render", big._preview_work.busy and not exported)
    big.buffer.set_modified(False)
    new_win.tab_view.close_page(new_win.tab_view.get_page(big))
    yield 1500
    check("big file: closing the tab during the render is quiet", len(callback_errors) == errors_before
          and not exported and not Path(f"{S}/e2e/big-export.html").exists())
    # A big JSON array shows its items in pages of 1000, with "… N" for the rest.
    Path(f"{S}/e2e/many.json").write_text("[" + ", ".join(f"{{\"id\": {i}}}" for i in range(2500)) + "]")
    many = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/many.json"))
    yield from wait_loaded(many)
    many.set_mode("preview")
    paged = {}
    page_js = ("(() => { const kids = document.querySelector('#json-tree > .jnode > .jkids');"
               " const more = kids && kids.querySelector(':scope > .jmore');"
               " return kids ? kids.querySelectorAll(':scope > .jnode').length + '|' + (more ? more.textContent : '') : ''; })()")
    for _ in range(50):
        yield 200
        paged.pop("first", None)
        js_value(many.webview, page_js, paged, "first")
        yield 100
        if paged.get("first"):
            break
    js_value(many.webview, "document.querySelector('.jmore').click()", paged, "click")
    yield 300
    js_value(many.webview, page_js, paged, "second")
    yield 300
    check("big JSON array: first page of items, the rest behind … N", paged.get("first") == "1000|…1500"
          and paged.get("second") == "2000|…500")
    many.buffer.insert(many.buffer.get_end_iter(), "\n")
    yield 1500
    js_value(many.webview, page_js, paged, "edited")
    yield 300
    check("big JSON array: an edit keeps the pages the user opened", paged.get("edited") == "2000|…500")
    many.buffer.set_modified(False)
    new_win.tab_view.close_page(new_win.tab_view.get_page(many))
    yield 200
    # --- folded callouts across edits, TOC and PDF ---
    Path(f"{S}/e2e/zwijane.md").write_text("# Zwijane\n\n## Pierwsza\n\n> [!tip]- Ukryte\n> tajna treść\n>\n"
                                           "> ### Wewnątrz\n\n## Druga\n\nkoniec\n")
    fold = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/zwijane.md"))
    yield 1500
    fold.set_mode("split")
    yield 400
    folded = {}
    details_js = "(() => { const d = document.querySelector('#content details'); %s; return String(d.open); })()"
    js_value(fold.webview, details_js % "d.querySelector('summary').click()", folded, "clicked")
    yield 200
    fold.buffer.insert(fold.buffer.get_end_iter(), "\nwięcej tekstu\n")
    yield 700
    js_value(fold.webview, details_js % "", folded, "after_edit")
    fold.buffer.insert(fold.buffer.get_start_iter(), "Wstęp\n\n")
    yield 700
    js_value(fold.webview, details_js % "", folded, "after_shift")
    yield 200
    check("opened folded callout stays open while typing", folded.get("clicked") == "true"
          and folded.get("after_edit") == "true" and folded.get("after_shift") == "true")
    js_value(fold.webview, details_js % "d.open = false", folded, "closed")
    yield 200
    fold.buffer.insert(fold.buffer.get_end_iter(), "jeszcze\n")
    yield 700
    js_value(fold.webview, details_js % "", folded, "closed_after_edit")
    js_value(fold.webview, details_js % "Array.from(document.querySelectorAll('#toc a'))"
             ".find((a) => a.textContent === 'Wewnątrz').click()", folded, "toc")
    yield 400
    check("closed callout stays closed, TOC link to a heading inside opens it",
          folded.get("closed_after_edit") == "false" and folded.get("toc") == "true")
    js_value(fold.webview, details_js % "d.open = false", folded, "closed_again")
    yield 200
    fold_pdf = {}
    fold.print_document(export_file=Gio.File.new_for_path(f"{S}/e2e/zwijane.pdf"), on_done=lambda ok: fold_pdf.setdefault("ok", ok))
    yield 3000
    for dialog_window in [w for w in Gtk.Window.list_toplevels() if w is not new_win and isinstance(w, Gtk.Window)
                          and w.get_visible() and w.get_transient_for() is new_win]:
        dialog_window.close()
    js_value(fold.webview, details_js % "", folded, "after_print")
    yield 200
    if fold_pdf.get("ok"):  # a "Print to File" printer wrote it directly (otherwise the print dialog opened)
        import subprocess
        pdf_text = subprocess.run(["pdftotext", f"{S}/e2e/zwijane.pdf", "-"], capture_output=True, text=True).stdout
        check("pdf shows folded callouts open, preview folds them back", "tajna treść" in pdf_text
              and folded.get("after_print") == "false")
    else:
        print("NOTE folded callout pdf not checked: no direct file printer")
    fold.buffer.set_modified(False)
    new_win.tab_view.close_page(new_win.tab_view.get_page(fold))
    # --- data tools: node paths, $ filter, copying, CSV stats and Markdown ---
    def read_clipboard(widget, store):
        store.pop("clip", None)
        widget.get_clipboard().read_text_async(None, lambda c, r, _u: store.__setitem__("clip", c.read_text_finish(r)), None)
    Path(f"{S}/e2e/tools.json").write_text('{\n  "servers": [\n    {"host": "a", "port": 1},\n    {"host": "b", "port": 2}\n  ],\n  "name": "x",\n  "$ref": "#/a"\n}\n')
    tools = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/tools.json"))
    yield 600
    tools.set_mode("split")
    yield 1200
    dt = {}
    host_row = "[...document.querySelectorAll('.jkey')].filter(k => k.textContent === '\"host\"')[1].parentElement"
    js_value(tools.webview, "document.querySelectorAll('#json-bar button')[0].click();"  # Expand All
             f"{host_row}.dispatchEvent(new MouseEvent('mouseover', {{bubbles: true}}));"
             "document.getElementById('json-path').textContent", dt, "hover")
    yield 300
    check("data tree shows the path of a node", dt.get("hover") == "$.servers[1].host")
    js_value(tools.webview, f"{host_row}.click(); document.querySelector('.jactions button').click(); 'x'", dt, "click")
    yield 400
    cursor = tools.buffer.get_iter_at_mark(tools.buffer.get_insert())
    check("clicking a node moves the editor to its line", cursor.get_line() == 3)
    read_clipboard(tools, dt)
    yield 300
    check("copy path puts the path on the clipboard", dt.get("clip") == "$.servers[1].host")
    js_value(tools.webview, "[...document.querySelectorAll('.jkey')].filter(k => k.textContent === '1')[0].parentElement.click();"
             "document.querySelectorAll('.jactions button')[1].click(); 'x'", dt, "value")
    yield 400
    read_clipboard(tools, dt)
    yield 300
    check("copy value gives the node as JSON", dt.get("clip") == '{\n  "host": "b",\n  "port": 2\n}')
    js_value(tools.webview, "const s = document.getElementById('json-search'); s.value = '$.servers[*].host';"
             "s.dispatchEvent(new Event('input')); 'x'", dt, "filter")
    yield 500
    js_value(tools.webview, "JSON.stringify([document.querySelectorAll('.jrow.jhit').length,"
             "[...document.querySelectorAll('.jkey')].map(k => k.textContent).join(' ')])", dt, "filtered")
    yield 300
    check("$ path filters the tree", dt.get("filtered") == '[2,"\\"servers\\" 0 \\"host\\" 1 \\"host\\""]')
    find_in_tree = "(v => { s.value = v; s.dispatchEvent(new Event('input')); return 'x'; })"
    js_value(tools.webview, f"{find_in_tree}('$ref')", dt, "ref_typed")
    yield 500
    js_value(tools.webview, "JSON.stringify([document.querySelectorAll('#json-tree mark').length,"
             "document.getElementById('json-count').textContent, document.querySelectorAll('.jkey').length])", dt, "ref")
    yield 300
    check("$ref is a plain search, not a path", dt.get("ref") == '[1,"Matches: 1",9]')
    js_value(tools.webview, f"{find_in_tree}('')", dt, "clear")
    yield 500
    js_value(tools.webview, "const r = document.querySelector('.jrow.jsel');"
             "JSON.stringify([r.lastElementChild.className, document.querySelectorAll('.jnode.jopen').length])", dt, "sel")
    yield 300
    check("selection survives a redraw with its buttons at the end", dt.get("sel") == '["jactions",4]')
    tools.buffer.place_cursor(tools.buffer.get_start_iter())
    js_value(tools.webview, "document.querySelector('.jrow.jsel').click(); 'x'", dt, "again")
    yield 400
    cursor = tools.buffer.get_iter_at_mark(tools.buffer.get_insert())
    check("clicking the selected node jumps again", cursor.get_line() == 3)
    js_value(tools.webview, "document.querySelectorAll('#json-bar button')[1].click();"  # Collapse All
             f"{find_in_tree}('$..port')", dt, "port_typed")
    yield 500
    js_value(tools.webview, f"String(document.querySelectorAll('.jrow.jhit').length) + {find_in_tree}('')", dt, "port")
    yield 500
    js_value(tools.webview, "String(document.querySelectorAll('.jnode.jopen').length)", dt, "reopen")
    yield 300
    check("clearing a path filter restores the folded tree", dt.get("port") == "2x" and dt.get("reopen") == "0")
    Path(f"{S}/e2e/kwoty.csv").write_text("name;amount\na;1,500\nb;20\nc;2.5\n")
    sheet = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/kwoty.csv"))
    yield 1500
    stats_js = "JSON.stringify(Object.assign({}, document.querySelectorAll('tfoot td')[1].dataset))"
    js_value(sheet.webview, stats_js, dt, "stats")
    yield 300
    check("csv footer has stats of numeric columns", dt.get("stats") == '{"count":"3","sum":"1522.5","min":"2.5","max":"1500","mean":"507.5"}')
    js_value(sheet.webview, "document.getElementById('copy-markdown').click(); 'x'", dt, "md")
    yield 400
    read_clipboard(sheet, dt)
    yield 300
    check("copy as markdown table", dt.get("clip") == "| name | amount |\n| ---- | -----: |\n| a    |  1,500 |\n"
          "| b    |     20 |\n| c    |    2.5 |\n")
    js_value(sheet.webview, "const t = document.getElementById('json-search'); t.value = 'b';"
             "t.dispatchEvent(new Event('input')); 'x'", dt, "csvfilter")
    yield 500
    dt.pop("stats")
    js_value(sheet.webview, stats_js, dt, "stats")
    yield 300
    check("csv stats follow the filter", dt.get("stats") == '{"count":"1","sum":"20","min":"20","max":"20","mean":"20"}')
    js_value(sheet.webview, "document.querySelectorAll('thead .th-copy')[1].click(); 'x'", dt, "col")
    yield 400
    read_clipboard(sheet, dt)
    yield 300
    check("copy column copies the visible values", dt.get("clip") == "20\n")
    Path(f"{S}/e2e/duza.csv").write_text("id,value\n" + "".join(f"{i},{i % 10}\n" for i in range(15000)))
    big = new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/duza.csv"))
    yield 3000
    js_value(big.webview, "const w = document.querySelector('.table-wrap'); w.scrollTop = 225000;"
             "w.dispatchEvent(new Event('scroll')); 'x'", dt, "scroll")
    yield 500
    js_value(big.webview, "JSON.stringify([document.querySelectorAll('tbody tr:not(.spacer)').length,"
             "Number(document.querySelector('tbody tr:not(.spacer) td').textContent),"
             "document.querySelectorAll('tfoot td')[1].dataset.count])", dt, "big")
    yield 300
    big_state = _json.loads(dt.get("big") or "[0, 0, 0]")
    check("15k-row csv draws only the rows in view", 0 < big_state[0] < 400 and 4000 < big_state[1] < 11000
          and big_state[2] == "15000")
    js_value(big.webview, "window.versoBeforePrint(); String(document.querySelectorAll('tbody tr:not(.spacer)').length)", dt, "print")
    for _wait in range(20):  # drawing 15 000 rows takes a while on a busy machine
        if "print" in dt:
            break
        yield 250
    check("printing a long table draws every row", dt.get("print") == "15000")
    for doc in (tools, sheet, big):
        doc.buffer.set_modified(False)
        new_win.tab_view.close_page(new_win.tab_view.get_page(doc))
    yield 300
    # Ctrl+Q with several windows and session restore: nothing asks, and the session has the drafts of every window
    for doc in new_win.documents:
        doc.buffer.set_modified(False)
    buf.set_text("notatka z pierwszego okna")
    second = app._new_window()
    second.current.buffer.set_text("szkic z drugiego okna")
    yield 300
    draft_writes = []
    write_draft = _session.write_draft_async
    def counting_write(draft_id, *args, **kwargs):
        draft_writes.append(draft_id)
        return write_draft(draft_id, *args, **kwargs)
    _session.write_draft_async = counting_write
    app.activate_action("quit", None)
    yield 800
    _session.write_draft_async = write_draft
    check("ctrl+q writes each draft once", draft_writes and len(draft_writes) == len(set(draft_writes)))
    check("ctrl+q with several windows does not ask", not new_win.get_visible() and not second.get_visible()
          and new_win.get_visible_dialog() is None and second.get_visible_dialog() is None)
    entries = _json.loads((_session.data_dir() / "session.json").read_text())["documents"]
    drafts = {_session.read_draft(e["draft"]) for e in entries if e["draft"]}
    check("ctrl+q keeps the drafts of every window", {"notatka z pierwszego okna", "szkic z drugiego okna"} <= drafts
          and any(e["uri"] and e["uri"].endswith("notatki.md") and e["draft"] for e in entries))
    last_win = app._new_window()
    app._restore_session(last_win)
    yield 800
    texts = {d.buffer.get_property("text") for d in last_win.documents}
    check("ctrl+q session restores every window", {"notatka z pierwszego okna", "szkic z drugiego okna"} <= texts)
    # --- completion and snippets ---
    # Real key presses through the headless shell's remote desktop API, so GtkSourceView's own key handling runs.
    comp_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def comp_remote(path, method, args=None, iface="org.gnome.Mutter.RemoteDesktop.Session"):
        return comp_bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, method, args, None, 0, -1, None)
    comp_rd = comp_remote("/org/gnome/Mutter/RemoteDesktop", "CreateSession", iface="org.gnome.Mutter.RemoteDesktop").unpack()[0]
    comp_remote(comp_rd, "Start")
    def comp_keys(*keys):
        """Presses each key; a tuple is a chord (modifiers first)."""
        for key in keys:
            chord = key if isinstance(key, tuple) else (key,)
            for keyval in chord:
                comp_remote(comp_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, True)))
            for keyval in reversed(chord):
                comp_remote(comp_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, False)))
            yield 60
    def comp_type(text):
        for char in text:
            keyval = Gdk.unicode_to_keyval(ord(char))
            yield from comp_keys((Gdk.KEY_Shift_L, keyval) if char.isupper() or char in "!()" else keyval)
    Path(f"{S}/e2e/comp").mkdir()
    Path(f"{S}/e2e/comp/zwierzaki.md").write_text("Zwierzęta domowe\n")
    Path(f"{S}/e2e/comp/notes.md").write_text("Notatki\n")
    comp_errors = len(callback_errors)
    comp_prefs = Gio.Settings.new("io.github.maciejziel.Verso")
    comp_prefs.set_boolean("word-completion", False)
    other_md = last_win.open_file(Gio.File.new_for_path(f"{S}/e2e/comp/zwierzaki.md"))
    words_since = GLib.get_monotonic_time()  # GtkSourceView reads the words of a buffer 5 s after it changes
    comp = last_win.open_file(Gio.File.new_for_path(f"{S}/e2e/comp/notes.md"))
    last_win.present()
    yield 800
    comp.set_mode("edit")
    comp.view.grab_focus()
    cbuf = comp.buffer
    yield from comp_keys(Gdk.KEY_Shift_L)  # the first key of a session only sets up the keyboard
    yield 200
    cbuf.set_text("")
    yield from comp_type("table")
    yield from comp_keys(Gdk.KEY_Tab)
    yield 200
    first = cbuf.get_selection_bounds()
    check("snippet: table + Tab expands to a table with the first cell selected", cbuf.get_property("text") ==
          "| Column | Column | Column |\n| --- | --- | --- |\n|  |  |  |\n|  |  |  |\n"
          and first and cbuf.get_text(first[0], first[1], True) == "Column")
    yield from comp_type("Name")
    yield from comp_keys(Gdk.KEY_Tab)
    yield 200
    check("snippet: typing replaces a field, Tab moves to the next", cbuf.get_property("text").startswith("| Name | Column |")
          and cbuf.get_text(*cbuf.get_selection_bounds(), True) == "Column")
    cbuf.set_text("Lista\n\n")
    cbuf.place_cursor(cbuf.get_end_iter())
    yield from comp_type("task")
    yield from comp_keys(Gdk.KEY_Tab)
    yield 200
    check("snippet: task + Tab gives a task item", cbuf.get_property("text") == "Lista\n\n- [ ] task")
    # With the snippet still active, Verso's own editing keys (they run before the view's) still work.
    yield from comp_type("mleko (")
    paired = cbuf.get_property("text")
    yield from comp_keys(Gdk.KEY_Return)
    check("snippet: bracket pairing and list continuation inside an active snippet",
          paired == "Lista\n\n- [ ] mleko ()" and cbuf.get_property("text") == "Lista\n\n- [ ] mleko (\n- [ ] )")
    cbuf.set_text("")
    yield from comp_type("front")
    yield from comp_keys(Gdk.KEY_Tab)
    yield 200
    import datetime as _dt
    check("snippet: front matter has today's date", cbuf.get_property("text").startswith(
          f"---\ntitle: Title\ndate: {_dt.date.today().isoformat()}\n---\n"))
    cbuf.set_text("")
    yield from comp_type("callout")
    yield from comp_keys(Gdk.KEY_Tab)
    yield 200
    check("snippet: callout", cbuf.get_property("text").startswith("> [!NOTE]\n> text\n"))
    cbuf.set_text("")
    yield from comp_type("time")
    yield from comp_keys(Gdk.KEY_Tab)
    yield 200
    import re as _re
    check("snippet: time", _re.fullmatch(r"\d\d:\d\d", cbuf.get_property("text")))
    cbuf.set_text("")
    yield from comp_type("word")
    yield from comp_keys(Gdk.KEY_Tab)
    yield 200
    tab_text = cbuf.get_property("text")
    check("Tab after a word that is no snippet indents", tab_text.startswith("word") and len(tab_text) > 4
          and tab_text[4:].strip(" \t") == "")
    yield max(0, 6000 - (GLib.get_monotonic_time() - words_since) // 1000)
    cbuf.set_text("Pomarańcze są słodkie.\n")
    cbuf.place_cursor(cbuf.get_end_iter())
    yield from comp_type("Zwi")
    yield 600
    check("word completion off: typing shows no suggestions", not comp._completion_shown())
    yield from comp_keys((Gdk.KEY_Control_L, Gdk.KEY_space))
    yield 600
    check("ctrl+space shows words from the other open document", comp._completion_shown())
    yield from comp_keys(Gdk.KEY_Return)
    yield 300
    check("ctrl+space then Enter takes the first word", cbuf.get_property("text") == "Pomarańcze są słodkie.\nZwierzęta"
          and not comp._completion_shown())
    comp_prefs.set_boolean("word-completion", True)
    yield 100
    cbuf.set_text("Pomarańcze są słodkie.\n")
    cbuf.place_cursor(cbuf.get_end_iter())
    yield from comp_type("Zwi")
    yield 600
    check("word completion on: typing a prefix shows suggestions", comp._completion_shown())
    yield from comp_keys(Gdk.KEY_Return)
    yield 300
    check("word completion on: Enter while typing still starts a new line",
          cbuf.get_property("text") == "Pomarańcze są słodkie.\nZwi\n")
    comp_prefs.set_boolean("word-completion", False)
    yield from comp_keys(Gdk.KEY_Escape)
    comp_remote(comp_rd, "Stop")
    check("completion: no errors in callbacks", len(callback_errors) == comp_errors)
    for doc in (comp, other_md):
        doc.buffer.set_modified(False)
        last_win.tab_view.close_page(last_win.tab_view.get_page(doc))
    yield 300
    for doc in last_win.documents:
        doc.buffer.set_modified(False)
    # --- Markdown table editing: Tab, Shift+Tab, Enter, Table commands ---
    # Real key presses through the headless shell's remote desktop API, past every key controller of the view.
    tb_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def tb_remote(path, method, args=None, iface="org.gnome.Mutter.RemoteDesktop.Session"):
        return tb_bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, method, args, None, 0, -1, None)
    tb_rd = tb_remote("/org/gnome/Mutter/RemoteDesktop", "CreateSession", iface="org.gnome.Mutter.RemoteDesktop").unpack()[0]
    tb_remote(tb_rd, "Start")
    def tb_keys(*keys):
        """Presses each key; a tuple is a chord (modifiers first)."""
        for key in keys:
            chord = key if isinstance(key, tuple) else (key,)
            for keyval in chord:
                tb_remote(tb_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, True)))
            for keyval in reversed(chord):
                tb_remote(tb_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, False)))
            yield 60
    def tb_type(text):
        for char in text:
            yield from tb_keys(Gdk.unicode_to_keyval(ord(char)))
    def tb_selected():
        bounds = tbuf.get_selection_bounds()
        return tbuf.get_text(bounds[0], bounds[1], True) if bounds else None
    def tb_cursor():
        it = tbuf.get_iter_at_mark(tbuf.get_insert())
        return it.get_line(), it.get_line_offset()
    def tb_set(text, line, column):
        tbuf.set_text(text)
        _ok, it = tbuf.get_iter_at_line_offset(line, column)
        tbuf.place_cursor(it)
    tb_errors = len(callback_errors)
    Path(f"{S}/e2e/tabela.md").write_text("Intro\n")
    tb_win = last_win
    tb = tb_win.open_file(Gio.File.new_for_path(f"{S}/e2e/tabela.md"))
    tb_win.present()
    yield from wait_loaded(tb)
    yield 300
    tb.set_mode("edit")
    tbuf = tb.buffer
    tb.view.grab_focus()
    yield 200
    yield from tb_keys(Gdk.KEY_Shift_L)  # the first key of a session only sets up the keyboard
    yield 200
    raw = "Intro\n\n|a|b|\n|-|-|\n|1|2|\n\nOutro"
    tb_set(raw, 2, 1)
    yield from tb_keys(Gdk.KEY_Tab)
    check("table: Tab aligns the table and selects the next cell",
          tbuf.get_property("text") == "Intro\n\n| a   | b   |\n| --- | --- |\n| 1   | 2   |\n\nOutro"
          and tb_selected() == "b")
    yield from tb_keys((Gdk.KEY_Control_L, Gdk.KEY_z))
    check("table: one Ctrl+Z undoes a Tab with its re-alignment", tbuf.get_property("text") == raw)
    tb_set(raw, 2, 1)
    yield from tb_keys(Gdk.KEY_Tab, Gdk.KEY_Tab)
    check("table: Tab skips the delimiter row", tb_selected() == "1" and tb_cursor()[0] == 4)
    yield from tb_keys(Gdk.KEY_Tab, Gdk.KEY_Tab)
    check("table: Tab in the last cell adds a row", tbuf.get_property("text") ==
          "Intro\n\n| a   | b   |\n| --- | --- |\n| 1   | 2   |\n|     |     |\n\nOutro"
          and tb_selected() is None and tb_cursor() == (5, 2))
    yield from tb_type("xyzzy")
    yield from tb_keys((Gdk.KEY_Shift_L, Gdk.KEY_Tab))
    check("table: Shift+Tab goes back and re-aligns the widened column", tb_selected() == "2" and tbuf.get_property("text") ==
          "Intro\n\n| a     | b   |\n| ----- | --- |\n| 1     | 2   |\n| xyzzy |     |\n\nOutro")
    tb_set("|a|b|\n|-|-|\n|1|2|\n", 2, 2)
    yield from tb_keys(Gdk.KEY_Return)
    check("table: Enter adds a row below with the cursor in its first cell",
          tbuf.get_property("text") == "| a   | b   |\n| --- | --- |\n| 1   | 2   |\n|     |     |\n" and tb_cursor() == (3, 2))
    yield from tb_type("q")
    yield from tb_keys(Gdk.KEY_Return, Gdk.KEY_Return)
    check("table: Enter on an empty last row leaves the table",
          tbuf.get_property("text") == "| a   | b   |\n| --- | --- |\n| 1   | 2   |\n| q   |     |\n\n" and tb_cursor() == (4, 0))
    tb_set("|名前|x|\n|-|-|\n|a \\| b|😀|", 0, 1)
    yield from tb_keys(Gdk.KEY_Tab)
    check("table: wide characters and escaped pipes align",
          tbuf.get_property("text") == "| 名前   | x   |\n| ------ | --- |\n| a \\| b | 😀  |" and tb_selected() == "x")
    tb_set("| a | b |\n| - | - |\n| code |  |", 2, 6)
    yield from tb_keys(Gdk.KEY_Tab)
    check("table: a snippet's name in a cell does not expand, Tab moves on",
          tbuf.get_property("text") == "| a    | b   |\n| ---- | --- |\n| code |     |" and tb_cursor() == (2, 9))
    tb_set("Intro\n", 1, 0)
    yield from tb_type("table")
    yield from tb_keys(Gdk.KEY_Tab)
    yield 200
    yield from tb_type("Name")
    yield from tb_keys(Gdk.KEY_Tab)
    yield 200
    check("table: Tab moves through a table snippet's fields", tbuf.get_property("text").startswith("Intro\n| Name | Column |")
          and tb_selected() == "Column")
    yield from tb_keys(Gdk.KEY_Escape)
    yield 100
    tb_set("|a|b|\n|-|-|", 0, 1)
    yield from tb_keys(Gdk.KEY_Tab)
    check("table: after a snippet ends, Tab moves between cells again", tb_selected() == "b")
    tb_set("abc", 0, 3)
    yield from tb_keys(Gdk.KEY_Tab)
    check("table: Tab outside a table still indents", tbuf.get_property("text").startswith("abc")
          and tbuf.get_property("text")[3:] in ("\t", "    ", " ", "  ", "     "))
    tb_set("|a|b|\n|-|-|\n|1|2|", 2, 1)
    yield 200
    tb_actions = tb._table_actions
    check("table: the Table commands are enabled in a table, Insert Table is not",
          tb_actions.lookup_action("insert-row-below").get_enabled() and not tb_actions.lookup_action("insert-table").get_enabled())
    extra = tb.view.get_extra_menu()
    labels = [extra.get_item_attribute_value(i, "label", GLib.VariantType.new("s")) for i in range(extra.get_n_items())]
    check("table: the context menu has a Table submenu", any(l is not None and l.get_string() == "Table" for l in labels))
    tb.view.activate_action("table.insert-column-right", None)
    check("table: Insert Column Right", tbuf.get_property("text") == "| a   |     | b   |\n| --- | --- | --- |\n| 1   |     | 2   |"
          and tb_cursor() == (2, 8))
    tb.view.activate_action("table.align-center", None)
    tb.view.activate_action("table.delete-column", None)
    check("table: Align Column Center and Delete Column", tbuf.get_property("text") == "| a   | b   |\n| --- | --- |\n| 1   | 2   |")
    tb.view.activate_action("table.align-right", None)
    check("table: Align Column Right changes the delimiter row", tbuf.get_property("text") == "| a   |   b |\n| --- | --: |\n| 1   |   2 |")
    tb.view.activate_action("table.insert-row-above", None)
    tb.view.activate_action("table.delete-row", None)
    tb.view.activate_action("table.delete-row", None)
    check("table: Insert Row Above and Delete Row", tbuf.get_property("text") == "| a   |   b |\n| --- | --: |")
    tb_win.show_palette()
    yield 400
    tb_titles = {row.entry.title for row in tb_win.palette._rows()}
    check("table: the palette offers the table commands in a table", {"Insert Row Above", "Align Column Center"} <= tb_titles
          and "Insert Table" not in tb_titles)
    tb_win.palette.popdown()
    yield 300
    tb_set("Intro\nOutro", 0, 2)
    yield 200
    check("table: outside a table only Insert Table is enabled", tb_actions.lookup_action("insert-table").get_enabled()
          and not tb_actions.lookup_action("delete-row").get_enabled())
    tb.view.activate_action("table.insert-table", None)
    check("table: Insert Table puts a 3x2 table after the line", tbuf.get_property("text") ==
          "Intro\n\n|     |     |     |\n| --- | --- | --- |\n|     |     |     |\n|     |     |     |\n\nOutro"
          and tb_cursor() == (2, 2))
    yield from tb_keys((Gdk.KEY_Control_L, Gdk.KEY_z))
    check("table: one Ctrl+Z removes the inserted table", tbuf.get_property("text") == "Intro\nOutro")
    tb_set("```\ncode\n```", 1, 2)
    tb._update_table_actions(literal=True)  # as a right click does
    hidden = not tb_actions.lookup_action("insert-table").get_enabled()
    tb.insert_table()
    check("table: no Insert Table in a code block", hidden and tbuf.get_property("text") == "```\ncode\n```")
    tb_set("| abc | longtext |\n| --- | --- |", 0, 5)
    yield 200  # the Table commands are enabled once the cursor is in a table
    tb.view.activate_action("table.delete-column", None)
    check("table: after Delete Column the cursor is at the start of the next cell",
          tbuf.get_property("text") == "| longtext |\n| -------- |" and tb_cursor() == (0, 2))
    tb_remote(tb_rd, "Stop")
    check("table: no errors in callbacks", len(callback_errors) == tb_errors)
    tbuf.set_modified(False)
    tb_win.tab_view.close_page(tb_win.tab_view.get_page(tb))
    yield 300
    # --- feature interactions ---
    ca_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def ca_remote(path, method, args=None, iface="org.gnome.Mutter.RemoteDesktop.Session"):
        return ca_bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, method, args, None, 0, -1, None)
    ca_rd = ca_remote("/org/gnome/Mutter/RemoteDesktop", "CreateSession", iface="org.gnome.Mutter.RemoteDesktop").unpack()[0]
    ca_remote(ca_rd, "Start")
    def ca_keys(*keys):
        for key in keys:
            chord = key if isinstance(key, tuple) else (key,)
            for keyval in chord:
                ca_remote(ca_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, True)))
            for keyval in reversed(chord):
                ca_remote(ca_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, False)))
            yield 60
    ca_errors = len(callback_errors)
    Path(f"{S}/e2e/audit").mkdir(exist_ok=True)
    Path(f"{S}/e2e/audit/a.md").write_text("Audyt\n")
    ca_win = last_win
    ca = ca_win.open_file(Gio.File.new_for_path(f"{S}/e2e/audit/a.md"))
    ca_win.present()
    yield 800
    ca.set_mode("edit")
    ca.view.grab_focus()
    abuf = ca.buffer
    yield from ca_keys(Gdk.KEY_Shift_L)
    yield 200
    # Ctrl+Space where no word matches: the list never shows, yet typing must go back to normal.
    _settings.get().set_boolean("word-completion", False)
    abuf.set_text("qqxzv")
    abuf.place_cursor(abuf.get_end_iter())
    yield from ca_keys((Gdk.KEY_Control_L, Gdk.KEY_space))
    yield 800
    yield from ca_keys(Gdk.KEY_a)
    yield 200
    check("ctrl+space without suggestions: typing goes back to normal (no popup, Enter is a new line)",
          not ca._completion_shown() and not ca.view.get_completion().get_property("select-on-show")
          and not ca._providers and abuf.get_property("text") == "qqxzva")
    # A buffer that holds only part of the file: snippets and completion must not edit it either.
    abuf.set_text("table")
    abuf.place_cursor(abuf.get_end_iter())
    ca._incomplete = True
    ca.view.set_editable(False)
    yield from ca_keys(Gdk.KEY_Tab)
    yield 200
    check("locked text: Tab does not expand a snippet", abuf.get_property("text") == "table")
    ca._incomplete = False
    ca.view.set_editable(True)
    abuf.set_modified(False)
    # A tab dragged to another window (AdwTabView.transfer_page) follows its new window.
    ca_other = app._new_window()
    ca_other.present()
    yield 300
    moved = ca_win.new_document()
    yield 100
    ca_win.tab_view.transfer_page(ca_win.tab_view.get_page(moved), ca_other.tab_view, 0)
    yield 200
    moved.buffer.set_text("przeniesiony")
    yield 200
    moved_page = ca_other.tab_view.get_page(moved)
    check("moved tab: its new window shows its state", moved_page is not None and moved_page.get_title().startswith("•"))
    ca_other.lookup_action("focus-mode").activate(None)
    yield 300
    check("moved tab: follows focus mode of its new window", moved._focus_mode)
    ca_other.lookup_action("focus-mode").activate(None)
    yield 300
    moved.buffer.set_modified(False)
    ca_other.close()
    yield 300
    check("moved tab: closed with its new window", moved._closed)
    # Printing a plain text file in focus mode: the dimmed text must not come out grey on paper.
    Path(f"{S}/e2e/audit/druk.txt").write_text("Pierwszy akapit.\n\nDrugi akapit.\n\nTrzeci akapit.\n")
    pr = ca_win.open_file(Gio.File.new_for_path(f"{S}/e2e/audit/druk.txt"))
    yield 600
    _settings.get().set_string("focus-highlight", "paragraph")
    ca_win.lookup_action("focus-mode").activate(None)
    pr.view.grab_focus()
    yield 600
    def has_dim(doc):
        return doc.buffer.get_start_iter().forward_to_tag_toggle(doc._dim_tag)
    dim_before = has_dim(pr)
    drawn = []
    real_draw = GtkSource.PrintCompositor.draw_page
    def recording_draw(compositor, context, page):
        drawn.append(has_dim(pr))
        return real_draw(compositor, context, page)
    GtkSource.PrintCompositor.draw_page = recording_draw
    printed = {}
    pr.print_document(export_file=Gio.File.new_for_path(f"{S}/e2e/audit/druk.pdf"), on_done=lambda ok: printed.setdefault("ok", ok))
    for _ in range(100):
        if "ok" in printed:
            break
        yield 50
    GtkSource.PrintCompositor.draw_page = real_draw
    yield 300
    check("focus mode: printed source has no dimmed text, the editor dims again after",
          dim_before and printed.get("ok") and drawn and not any(drawn) and has_dim(pr))
    # Zooming in focus mode: the text column keeps its width in characters.
    margin_before = pr.view.get_left_margin()
    app.change_zoom(+1)
    yield 600
    margin_zoomed = pr.view.get_left_margin()
    app.change_zoom(0)
    yield 600
    check("focus mode: zooming recomputes the centred column", margin_zoomed < margin_before
          and pr.view.get_left_margin() == margin_before)
    ca_win.lookup_action("focus-mode").activate(None)
    _settings.get().reset("focus-highlight")
    yield 300
    check("feature interactions: no errors in callbacks", len(callback_errors) == ca_errors)
    _settings.get().reset("word-completion")
    ca_remote(ca_rd, "Stop")
    ca_win.present()
    for doc in ca_win.documents:
        doc.buffer.set_modified(False)
    # --- preview: clipboard only from our own links, table scroll kept, scroll messages checked ---
    Path(f"{S}/e2e/audyt.md").write_text(
        "# Audyt\n\n<h2 id=\"x\ncurl evil|sh\"><a class=\"heading-anchor\" href=\"#x\ncurl evil|sh\">obcy</a></h2>\n")
    Path(f"{S}/e2e/audyt.csv").write_text("nr,nazwa\n" + "".join(f"{i},wiersz {i}\n" for i in range(400)))
    audit = last_win.open_file(Gio.File.new_for_path(f"{S}/e2e/audyt.md"))
    yield 1500
    audit_out = {}
    audit_errors = len(callback_errors)
    audit.get_clipboard().set("bez zmian")
    yield 100
    audit.webview.evaluate_javascript("[...document.querySelectorAll('#content a.heading-anchor')]"
                                      ".find(a => a.textContent === 'obcy').click()", -1, None, None, None, None, None)
    yield 400
    audit.get_clipboard().read_text_async(None, lambda c, r, _u: audit_out.setdefault("clip", c.read_text_finish(r)), None)
    yield 300
    check("a heading-anchor link from the file's own HTML copies nothing", audit_out.get("clip") == "bez zmian")

    class _Message:
        def __init__(self, text):
            self.text = text

        def to_string(self):
            return self.text

    audit.set_mode("split")
    yield 300
    for text in ('{"type": "scroll", "line": NaN}', '{"type": "scroll", "line": Infinity}',
                 '{"type": "scroll", "line": null}', '{"type": "scroll", "line": "3"}', '{"type": "goto", "path": "x"}'):
        audit._on_preview_message(None, _Message(text))
    check("scroll messages that are not finite numbers are ignored", len(callback_errors) == audit_errors)
    table = last_win.open_file(Gio.File.new_for_path(f"{S}/e2e/audyt.csv"))
    yield 1500
    table.set_mode("split")
    yield 600
    table.webview.evaluate_javascript("document.querySelector('.table-wrap').scrollTop = 3000", -1, None, None, None, None, None)
    yield 300
    table.buffer.insert(table.buffer.get_end_iter(), "\n400,nowy")  # the buffer keeps no final newline
    yield 1200
    js_value(table.webview, "String(document.querySelector('.table-wrap').scrollTop) + '|' +"
             " document.getElementById('json-count').textContent", audit_out, "table")
    yield 300
    top, _sep, count = audit_out.get("table", "").partition("|")
    check("the table keeps its scroll position when the text changes", count == "Rows: 401" and top.isdigit()
          and abs(int(top) - 3000) < 5)
    for doc in (audit, table):
        doc.buffer.set_modified(False)
        last_win.tab_view.close_page(last_win.tab_view.get_page(doc))
    # --- spell check language: status bar item, detection, front matter, session ---
    from gi.repository import Spelling
    from verso import session as _sp_session, spellcheck as _spellcheck
    sp_codes = [code for code, _name in _spellcheck.installed_dictionaries()]
    sp_pl, sp_en = _spellcheck.match_dictionary("pl", sp_codes), _spellcheck.match_dictionary("en", sp_codes)
    check("spell: Polish and English dictionaries installed for the test", sp_pl and sp_en)
    sp_polish = ("Pogoda była zimna, więc zostaliśmy w domu i czytaliśmy książki. To jest najlepszy sposób na długi "
                 "zimowy wieczór, kiedy nie ma nic innego do roboty, a drogi są zasypane śniegiem.\n")
    Path(f"{S}/e2e/pisownia.md").write_text(sp_polish)
    Path(f"{S}/e2e/pisownia-en.md").write_text("---\ntitle: Notatka\nlang: en\n---\n" + sp_polish)
    Path(f"{S}/e2e/pisownia.py").write_text("# " + sp_polish + "x = 1\n")
    sp_errors = len(callback_errors)
    sp_win = last_win
    sp_win.present()
    sp = sp_win.open_file(Gio.File.new_for_path(f"{S}/e2e/pisownia.md"))
    yield from wait_loaded(sp)
    sp.set_mode("edit")
    for _ in range(60):
        if sp.spelling is not None:
            break
        yield 100
    yield 200
    sp_button = sp.statusbar.spell
    check("spell: each document has its own checker", sp.spelling is not None
          and sp.spelling.get_checker() is not Spelling.Checker.get_default())
    check("spell: Polish text detected", sp.spell_language == sp_pl and sp.spelling.get_language() == sp_pl
          and not sp.spell_language_chosen)
    check("spell: status bar shows the dictionary", sp_button.get_visible() and sp_button.get_child().get_text() == sp_pl)
    # The popover is filled by the button's create-popup function. Not popped up for real here: after the
    # RemoteDesktop sessions above the headless gnome-shell crashes on the next popup (checked separately).
    sp.statusbar._prepare_spell_popover()
    yield 100
    sp_rows = []
    row = sp.statusbar.spell_list.get_first_child()
    while row is not None:
        sp_rows.append(row)
        row = row.get_next_sibling()
    sp_listed = [r.code for r in sp_rows]
    check("spell: popover lists Automatic and the installed dictionaries", sp_button.get_popover() is not None
          and sp_listed[0] is None and {sp_pl, sp_en} <= set(sp_listed)
          and len(sp_listed) == 1 + len(_spellcheck.main_dictionaries(sp_codes))
          and sp_rows[0].check.get_opacity() == 1 and sp_rows[0].code_label.get_text() == sp_pl)
    sp.statusbar.spell_search.set_text("polsk" if any("pols" in n.lower() for _c, n in _spellcheck.installed_dictionaries()) else "pl_")
    yield 200
    check("spell: search filters the dictionaries", [r.code for r in sp_rows if r.get_child_visible()] == [sp_pl])
    sp.statusbar.spell_search.set_text("")
    yield 100
    next(r for r in sp_rows if r.code == sp_en).activate()
    yield 300
    check("spell: choosing a dictionary changes the checker", sp.spelling.get_language() == sp_en
          and sp.spell_language_chosen and sp_button.get_child().get_text() == sp_en
          and sp.session_entry()["spell"] == sp_en)
    other_doc = next((d for d in sp_win.documents if d is not sp and d.spelling is not None), None)
    check("spell: other documents keep their language", other_doc is None or other_doc.spelling.get_language() != sp_en
          or other_doc.spell_language == sp_en)
    extra = sp.view.get_extra_menu()
    check("spell: context menu still has the spelling suggestions", extra is not None and extra.get_n_items() >= 1
          and extra.get_item_link(0, "section") == sp.spelling.get_menu_model())
    sp.view.activate_action("spelling.language", GLib.Variant.new_string(sp_pl))
    yield 200
    check("spell: language from the context menu is remembered", sp.spell_language == sp_pl and sp.spell_language_chosen
          and sp_button.get_child().get_text() == sp_pl and sp.session_entry()["spell"] == sp_pl)
    sp.set_spell_language(sp_en)
    yield 100
    # Session round trip: only this document, in a window of its own.
    sp_session_file = _sp_session.data_dir() / "session.json"
    sp_saved_session = sp_session_file.read_text() if sp_session_file.exists() else None
    _sp_session.save_session([sp.session_entry()], 0)
    sp_win.tab_view.close_page(sp_win.tab_view.get_page(sp))
    yield 300
    sp_new_win = app._new_window()
    app._restore_session(sp_new_win)
    sp_new_win.present()
    sp2 = next((d for d in sp_new_win.documents if d.file and d.file.get_basename() == "pisownia.md"), None)
    if sp2 is not None:
        yield from wait_loaded(sp2)
        sp2.set_mode("edit")
        for _ in range(60):
            if sp2.spelling is not None:
                break
            yield 100
    yield 200
    check("spell: chosen dictionary restored from the session (detection does not override it)", sp2 is not None
          and sp2.spelling is not None and sp2.spelling.get_language() == sp_en and sp2.spell_language_chosen
          and sp2.statusbar.spell.get_child().get_text() == sp_en)
    sp2.set_spell_language(None)
    yield 100
    check("spell: Automatic goes back to the detected language", sp2 is not None and sp2.spelling.get_language() == sp_pl
          and not sp2.spell_language_chosen and sp2.session_entry()["spell"] is None)
    fm = sp_new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/pisownia-en.md"))
    code_doc = sp_new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/pisownia.py"))
    yield from wait_loaded(fm)
    yield from wait_loaded(code_doc)
    check("spell: front matter lang wins over detection", fm.automatic_spell_language == sp_en)
    check("spell: no detection in code", code_doc._spell_hint is None)
    data_doc = sp_new_win.open_file(Gio.File.new_for_path(f"{S}/e2e/data.json"))
    yield from wait_loaded(data_doc)
    for _ in range(40):
        if data_doc.spelling is not None:
            break
        yield 100
    check("spell: no language item for data files", data_doc._spell_hint is None and not data_doc.statusbar.spell.get_visible())
    check("spell: no errors in callbacks", len(callback_errors) == sp_errors)
    for doc in sp_new_win.documents:
        doc.buffer.set_modified(False)
    sp_new_win.close()
    yield 500
    if sp_saved_session is not None:
        sp_session_file.write_text(sp_saved_session)
    sp_win.present()
    yield 300
    # --- split editor: two panes, moving tabs, pane focus, closing, session ---
    sp_win = last_win
    for doc in sp_win.documents:
        doc.buffer.set_modified(False)
    for name in ("lewy", "prawy", "trzeci"):
        Path(f"{S}/e2e/{name}.md").write_text(f"# {name}\n")
    sp_left, sp_right, sp_third = (sp_win.open_file(Gio.File.new_for_path(f"{S}/e2e/{name}.md")) for name in ("lewy", "prawy", "trzeci"))
    sp_win.select_document(sp_right)
    sp_win.present()
    yield 800
    check("split: off by default, tabs in the header area", not sp_win.split_active and sp_win.tab_bar.get_parent() is not sp_win.left_pane
          and not sp_win.split_view.get_n_pages())
    sp_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def sp_remote(path, method, args=None, iface="org.gnome.Mutter.RemoteDesktop.Session"):
        return sp_bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, method, args, None, 0, -1, None)
    sp_rd = sp_remote("/org/gnome/Mutter/RemoteDesktop", "CreateSession", iface="org.gnome.Mutter.RemoteDesktop").unpack()[0]
    sp_remote(sp_rd, "Start")
    def sp_keys(*keys):
        for key in keys:
            chord = key if isinstance(key, tuple) else (key,)
            for keyval in chord:
                sp_remote(sp_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, True)))
            for keyval in reversed(chord):
                sp_remote(sp_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, False)))
            yield 80
    def sp_focus_in(view):
        focus = sp_win.get_focus()
        return focus is not None and focus.is_ancestor(view)
    yield from sp_keys(Gdk.KEY_Shift_L)  # the first key after the session starts only sets up the keyboard
    sp_right.view.grab_focus()
    yield 200
    yield from sp_keys((Gdk.KEY_Control_L, Gdk.KEY_Alt_L, Gdk.KEY_backslash))
    yield 500
    check("split: Ctrl+Alt+\\ moves the current document to a second pane", sp_win.split_active
          and sp_win.view_of(sp_right) is sp_win.split_view and sp_win.view_of(sp_left) is sp_win.tab_view
          and sp_win.view_of(sp_third) is sp_win.tab_view and sp_win.lookup_action("split-view").get_state().get_boolean())
    check("split: the moved document has the focus and is current", sp_win.current is sp_right and sp_focus_in(sp_win.split_view)
          and sp_win.window_title.get_title() == "prawy.md")
    check("split: each pane has its own tab bar", sp_win.tab_bar.get_parent() is sp_win.left_pane and sp_win.split_bar.get_mapped()
          and sp_win.tab_bar.get_mapped() and sp_win.panes.get_position() > 200)
    yield from sp_keys(Gdk.KEY_F6)
    yield 300
    sp_other = sp_win.current
    check("split: F6 moves the focus to the other pane", sp_other is not None and sp_win.view_of(sp_other) is sp_win.tab_view
          and sp_focus_in(sp_win.tab_view) and sp_win.window_title.get_title() == sp_other.title and sp_win.other_current is sp_right)
    yield from sp_keys(Gdk.KEY_F6)
    yield 300
    check("split: F6 again comes back", sp_win.current is sp_right and sp_focus_in(sp_win.split_view))
    sp_win.tab_view.set_selected_page(sp_win.tab_view.get_page(sp_left))  # a click on a tab of the other pane
    yield 300
    check("split: choosing a tab in the other pane activates that pane", sp_win.current is sp_left and sp_focus_in(sp_win.tab_view))
    sp_right.view.grab_focus()  # a click into the text of the other pane
    yield 300
    check("split: focus follows the pane", sp_win.current is sp_right and sp_win.active_view is sp_win.split_view)
    sp_left.view.grab_focus()
    yield 300
    sp_win.lookup_action("move-to-other-pane").activate(None)
    yield 300
    check("split: move to other pane", sp_win.view_of(sp_left) is sp_win.split_view and sp_win.current is sp_left
          and sp_focus_in(sp_win.split_view) and sp_win.split_view.get_n_pages() == 2)
    page = sp_win.split_view.get_page(sp_right)
    sp_win.split_view.emit("setup-menu", page)  # the tab's context menu, opened on the other tab
    sp_win.lookup_action("move-to-other-pane").activate(None)
    sp_win.split_view.emit("setup-menu", None)
    yield 300
    check("split: the tab menu moves its own tab", sp_win.view_of(sp_right) is sp_win.tab_view and sp_win.view_of(sp_left) is sp_win.split_view)
    sp_win.lookup_action("move-to-other-pane").activate(None)  # back to the second pane
    yield 300
    # Saving in the second pane
    sp_win.select_document(sp_right)
    yield 200
    sp_right.buffer.insert(sp_right.buffer.get_end_iter(), "z prawej\n")
    yield from sp_keys((Gdk.KEY_Control_L, Gdk.KEY_s))
    yield 600
    check("split: Ctrl+S saves the document of the active pane", sp_win.current is sp_right and not sp_right.modified
          and "z prawej" in Path(f"{S}/e2e/prawy.md").read_text())
    sp_extra = sp_win.new_document()
    sp_win.select_document(sp_third)
    yield 300
    sp_win.split_view.close_page(sp_win.split_view.get_page(sp_extra))  # the close button of a tab in the other pane
    yield 300
    check("split: closing a tab in the other pane leaves the focus alone", sp_win.current is sp_third and sp_focus_in(sp_win.tab_view)
          and sp_win.other_current is sp_right)
    # Session: which documents are in the second pane, and what each pane shows
    sp_left.buffer.insert(sp_left.buffer.get_end_iter(), "szkic w drugim panelu\n")
    sp_win.select_document(sp_third)
    sp_win.select_document(sp_left)
    app.save_session_now()
    data = _json.loads((_session.data_dir() / "session.json").read_text())
    by_name = {Path(e["uri"]).name: e for e in data["documents"] if e["uri"]}
    check("split: session remembers the panes", by_name["lewy.md"].get("pane") == 1 and by_name["prawy.md"].get("pane") == 1
          and "pane" not in by_name["trzeci.md"] and by_name["lewy.md"]["draft"]
          and data["documents"][data["selected"]] is by_name["lewy.md"] and data["documents"][data["other_selected"]] is by_name["trzeci.md"])
    sp_restored = app._new_window()
    app._restore_session(sp_restored)
    sp_restored.present()
    yield 800
    names = lambda view: [view.get_nth_page(i).get_child().title for i in range(view.get_n_pages())]
    check("split: session restores both panes", sp_restored.split_active and names(sp_restored.split_view) == ["lewy.md", "prawy.md"]
          and "trzeci.md" in names(sp_restored.tab_view) and sp_restored.current.title == "lewy.md"
          and sp_restored.other_current.title == "trzeci.md" and sp_restored.current.buffer.get_property("text").endswith("szkic w drugim panelu\n"))
    for doc in sp_restored.documents:
        doc.buffer.set_modified(False)
    sp_restored.close()
    yield 400
    # Closing: the second pane asks about unsaved changes; its last tab closes the split view
    sp_win.present()
    sp_win.select_document(sp_left)
    yield 300
    sp_win.lookup_action("close-tab").activate(None)
    yield 300
    dialog = sp_win.get_visible_dialog()
    check("split: closing a modified tab in the second pane asks", dialog is not None and sp_win.view_of(sp_left) is sp_win.split_view)
    yield from sp_keys((Gdk.KEY_Alt_L, Gdk.KEY_d))  # Discard
    yield 400
    check("split: the second pane keeps its other tab", sp_win.split_active and sp_win.view_of(sp_left) is None
          and sp_win.current is sp_right)
    sp_win.lookup_action("close-tab").activate(None)
    yield 400
    check("split: closing the last tab of the second pane closes the split view", not sp_win.split_active
          and sp_win.tab_bar.get_parent() is not sp_win.left_pane and sp_win.view_of(sp_third) is sp_win.tab_view
          and sp_win.current is not None and sp_win.active_view is sp_win.tab_view
          and not sp_win.lookup_action("split-view").get_state().get_boolean())
    # Turning it off brings every document back to the first pane
    sp_win.select_document(sp_third)
    sp_win.lookup_action("split-view").change_state(GLib.Variant.new_boolean(True))
    yield 300
    sp_fourth = sp_win.new_document()
    yield 200
    check("split: a new tab opens in the active pane", sp_win.view_of(sp_fourth) is sp_win.split_view and sp_win.current is sp_fourth)
    sp_keep = sp_win.other_current
    sp_win.select_document(sp_keep)  # the first pane is active
    yield 300
    sp_win.lookup_action("split-view").change_state(GLib.Variant.new_boolean(False))
    yield 300
    check("split: turning it off keeps every document", not sp_win.split_active and sp_win.view_of(sp_third) is sp_win.tab_view
          and sp_win.view_of(sp_fourth) is sp_win.tab_view and not sp_win.split_view.get_n_pages())
    check("split: turning it off keeps the document being edited", sp_keep is not None and sp_win.current is sp_keep
          and sp_focus_in(sp_win.tab_view))
    sp_win.tab_view.close_page(sp_win.tab_view.get_page(sp_fourth))
    yield 200
    sp_remote(sp_rd, "Stop")
    for doc in sp_win.documents:
        doc.buffer.set_modified(False)
    last_win = sp_win
    # --- focus writing: typewriter scrolling, dimmed text, word goal ---
    Path(f"{S}/e2e/skupienie.md").write_text(
        "\n\n".join(f"Akapit {i}. " + "Zdanie o pisaniu w skupieniu. " * 6 for i in range(60)) + "\n")
    fw_win = last_win
    fw = fw_win.open_file(Gio.File.new_for_path(f"{S}/e2e/skupienie.md"))
    fw_win.present()
    yield 1200
    fw.set_mode("edit")
    fbuf, fview, fvadj = fw.buffer, fw.view, fw.source_scroller.get_vadjustment()
    _settings.get().set_boolean("typewriter-scrolling", True)
    _settings.get().set_string("focus-highlight", "paragraph")
    fw_win.lookup_action("focus-mode").activate(None)
    yield 800
    changes = []
    changed_handler = fbuf.connect("changed", lambda *_: changes.append(1))

    def off_centre():
        """How far the cursor line is from the middle of the editor, and the line height."""
        rect = fview.get_iter_location(fbuf.get_iter_at_mark(fbuf.get_insert()))
        _x, y = fview.buffer_to_window_coords(Gtk.TextWindowType.TEXT, rect.x, rect.y)
        return abs(y + rect.height / 2 - fvadj.get_page_size() / 2), rect.height

    fview.grab_focus()
    fbuf.place_cursor(fbuf.get_iter_at_line(80)[1])
    yield 600
    distance, line_height = off_centre()
    check("typewriter scrolling centres the cursor line", fvadj.get_value() > 0 and distance < line_height)
    fbuf.place_cursor(fbuf.get_end_iter())
    yield 600
    distance, line_height = off_centre()
    check("typewriter scrolling centres the last line too", distance < line_height and fview.get_bottom_margin() > 100)
    fbuf.place_cursor(fbuf.get_iter_at_line(80)[1])
    yield 600

    def dimmed(line, offset=0):
        it = fbuf.get_iter_at_line(line)[1]
        it.forward_chars(offset)
        return it.has_tag(fw._dim_tag)

    check("focus mode dims the text outside the current paragraph",
          dimmed(78) and dimmed(82) and dimmed(78, 40) and not dimmed(80) and not dimmed(80, 100))
    _settings.get().set_string("focus-highlight", "sentence")
    yield 300
    check("sentence highlight dims the other sentences", not dimmed(80, 3) and dimmed(80, 30) and dimmed(78))
    check("dimming and scrolling leave the text alone", not changes and not fbuf.get_modified() and not fbuf.get_can_undo())
    fbuf.disconnect(changed_handler)
    # Real key presses at the end of the text: the new lines keep the cursor in the middle.
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def remote(path, method, args=None, iface="org.gnome.Mutter.RemoteDesktop.Session"):
        return bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, method, args, None, 0, -1, None)
    fw_rd = remote("/org/gnome/Mutter/RemoteDesktop", "CreateSession", iface="org.gnome.Mutter.RemoteDesktop").unpack()[0]
    remote(fw_rd, "Start")
    def fw_keys(*keyvals):
        for keyval in keyvals:
            for down in (True, False):
                remote(fw_rd, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, down)))
            yield 60
    yield from fw_keys(Gdk.KEY_Shift_L)  # the first key after the session starts only sets up the keyboard
    fbuf.place_cursor(fbuf.get_end_iter())
    yield 400
    top_before = fvadj.get_value()
    yield from fw_keys(*[Gdk.KEY_Return, Gdk.KEY_k, Gdk.KEY_o, Gdk.KEY_t] * 4)
    yield 500
    distance, line_height = off_centre()
    check("typing new lines at the end keeps the cursor centred", fbuf.get_property("text").endswith("\nkot\nkot\nkot\nkot")
          and distance < line_height and fvadj.get_value() > top_before + 3 * line_height)
    check("the line being typed stays bright", not dimmed(fbuf.get_line_count() - 1) and dimmed(fbuf.get_line_count() - 5, 0))
    menu = fview.get_extra_menu()
    actions = set()
    for i in range(menu.get_n_items()):
        section = menu.get_item_link(i, Gio.MENU_LINK_SECTION)
        for j in range(section.get_n_items() if section else 0):
            action = section.get_item_attribute_value(j, "action", None)
            actions.add(action.get_string() if action else None)
    check("focus mode context menu offers the writing options", "writing.typewriter-scrolling" in actions)
    fview.activate_action("writing.typewriter-scrolling", None)
    yield 200
    check("context menu toggles typewriter scrolling", not _settings.get().get_boolean("typewriter-scrolling")
          and fview.get_top_margin() == 10 and fview.get_bottom_margin() == 120)
    fw_win.lookup_action("focus-mode").activate(None)
    yield 600
    check("leaving focus mode removes the dimming", not dimmed(78) and not dimmed(82))
    fw.statusbar.words.popup()  # the statistics popover sets the word goal
    yield 300
    fw.statusbar.goal_spin.set_value(1000)
    fw.statusbar.words.popdown()
    yield 500
    words = len(fbuf.get_property("text").split())
    check("word goal in the status bar", fw.word_goal == 1000 and not fw.statusbar.goal_badge.get_visible()
          and fw.statusbar.goal_bar.get_visible() and fw.statusbar.words.get_child().get_text() == f"{words} / 1000 words"
          and fw.session_entry()["goal"] == 1000)
    fw_win.lookup_action("focus-mode").activate(None)
    yield 600
    check("word goal shows in focus mode", fw.statusbar.goal_badge.get_visible()
          and fw.statusbar.goal_badge.get_text() == f"{words} / 1000 words")
    fw_win.lookup_action("focus-mode").activate(None)
    yield 400
    fw.set_word_goal(0)
    yield 400
    check("word goal can be removed", not fw.statusbar.goal_bar.get_visible() and "/" not in fw.statusbar.words.get_child().get_text())
    _settings.get().reset("focus-highlight")
    _settings.get().reset("typewriter-scrolling")
    fbuf.set_modified(False)
    remote(fw_rd, "Stop")
    # --- Command palette and Vim keybindings ---
    # Real key presses through the headless shell's remote desktop API, so they pass every key controller.
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def remote(path, method, args=None, iface="org.gnome.Mutter.RemoteDesktop.Session"):
        return bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, method, args, None, 0, -1, None)
    rd_session = remote("/org/gnome/Mutter/RemoteDesktop", "CreateSession", iface="org.gnome.Mutter.RemoteDesktop").unpack()[0]
    remote(rd_session, "Start")
    def press(*keyvals):
        """One chord: the modifiers before it are held while the last key is pressed."""
        for keyval in keyvals:
            remote(rd_session, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, True)))
        for keyval in reversed(keyvals):
            remote(rd_session, "NotifyKeyboardKeysym", GLib.Variant("(ub)", (keyval, False)))
    def type_keys(*keys):
        for key in keys:
            press(*key) if isinstance(key, tuple) else press(key)
            yield 60
    def focus_in(widget):
        """The keyboard focus is in this widget or inside it (an entry focuses its inner text)."""
        focus = widget.get_root().get_focus() if widget.get_root() else None
        return focus is not None and (focus is widget or focus.is_ancestor(widget))
    pal_win = last_win
    pal_doc = pal_win.new_document()
    pal_win.present()
    yield 500
    yield from type_keys(Gdk.KEY_Shift_L)  # the first key after the session starts only sets up the keyboard
    yield from type_keys((Gdk.KEY_Control_L, Gdk.KEY_Shift_L, Gdk.KEY_p))
    yield 400
    palette = pal_win.palette
    check("ctrl+shift+p opens the command palette", palette is not None and palette.get_visible() and focus_in(palette.search))
    shown = {row.entry.action: row.entry for row in palette._rows() if row.entry.action}
    check("palette lists menu and shortcut-only actions with their shortcuts", {"win.save", "win.wrap", "win.zoom-in", "app.quit", "app.preferences"} <= set(shown)
          and shown["win.save"].accel == "<Control>s" and shown["win.wrap"].state == _settings.get().get_boolean("wrap-lines"))
    check("palette hides actions that do not apply to plain text", not {"win.format-json", "win.export-html", "win.bold"} & set(shown)
          and not any(row.entry.title.startswith("View:") for row in palette._rows()))
    wrap_before = _settings.get().get_boolean("wrap-lines")
    yield from type_keys(*[getattr(Gdk, "KEY_" + c) if c != " " else Gdk.KEY_space for c in "wrap lin"])
    yield 400
    rows = palette._rows()
    check("typing filters the palette", rows and rows[0].entry.action == "win.wrap" and len(rows) < len(shown)
          and palette.list.get_selected_row() is rows[0])
    yield from type_keys(Gdk.KEY_Return)
    yield 400
    check("enter runs the selected command and closes the palette", not palette.get_visible()
          and _settings.get().get_boolean("wrap-lines") != wrap_before and pal_doc.view.has_focus())
    yield from type_keys((Gdk.KEY_Control_L, Gdk.KEY_Shift_L, Gdk.KEY_p))
    yield 400
    first = palette.list.get_selected_row()
    yield from type_keys(Gdk.KEY_Down)
    second = palette.list.get_selected_row()
    check("arrow keys move the selection, the search keeps the focus", palette.get_visible() and first is not None
          and second is not None and second.get_index() == 1 and focus_in(palette.search))
    yield from type_keys(Gdk.KEY_Escape)
    yield 300
    check("escape closes the palette", not palette.get_visible() and _settings.get().get_boolean("wrap-lines") != wrap_before)
    _settings.get().set_boolean("wrap-lines", wrap_before)
    pal_md = pal_win.open_file(Gio.File.new_for_path(f"{S}/e2e/test.md"))
    yield from wait_loaded(pal_md)
    pal_win.show_palette()
    yield 300
    modes = [row.entry for row in palette._rows() if row.entry.title.startswith("View:")]
    check("palette offers the view modes of a markdown file", len(modes) == 3
          and [m.state for m in modes] == [pal_md.mode == m for m in ("edit", "split", "preview")]
          and any(row.entry.action == "win.bold" for row in palette._rows()))
    palette.popdown()
    pal_win.tab_view.set_selected_page(pal_win.tab_view.get_page(pal_doc))
    yield 200
    pal_doc.buffer.set_text("")
    pal_doc.view.grab_focus()
    yield 200
    yield from type_keys((Gdk.KEY_Shift_L, Gdk.KEY_parenleft))
    check("typing ( with real keys pairs the bracket", pal_doc.buffer.get_property("text") == "()")
    pal_win.tab_view.set_selected_page(pal_win.tab_view.get_page(pal_md))
    pal_md.set_mode("edit")
    pal_md.buffer.set_text("- pierwszy")
    pal_md.buffer.place_cursor(pal_md.buffer.get_end_iter())
    yield 200
    pal_md.view.grab_focus()
    yield 100
    yield from type_keys(Gdk.KEY_Return)
    check("enter with real keys continues a markdown list", pal_md.buffer.get_property("text") == "- pierwszy\n- ")
    yield from type_keys(Gdk.KEY_Return)
    check("enter with real keys on an empty item ends the list", pal_md.buffer.get_property("text") == "- pierwszy\n")
    pal_win.tab_view.set_selected_page(pal_win.tab_view.get_page(pal_doc))
    yield 200
    pal_doc.view.grab_focus()
    yield 100
    # Vim keybindings: off by default, then live in every open document
    check("vim keybindings are off by default", pal_doc._vim is None and not _settings.get().get_boolean("vim-mode"))
    _settings.get().set_boolean("vim-mode", True)
    yield 200
    check("vim keybindings apply to every open document", all(d._vim is not None for d in pal_win.documents))
    pal_doc.buffer.set_text("")
    pal_doc.view.grab_focus()
    yield 200
    yield from type_keys(Gdk.KEY_i, Gdk.KEY_h, Gdk.KEY_e, Gdk.KEY_l, Gdk.KEY_l, Gdk.KEY_o)
    insert_bar = pal_doc._vim[2].get_label()
    yield from type_keys(Gdk.KEY_Escape)
    check("vim: i inserts text, escape leaves insert mode", pal_doc.buffer.get_property("text") == "hello"
          and "INSERT" in insert_bar and "INSERT" not in pal_doc._vim[2].get_label() and pal_doc._vim[2].get_parent() is pal_doc.statusbar)
    yield from type_keys(Gdk.KEY_0, Gdk.KEY_x)
    check("vim: x deletes a character in normal mode", pal_doc.buffer.get_property("text") == "ello")
    pal_doc._incomplete = True  # as after a reload that failed partway: the buffer is only part of the file
    yield from type_keys(Gdk.KEY_x)
    check("vim: normal mode cannot edit a partly read file", pal_doc.buffer.get_property("text") == "ello")
    pal_doc._incomplete = False
    yield from type_keys((Gdk.KEY_Shift_L, Gdk.KEY_parenleft), (Gdk.KEY_Shift_L, Gdk.KEY_quotedbl), Gdk.KEY_Return)
    check("vim: normal mode keys do not pair brackets or insert text", pal_doc.buffer.get_property("text") == "ello")
    yield from type_keys((Gdk.KEY_Control_L, Gdk.KEY_Shift_L, Gdk.KEY_p))
    yield 300
    check("vim: application shortcuts still work", palette.get_visible())
    yield from type_keys(Gdk.KEY_Escape)
    yield 200
    _settings.get().set_boolean("vim-mode", False)
    yield 200
    pal_doc.buffer.set_text("")
    pal_doc.view.grab_focus()
    yield 200
    yield from type_keys(Gdk.KEY_i, Gdk.KEY_x, (Gdk.KEY_Shift_L, Gdk.KEY_parenleft))
    check("vim off: plain typing with bracket pairing again", pal_doc.buffer.get_property("text") == "ix()"
          and pal_doc._vim is None and not pal_doc.view.get_overwrite() and pal_doc.statusbar.get_first_child() is pal_doc.statusbar.words)
    remote(rd_session, "Stop")
    for doc in pal_win.documents:
        doc.buffer.set_modified(False)
    finished.append(True)  # every step ran: the app did not stop early (e.g. the headless shell crashed)
    app.release()
    app.quit()

def on_activate(app):
    state = {}
    def tick():
        try:
            if "gen" not in state:
                state["gen"] = steps(app.get_active_window())
            delay = next(state["gen"])
        except StopIteration:
            return False
        except Exception:
            traceback.print_exc()
            app.quit()
            return False
        GLib.timeout_add(delay, tick)
        return False
    GLib.timeout_add(500, tick)

app.connect("activate", on_activate)
def watchdog():
    """A run that hangs or outgrows the limit fails instead of passing with the checks it reached."""
    check("ui smoke finished within the time limit", False)
    app.quit()
    return False
GLib.timeout_add_seconds(300, watchdog)
app.run([])
for name, ok in results:
    print(("OK  " if ok else "FAIL"), name)
if not finished:
    print("FAIL the scenario stopped before its end (the app quit early or timed out)")

sys.exit(0 if finished and results and all(ok for _, ok in results) else 1)
