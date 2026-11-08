# Verso roadmap

Goal: a GNOME text editor that can replace GNOME Text Editor for everyday work. It should be as fast and native, with live previews and deeper customization, and ship on Flathub in about 20 languages.

Status legend: [ ] todo, [~] in progress, [x] done.

## M1. Foundation

- [x] English source strings with gettext; Polish as the reference translation
- [x] Meson build: install modules, data, icons, desktop file, metainfo, GSettings schema and translations
- [x] GSettings schema: window state, session, all preferences
- [x] Session restore: reopen tabs, selected tab and window size after restart
- [x] JSON tree keeps the key order from the file (the preview payload uses ordered pairs)
- [x] Preferences dialog (`Adw.PreferencesDialog`) with style scheme previews, font, display, indentation, editing, session and default view

## M2. Editor on par with GNOME Text Editor, then better

- [x] Load and save through `GtkSource.FileLoader` / `FileSaver`: encodings, line endings, BOM, compression
- [x] Status and properties popover: cursor position, encoding, line endings, indentation, language (each one changeable)
- [x] Go to line (Ctrl+L)
- [x] Autosave drafts: unsaved documents survive closing the app and a reboot
- [x] Overview map (`GtkSource.Map`) next to the editor
- [x] Preferences: style scheme (all GtkSourceView schemes with live previews), custom font and size, tab width, spaces or tabs, line numbers, current-line highlight, visible whitespace, right margin, bracket auto-pairing, word wrap
- [x] `.editorconfig` support: indent_style, indent_size and tab_width (the status bar choice still wins)
- [x] Markdown writing: list and quote continuation, Ctrl+B / Ctrl+I / Ctrl+` / Ctrl+K, links from pasted URLs, pasted images saved to `images/` next to the file, table alignment (Ctrl+Shift+I)
- [x] Focus mode (F11): full screen, no bars, the text in a centred column
- [x] Outline sidebar for Markdown (F9): headings, current section, jump to a section in the editor or the preview

## M3. Previews

- [x] Move Markdown rendering to markdown-it-py so every block carries its source line
- [x] Synchronized scrolling between editor and preview in split mode
- [x] Markdown extras: front matter, KaTeX math, Mermaid diagrams, footnotes and definition lists (mdit-py-plugins, optional outside the Flatpak)
- [x] Preview themes: GitHub, Document (serif, print-like), Reader (large, centered); content width and preview font
- [x] CSV / TSV: table with sticky header, column sorting, search, delimiter detection
- [x] YAML / TOML / XML: the same tree view as JSON
- [x] JSON with comments and trailing commas, JSON Lines, INI / .env / .editorconfig / systemd units in the tree view
- [x] HTML: rendered page with scripts off by default; SVG: rendered image
- [x] Print and export to PDF from the preview (`WebKit.PrintOperation`)
- [x] Export Markdown to a standalone HTML file (styles inline, KaTeX fonts embedded, no scripts)
- [x] Default view mode per file type (preferences: Markdown, data files, HTML and SVG)

## M4. Release quality

- [x] Startup and memory: the preview's WebView (and web process) is made only when a tab shows it, spell checking loads after the preview; first frame 1.25 s → 0.65 s, five tabs 1 GB → 0.2 GB of WebKit memory

- [~] Translations: pl (reference, reviewed); machine drafts waiting for native review: de, fr, es, pt_BR, it, ru, uk, zh_CN, zh_TW, ja, ko, tr, nl, cs, sv, hu, fi, ar, hi, id
- [x] RTL layout check (ar): the GTK UI mirrors; Markdown blocks, CSV cells and tables take their direction from their text
- [x] MetaInfo: description, light and dark screenshots (`tools/screenshots.sh`), releases, OARS rating, URLs; validated with `appstreamcli`
- [x] Accessibility pass: keyboard-only use, labels for icon buttons, screen reader names (UI test checks every icon button)
- [x] English README with screenshots; Weblate later

## M5. Flatpak and Flathub

- [x] Flatpak manifest `io.github.maciejziel.Verso.yml` (GNOME 51; bundled libspelling, markdown-it-py, plugins, pygments, PyYAML); Verso writes its own font configuration without the host's font caches (stale ones hung the preview) and shares its font cache with the web process (`verso/fonts.py`)
- [x] Print dialog in the Flatpak (through the print portal; printers and "Print to File" listed), PDF export
- [ ] `--filesystem=home` justified in the submission: relative images, links between files, file watching
- [x] GitHub Actions: build the Flatpak on every push (`.github/workflows/flatpak.yml`)
- [x] Public repo, `v1.0.0` tag and GitHub release
- [ ] Flathub submission PR; app verification through the GitHub account

## After 1.0

- Promotion: This Week in GNOME, r/gnome, r/linux; GNOME Circle application
- Weblate for community translations
- [x] Snippets and word completion (GtkSourceView); path completion in links is blocked by PyGObject (the async completion vfunc gets no task)
- [x] Command palette (Ctrl+Shift+P) and Vim keybindings
- [x] Clipboard: rich text pasted as Markdown, drag and drop of images and files, Copy as Rich Text
- [x] Data tools: node paths, path filter, jump to line, CSV column statistics, Markdown table export
- [x] Writing: typewriter scrolling, dimmed text around the current sentence or paragraph, word goal
- [x] Markdown: GitHub alerts and Obsidian callouts, emoji shortcodes, wiki links, ==highlight==, find in the preview
- Ideas: split editor (two files side by side)
- [x] Document statistics: a popover on the status bar word count (words, characters, lines, paragraphs, sentences, reading time)
