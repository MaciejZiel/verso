"""Where a link clicked in the preview goes. A Markdown or HTML file can link to anything, so only a few
kinds of links leave Verso: web pages and mail go to the default app, files to the app for their type,
and files Verso previews open in a new tab. Every other scheme (custom app handlers, javascript:,
data:, network shares) is ignored."""

from urllib.parse import unquote, urlsplit

from . import render

WEB_SCHEMES = {"http", "https", "mailto"}


def link_target(uri):
    """'tab' (open in Verso), 'uri' (Gtk.UriLauncher), 'file' (Gtk.FileLauncher) or None (ignore)."""
    try:
        parts = urlsplit(uri or "")
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme in WEB_SCHEMES:
        return "uri"
    if scheme != "file" or parts.netloc.lower() not in ("", "localhost"):
        return None
    return "tab" if render.kind_of(unquote(parts.path)) else "file"
