# Submitting Verso to Flathub

`io.github.maciejziel.Verso.yml` here is the manifest for the Flathub
repository: the one in the repository root, with Verso built from a release
tag instead of the working tree. Regenerate it for each release:

```bash
tools/flathub_manifest.py v1.0.0
```

## Check before submitting

```bash
# lint the manifest and the metainfo, as Flathub's CI does
flatpak run --command=flatpak-builder-lint org.flatpak.Builder manifest packaging/flathub/io.github.maciejziel.Verso.yml
flatpak run --command=flatpak-builder-lint org.flatpak.Builder appstream data/io.github.maciejziel.Verso.metainfo.xml.in

# build from the tag on GitHub and lint the resulting repository
flatpak run org.flatpak.Builder --force-clean --user --install-deps-from=flathub \
  --repo=repo builddir packaging/flathub/io.github.maciejziel.Verso.yml
flatpak run --command=flatpak-builder-lint org.flatpak.Builder repo repo
```

Checked for v1.0.0 (2026-11-05): the manifest and metainfo lints pass, the
build from the tag succeeds, and the repository lint reports only
`appstream-external-screenshot-url` and
`appstream-screenshots-not-mirrored-in-ostree`. Those two come from a local
build: Flathub's builder mirrors the screenshots to
`https://dl.flathub.org/media` itself (`--mirror-screenshots-url`).

### Before the next release

The manifest gained no modules or permissions since v1.0.0; the features added
after it need only GtkSourceView 5 (in the runtime), the Python standard library
and the wheels already listed. Still to check on a Flatpak build:

- the CI job (`.github/workflows/flatpak.yml`) builds the bundle; also start it
  once: `flatpak run io.github.maciejziel.Verso file.md` with footnotes,
  KaTeX and Mermaid in the preview, and Tab after `table` expands the snippet
  (snippets are read from `/app/share/verso/verso/data/snippets`);
- files dropped from Files into a document under the home folder become
  relative links (the file-transfer portal hands over the real path only for
  files the app can already read);
- Copy as Rich Text pastes formatted text into another app, and HTML copied
  from a browser pastes as Markdown;
- the screenshots: take them again from the Flatpak (Adwaita Sans, one window
  size), and point the URLs in the MetaInfo at the release tag instead of `main`.

To release: bump `version:` in `meson.build`, add the `<release>` element below
(newest first, with the date) to the MetaInfo, regenerate the translation template
(`meson compile -C _build verso-pot verso-update-po`) and translate the new
strings, tag `v1.1.0` and run `tools/flathub_manifest.py v1.1.0`. Release notes
in GNOME Software and on Flathub are one paragraph and one short list.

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
          <li>Large files render on a worker thread; saving asks before overwriting changes made by another program</li>
        </ul>
      </description>
    </release>
```

## Submission

1. Fork <https://github.com/flathub/flathub> and clone the `new-pr` branch.
2. Copy `io.github.maciejziel.Verso.yml` into the root of the clone, commit
   and push.
3. Open a pull request against `new-pr` titled `Add io.github.maciejziel.Verso`
   with the text below.
4. Comment `bot, build` on the pull request for a test build.
5. After the merge, verify the app on <https://flathub.org/developers>: an
   `io.github.<user>` ID is verified through the GitHub account that owns the
   repository.

### Pull request text

> Verso is a GTK 4 / libadwaita text editor with live previews for Markdown
> (KaTeX, Mermaid, footnotes, alerts), JSON/YAML/TOML/XML/INI trees, CSV tables,
> HTML and SVG, print and PDF export, session restore, `.editorconfig` support,
> a focus mode, a command palette, snippets and pasting web pages as Markdown.
> Source: https://github.com/MaciejZiel/verso (MIT).
>
> **Permissions**
>
> - `--filesystem=home`: Verso is a general-purpose text editor. Opening a
>   file through the portal gives access to that one file only, but the
>   Markdown preview loads images and follows links relative to the file's
>   folder (`![](images/diagram.png)`, `[next](chapter-2.md)`), pasted images
>   are saved to an `images/` folder next to the document, `.editorconfig`
>   files are read from the parent folders, and the open file is watched for
>   changes on disk. None of this works through the document portal. Other
>   editors on Flathub ask for more: GNOME Text Editor, gedit, Apostrophe,
>   MarkText and Typora use `--filesystem=host`; Verso limits itself to the
>   home folder.
> - `--device=dri`: the previews are WebKitGTK views, which need GPU access
>   for acceptable rendering performance.
> - `--share=ipc`, `--socket=wayland`, `--socket=fallback-x11`: the usual GUI
>   permissions.
>
> No network access is requested: scripts in HTML previews are off, and the
> previews' content security policy allows only local files and `data:` URLs.
> A file opened from outside the home folder (through the file chooser portal)
> is edited normally, but its preview cannot load the images or follow the
> links next to it.
