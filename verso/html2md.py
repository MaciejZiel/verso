"""HTML from the clipboard (web pages, LibreOffice, Google Docs, Word) to Markdown, with the standard library only."""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from . import mdedit

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
# Elements whose content is never text of the document: code, styles, widgets, inline drawings.
_SKIP = {"script", "style", "title", "noscript", "template", "xml", "svg", "math", "object", "iframe",
         "button", "select", "textarea", "canvas", "audio", "video"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK = _HEADINGS | {
    "address", "article", "aside", "blockquote", "body", "caption", "center", "dd", "details", "dialog", "div",
    "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "header", "hgroup", "hr", "html", "li",
    "main", "nav", "ol", "p", "pre", "section", "summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
}
_LISTS = {"ul", "ol"}
_CELLS = {"td", "th"}
_SECTIONS = {"thead", "tbody", "tfoot"}
# A start tag closes the open element of the same kind up to (not past) these containers, as browsers do.
_IMPLIED = {"li": ("li", _LISTS), "dt": ("dt dd", {"dl"}), "dd": ("dt dd", {"dl"}),
            "td": ("td th", {"tr", "table"}), "th": ("td th", {"tr", "table"}),
            "tr": ("tr td th", {"table"} | _SECTIONS), "thead": ("thead tbody tfoot tr td th", {"table"}),
            "tbody": ("thead tbody tfoot tr td th", {"table"}), "tfoot": ("thead tbody tfoot tr td th", {"table"})}
_MONO = re.compile(r"mono|courier|consolas|menlo|monaco|code", re.I)
_RICH_TAGS = _HEADINGS | _LISTS | {"a", "img", "table", "blockquote", "pre", "code", "hr", "kbd", "samp", "tt", "dl"}
LIMIT = 4_000_000  # bytes of HTML; larger pastes (a whole page) take the plain text instead
MAX_DEPTH = 150  # deeper elements are flattened into their parent, so conversion never hits the recursion limit


class _Node:
    __slots__ = ("tag", "attrs", "children", "_block")

    def __init__(self, tag, attrs):
        self.tag = tag
        self.attrs = attrs
        self.children = []
        self._block = None

    def css(self):
        return _css(self.attrs.get("style", ""))


class _Item(str):
    """A Word list paragraph: consecutive ones join without a blank line."""


class _List(str):
    """A rendered list: inside a list item it follows the item's text without a blank line."""


def _css(style):
    props = {}
    for part in style.split(";"):
        name, sep, value = part.partition(":")
        if sep:
            props[name.strip().lower()] = value.strip().lower()
    return props


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack = [self.root]
        self.skip_tag = None
        self.skip_depth = 0
        self.marker = None  # text of a Word list bullet (<![if !supportLists]> … <![endif]>) being read

    def handle_starttag(self, tag, attrs):
        if self.skip_tag:
            self.skip_depth += tag == self.skip_tag
            return
        if tag in _SKIP:
            self.skip_tag, self.skip_depth = tag, 1
            return
        self._close_implied(tag)
        node = _Node(tag, {name: value or "" for name, value in attrs})
        self.stack[-1].children.append(node)
        if tag not in _VOID and len(self.stack) < MAX_DEPTH:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def _close_implied(self, tag):
        if tag == "p" or (tag in _BLOCK and tag not in _CELLS and tag != "li"):
            closes, stops = ("p",), _BLOCK  # a block start ends an open paragraph
        elif tag in _IMPLIED:
            names, stops = _IMPLIED[tag]
            closes = names.split()
        else:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            name = self.stack[index].tag
            if name in closes:
                del self.stack[index:]
                return
            if name in stops:
                return

    def handle_endtag(self, tag):
        if self.skip_tag:
            if tag == self.skip_tag:
                self.skip_depth -= 1
                if self.skip_depth == 0:
                    self.skip_tag = None
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        if self.skip_tag:
            return
        if self.marker is not None:
            self.marker += data
            return
        children = self.stack[-1].children
        if children and isinstance(children[-1], str):
            children[-1] += data
        else:
            children.append(data)

    def _office(self, text):
        text = text.strip().lower()
        if text.startswith("[if !supportlists]") or text == "if !supportlists":
            self.marker = ""
        elif text in ("[endif]", "endif") and self.marker is not None:
            for node in reversed(self.stack):
                if node.tag == "p":
                    node.attrs["data-verso-marker"] = self.marker.replace("\xa0", " ").strip()
                    break
            self.marker = None

    def handle_comment(self, data):
        self._office(data)  # <!--[if !supportLists]--> … <!--[endif]-->

    def unknown_decl(self, data):
        self._office(data)  # <![if !supportLists]> … <![endif]>


def _parse(html):
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.root


def decode(data):
    """Clipboard bytes to text: UTF-8 usually, UTF-16 with a byte order mark from some apps."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace").replace("\x00", "")


# ---------- inline ----------

_SPACES = re.compile(r"[ \t\n\r\f]+")
_ESCAPE = re.compile(r"[\\`*\[\]]|(?<!\w)_|_(?!\w)|~~|<(?=[A-Za-z/!?])|&(?=#?\w+;)")
_MERGE = re.compile(r"(?<=[^\s*])\*\*\*\*(?=[^\s*])|(?<=[^\s~])~~~~(?=[^\s~])")  # **a****b** → **ab**


def _escape(text):
    return _ESCAPE.sub(lambda m: "".join("\\" + char for char in m.group(0)), text)


_LINE_START = re.compile(r"^(?:#{1,6}(?=\s|$)|>|[-+](?=\s|$)|=+\s*$|-+\s*$)")
_ORDERED_START = re.compile(r"^(\d{1,9})([.)])(?=\s|$)")


def _escape_start(line):
    """Text that would start a heading, quote, list or setext underline at the beginning of a line."""
    if _LINE_START.match(line):
        return "\\" + line
    return _ORDERED_START.sub(r"\1\\\2", line)


def _split_space(text):
    """(leading space, text, trailing space). A regex "(\\s*)(.*?)(\\s*)" took quadratic time on many line breaks."""
    core = text.strip()
    if not core:
        return text, "", ""
    start = len(text) - len(text.lstrip())
    return text[:start], core, text[start + len(core):]


def _wrap(text, marker):
    """**text** with the surrounding spaces (and line breaks) moved out of the markers."""
    lead, core, trail = _split_space(text)
    return f"{lead}{marker}{core}{marker}{trail}" if core else text


def _code_span(text):
    lead, text, trail = re.fullmatch(r"( ?)(.*?)( ?)", text, re.S).groups()
    if not text.strip():
        return lead + text + trail
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{lead}{fence}{pad}{text}{pad}{fence}{trail}"


def _unwrap_redirect(href):
    """Google Docs sends links through https://www.google.com/url?q=<target>."""
    parts = urlsplit(href)
    if parts.netloc in ("www.google.com", "google.com") and parts.path == "/url":
        target = parse_qs(parts.query).get("q")
        if target:
            return target[0]
    return href


def _destination(url, title=""):
    url = mdedit.destination(url)
    if title:
        url += ' "' + title.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return url


def _styles(node):
    """Bold, italic, strike-through and code of an element, from its tag and inline style
    (Google Docs and LibreOffice mark them with spans; <b style="font-weight:normal"> is not bold)."""
    tag, css = node.tag, node.css()
    styles = set()
    weight = css.get("font-weight", "")
    if weight in ("bold", "bolder") or (weight.isdigit() and int(weight) >= 600) or (tag in ("b", "strong") and not weight):
        styles.add("b")
    style = css.get("font-style", "")
    if style in ("italic", "oblique") or (tag in ("i", "em", "cite", "dfn", "var") and not style):
        styles.add("i")
    decoration = css.get("text-decoration", "") + css.get("text-decoration-line", "")
    if tag in ("s", "strike", "del") or "line-through" in decoration:
        styles.add("s")
    family = css.get("font-family", "").split(",")[0].strip(" '\"")
    if tag in ("code", "kbd", "samp", "tt") or (family and _MONO.search(family)):
        styles.add("code")
    return styles


class _Converter:
    def inline(self, children, ctx):
        return _MERGE.sub("", "".join(self._inline(child, ctx) for child in children))

    def _inline(self, node, ctx):
        if isinstance(node, str):
            text = _SPACES.sub(" ", node)
            return text if "code" in ctx else _escape(text)
        tag = node.tag
        if tag == "br":
            return "\n"
        if tag == "img":
            return _image(node)
        if tag == "input":
            if node.attrs.get("type", "").lower() == "checkbox":
                return "[x] " if "checked" in node.attrs else "[ ] "
            return ""
        if tag in _BLOCK:
            return "\n" + self.inline(node.children, ctx) + "\n"
        if tag == "a":
            return self._link(node, ctx)
        styles = _styles(node) - ctx
        if "code" in ctx:
            return self.inline(node.children, ctx)
        if "code" in styles:
            return _code_span(self.inline(node.children, ctx | {"code"}))
        text = self.inline(node.children, ctx | styles)
        for style, marker in (("i", "*"), ("b", "**"), ("s", "~~")):
            if style in styles:
                text = _wrap(text, marker)
        return text

    def _link(self, node, ctx):
        label = self.inline(node.children, ctx | {"a"})
        href = _unwrap_redirect(node.attrs.get("href", "").strip())
        if "a" in ctx or not href or href.lower().startswith("javascript:"):
            return label
        lead, core, trail = _split_space(label)
        if not core:
            return label
        if core == _escape(href) and re.match(r"(?:https?|ftp|mailto):\S+$", href) and not re.search(r"[<>]", href):
            return f"{lead}<{href}>{trail}"
        return f"{lead}[{core}]({_destination(href, node.attrs.get('title', ''))}){trail}"

    # ---------- blocks ----------

    def is_block(self, node):
        """A block element, or an inline one wrapping blocks (Google Docs puts the whole copy in a <b>)."""
        if isinstance(node, str):
            return False
        if node._block is None:
            node._block = node.tag in _BLOCK or any(self.is_block(child) for child in node.children)
        return node._block

    def blocks(self, children, ctx=frozenset()):
        out, run = [], []

        def flush():
            if run:
                out.extend(_paragraphs(self.inline(run, ctx)))
                run.clear()

        for child in children:
            if self.is_block(child):
                flush()
                out.extend(self._block(child, ctx))
            else:
                run.append(child)
        flush()
        return out

    def _block(self, node, ctx):
        tag, css = node.tag, node.css()
        if tag in _HEADINGS:
            text = " ".join(_paragraphs(self.inline(node.children, ctx | {"b"}))).replace("\\\n", " ")
            return [f"{'#' * int(tag[1])} {text}"] if text else []
        if tag == "p" and "mso-list" in css:
            return self._office_item(node, ctx, css["mso-list"])
        if tag == "hr":
            return ["---"]
        if tag == "pre" or _preformatted(node):
            return _code_block(node)
        if tag == "blockquote":
            text = join(self.blocks(node.children, ctx))
            return ["\n".join(f"> {line}" if line else ">" for line in text.split("\n"))] if text else []
        if tag in _LISTS or tag == "li":
            text = self._list(node, ctx) if tag != "li" else _hang("- ", join(self.blocks(node.children, ctx)))
            return [_List(text)] if text else []
        if tag == "table":
            return self._table(node, ctx)
        if tag == "dl":
            return self._definitions(node, ctx)
        return self.blocks(node.children, ctx)

    def _list(self, node, ctx):
        items = []
        for child in node.children:
            if isinstance(child, str):
                if child.strip():
                    items.append(_paragraphs(self.inline([child], ctx)))
            elif child.tag in _LISTS and items:
                items[-1].append(_List(self._list(child, ctx)))  # <ul><li>a</li><ul>…</ul></ul> (Google Docs)
            elif child.tag == "li":
                items.append(self.blocks(child.children, ctx))
            else:
                items.append(self.blocks([child], ctx))
        try:
            number = int(node.attrs.get("start") or 1)
        except ValueError:
            number = 1
        lines = []
        for blocks in items:
            marker = f"{number}. " if node.tag == "ol" else "- "
            number += 1
            body = ""
            for block in blocks:
                if block:
                    body += ("\n" if isinstance(block, _List) else "\n\n") + block if body else block
            lines.append(_hang(marker, body))
        return "\n".join(lines)

    def _office_item(self, node, ctx, mso):
        level = re.search(r"level(\d+)", mso)
        indent = "    " * (int(level.group(1)) - 1 if level else 0)
        marker = node.attrs.get("data-verso-marker", "")
        if re.fullmatch(r"\d{1,9}[.)]", marker):
            bullet = marker
        elif re.fullmatch(r"\(?[A-Za-z]{1,4}[.)]", marker):
            bullet = "1."
        else:
            bullet = "-"
        text = " ".join(_paragraphs(self.inline(node.children, ctx)))
        return [_Item(f"{indent}{bullet} {text}")] if text else []

    def _cell(self, cell, ctx):
        text = self.inline(cell.children, ctx).replace("\xa0", " ")
        lines = [re.sub(" {2,}", " ", line).strip() for line in text.split("\n")]
        return "<br>".join(line for line in lines if line).replace("|", "\\|")

    def _table(self, node, ctx):
        rows, aligns, out = [], [], []

        def collect(part):
            for child in part.children:
                if isinstance(child, str):
                    continue
                if child.tag in _SECTIONS:
                    collect(child)
                elif child.tag == "caption":
                    out.extend(_paragraphs(self.inline(child.children, ctx)))
                elif child.tag == "tr":
                    rows.append([cell for cell in child.children if not isinstance(cell, str) and cell.tag in _CELLS])

        collect(node)
        rows = [row for row in rows if row]
        if not rows:
            return out
        if max(len(row) for row in rows) == 1:
            # A layout table with one column: its cells are just blocks of text.
            for row in rows:
                out.extend(self.blocks(row[0].children, ctx))
            return out
        texts = []
        for row in rows:
            cells = []
            for cell in row:
                cells.append(self._cell(cell, ctx))
                try:
                    span = min(int(cell.attrs.get("colspan") or 1), 100)
                except ValueError:
                    span = 1
                cells.extend([""] * (span - 1))
            texts.append(cells)
        width = max(len(cells) for cells in texts)
        texts = [cells + [""] * (width - len(cells)) for cells in texts]
        for cell in rows[0]:
            align = (cell.attrs.get("align") or cell.css().get("text-align", "")).lower()
            aligns.append({"center": ":---:", "right": "---:", "left": ":---"}.get(align, "---"))
        aligns += ["---"] * (width - len(aligns))
        lines = ["| " + " | ".join(cells) + " |" for cells in texts]
        lines.insert(1, "| " + " | ".join(aligns[:width]) + " |")
        out.append("\n".join(mdedit.format_table(lines)))
        return out

    def _definitions(self, node, ctx):
        lines = []
        for child in node.children:
            if isinstance(child, str) or child.tag not in ("dt", "dd"):
                continue
            text = " ".join(_paragraphs(self.inline(child.children, ctx))).replace("\\\n", " ")
            if not text:
                continue
            if child.tag == "dt" and lines and lines[-1].startswith(": "):
                lines.append("")  # a blank line before the next term
            lines.append(f": {text}" if child.tag == "dd" else text)
        return ["\n".join(lines)] if lines else []


def _preformatted(node):
    """A <div> kept as written in a monospace font: code copied from an editor such as VS Code."""
    css = node.css()
    return node.tag == "div" and css.get("white-space", "").startswith("pre") and bool(_MONO.search(css.get("font-family", "")))


def _image(node):
    src = node.attrs.get("src", "").strip()
    if not src or src.startswith("data:"):
        return ""  # inline data would put kilobytes of base64 in the text
    alt = _SPACES.sub(" ", node.attrs.get("alt", "")).strip()
    return f"![{mdedit.escape_label(alt)}]({_destination(src, node.attrs.get('title', ''))})"


def _paragraphs(text):
    """Inline Markdown to paragraphs: a line break becomes a hard break (backslash), two in a row a new paragraph."""
    groups, lines = [], []
    for line in text.replace("\xa0", " ").split("\n"):
        line = re.sub(" {2,}", " ", line).strip()
        if line:
            lines.append(_escape_start(line))
        elif lines:
            groups.append(lines)
            lines = []
    if lines:
        groups.append(lines)
    return ["\\\n".join(group) for group in groups]


def _hang(marker, body):
    lines = body.split("\n")
    pad = " " * len(marker)
    return "\n".join([(marker + lines[0]).rstrip()] + [pad + line if line else "" for line in lines[1:]])


def _raw_text(node, out):
    """The text of a code block as written: line breaks from <br> and from block children (a line per <div>)."""
    for child in node.children:
        if isinstance(child, str):
            out.append(child)
        elif child.tag == "br":
            out.append("\n")
        elif child.tag in _BLOCK:
            if out and not out[-1].endswith("\n"):
                out.append("\n")
            _raw_text(child, out)
            if out and not out[-1].endswith("\n"):
                out.append("\n")
        else:
            _raw_text(child, out)
    return out


def _code_block(node):
    text = "".join(_raw_text(node, [])).replace("\xa0", " ").replace("\r\n", "\n")
    if text.startswith("\n"):
        text = text[1:]  # browsers ignore a line break right after <pre>
    text = text.rstrip("\n")
    if not text.strip():
        return []
    classes = " ".join(n.attrs.get("class", "") for n in [node, *[c for c in node.children if not isinstance(c, str)]])
    match = re.search(r"(?:language|lang|highlight-source)-([\w+#.-]+)", classes)
    lang = match.group(1) if match else ""
    longest = max((len(run) for run in re.findall(r"^\s*(`{3,})", text, re.M)), default=2)
    fence = "`" * (longest + 1)
    return [f"{fence}{lang}\n{text}\n{fence}"]


def join(blocks):
    """Blocks separated by blank lines; Word list paragraphs stay together as one list."""
    out, previous = [], None
    for block in blocks:
        if not block:
            continue
        if previous is not None:
            out.append("\n" if isinstance(block, _Item) and isinstance(previous, _Item) else "\n\n")
        out.append(block)
        previous = block
    return "".join(out)


def convert(html):
    """Markdown for the HTML: headings, paragraphs, emphasis, links, images, lists, quotes, code, tables."""
    return _markdown(_parse(html))


def _markdown(root):
    return join(_Converter().blocks(root.children)).strip("\n")


def for_paste(html, has_text):
    """Markdown to paste for the clipboard's HTML, or "" when its plain text (has_text) says as much."""
    root = _parse(html)
    if has_text and not _has_formatting(root):
        return ""
    return _markdown(root)


def has_formatting(html):
    """Whether Markdown made from the HTML says more than its plain text: formatting, links, lists,
    tables, code, or at least two paragraphs. Plain spans and line breaks are not worth converting."""
    return _has_formatting(_parse(html))


def _has_formatting(root):
    paragraphs = 0
    stack = [root]
    while stack:
        node = stack.pop()
        for child in node.children:
            if isinstance(child, str):
                continue
            if child.tag in _RICH_TAGS - {"a"} or (child.tag == "a" and child.attrs.get("href")):
                return True
            if child.tag == "p" and "mso-list" in child.css():
                return True
            if _styles(child) or _preformatted(child):
                return True
            if child.tag == "p":
                paragraphs += 1
                if paragraphs > 1:
                    return True
            stack.append(child)
    return False
