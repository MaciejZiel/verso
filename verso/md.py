"""Markdown → HTML with markdown-it-py.

On top of CommonMark: tables, strikethrough, autolinks, task lists, heading anchors with a table
of contents, YAML front matter, math ($…$, $$…$$) for KaTeX, ```mermaid diagrams, highlighted code,
GitHub alerts (> [!NOTE], also Obsidian's "> [!tip]- Title"), :emoji: shortcodes, [[wiki links]], ==highlight==
and, when mdit-py-plugins is installed, footnotes and definition lists.
Every block element carries data-line (its first source line) for synchronized scrolling."""

from functools import cache, lru_cache
from gettext import gettext as _
import html
import os
import re
import threading
import time
import unicodedata
from html.parser import HTMLParser
from urllib.parse import quote

# markdown-it and Pygments are imported where they are used: they take a tenth of a second,
# and the window would wait for them.
from .emoji import EMOJI

_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.S)  # LF or CRLF
_TASK = re.compile(r"^\[([ xX])\]\s")
_FOOTNOTE_ID = re.compile(r"fn(ref)?\d+(:\d+)?")  # ids the footnote plugin gives its links and notes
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


# ---------- alerts, emoji, wiki links, ==highlight== ----------

# "[!NOTE]" alone on the first line of a quote (GitHub), or "[!tip]- Own title" (Obsidian: - folded, + foldable).
_ALERT = re.compile(r"\[!([A-Za-z]+)\]([+-]?)(?:[ \t]+(.*?))?[ \t]*\Z")
# GitHub's five kinds, and Obsidian's callout names drawn as the closest of them.
_ALERT_KINDS = {
    "note": "note", "info": "note", "todo": "note", "abstract": "note", "summary": "note", "tldr": "note",
    "example": "note", "quote": "note", "cite": "note",
    "tip": "tip", "hint": "tip", "success": "tip", "check": "tip", "done": "tip",
    "important": "important", "question": "important", "help": "important", "faq": "important",
    "warning": "warning", "attention": "warning",
    "caution": "caution", "danger": "caution", "error": "caution", "failure": "caution", "fail": "caution",
    "missing": "caution", "bug": "caution",
}
_ICON = ('<svg class="markdown-alert-icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="none" '
         'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">{}</svg>')
_DOT = '<circle cx="8" cy="{}" r=".85" fill="currentColor" stroke="none"/>'
_ALERT_ICONS = {
    "note": _ICON.format('<circle cx="8" cy="8" r="6.25"/><path d="M8 7.25v4"/>' + _DOT.format(4.9)),
    "tip": _ICON.format('<path d="M6.25 14.25h3.5M8 1.75a4.25 4.25 0 0 0-2.5 7.7c.5.4.75.9.75 1.5v.8h3.5v-.8'
                        'c0-.6.25-1.1.75-1.5A4.25 4.25 0 0 0 8 1.75z"/>'),
    "important": _ICON.format('<path d="M2.75 3.25a1 1 0 0 1 1-1h8.5a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1H7.5l-3 2.75v-2.75h-.75'
                              'a1 1 0 0 1-1-1z"/><path d="M8 4.5v2.75"/>' + _DOT.format(9.3)),
    "warning": _ICON.format('<path d="M8 1.9 14.6 13.6H1.4z"/><path d="M8 6v3.4"/>' + _DOT.format(11.5)),
    "caution": _ICON.format('<path d="M5.3 1.75h5.4l3.55 3.55v5.4l-3.55 3.55H5.3L1.75 10.7V5.3z"/><path d="M8 4.75v3.75"/>'
                            + _DOT.format(10.9)),
}


def _alert_title(kind):
    titles = {"note": _("Note"), "tip": _("Tip"), "important": _("Important"), "warning": _("Warning"),
              "caution": _("Caution")}
    return titles[kind]


def _alerts(state):
    """Core rule (after block parsing): a quote starting with [!KIND] becomes an alert; the marker line goes."""
    tokens = state.tokens
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if (token.type == "blockquote_open" and i + 2 < len(tokens) and tokens[i + 1].type == "paragraph_open"
                and tokens[i + 2].type == "inline"):
            inline = tokens[i + 2]
            first, _newline, rest = inline.content.partition("\n")
            match = _ALERT.match(first)
            name = match.group(1).lower() if match else ""
            if name in _ALERT_KINDS:
                kind = _ALERT_KINDS[name]
                title = match.group(3) or (_alert_title(kind) if name == kind else name.capitalize())
                close = next(j for j in range(i + 1, len(tokens))
                             if tokens[j].type == "blockquote_close" and tokens[j].level == token.level)
                token.type, tokens[close].type = "alert_open", "alert_close"
                token.meta = tokens[close].meta = {"kind": kind, "title": title, "fold": match.group(2)}
                token.attrSet("class", f"markdown-alert markdown-alert-{kind}")
                if rest.strip():
                    inline.content = rest
                    for part in (tokens[i + 1], inline):  # the paragraph now starts on the next source line
                        if part.map:
                            part.map = [part.map[0] + 1, part.map[1]]
                else:
                    del tokens[i + 1 : i + 4]  # the paragraph held only the marker
        i += 1


def _render_alert_open(self, tokens, idx, options, env):
    token = tokens[idx]
    title = _ALERT_ICONS[token.meta["kind"]] + html.escape(token.meta["title"])
    if token.meta["fold"]:
        opened = " open" if token.meta["fold"] == "+" else ""
        return f'<details{self.renderAttrs(token)}{opened}><summary class="markdown-alert-title" dir="auto">{title}</summary>\n'
    # The title has its own direction, so the alert's dir="auto" follows its body ("Note" over Hebrew text).
    return f'<div{self.renderAttrs(token)}><p class="markdown-alert-title" dir="auto">{title}</p>\n'


def _render_alert_close(self, tokens, idx, options, env):
    return "</details>\n" if tokens[idx].meta["fold"] else "</div>\n"


_EMOJI = re.compile(r":([a-z0-9_+\-]+):")
_LAST_SPACE = re.compile(r".*\s", re.S)  # greedy: one pass, no backtracking per start
_RUN_AFTER = re.compile(r"\S{0,2000}")
_URL_BLOCK = 1000


def _in_bare_url(state, pos):
    """Whether pos lies in a bare URL that linkify will turn into a link (markdown-it's inline linkify
    only catches URLs at the start of the pending text, the core rule the rest after inline parsing).

    linkify looks at the run of non-space text around pos; each run is asked once per text (that took
    a millisecond for each ":" or "=="). A run longer than 2000 characters is looked at in windows
    of a few thousand, aligned so that neighbouring positions share one."""
    linkify = getattr(state.md, "linkify", None) if state.md.options.get("linkify") else None
    if linkify is None:
        return False
    src = state.src
    cache = state.env.get("_verso_bare_urls") if isinstance(state.env, dict) else None
    if cache is None or cache[0] is not src:
        cache = (src, {})
        if isinstance(state.env, dict):
            state.env["_verso_bare_urls"] = cache
    block = pos // _URL_BLOCK * _URL_BLOCK
    space = _LAST_SPACE.match(src, max(0, pos - 2000), pos)
    start = space.end() if space else max(0, block - 2000)
    end = _RUN_AFTER.match(src, pos).end()
    if end - pos >= 2000:
        end = block + 3000
    spans = cache[1].get((start, end))
    if spans is None:
        run = src[start:end]
        found = linkify.match(run) if linkify.pretest(run) else None
        spans = cache[1][(start, end)] = [(m.index, m.last_index) for m in found or ()]
    return any(first <= pos - start < last for first, last in spans)


def _join_text(children):
    """Emoji tokens become text again, joined with the text around them in one pass (markdown-it's own
    joining adds one token at a time, quadratic in a paragraph of many shortcodes). Image alt text and
    linkify see them as before."""
    out = []
    for token in children:
        if token.children:
            token.children = _join_text(token.children)
        if token.type in ("text", "emoji"):
            if out and out[-1].type == "text" and isinstance(out[-1].content, list):
                out[-1].content.append(token.content)
                continue
            token.type = "text"
            token.content = [token.content]
        out.append(token)
    for token in out:
        if token.type == "text" and isinstance(token.content, list):
            token.content = "".join(token.content)
    return out


def _emoji_to_text(state):
    for token in state.tokens:
        if token.type == "inline" and token.children:
            token.children = _join_text(token.children)


def _emoji(state, silent):
    """:smile: → 😄 for the shortcodes in emoji.EMOJI; "a:smile:" (glued to a word) stays text."""
    pos = state.pos
    if state.src[pos] != ":" or (pos > 0 and state.src[pos - 1].isalnum()):
        return False
    match = _EMOJI.match(state.src, pos, state.posMax)
    if not match or match.group(1) not in EMOJI or _in_bare_url(state, pos):
        return False
    if not silent:
        # Not a "text" token: markdown-it joins neighbouring text tokens one by one, in quadratic time.
        state.push("emoji", "", 0).content = EMOJI[match.group(1)]
    state.pos = match.end()
    return True


_WIKI = re.compile(r"\[\[([^\[\]|\n]+)(?:\|([^\[\]\n]+))?\]\]")
_WIKI_SKIP = {"node_modules", "__pycache__"}
WIKI_INDEX_LIMIT = 5000  # files remembered per folder tree
WIKI_DIR_LIMIT = 500  # folders read per folder tree (empty ones count too)
WIKI_DEPTH = 3  # folders below the document's own searched for [[Note]]
WIKI_INDEX_TTL = 3.0  # seconds: the preview re-renders on every keystroke, new files show up soon after
_WIKI_BASES = 16  # folder trees kept in the cache
_wiki_index = {}  # base → (time, {lowercase path or path ending: path})
_wiki_answers = {}  # base → (time, {page: answer})
_wiki_lock = threading.Lock()


def _scan_notes(base):
    """Paths of the files under base (relative, "/"-separated), shallow ones first, in name order."""
    found, level, scanned = [], [""], 0
    for _depth in range(WIKI_DEPTH + 1):
        deeper = []
        for folder in level:
            if scanned >= WIKI_DIR_LIMIT or len(found) >= WIKI_INDEX_LIMIT:
                return found
            scanned += 1
            try:
                with os.scandir(os.path.join(base, folder)) as it:
                    entries = sorted(it, key=lambda e: e.name.lower())
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith(".") or len(found) >= WIKI_INDEX_LIMIT:
                    continue
                path = f"{folder}/{entry.name}" if folder else entry.name
                try:
                    if entry.is_dir() and entry.name not in _WIKI_SKIP:
                        deeper.append(path)
                    elif entry.is_file():
                        found.append(path)
                except OSError:
                    continue
        level = deeper
    return found


def _cached(cache, base, make):
    """cache[base] made again by make() after a few seconds; at most _WIKI_BASES folders kept.
    Locked: the worker thread and the main thread render at the same time. make() runs outside the
    lock, so a folder scan on the worker does not hold up a render on the main thread."""
    with _wiki_lock:
        now = time.monotonic()
        entry = cache.get(base)
        if entry and now - entry[0] < WIKI_INDEX_TTL:
            return entry[1]
    value = make()
    with _wiki_lock:
        if base not in cache and len(cache) >= _WIKI_BASES:
            cache.pop(min(cache, key=lambda b: cache[b][0]))
        cache[base] = (now, value)
    return value


def _note_index(base):
    """Maps each lowercase path under base and each of its endings ("b/c.md", "c.md" of "a/b/c.md")
    to the shallowest such file; made again after a few seconds."""
    def make():
        lookup = {}
        for path in _scan_notes(base):
            parts = path.lower().split("/")
            for i in range(len(parts)):
                lookup.setdefault("/".join(parts[i:]), path)
        return lookup

    return _cached(_wiki_index, base, make)


def resolve_wikilink(base_dir, page):
    """The file [[page]] points at, relative to base_dir ("/"-separated), or None: page or page.md in the
    document's folder, else the shallowest file of that name (any case) in the folders below.
    Answers are cached for a few seconds (the preview asks on every keystroke)."""
    page = page.replace("\\", "/").strip().lstrip("/")
    if not base_dir or not page:
        return None
    answers = _cached(_wiki_answers, base_dir, dict)
    if page not in answers:
        answers[page] = _find_note(base_dir, page)
    return answers[page]


def _find_note(base_dir, page):
    names = ([page] if os.path.splitext(page)[1] else []) + [page + ".md"]
    for name in names:
        # os.path.isfile is False on any OSError; Path.is_file raises EACCES, ENAMETOOLONG… on Python 3.12+.
        if os.path.isfile(os.path.join(base_dir, name)):
            return name
    lookup = _note_index(base_dir)  # only on a miss: notes next to the document need no folder scan
    for name in names:
        if name.lower() in lookup:
            return lookup[name.lower()]
    return None


_REF_LABEL = re.compile(r"\[([^\[\]]*)\]")


def _link_follows(state, match):
    """Whether "[[x]]" is the label of a link: "[[x]](url)", or "[[x]][ref]" / "[[x]][]" with ref defined."""
    end = match.end()
    if state.src.startswith("(", end):
        return True
    label = _REF_LABEL.match(state.src, end, state.posMax)
    if not label:
        return False
    from markdown_it.common.utils import normalizeReference

    key = normalizeReference(label.group(1) or match.group(0)[1:-1])
    return key in state.env.get("references", {})


def _wikilink(state, silent):
    """[[Note]], [[Note|label]], [[Note#Heading]] and [[#Heading]].

    Not in silent mode: the link rule scans its label with silent rules and gives up on any bracketed
    piece they take as a whole, so "[a [[Note]] b](url)" stays a link (with the brackets as text).
    Not as a link label ("[[1]](url)" is a link labelled "[1]", so is "[[1]][ref]" with [ref] defined)
    nor for "[[^1]]" (a footnote in brackets)."""
    if silent or not state.src.startswith("[[", state.pos) or getattr(state, "linkLevel", 0) > 0:
        return False
    match = _WIKI.match(state.src, state.pos, state.posMax)
    if (not match or not match.group(1).strip() or match.group(1).lstrip().startswith("^")
            or _link_follows(state, match)):
        return False
    target = match.group(1).strip()
    page, _hash, heading = target.partition("#")
    fragment = "#" + _slug(heading.strip(), {}) if heading.strip() else ""
    href = None
    if not page.strip():
        href = fragment or None
    else:
        path = resolve_wikilink(state.env.get("base_dir"), page)
        if path is not None:
            href = quote(path) + fragment
    link = state.push("link_open", "a", 1)
    if href:
        link.attrs = {"href": href, "class": "wikilink"}
    else:
        link.attrs = {"class": "wikilink wikilink-missing",
                      "title": _("No file “{name}” found").format(name=page.strip() + ".md")}
    state.push("text", "", 0).content = (match.group(2) or "").strip() or target
    state.push("link_close", "a", -1)
    state.pos = match.end()
    return True


def _mark(state, silent):
    """==highlighted== → <mark>; like **: no space just inside, other inline syntax nested."""
    src, start = state.src, state.pos
    if (not src.startswith("==", start) or start + 2 >= state.posMax or src[start + 2] in " \t\n="
            or (start > 0 and src[start - 1] == "=") or _in_bare_url(state, start)):
        return False
    end = -1
    state.pos = start + 2
    while state.pos < state.posMax:
        pos = state.pos
        if (src.startswith("==", pos) and not src[pos - 1].isspace()
                and (pos + 2 >= state.posMax or src[pos + 2] != "=")):
            end = pos
            break
        wiki = _WIKI.match(src, pos, state.posMax) if src.startswith("[[", pos) else None
        if wiki:  # the wiki link rule takes no part in silent scans (see _wikilink)
            state.pos = wiki.end()
            continue
        state.md.inline.skipToken(state)  # steps over code spans, links and the like as one piece
        if state.pos <= pos:  # a rule that claims a match without moving on (see _safe_linkify)
            state.pos = pos + 1
    state.pos = start
    if end < 0:
        return False
    if not silent:
        old_max = state.posMax
        state.push("mark_open", "mark", 1)
        state.pos, state.posMax = start + 2, end
        state.md.inline.tokenize(state)
        state.posMax = old_max
        state.push("mark_close", "mark", -1)
    state.pos = end + 2
    return True


def _safe_linkify(state, silent):
    """markdown-it-py's inline linkify, refused when it would not move forward: with a stale scheme
    ("example.com[http://http://x](y)") it moved the position by zero or less, and parsing never ended."""
    from markdown_it.rules_inline.linkify import linkify

    saved = state.pos, state.pending, state.pendingLevel, len(state.tokens), len(state.tokens_meta)
    if not linkify(state, silent):
        return False
    if state.pos > saved[0]:
        return True
    state.pos, state.pending, state.pendingLevel = saved[:3]
    del state.tokens[saved[3]:], state.tokens_meta[saved[4]:]
    return False


# ---------- rendering ----------

def _slug(text, used):
    """A unique id for a heading. used maps each id given so far to the next number to try for it,
    so many headings of one name ("## Example") take linear, not quadratic, time."""
    text = unicodedata.normalize("NFKC", text).strip().lower()
    slug = re.sub(r"[^\w\- ]", "", text).replace(" ", "-") or "section"
    n = used.get(slug, 0)
    candidate = f"{slug}-{n}" if n else slug
    while candidate in used or candidate in _PAGE_IDS or _FOOTNOTE_ID.fullmatch(candidate):
        n += 1
        candidate = f"{slug}-{n}"
    used.setdefault(candidate, 1)
    used[slug] = n + 1
    return candidate


def _line_attr(token):
    return f' data-line="{token.map[0]}"' if token.map else ""


@cache
def _formatter():
    from pygments.formatters import HtmlFormatter

    return HtmlFormatter(nowrap=True)


def _highlight(code, lexer):
    from pygments import highlight

    return highlight(code, lexer, _formatter())


@lru_cache(maxsize=64)
def _lexer(lang):
    """The Pygments lexer for a fence's language, or None; looking one up takes ~1 ms, a long
    document has hundreds of fences, and lexers keep no state between highlight() calls."""
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound

    try:
        return get_lexer_by_name(lang)
    except ClassNotFound:
        return None


def _render_fence(self, tokens, idx, options, env):
    token = tokens[idx]
    words = (token.info or "").split()
    lang = words[0] if words else ""  # "``` " has an info string of spaces only
    code = token.content
    if lang.lower() == "mermaid":
        return f'<div class="mermaid-diagram"{_line_attr(token)}><pre class="mermaid">{html.escape(code)}</pre></div>\n'
    lexer = _lexer(lang) if lang else None
    body = _highlight(code, lexer) if lexer else html.escape(code)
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
    used, toc = {}, []
    top_level = set()  # indexes in toc of headings outside lists and quotes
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
            title = "".join(child.content for child in (tokens[i + 1].children or []) if child.type in ("text", "code_inline", "emoji"))
            anchor = _slug(title, used)
            token.attrSet("id", anchor)
            if token.level == 0:
                top_level.add(len(toc))
            toc.append((int(token.tag[1]), anchor, title, token.map[0] if token.map else 0))
        if token.type == "list_item_open" and i + 2 < len(tokens) and tokens[i + 2].type == "inline":
            inline = tokens[i + 2]
            match = _TASK.match(inline.content)
            if match and inline.children and inline.children[0].type == "text":
                checked = " checked" if match.group(1).lower() == "x" else ""
                first = inline.children[0]
                first.content = first.content[match.end():]
                box = type(token)("html_inline", "", 0)
                box.content = f'<input type="checkbox" disabled{checked}> '
                inline.children.insert(0, box)
                token.attrSet("class", "task-list-item")
    state.env["toc"] = toc
    state.env["top_level"] = top_level


_AUTO_DIR_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "blockquote", "table", "dl"}


def _build():
    from markdown_it import MarkdownIt

    try:
        from mdit_py_plugins.deflist import deflist_plugin
        from mdit_py_plugins.footnote import footnote_plugin
    except ImportError:  # optional: without it footnotes and definition lists stay plain text
        deflist_plugin = footnote_plugin = None
    try:
        import linkify_it  # noqa: F401 — markdown-it's linkify rule needs it
        linkify = True
    except ImportError:  # optional (not installed with markdown-it on Fedora): bare URLs stay text
        linkify = False

    md = MarkdownIt("commonmark", {"html": True, "linkify": linkify, "typographer": False})
    md.enable(["table", "strikethrough", *(["linkify"] if linkify else [])])
    if footnote_plugin is not None and deflist_plugin is not None:
        md.use(footnote_plugin).use(deflist_plugin)
    if linkify:
        md.inline.ruler.at("linkify", _safe_linkify)
    md.inline.ruler.before("escape", "math_inline", _math_inline)
    md.inline.ruler.before("strikethrough", "emoji", _emoji)  # after linkify, which also starts at ":"
    md.inline.ruler.before("emphasis", "mark", _mark)
    md.inline.ruler.before("link", "wikilink", _wikilink)
    md.block.ruler.before("fence", "math_block", _math_block, {"alt": ["paragraph", "reference", "blockquote", "list"]})
    md.core.ruler.after("block", "verso_alerts", _alerts)
    md.core.ruler.after("inline", "verso_emoji_text", _emoji_to_text)  # before linkify, as plain text was
    md.core.ruler.push("verso_decorate", _decorate)
    md.add_render_rule("alert_open", _render_alert_open)
    md.add_render_rule("alert_close", _render_alert_close)
    md.add_render_rule("fence", _render_fence)
    md.add_render_rule("code_block", _render_fence)
    md.add_render_rule("math_inline", _render_math_inline)
    md.add_render_rule("math_block", _render_math_block)
    return md


_LOCAL = threading.local()  # one parser per thread: previews of big files render on a worker thread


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
            f"<tr><th dir=\"auto\">{html.escape(str(key))}</th><td dir=\"auto\">{html.escape(str(value))}</td></tr>" for key, value in data.items()
        )
        return f'<table class="front-matter" data-line="0">{rows}</table>\n'
    return f'<pre class="front-matter" data-line="0">{html.escape(text)}</pre>\n'


def prepare():
    """Loads the parser ahead of the first render, while there is something else to wait for."""
    _parser()


def _parser():
    md = getattr(_LOCAL, "md", None)
    if md is None:
        md = _LOCAL.md = _build()
    return md


def _split_front_matter(text):
    """(front matter or None, body) — the body keeps empty lines in place of the block, so line numbers match the source."""
    match = _FRONT_MATTER.match(text)
    if not match:
        return None, text
    return match.group(1), "\n" * match.group(0).count("\n") + text[match.end():]


def render(text, base_dir=None):
    """Returns (html, toc, features) — features tells the page which scripts it needs (math, mermaid).

    toc entries are (level, anchor, title, source line); base_dir is the document's folder, where
    [[wiki links]] are looked up (without it they show as missing)."""
    front, text = _split_front_matter(text)
    prefix = _front_matter_html(front) if front is not None else ""
    env = {"base_dir": base_dir}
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


def sections(text):
    """(headings as from outline(), indexes of those that stand on their own, not in a list or a quote)."""
    env = {}
    _parser().parse(_split_front_matter(text)[1], env)
    return env.get("toc", []), env.get("top_level", set())


def line_after_block(text, line):
    """The line at which something new can go in without splitting the block (paragraph, heading, list,
    code…) or the front matter that this line is part of; the line itself between blocks."""
    front, body = _split_front_matter(text)
    if front is not None:
        first = text[:_FRONT_MATTER.match(text).end()].count("\n")
        if line < first:
            return first
    lines = body.split("\n")
    for token in _parser().parse(body, {}):
        if token.level or not token.map or not token.map[0] <= line < token.map[1]:
            continue
        end = min(token.map[1], len(lines))
        while end > token.map[0] + 1 and not lines[end - 1].strip():
            end -= 1
        return end if line < end else line
    return line


_TOC_START = re.compile(r"\s*<!--\s*toc\s*-->\s*", re.I)
_TOC_END = re.compile(r"\s*<!--\s*/toc\s*-->\s*", re.I)


def toc_marks(text):
    """(first line, last line) of the table of contents kept between <!-- toc --> and <!-- /toc -->, or None.
    Only real comments count, not an example inside a code block."""
    start = None
    for token in _parser().parse(_split_front_matter(text)[1], {}):
        if token.type != "html_block" or token.level or not token.map:
            continue
        if _TOC_START.fullmatch(token.content):
            start = token.map[0]
        elif start is not None and _TOC_END.fullmatch(token.content):
            return start, token.map[0]
    return None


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
# Dropped with their content, and dropped alone (raw HTML in the Markdown: the receiving app must not run or load it).
_UNSAFE_PAIRED = {"script", "style", "iframe", "object", "frameset", "noembed", "noframes", "noscript", "template",
                  "textarea", "title", "xmp"}
_UNSAFE_SINGLE = {"embed", "frame", "link", "meta", "base", "param", "animate", "set", "animatemotion",
                  "animatetransform", "form"}
_URL_ATTRS = {"href", "src", "action", "formaction", "xlink:href", "poster", "background", "cite", "longdesc"}
_ATTR_NAME = re.compile(r"[a-z][\w:.-]*")
_SAFE_DATA = re.compile(r"data:image/(?:png|gif|jpeg|webp);", re.I)
_ALERT_STYLE = "margin:0 0 1em;padding:0 1em;border-left:4px solid #0969da;"


class _RichCleaner(HTMLParser):
    """Writes the rendered HTML again tag by tag, as a browser reads it ("<img src=x/onerror=…>" has an
    onerror attribute): without scripts, event handlers or script URLs, with inline styles added."""

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.out = []
        self.skip = None  # [tag, depth] of an element dropped with its content
        self.after_pre = False  # the last thing written was <pre>: a <code> right after it is a code block

    def _url(self, name, value):
        bare = re.sub(r"[\x00-\x20\x7f]+", "", value).lower()  # browsers ignore tabs and newlines in "java\tscript:"
        if bare.startswith(("javascript:", "vbscript:", "livescript:")) or (
                bare.startswith("data:") and not (name == "src" and _SAFE_DATA.match(bare))):
            return None
        if self.base and value and not value.startswith("#") and not re.match(r"[A-Za-z][\w+.-]*:", value):
            from urllib.parse import urljoin

            return urljoin(self.base, value)
        return value

    def _tag(self, tag, attrs, close):
        if self.skip:
            self.skip[1] += tag == self.skip[0] and not close
            return
        classes = (dict(attrs).get("class") or "").split()
        if tag in _UNSAFE_PAIRED or (tag == "svg" and "markdown-alert-icon" in classes):  # mail apps drop or mangle SVG
            if not close:
                self.skip = [tag, 1]
            return
        if tag in _UNSAFE_SINGLE:
            return
        css = _RICH_STYLES.get(tag, "")
        if tag == "code" and not self.after_pre:
            css += _INLINE_CODE_STYLE
        if tag in ("div", "details") and "markdown-alert" in classes:
            css = _ALERT_STYLE
        kept = []
        for name, value in attrs:
            # A name such as "=onerror" is no attribute to a browser, but a laxer reader might take it for one.
            if name.startswith("on") or name in ("data-line", "srcdoc") or not _ATTR_NAME.fullmatch(name):
                continue
            if value is not None and name in _URL_ATTRS:
                value = self._url(name, value)
                if value is None:
                    continue
            if name == "style" and css:
                value, css = css + (value or ""), ""
            kept.append(name if value is None else f'{name}="{html.escape(value)}"')
        if css:
            kept.insert(0, f'style="{css}"')
        self.out.append(f"<{tag}{''.join(' ' + a for a in kept)}{'/' if close else ''}>")
        self.after_pre = tag == "pre"

    def handle_starttag(self, tag, attrs):
        self._tag(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._tag(tag, attrs, True)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[0]:
                self.skip[1] -= 1
                if not self.skip[1]:
                    self.skip = None
            return
        if tag not in _UNSAFE_PAIRED and tag not in _UNSAFE_SINGLE:
            self.out.append(f"</{tag}>")
            self.after_pre = False

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))
            self.after_pre = False

    # Comments, <!doctype>, <?…?> and <![CDATA[…]]> are dropped.


def rich_html(text, base=None, base_dir=None):
    """The Markdown as an HTML fragment for the clipboard (Copy as Rich Text): minimal styles inline,
    no scripts or event handlers, no front matter; relative links and images resolved against base (a folder URI
    ending in /), so they still point at the files in other apps; [[wiki links]] are looked up in base_dir."""
    cleaner = _RichCleaner(base)
    cleaner.feed(render(_split_front_matter(text)[1], base_dir)[0])
    cleaner.close()
    return '<meta charset="utf-8">' + "".join(cleaner.out)
