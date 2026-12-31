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

Long documents get an outline (F9, or the button in the header bar) that follows the text, can be
searched, and moves whole sections with Alt+Up and Alt+Down. *Insert or Update Table of Contents* writes
a list of links into the file and later brings it up to date.

File History (Ctrl+Alt+H) keeps a copy of a file each time you save it, shows what changed since and brings
an earlier version back. The copies stay on your computer, and the preferences turn them off.

Show Folder (Shift+F9) lists the text files of a folder you choose, and Ctrl+Shift+F searches in all of them.

![The folder panel next to a preview](data/screenshots/folder-panel.png)

The preview comes in six styles, and *Export as PDF* uses the same one, with page numbers and the margins you
pick. The main menu switches between light and dark, and *Appearance* below it has the accent color, the colors
of the text and the fonts. You can also set your own keyboard shortcuts. Focus mode (F11, Esc to leave) hides
everything but the text.

Ctrl+Shift+T brings back the tab you closed last, and Ctrl with the mouse wheel zooms the text and the preview.

## Install

**Ubuntu 24.04+, Linux Mint 22+, Debian 13+:** download [verso.deb](https://maciejziel.github.io/verso/verso.deb), open it
and choose Install. The package is about 1 MB and uses the libraries of your system. It adds the Verso repository to your
software sources, so new versions arrive with the system updates; removing Verso removes the repository too.

**Fedora and other systems**, with Flatpak on x86_64:

```
flatpak install --user https://maciejziel.github.io/verso/verso.flatpakref
```

or open [the same file](https://maciejziel.github.io/verso/) in GNOME Software. This also downloads the GNOME 51 runtime from
Flathub if you do not have it, and `flatpak update` brings new versions.

At the first start Verso asks which files it should open from now on. The choice is in the preferences too, under Behavior.

Each [release](https://github.com/MaciejZiel/verso/releases/latest) has the Flatpak as a single file too,
`verso.flatpak`, for `flatpak install --user verso.flatpak`; that one does not update itself. To move from it to
the version that does, remove Verso first and then run the command above; your settings stay:

```
flatpak uninstall --user io.github.maciejziel.Verso
```

## Notes on how it works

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
- Apart from English and Polish, the translations are machine-made and no native speaker has checked them.
  Expect odd wording; corrections are welcome.
- Verso is not on Flathub.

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
GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_outline.py
GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_preferences.py
GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_features.py
GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_keys.py
```

The ones named `ui_` drive a real window in an invisible GNOME Shell: they type, paste, save, print to PDF and
read the preview's DOM. `tools/screenshots.sh` regenerates the screenshots the same way.

## Translations

Verso speaks 21 languages besides English. Polish is the reference translation; the other 20 (ar, cs, de, es, fi,
fr, hi, hu, id, it, ja, ko, nl, pt_BR, ru, sv, tr, uk, zh_CN, zh_TW) are machine translations that no
native speaker has reviewed. If one reads badly in your language, fix the file in `po/` and open a pull
request, or tell me in an issue.

To update the template after changing strings: `meson compile -C _build verso-pot verso-update-po`.

## License

MIT. Made by [Maciej Zieliński](https://maciejzielinski.dev).
