# Verso

[![CI](https://github.com/MaciejZiel/verso/actions/workflows/flatpak.yml/badge.svg)](https://github.com/MaciejZiel/verso/actions/workflows/flatpak.yml) [![Release](https://img.shields.io/github/v/release/MaciejZiel/verso)](https://github.com/MaciejZiel/verso/releases) [![License](https://img.shields.io/github/license/MaciejZiel/verso)](LICENSE)

GNOME Text Editor is where I write notes, READMEs and config files, but it cannot show me what a Markdown
file looks like or make sense of a long JSON file. Verso is the editor I built for that: a GTK 4 and
libadwaita text editor that keeps a live preview next to the text.

![Markdown with a live preview side by side](data/screenshots/markdown-split.png)

Markdown renders the way GitHub shows it, with tables, task lists, footnotes, alerts, KaTeX math and
Mermaid diagrams, and the preview scrolls with the editor. JSON, YAML, TOML, XML and INI files open as a
collapsible tree you can search and filter by path; CSV files open as a sortable table. Everything else is
a plain text editor built on GtkSourceView, with tabs, find and replace, spell checking and a split view.

A few things I cared about while building it:

- Unsaved text is written to a drafts folder a moment after you stop typing, so closing Verso, a crash or
  a reboot does not lose it. Saving over a file another program has changed asks first.
- The preview runs with JavaScript off for HTML files and a content security policy that only allows
  local files: a document cannot make Verso load anything from the network. KaTeX and Mermaid ship with
  the app.
- The web view and its process are created only when a tab shows a preview. Five open tabs went from
  1 GB to 0.2 GB of WebKit memory after that change, and the first window appears in about 0.65 s.
- Rendering, the outline and the word count of large documents run on a worker thread, so typing in a
  big file does not wait for them.

## Limitations

- Every tab with a visible preview has a WebKit web view behind it. That costs tens of megabytes per tab,
  far more than GNOME Text Editor.
- Files above 20 MB, and files that look binary, open only after a question. Editing works, but the
  preview of a file that size takes seconds to update.
- Images from the web are not shown in the preview, on purpose (see above). Exported HTML files do show them.
- In the Flatpak, Verso can read your home folder. Relative images and links that point outside it, and
  files opened from elsewhere through the file chooser, only work for that one file.
- The interface is in English and Polish. Machine-translated drafts of 20 more languages sit in `po/`
  but are not shipped until native speakers review them.
- Verso is not on Flathub yet. The manifest and the submission notes are in `packaging/flathub/`.

## Running from the source tree

Ubuntu 26.04 needs:

```
sudo apt install gir1.2-webkit-6.0 gir1.2-gtksource-5 gir1.2-spelling-1 \
                 python3-markdown-it python3-pygments python3-yaml meson gettext
sudo apt install python3-mdit-py-plugins   # optional: footnotes and definition lists
sudo apt install python3-linkify-it        # optional: bare URLs as links
```

```
./bin/verso file.md      # run without installing (compiles the schema and translations into .dev/)
./install.sh             # meson install into ~/.local, default app for .md and .json
./uninstall.sh
flatpak-builder --user --install --force-clean build io.github.maciejziel.Verso.yml   # or as a Flatpak
```

Ctrl+? lists every keyboard shortcut; Ctrl+Shift+P opens a command palette with every command.

## Tests

```
python3 -m pytest tests -q                         # unit tests
meson setup _build && meson test -C _build         # desktop file, MetaInfo, schema, install list
GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_smoke.py
```

The last one drives a real window in an invisible GNOME Shell: it types, pastes, saves, prints to PDF and
reads the preview's DOM. `tools/screenshots.sh` regenerates the screenshots the same way.

## Translations

`po/LINGUAS` lists the shipped languages: only Polish so far. The other files in `po/` (ar, cs, de,
es, fi, fr, hi, hu, id, it, ja, ko, nl, pt_BR, ru, sv, tr, uk, zh_CN, zh_TW) are machine-translated
drafts. They are not built or installed until a native speaker reviews them, and they lack the strings
added after they were drafted.

To update the template after changing strings: `meson compile -C _build verso-pot verso-update-po`.

## License

MIT
