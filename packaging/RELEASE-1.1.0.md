# Draft: release 1.1.0

Not applied yet. When the version is bumped (meson.build `version:`), copy the
`<release>` element below into `<releases>` of
`data/io.github.maciejziel.Verso.metainfo.xml.in` (newest first), set the date,
regenerate the translation template (`meson compile -C _build verso-pot
verso-update-po`), translate the new strings, tag `v1.1.0` and run
`tools/flathub_manifest.py v1.1.0`.

Release descriptions are shown in GNOME Software and on Flathub; keep them to
one paragraph and one short list (no nested lists, no links).

```xml
    <release version="1.1.0" date="YYYY-MM-DD">
      <description>
        <p>A command palette, Markdown alerts and smarter pasting.</p>
        <ul>
          <li>Command palette (Ctrl+Shift+P) with every command and recent file, and optional Vim keybindings</li>
          <li>Markdown alerts and Obsidian callouts, emoji shortcodes, wiki links between notes and highlighted text</li>
          <li>Text pasted from web pages and office documents becomes Markdown; dropped images and files become links; Copy as Rich Text for mail and office apps</li>
          <li>Snippets (Tab) and word completion (Ctrl+Space)</li>
          <li>Focus mode dims the text around the current sentence or paragraph, with typewriter scrolling and a word goal</li>
          <li>Data trees show node paths and filter by path; CSV tables show column statistics and copy as a Markdown table</li>
          <li>Find in the preview, and document statistics in the status bar</li>
          <li>Translations into 20 more languages</li>
          <li>Many fixes for loading large files, session restore and JSON formatting</li>
        </ul>
      </description>
    </release>
```

## Longer notes (GitHub release page)

### New
- **Command palette** (Ctrl+Shift+P): every window and application command with its shortcut, plus recent files; fuzzy, accent-insensitive search. Optional **Vim keybindings** (Preferences).
- **Markdown**: GitHub alerts (`> [!NOTE]`, `[!TIP]`, `[!WARNING]`…) and Obsidian callouts, also collapsible; `:emoji:` shortcodes; `[[wiki links]]` that open the note in a new tab; `==highlights==`.
- **Clipboard**: HTML from web pages and office documents is pasted as Markdown (Ctrl+Shift+V pastes plain text); dropped images are copied next to the document and dropped files become relative links; Copy as Rich Text (Ctrl+Shift+C) for mail and office apps.
- **Snippets and completion**: `table`, `code`, `callout`, `details`… expand with Tab; word completion from all open documents (Ctrl+Space).
- **Focus mode**: dims everything but the current sentence or paragraph, optional typewriter scrolling and a word goal.
- **Data tools**: node paths to copy, filtering by path (`$.items[*].name`, XPath for XML), a click jumps to the line in the editor; CSV column statistics and copying as a Markdown table.
- **Find in the preview**; **document statistics** (words, characters, sentences, reading time) for the document and the selection.
- Default view per file type, also for HTML and SVG; right-to-left text in the preview.
- Translations: German, French, Spanish, Brazilian Portuguese, Italian, Russian, Ukrainian, Simplified and Traditional Chinese, Japanese, Korean, Turkish, Dutch, Czech, Swedish, Hungarian, Finnish, Arabic, Hindi and Indonesian (first drafts, reviews welcome).

### Fixed
- Loading large files: a partially loaded text is read-only and never saved, drafted or overwritten; reopening and closing during loading behave.
- JSON formatting keeps numbers as written and rejects duplicate keys, NaN and Infinity; the JSON preview shows numbers exactly.
- Ctrl+Q with several windows saves the session and drafts of every window once.
- HTML export runs no scripts (CSP); front matter with CRLF line endings; heading anchors no longer clash with the preview's own IDs.
- Auto-pairing of brackets and Markdown list continuation now work with real typing.
