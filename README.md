# Verso

[![Flatpak build](https://github.com/MaciejZiel/verso/actions/workflows/flatpak.yml/badge.svg)](https://github.com/MaciejZiel/verso/actions/workflows/flatpak.yml) [![Release](https://img.shields.io/github/v/release/MaciejZiel/verso)](https://github.com/MaciejZiel/verso/releases) [![License](https://img.shields.io/github/license/MaciejZiel/verso)](LICENSE)

A text editor for GNOME that shows what your files look like while you write them. Built with GTK 4, libadwaita, GtkSourceView and WebKitGTK.

![Markdown with a live preview side by side](data/screenshots/markdown-split.png)

## Features

- **Markdown** rendered like on GitHub: tables, task lists, highlighted code, footnotes, definition lists, front matter, KaTeX math, Mermaid diagrams, alerts (`> [!NOTE]`, also Obsidian callouts), `:emoji:` shortcodes, `[[wiki links]]` between notes and `==highlights==`
- **Edit, Preview, or both Side by Side** (Ctrl+E switches), with synchronized scrolling
- **Outline** of the headings (F9) to move around long documents, and a **focus mode** (F11) with only the text: the rest of the text dimmed around the current sentence or paragraph, optional typewriter scrolling and a word goal
- **Writing helpers**: lists and quotes continue on Enter, Ctrl+B / Ctrl+I / Ctrl+K for bold, italic and links, Ctrl+Shift+I aligns tables, a URL pasted over text becomes a link, a pasted image is saved next to the file, text copied from a web page or an office document is pasted as Markdown, dropped images and files become links, and Copy as Rich Text puts formatted text on the clipboard for mail and office apps
- **Snippets** (type `table`, `code`, `callout`… and press Tab) and word completion (Ctrl+Space)
- **Command palette** (Ctrl+Shift+P) with every command and recent file, and optional **Vim keybindings**
- **JSON, YAML, TOML and XML** as a collapsible, searchable tree that keeps the order of the file, with node paths to copy, filtering by path (`$.items[*].name`, XPath for XML) and a click that jumps to the line in the editor; also JSON with comments (`tsconfig.json`, `.jsonc`), JSON Lines (`.jsonl`) and INI-style files (`.ini`, `.env`, `.editorconfig`, systemd units)
- **CSV and TSV** as a table you can sort and filter, with column statistics and copying as a Markdown table
- **HTML and SVG** previews; HTML runs without scripts
- Preview themes (GitHub, Document, Reader), print, export to PDF or to a standalone HTML file
- Unsaved changes are kept as drafts: they survive closing Verso, a crash or a restart
- Encodings, line endings and indentation per document, indentation from the project's `.editorconfig`; files changed on disk are noticed
- Tabs, find and replace (also in the preview), go to line, spell checking, overview map, dark mode, session restore
- **Document statistics** in the status bar: words, characters, lines, paragraphs, sentences and reading time, for the whole document and the selection
- Works offline: KaTeX and Mermaid ship with the app, the preview never loads anything from the network

| | |
|---|---|
| ![Preview with the outline, dark mode](data/screenshots/markdown-outline-dark.png) | ![JSON tree](data/screenshots/json-tree.png) |
| ![CSV table, dark mode](data/screenshots/csv-table-dark.png) | ![Focus mode](data/screenshots/focus-mode.png) |
| ![Alerts, math and diagrams, dark mode](data/screenshots/markdown-alerts-dark.png) | ![Command palette](data/screenshots/command-palette.png) |

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Ctrl+E | Switch between edit and preview |
| F9 | Show or hide the outline (Esc returns to the text) |
| F11 | Focus mode: full screen, only the text |
| Ctrl+B / Ctrl+I / Ctrl+` | Bold / italic / code (Markdown) |
| Ctrl+K | Insert a link (Markdown) |
| Ctrl+Shift+I | Format JSON, or align the Markdown table at the cursor |
| Ctrl+Shift+P | Command palette |
| Ctrl+F / Ctrl+H | Find / find and replace |
| Ctrl+Space | Show completion; Tab expands a snippet (Markdown) |
| Ctrl+Shift+V / Ctrl+Shift+C | Paste as plain text / copy as rich text (Markdown) |
| Ctrl+L | Go to line |
| Ctrl+P | Print |
| Ctrl+T, Ctrl+W | New tab, close tab |
| Ctrl+? | All shortcuts |

## Running from the source tree

Verso is heading to Flathub; until then it runs from the source tree. Ubuntu 26.04 needs:

```
sudo apt install gir1.2-webkit-6.0 gir1.2-gtksource-5 gir1.2-spelling-1 \
                 python3-markdown-it python3-pygments python3-yaml meson gettext
sudo apt install python3-mdit-py-plugins   # optional: footnotes and definition lists
sudo apt install python3-linkify-it        # optional: bare URLs as links (Ubuntu installs it with markdown-it; Fedora does not)
```

```
./bin/verso file.md      # run without installing (compiles schema and translations into .dev/)
./install.sh             # meson install into ~/.local, default app for .md and .json
./uninstall.sh
```

## Tests

```
python3 -m pytest tests -q                         # unit tests
meson test -C _build                               # desktop file, MetaInfo, schema, install list
GSETTINGS_SCHEMA_DIR=.dev/schemas GSETTINGS_BACKEND=memory tools/headless.sh python3 tests/ui_smoke.py   # real window in an invisible GNOME Shell
```

`tools/screenshots.sh` regenerates the screenshots in `data/screenshots/` the same way.

## Translations

Translations live in `po/`: Verso speaks 21 languages. Polish is the reviewed reference; the other 20 (de, fr, es, pt_BR, it, ru, uk, zh_CN, zh_TW, ja, ko, tr, nl, cs, sv, hu, fi, ar, hi, id) are first drafts that still need a native speaker's review, so corrections are very welcome. To update the template after changing strings: `meson compile -C _build verso-pot verso-update-po`.

## Roadmap

See [ROADMAP.md](ROADMAP.md).

## License

MIT
