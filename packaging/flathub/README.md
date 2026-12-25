# Submitting Verso to Flathub

**These files cannot be submitted as they are.** Flathub's
[generative AI policy](https://docs.flathub.org/docs/for-app-authors/requirements#generative-ai-policy)
does not accept manifests made with the help of AI, and this one was. It also wants the submission, its
description and the review replies written by a person, and AI-generated code in the application disclosed.
A submission needs a manifest written by hand; what follows only helps to test one.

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
  size). The MetaInfo already points their URLs at the `v1.1.0` tag, so they
  load only once that tag is pushed.

For 1.1.0, `meson.build` and `verso/app.py` say 1.1.0, the MetaInfo has the
`<release>` element (dated 2026-12-11: set the real date of the tag) and the
Polish translation covers the new strings. What is left: tag `v1.1.0` on the
commit that is released, run `tools/flathub_manifest.py v1.1.0` and commit the
regenerated manifest. Release notes in GNOME Software and on Flathub are one
paragraph and one short list; the GitHub release can reuse the MetaInfo text.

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
