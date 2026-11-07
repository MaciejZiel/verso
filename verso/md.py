"""Markdown → HTML with markdown-it-py.

On top of CommonMark: tables, strikethrough, autolinks, task lists, heading anchors with a table
of contents, YAML front matter, math ($…$, $$…$$) for KaTeX, ```mermaid diagrams, highlighted code,
and, when mdit-py-plugins is installed, footnotes and definition lists.
Every block element carries data-line (its first source line) for synchronized scrolling."""

import html
import re
import unicodedata

from markdown_it import MarkdownIt
from markdown_it.token import Token
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

try:
    from mdit_py_plugins.deflist import deflist_plugin
    from mdit_py_plugins.footnote import footnote_plugin
except ImportError:  # optional: without it footnotes and definition lists stay plain text
    deflist_plugin = footnote_plugin = None

try:
    import linkify_it  # noqa: F401 — markdown-it's linkify rule imports it on the first render
    LINKIFY = True
except ImportError:  # optional (not installed with markdown-it on Fedora): bare URLs stay text
    LINKIFY = False

_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.S)  # LF or CRLF
_TASK = re.compile(r"^\[([ xX])\]\s")
_FOOTNOTE_ID = re.compile(r"fn(ref)?\d+(:\d+)?")  # ids the footnote plugin gives its links and notes
_FORMATTER = HtmlFormatter(nowrap=True)
# Ids of the preview page itself (preview.js, preview.css, the HTML export): a heading "## TOC" must not
# take id="toc", or the page would find the heading instead of its contents panel.
_PAGE_IDS = {"root", "layout", "content", "toc", "json-bar", "json-search", "json-count", "json-raw", "json-tree"}


# ---------- math ----------

def _math_inline(state, silent):
    """$x$ — not "$ x$", not "$5 and $6" (a digit right after the closing $ means currency)."""
    pos = state.pos
    if state.src[pos] != "$":
        return False
    if state.src.startswith("$$", pos):
        end = state.src.find("$$", pos + 2)
        if end == -1:
            return False
        content, after = state.src[pos + 2 : end], end + 2
        display = True
    else:
        if pos + 1 >= state.posMax or state.src[pos + 1].isspace():
            return False
        end = pos + 1
        while True:
            end = state.src.find("$", end)
            if end == -1:
                return False
            if state.src[end - 1] == "\\":
                end += 1
                continue
            break
        content, after = state.src[pos + 1 : end], end + 1
        if not content or content[-1].isspace() or (after < len(state.src) and state.src[after].isdigit()):
            return False
        display = False
    if not silent:
        token = state.push("math_inline", "", 0)
        token.content = content
        token.meta = {"display": display}
    state.pos = after
    return True


def _math_block(state, start_line, end_line, silent):
    begin = state.bMarks[start_line] + state.tShift[start_line]
    first = state.src[begin : state.eMarks[start_line]]
    if not first.startswith("$$"):
        return False
    rest = first[2:]
    if rest.rstrip().endswith("$$") and len(rest.rstrip()) >= 2:
        content, last = rest.rstrip()[:-2], start_line  # $$ … $$ on one line
    else:
        lines, line = [rest], start_line + 1
        while line < end_line:
            text = state.src[state.bMarks[line] + state.tShift[line] : state.eMarks[line]]
            if text.rstrip().endswith("$$"):
                lines.append(text.rstrip()[:-2])
                break
            lines.append(text)
            line += 1
        else:
            return False
        content, last = "\n".join(lines), line
    if silent:
        return True
    token = state.push("math_block", "div", 0)
    token.block = True
    token.content = content.strip()
    token.map = [start_line, last + 1]
    state.line = last + 1
    return True


# ---------- rendering ----------

def _slug(text, used):
    text = unicodedata.normalize("NFKC", text).strip().lower()
    slug = re.sub(r"[^\w\- ]", "", text).replace(" ", "-") or "section"
    candidate, n = slug, 1
    while candidate in used or candidate in _PAGE_IDS or _FOOTNOTE_ID.fullmatch(candidate):
        candidate = f"{slug}-{n}"
        n += 1
    used.add(candidate)
    return candidate


def _line_attr(token):
    return f' data-line="{token.map[0]}"' if token.map else ""


def _render_fence(self, tokens, idx, options, env):
    token = tokens[idx]
    words = (token.info or "").split()
    lang = words[0] if words else ""  # "``` " has an info string of spaces only
    code = token.content
    if lang.lower() == "mermaid":
        return f'<div class="mermaid-diagram"{_line_attr(token)}><pre class="mermaid">{html.escape(code)}</pre></div>\n'
    try:
        lexer = get_lexer_by_name(lang) if lang else None
    except ClassNotFound:
        lexer = None
    body = highlight(code, lexer, _FORMATTER) if lexer else html.escape(code)
    label = f' data-lang="{html.escape(lang)}"' if lang else ""
    return f'<div class="highlight"{_line_attr(token)}{label}><pre><code>{body}</code></pre></div>\n'


def _render_math_inline(self, tokens, idx, options, env):
    token = tokens[idx]
    cls = "math math-display" if token.meta.get("display") else "math math-inline"
    return f'<span class="{cls}">{html.escape(token.content)}</span>'


def _render_math_block(self, tokens, idx, options, env):
    token = tokens[idx]
    return f'<div class="math math-display"{_line_attr(token)}>{html.escape(token.content)}</div>\n'


def _decorate(state):
    """Core rule: line numbers on blocks, heading ids + TOC, task list checkboxes."""
    tokens = state.tokens
    used, toc = set(), []
    in_footnote = 0  # footnote bodies are moved to the end, so their headings stay out of the TOC
    for i, token in enumerate(tokens):
        if token.type in ("footnote_open", "footnote_close"):
            in_footnote += 1 if token.type == "footnote_open" else -1
        if token.block and token.nesting == 1 and token.map:
            token.attrSet("data-line", str(token.map[0]))
        if token.nesting == 1 and token.level == 0 and token.tag in _AUTO_DIR_TAGS:
            # Each top-level block takes its direction from its own text, as on GitHub: Arabic or Hebrew
            # paragraphs, lists, quotes and tables read right to left next to English ones. Only the
            # outer block: dir="auto" ignores the text of children that have their own dir attribute.
            token.attrSet("dir", "auto")
        if token.type == "heading_open" and i + 1 < len(tokens) and not in_footnote:
            title = "".join(child.content for child in (tokens[i + 1].children or []) if child.type in ("text", "code_inline"))
            anchor = _slug(title, used)
            token.attrSet("id", anchor)
            toc.append((int(token.tag[1]), anchor, title, token.map[0] if token.map else 0))
        if token.type == "list_item_open" and i + 2 < len(tokens) and tokens[i + 2].type == "inline":
            inline = tokens[i + 2]
            match = _TASK.match(inline.content)
            if match and inline.children and inline.children[0].type == "text":
                checked = " checked" if match.group(1).lower() == "x" else ""
                first = inline.children[0]
                first.content = first.content[match.end():]
                box = Token("html_inline", "", 0)
                box.content = f'<input type="checkbox" disabled{checked}> '
                inline.children.insert(0, box)
                token.attrSet("class", "task-list-item")
    state.env["toc"] = toc


_AUTO_DIR_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "blockquote", "table", "dl"}


def _build():
    md = MarkdownIt("commonmark", {"html": True, "linkify": LINKIFY, "typographer": False})
    md.enable(["table", "strikethrough", *(["linkify"] if LINKIFY else [])])
    if footnote_plugin is not None:
        md.use(footnote_plugin).use(deflist_plugin)
    md.inline.ruler.before("escape", "math_inline", _math_inline)
    md.block.ruler.before("fence", "math_block", _math_block, {"alt": ["paragraph", "reference", "blockquote", "list"]})
    md.core.ruler.push("verso_decorate", _decorate)
    md.add_render_rule("fence", _render_fence)
    md.add_render_rule("code_block", _render_fence)
    md.add_render_rule("math_inline", _render_math_inline)
    md.add_render_rule("math_block", _render_math_block)
    return md


_MD = None


FRONT_MATTER_NODE_LIMIT = 10_000


def _front_matter_html(text):
    from .render import _plain  # render imports this module

    try:
        import yaml

        # Aliases may repeat a list inside a list into billions of values (a: &a [x, x], b: &b [*a, *a] …):
        # the node budget stops that before str() would expand it on every keystroke.
        data = yaml.safe_load(text)
        _plain(data, _budget=[FRONT_MATTER_NODE_LIMIT])  # raises TooLarge; within the budget str() is cheap
    except Exception:  # noqa: BLE001 — any YAML problem, or too large: show the raw block instead
        data = None
    if isinstance(data, dict) and data:
        rows = "".join(
            f"<tr><th>{html.escape(str(key))}</th><td>{html.escape(str(value))}</td></tr>" for key, value in data.items()
        )
        return f'<table class="front-matter" data-line="0">{rows}</table>\n'
    return f'<pre class="front-matter" data-line="0">{html.escape(text)}</pre>\n'


def _parser():
    global _MD
    if _MD is None:
        _MD = _build()
    return _MD


def _split_front_matter(text):
    """(front matter or None, body) — the body keeps empty lines in place of the block, so line numbers match the source."""
    match = _FRONT_MATTER.match(text)
    if not match:
        return None, text
    return match.group(1), "\n" * match.group(0).count("\n") + text[match.end():]


def render(text):
    """Returns (html, toc, features) — features tells the page which scripts it needs (math, mermaid).

    toc entries are (level, anchor, title, source line)."""
    front, text = _split_front_matter(text)
    prefix = _front_matter_html(front) if front is not None else ""
    env = {}
    body = _parser().render(text, env)
    features = {"math": 'class="math ' in body, "mermaid": 'class="mermaid"' in body}
    return prefix + body, env.get("toc", []), features


def inline_tokens(text):
    """The inline tokens of one line of Markdown (for the formatting shortcuts)."""
    tokens = _parser().parseInline(text)
    children = (tokens[0].children or []) if tokens else []
    return [token for token in children if token.type != "text" or token.content]


def outline(text):
    """The headings as (level, anchor, title, source line), without rendering HTML (for the outline sidebar)."""
    env = {}
    _parser().parse(_split_front_matter(text)[1], env)
    return env.get("toc", [])


# ---------- copy as rich text ----------

# Inline styles: mail clients and online editors drop <style> elements and classes.
_RICH_STYLES = {
    "pre": "background:#f6f8fa;padding:8px 12px;border-radius:6px;white-space:pre-wrap;",
    "code": "font-family:monospace;",
    "blockquote": "margin:0 0 1em;padding:0 1em;border-left:4px solid #d0d7de;color:#57606a;",
    "table": "border-collapse:collapse;",
    "th": "border:1px solid #d0d7de;padding:4px 8px;background:#f6f8fa;",
    "td": "border:1px solid #d0d7de;padding:4px 8px;",
    "img": "max-width:100%;",
}
_INLINE_CODE_STYLE = "background:#eff1f3;padding:1px 4px;border-radius:4px;"
_UNSAFE = re.compile(r"<(script|style|iframe|object|embed|frameset|frame)\b.*?</\1\s*>|<(?:script|style|iframe|object|embed|"
                     r"frameset|frame|link|meta|base)\b[^>]*>", re.S | re.I)
_DROPPED_ATTR = re.compile(r"\s(?:on\w+|data-line)\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_URL_ATTR = re.compile(r"""\s(href|src)\s*=\s*("[^"]*"|'[^']*')""", re.I)


def rich_html(text, base=None):
    """The Markdown as an HTML fragment for the clipboard (Copy as Rich Text): minimal styles inline,
    no scripts or event handlers, no front matter; relative links and images resolved against base (a folder URI
    ending in /), so they still point at the files in other apps."""
    from urllib.parse import urljoin

    body = render(_split_front_matter(text)[1])[0]
    body = _UNSAFE.sub("", body)

    def url(match):
        name, value = match.group(1), match.group(2)[1:-1]
        if re.match(r"\s*javascript:", html.unescape(value), re.I):
            return ""
        if base and value and not value.startswith("#") and not re.match(r"[A-Za-z][\w+.-]*:", value):
            value = html.escape(urljoin(base, html.unescape(value)), quote=True)
        return f' {name}="{value}"'

    body = re.sub(r"<[A-Za-z][^>]*>", lambda tag: _URL_ATTR.sub(url, _DROPPED_ATTR.sub("", tag.group(0))), body)

    def style(match):
        tag, attrs = match.group(1).lower(), match.group(2)
        css = _RICH_STYLES[tag]
        if tag == "code" and not match.string.endswith("<pre>", 0, match.start()):
            css += _INLINE_CODE_STYLE
        if re.search(r"\sstyle\s*=\s*\"", attrs):
            return f"<{match.group(1)}" + re.sub(r"(\sstyle\s*=\s*\")", lambda m: m.group(1) + css, attrs, count=1) + ">"
        return f'<{match.group(1)} style="{css}"{attrs}>'

    body = re.sub(r"<(pre|code|blockquote|table|th|td|img)\b([^>]*)>", style, body, flags=re.I)
    return '<meta charset="utf-8">' + body
