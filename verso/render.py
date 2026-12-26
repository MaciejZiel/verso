"""Pure functions without GTK: the preview kind of a file, and its text turned into preview data."""

import html as html_lib
from gettext import gettext as _
import json
import os
import re
import secrets
from functools import cache
from pathlib import Path

from gi.repository import GLib

from . import md

DATA_DIR = Path(__file__).parent / "data"

# File kind by extension (dot files such as .env are recognised by name in kind_of).
KINDS = {
    "markdown": {".md", ".markdown", ".mdown", ".mkd"},
    "json": {".json", ".jsonc", ".geojson", ".webmanifest"},
    "jsonl": {".jsonl", ".ndjson"},
    "ini": {".ini", ".cfg", ".env", ".desktop", ".service", ".timer", ".socket"},
    "yaml": {".yaml", ".yml"},
    "toml": {".toml"},
    "xml": {".xml", ".xsd", ".xsl", ".xslt", ".rss", ".atom", ".plist", ".csproj", ".ui"},
    "csv": {".csv", ".tsv", ".tab"},
    "html": {".html", ".htm", ".xhtml"},
    "svg": {".svg"},
}
TREE_KINDS = {"json", "jsonl", "yaml", "toml", "xml", "ini"}  # shown with the collapsible tree
DATA_KINDS = TREE_KINDS | {"csv"}  # no spell checking or word count
TABLE_ROW_LIMIT = 20_000  # the whole payload goes to the page on every edit; it draws only the rows in view
TABLE_CELL_LIMIT = 300_000  # wide tables show fewer rows



def readable(name):
    """A file name or path to show; bytes that are not UTF-8 (files from old archives) become replacement
    characters, because GTK takes no other text."""
    return os.fsencode(name).decode("utf-8", "replace")


def shorten_home(path, home=None):
    """/home/me/x → ~/x, as in GNOME window titles."""
    home = home or str(Path.home())
    if path == home or path.startswith(home + "/"):
        return "~" + path[len(home) :]
    return path


def kind_of(name):
    """Preview kind for a file name ('markdown', 'json', 'csv', …) or None when there is no preview."""
    base = Path(name or "").name.lower()
    if is_env_file(base) or base == ".editorconfig":  # dot files have no suffix
        return "ini"
    suffix = Path(base).suffix
    return next((kind for kind, suffixes in KINDS.items() if suffix in suffixes), None)


def is_env_file(name):
    """.env, .env.local, production.env: KEY=value lines rather than INI sections."""
    base = Path(name or "").name.lower()
    return base == ".env" or base.startswith(".env.") or base.endswith(".env")


def json_allows_comments(name):
    """JSON dialects that allow comments and trailing commas (JSONC). Plain .json files stay strict:
    npm, browsers and most tools reject comments there."""
    base = Path(name or "").name.lower()
    return (base.endswith(".jsonc") or base in ("devcontainer.json", ".devcontainer.json")
            or (base.endswith(".json") and base.startswith(("tsconfig", "jsconfig"))))


def render_markdown(text, base_dir=None):
    """Returns (html, toc, features); see md.render."""
    return md.render(text, base_dir)


def _json_error(error, line=None):
    return _("Line {line}, column {column}: {message}").format(line=line or error.lineno, column=error.colno, message=error.msg)


def _too_deep():
    return _("The data is nested too deeply.")


class JsonNumber:
    """A JSON number as written in the file: 1.10, 1e400 and 12345678901234567890123 stay exactly
    that, where float would round them (or turn 1e400 into Infinity, which is not JSON)."""

    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text

    def __eq__(self, other):
        return isinstance(other, JsonNumber) and other.text == self.text

    def __hash__(self):
        return hash(self.text)

    def __repr__(self):
        return f"JsonNumber({self.text!r})"


class _NotJson(ValueError):
    """NaN or Infinity: Python's json reads them, but they are not JSON."""


class DuplicateKey(ValueError):
    def __init__(self, key):
        super().__init__(key)
        self.key = key


_JSON_CONSTANT = re.compile(r'"(?:\\.|[^"\\])*"|(-?(?:NaN|Infinity))')


def _reject_constant(name):
    raise _NotJson(name)


def _unique_object(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise DuplicateKey(key)
        data[key] = value
    return data


def _loads(text, literal_numbers=False, unique_keys=False):
    """json.loads that refuses NaN and Infinity, with an error at their place in the text."""
    number = JsonNumber if literal_numbers else None
    try:
        return json.loads(text, parse_constant=_reject_constant, parse_float=number, parse_int=number,
                          object_pairs_hook=_unique_object if unique_keys else None)
    except _NotJson:
        # The text parsed up to the constant, so its first appearance outside strings is the culprit.
        position = next((m.start(1) for m in _JSON_CONSTANT.finditer(text) if m.group(1)), 0)
        raise json.JSONDecodeError(_("NaN and Infinity are not valid JSON"), text, position) from None


def parse_json(text, allow_comments=False, literal_numbers=False, unique_keys=False):
    """(data, None) or (None, an error message with the line number). With allow_comments, also JSON with
    comments and trailing commas (tsconfig.json, VS Code settings, .jsonc). literal_numbers keeps
    numbers as JsonNumber; unique_keys raises DuplicateKey instead of keeping the last value."""
    options = {"literal_numbers": literal_numbers, "unique_keys": unique_keys}
    try:
        try:
            return _loads(text, **options), None
        except json.JSONDecodeError as error:
            if allow_comments:
                try:
                    return _loads(strip_jsonc(text), **options), None
                except json.JSONDecodeError as relaxed:
                    if relaxed.lineno != error.lineno or relaxed.colno != error.colno:
                        return None, _json_error(relaxed)  # the comments were fine; this is the real problem
            return None, _json_error(error)
    except RecursionError:
        return None, _too_deep()


def strip_jsonc(text):
    """Blanks out // and /* */ comments and trailing commas, outside strings. Everything else keeps
    its place, so error positions still point at the original text."""
    out = list(text)
    i, n = 0, len(text)
    in_string = False
    last_comma = None  # index of a comma not yet followed by anything but space and comments
    previous = ""  # the last character outside comments and space, before the current one
    while i < n:
        char = text[i]
        if in_string:
            if char == "\\":
                i += 2
                continue
            if char == '"':
                in_string = False
        elif char == '"':
            in_string, last_comma = True, None
        elif char == "/" and text.startswith("//", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
            continue
        elif char == "/" and text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out[i:end] = [c if c == "\n" else " " for c in text[i:end]]
            i = end
            continue
        elif char == ",":
            # A comma right after [ { or another comma has no value before it: an error to keep.
            last_comma = i if previous not in ("[", "{", ",", "") else None
        elif char in "}]":
            if last_comma is not None:
                out[last_comma] = " "
            last_comma = None
        elif not char.isspace():
            last_comma = None
        if not in_string and not char.isspace() or char == '"':
            previous = char
        i += 1
    return "".join(out)


JSONL_LIMIT = 5000


def jsonl_payload(text):
    """JSON Lines: one JSON value per line, shown as a list; very long files show their start."""
    # Only \n separates records: JSON strings may hold U+2028 and other characters splitlines() breaks on.
    lines = [(number, line.rstrip("\r")) for number, line in enumerate(text.split("\n"), 1) if line.strip()]
    records = []
    for number, line in lines[:JSONL_LIMIT]:
        try:
            records.append(_loads(line, literal_numbers=True))
        except RecursionError:
            return {"kind": "tree", "format": "jsonl", "error": _("Line {line}: {text}").format(
                line=number, text=_too_deep())}
        except json.JSONDecodeError as error:
            message = _json_error(error, line=number)
            return {"kind": "tree", "format": "jsonl", "error": _("Invalid {format}. {error}").format(format="JSON Lines", error=message)}
    payload = {"kind": "tree", "format": "jsonl", "tree": to_tree(records)}
    if len(lines) > JSONL_LIMIT:
        payload["note"] = _("Showing the first {shown} of {total} rows").format(shown=JSONL_LIMIT, total=len(lines))
    return payload


_INI_PAIR = re.compile(r"^([^=:]+?)\s*[=:]\s*(.*)$")


def _add(mapping, key, value):
    # Repeated keys are normal in systemd units (Environment=, After=…): keep every value.
    if key not in mapping:
        mapping[key] = value
    elif isinstance(mapping[key], list):
        mapping[key].append(value)
    else:
        mapping[key] = [mapping[key], value]


def parse_ini(text, name=""):
    """INI files: [section] headers, key = value or key: value, # and ; comments, keys before the
    first section, repeated keys as lists. .env files go to parse_env."""
    if is_env_file(name):
        return parse_env(text), None
    data, section = {}, None
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            title = line[1:-1].strip()
            if title in data and not isinstance(data[title], dict):
                return None, _("Line {line}: the section [{name}] has the name of a key above it.").format(line=number, name=title)
            section = data.setdefault(title, {})
            continue
        pair = _INI_PAIR.match(line)
        if pair is None:
            return None, _("Line {line}: {text}").format(line=number, text=line)
        _add(data if section is None else section, pair[1].strip(), pair[2].strip())
    return data, None


def parse_env(text):
    """KEY=value lines, optionally with "export", quotes and # comments after the value."""
    values = {}
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _sep, value = line.partition("=")
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if value[:1] in ("'", '"'):
            closing = value.find(value[0], 1)
            value = value[1:closing] if closing > 0 else value[1:]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


def format_json(text, indent=2):
    """(Pretty-printed JSON, None) or (None, an error message). Numbers stay as written, and
    duplicate keys are an error: formatting must not change the data."""
    try:
        data, error = parse_json(text, literal_numbers=True, unique_keys=True)
    except DuplicateKey as duplicate:
        return None, _("The key {key} appears twice in one object; formatting would keep only the last value.").format(
            key=json.dumps(duplicate.key, ensure_ascii=False))
    if error:
        return None, _("Invalid JSON. {error}").format(error=error)
    try:
        return _dump_json(data, " " * indent, "") + "\n", None
    except RecursionError:
        return None, _too_deep()


def _dump_json(value, step, indent):
    """json.dumps(indent=…, ensure_ascii=False) that writes JsonNumber as it was written."""
    if isinstance(value, JsonNumber):
        return value.text
    inner = indent + step
    if isinstance(value, dict):
        if not value:
            return "{}"
        items = (f"{inner}{json.dumps(key, ensure_ascii=False)}: {_dump_json(child, step, inner)}" for key, child in value.items())
        return "{\n" + ",\n".join(items) + f"\n{indent}}}"
    if isinstance(value, list):
        if not value:
            return "[]"
        return "[\n" + ",\n".join(inner + _dump_json(child, step, inner) for child in value) + f"\n{indent}]"
    return json.dumps(value, ensure_ascii=False)


def to_tree(value):
    """Data for the JS tree that keeps key order (JS objects put numeric-looking keys first).
    Numbers a JS double would change (12345678901234567890123, 1.10) go as their text: {"n": "1.10"}."""
    if isinstance(value, JsonNumber):
        return {"n": value.text}
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > 2**53:
        return {"n": str(value)}
    if isinstance(value, dict):
        return {"o": [[key, to_tree(child)] for key, child in value.items()]}
    if isinstance(value, list):
        return {"a": [to_tree(child) for child in value]}
    return {"v": value}


# A key (a string and its colon), an opening bracket, a closing bracket or another value; commas
# and colons never match on their own.
_JSON_TOKEN = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"(\s*:)?|([{\[])|([}\]])|[^\s{}\[\]:,"]+')


def source_line(kind, text, name, path):
    """0-based source line of a tree node, or None. path: child positions from the root as in the
    tree payload (for XML: element positions among element children). For a member of a mapping
    it is the line of its key."""
    if not isinstance(path, list) or len(path) > 1000 or not all(type(i) is int and i >= 0 for i in path):
        return None
    try:
        if kind == "json":
            if json_allows_comments(name) and "/" in text:
                text = strip_jsonc(text)  # comments may hold brackets and quotes
            return json_line(text, path)
        if kind == "jsonl":
            lines = [number for number, line in enumerate(text.split("\n")) if line.strip()]
            return lines[path[0]] if path and path[0] < len(lines) else None
        if kind == "yaml":
            return yaml_line(text, path)
        if kind == "xml":
            return xml_line(text, path)
    except Exception:  # noqa: BLE001 — the text changed into something unparsable: no jump
        return None
    return None


def json_line(text, path):
    """Line of the value at path in JSON (see source_line). Like the parsed data, a repeated key keeps
    the place of its first appearance and the value (and line) of its last."""
    root = None
    stack = []  # open containers: [children (dict or list), key, key line]
    line = position = 0

    def add(entry):
        if not stack:
            return entry
        frame = stack[-1]
        if isinstance(frame[0], list):
            frame[0].append(entry)
        elif frame[1] is not None:
            frame[0][frame[1]] = (frame[2], entry[1])  # a member is found at the line of its key
            frame[1] = None
        return root

    for match in _JSON_TOKEN.finditer(text):
        start = match.start()
        line += text.count("\n", position, start)
        position = start
        group = match.lastindex
        if group == 3:
            if stack:
                stack.pop()
        elif group == 1 and stack and isinstance(stack[-1][0], dict):
            raw = match.group(0)[:match.start(1) - start]
            try:
                stack[-1][1] = json.loads(raw)
            except ValueError:
                stack[-1][1] = raw
            stack[-1][2] = line
        elif group == 2:
            children = {} if text[start] == "{" else []
            root = add((line, children))
            stack.append([children, None, 0])
        else:
            root = add((line, None))
    node = root
    for index in path:
        children = None if node is None else node[1]
        if children is None:
            return None
        values = list(children.values()) if isinstance(children, dict) else children
        if index >= len(values):
            return None
        node = values[index]
    return None if node is None else node[0]


def yaml_line(text, path):
    """Line of the node at path in YAML (several documents are a list of documents). Follows the
    loaded data, so merge keys (<<) and repeated keys land where the preview shows them."""
    import yaml

    lines = {}  # id of a loaded dict or list -> {key: line} or [line, ...]
    keep = []  # the loaded containers stay alive, so their ids stay unique

    class Loader(yaml.SafeLoader):
        pass

    def mapping(loader, node):
        data = {}
        yield data
        data.update(loader.construct_mapping(node))  # flattens merge keys into node.value
        where = {}
        for key_node, _value in node.value:
            key = loader.construct_object(key_node)
            where[key] = key_node.start_mark.line
        lines[id(data)] = where
        keep.append(data)

    def sequence(loader, node):
        data = []
        yield data
        data.extend(loader.construct_sequence(node))
        lines[id(data)] = [child.start_mark.line for child in node.value]
        keep.append(data)

    Loader.add_constructor("tag:yaml.org,2002:map", mapping)
    Loader.add_constructor("tag:yaml.org,2002:seq", sequence)
    loader = Loader(text)
    documents, starts = [], []
    try:
        while loader.check_node():
            node = loader.get_node()
            starts.append(node.start_mark.line)
            documents.append(loader.construct_document(node))
    finally:
        loader.dispose()
    if not documents:
        return None
    if len(documents) == 1:
        value, line = documents[0], starts[0]
    else:
        value, line = documents, starts[0]
        lines[id(documents)] = starts
    for index in path:
        where = lines.get(id(value))
        if isinstance(value, dict) and isinstance(where, dict):
            keys = list(dict.fromkeys(str(key) for key in value))  # the preview's keys are text
            if index >= len(keys):
                return None
            key = [key for key in value if str(key) == keys[index]][-1]
            value, line = value[key], where.get(key)
        elif isinstance(value, list) and isinstance(where, list) and index < len(value):
            value, line = value[index], where[index]
        else:
            return None
    return line


class _Found(Exception):
    pass


def xml_line(text, path):
    """Line of the element at path (positions among element children, from the document)."""
    from xml.parsers import expat

    parser = expat.ParserCreate()
    counts = [0]  # children seen in each open element; the first entry is the document
    on_path = [0]

    def start(_name, _attributes):
        depth = len(counts) - 1
        here = on_path[0] == depth and depth < len(path) and path[depth] == counts[-1]
        counts[-1] += 1
        if here and depth == len(path) - 1:
            raise _Found(parser.CurrentLineNumber - 1)
        counts.append(0)
        on_path[0] += here

    def end(_name):
        counts.pop()
        if on_path[0] > len(counts) - 1:
            raise _Found(None)  # an element on the path closed without the child

    parser.StartElementHandler, parser.EndElementHandler = start, end
    try:
        parser.Parse(text, True)
    except _Found as found:
        return found.args[0]
    return None


def preview_strings():
    """Translated strings for preview.js."""
    return {
        "contents": _("Contents"),
        "searchJson": _("Search keys and values…"),
        "expandAll": _("Expand All"),
        "collapseAll": _("Collapse All"),
        "raw": _("Raw"),
        # Translators: count of search results in the JSON preview, e.g. "Matches: 3".
        "matches": _("Matches: {count}"),
        "noPreview": _("No preview for this file type."),
        "searchTable": _("Filter rows…"),
        # Translators: e.g. "Rows: 120"
        "rows": _("Rows: {count}"),
        # Translators: the table preview shows only the start of very long files.
        "truncated": _("Showing the first {shown} of {total} rows"),
        "emptyTable": _("The file has no rows."),
        "copyPath": _("Copy Path"),
        "copyValue": _("Copy Value"),
        "copied": _("Copied"),
        # Translators: tooltip of the search box above a JSON/YAML/XML tree.
        "pathHint": _("Text to find, or a path such as $.items[*].name to show only the matching nodes"),
        "badPath": _("Invalid path"),
        "copyColumn": _("Copy Column"),
        "copyMarkdown": _("Copy as Markdown Table"),
        # Translators: statistics of a numeric column below the table preview.
        "statCount": _("Count"),
        "statSum": _("Sum"),
        "statMin": _("Min"),
        "statMax": _("Max"),
        "statMean": _("Mean"),
        "copyLink": _("Copy Link to Section"),
    }


PLAIN_NODE_LIMIT = 200_000


class TooLarge(ValueError):
    pass


def _plain(value, _stack=None, _budget=None):
    """YAML/TOML values that JSON cannot carry (dates, sets, bytes…) become text.

    YAML aliases can point back at their parents (a: &x [*x]) or multiply into billions of nodes,
    so cycles are cut and the total number of nodes is capped."""
    stack = set() if _stack is None else _stack
    budget = [PLAIN_NODE_LIMIT] if _budget is None else _budget
    budget[0] -= 1
    if budget[0] < 0:
        raise TooLarge(_("The document is too large or has too many repeated aliases to preview."))
    if isinstance(value, (dict, list, tuple)):
        if id(value) in stack:
            return "*recursive*"
        stack.add(id(value))
        try:
            if isinstance(value, dict):
                return {str(key): _plain(child, stack, budget) for key, child in value.items()}
            return [_plain(child, stack, budget) for child in value]
        finally:
            stack.discard(id(value))
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _yaml_documents(yaml, text):
    """libyaml's loader when PyYAML has it: the same data, about seven times faster on big files.
    Its error messages are vaguer, so an invalid file is read again by the Python loader for the message."""
    fast = getattr(yaml, "CSafeLoader", None)
    if fast is not None:
        try:
            return list(yaml.load_all(text, Loader=fast))
        except yaml.YAMLError:
            pass
    return list(yaml.safe_load_all(text))


def parse_yaml(text):
    import yaml

    try:
        documents = _yaml_documents(yaml, text)
        data = _plain(documents[0] if len(documents) == 1 else documents)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = _("Line {line}, column {column}: ").format(line=mark.line + 1, column=mark.column + 1) if mark else ""
        return None, where + str(getattr(error, "problem", None) or error)
    except TooLarge as error:
        return None, str(error)
    except RecursionError:
        return None, _too_deep()
    except ValueError as error:  # a value the YAML resolver accepts but Python cannot hold: a: 2023-02-30
        return None, str(error)
    return data, None


def parse_toml(text):
    import tomllib

    try:
        return _plain(tomllib.loads(text)), None
    except (tomllib.TOMLDecodeError, ValueError) as error:  # ValueError: an integer of over 4300 digits
        return None, str(error)
    except RecursionError:
        return None, _too_deep()


def xml_tree(text):
    """XML as tree nodes: attributes as "@name", text as "#text", children by tag (repeats allowed)."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        line, column = error.position
        return None, _("Line {line}, column {column}: {message}").format(line=line, column=column + 1, message=str(error).split(":")[0])

    def node(element):
        pairs = [[f"@{name}", {"v": value}] for name, value in element.attrib.items()]
        text_value = (element.text or "").strip()
        children = list(element)
        if text_value and not children and not pairs:
            return {"v": text_value}
        if text_value:
            pairs.append(["#text", {"v": text_value}])
        pairs.extend([child.tag, node(child)] for child in children)
        return {"o": pairs}

    try:
        return {"o": [[root.tag, node(root)]]}, None
    except RecursionError:
        return None, _too_deep()


def table_payload(text, name=""):
    """CSV/TSV as header + rows; the delimiter is sniffed unless the extension says tab."""
    import csv
    import io

    sample = text[:20000]
    if Path(name).suffix.lower() in (".tsv", ".tab"):
        dialect = csv.excel_tab
    else:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
    try:
        rows = list(csv.reader(io.StringIO(text), dialect))
    except csv.Error as error:
        return {"kind": "table", "header": [], "rows": [], "total": 0, "error": _("Could not read the table: {error}").format(error=error)}
    rows = [row for row in rows if row]
    if not rows:
        return {"kind": "table", "header": [], "rows": [], "total": 0}
    header, body = rows[0], rows[1:]
    return {
        "kind": "table",
        "header": header,
        "rows": body[:min(TABLE_ROW_LIMIT, max(1000, TABLE_CELL_LIMIT // len(header)))],
        "total": len(body),
        "delimiter": {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}.get(dialect.delimiter, dialect.delimiter),
    }


def _parse_json_preview(text, name):
    if json_allows_comments(name):
        return parse_json(text, allow_comments=True, literal_numbers=True)
    data, error = parse_json(text, literal_numbers=True)
    if error and len(text) < 200_000 and parse_json(text, allow_comments=True, literal_numbers=True)[1] is None:
        # Valid JSONC: say why it is still an error here.
        error += " " + _("Comments and trailing commas are allowed only in .jsonc files.")
    return data, error


def preview_payload(kind, text, name="", base_dir=None):
    """Data for the preview page (preview.js). Never raises: a parser failure becomes an error
    payload, so the preview, printing and export always get an answer. base_dir: the file's folder."""
    try:
        return _preview_payload(kind, text, name, base_dir)
    except RecursionError:
        message = _too_deep()
    except Exception as error:  # noqa: BLE001 — the safety net for a parser bug we have not met yet
        detail = f"{type(error).__name__}: {error}"
        message = _("Could not make the preview: {error}").format(error=detail)
    if kind == "markdown":
        content = f'<div class="error">{html_lib.escape(message)}</div>'
        # No toc: the headings are unknown, so the outline sidebar keeps the last ones it had.
        return {"kind": "markdown", "html": content, "toc": None, "features": {}}
    if kind == "csv":
        return {"kind": "table", "header": [], "rows": [], "total": 0, "error": message}
    if kind in TREE_KINDS:
        return {"kind": "tree", "format": kind, "error": message}
    return {"kind": "none"}


def _preview_payload(kind, text, name, base_dir=None):
    if kind == "markdown":
        html, toc, features = render_markdown(text, base_dir)
        return {"kind": "markdown", "html": html, "toc": toc, "features": features}
    if kind in TREE_KINDS:
        if kind == "jsonl":
            return jsonl_payload(text)
        if kind == "xml":
            tree, error = xml_tree(text)
        else:
            parsers = {"json": lambda t: _parse_json_preview(t, name), "yaml": parse_yaml, "toml": parse_toml,
                       "ini": lambda t: parse_ini(t, name)}
            data, error = parsers[kind](text)
            tree = None if error else to_tree(data)
        label = {"json": "JSON", "yaml": "YAML", "toml": "TOML", "xml": "XML", "ini": "INI"}[kind]
        if error:
            return {"kind": "tree", "format": kind, "error": _("Invalid {format}. {error}").format(format=label, error=error)}
        return {"kind": "tree", "format": kind, "tree": tree}
    if kind == "csv":
        return table_payload(text, name)
    if kind == "svg":
        return {"kind": "image", "svg": text}
    return {"kind": "none"}


@cache
def _pygments_css():
    from pygments.formatters import HtmlFormatter

    light = HtmlFormatter(style="default").get_style_defs("html:not(.dark) .highlight")
    dark = HtmlFormatter(style="github-dark").get_style_defs("html.dark .highlight")
    return light + "\n" + dark


@cache
def _katex_css_inline():
    """KaTeX's style sheet with its fonts embedded, for exported pages that must work on their own."""
    import base64

    folder = DATA_DIR / "vendor" / "katex"
    css = (folder / "katex.min.css").read_text(encoding="utf-8")
    # Only the woff2 files are vendored; drop the woff/ttf fallbacks that point at nothing.
    css = re.sub(r',url\(fonts/[^)]+\.(?:woff|ttf)\) format\("[a-z]+"\)', "", css)

    def embed(match):
        data = base64.b64encode((folder / "fonts" / match.group(1)).read_bytes()).decode()
        return f"url(data:font/woff2;base64,{data})"

    return re.sub(r"url\(fonts/([^)]+\.woff2)\)", embed, css)


# A file meant to be read elsewhere, so unlike the preview it may show images from the web; otherwise as the
# preview's policy without its scripts: our inline styles and embedded fonts, no scripts, frames, forms or
# <base> from the document's raw HTML.
_EXPORT_CSP = ("default-src 'none'; img-src file: data: https: http:; media-src file: data: https: http:; "
               "style-src 'unsafe-inline'; font-src data:; base-uri 'none'; form-action 'none'")


_ANCHOR_TITLE = re.compile(r'(<a class="heading-anchor" href="[^"]*") title="[^"]*"')


def export_page(title, classes, content, toc, math=False, font=None):
    """A standalone HTML file of a rendered Markdown preview: our styles inline, math and diagrams as
    the preview rendered them (KaTeX fonts embedded when there is math), no scripts. font: CSS variables."""
    css = (DATA_DIR / "preview.css").read_text(encoding="utf-8")
    styles = f"{css}\n{_pygments_css()}" + (f"\n{_katex_css_inline()}" if math else "")
    kept = " ".join([*(c for c in classes.split() if c != "dark"), "exported"])  # light, with its own contents
    variables = "; ".join(f"{name}: {value}" for name, value in (font or {}).items())
    # The "#" before headings stays a link to the section, but nothing copies it there: no "Copy Link" tooltip.
    content = _ANCHOR_TITLE.sub(r"\1", content)
    return (
        f"<!doctype html>\n<html class=\"{html_lib.escape(kept)}\" style=\"{html_lib.escape(variables)}\"><head><meta charset=\"utf-8\">"
        # Raw HTML from the Markdown (<script>, onclick=…) stays in the content; this keeps it inert.
        # Math and diagrams are already rendered (HTML and SVG), so the page needs no scripts.
        f"<meta http-equiv=\"Content-Security-Policy\" content=\"{_EXPORT_CSP}\">"
        f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<meta name=\"generator\" content=\"Verso\"><title>{html_lib.escape(title)}</title>"
        f"<style>{styles}</style></head>\n<body><div id=\"root\"><div id=\"layout\">{content}{toc}</div></div></body></html>\n"
    )


# Applied by the WebView to every page it shows, as if sent in an HTTP header (WebKit's
# default-content-security-policy), so it also covers HTML files, which are shown as they are: local
# files and data: URLs only, never the network. Page scripts in HTML files are off anyway; the
# preview page narrows scripts further with its own nonce policy (build_page).
PREVIEW_BASELINE_CSP = (
    "default-src 'none'; img-src file: data:; media-src file: data:; style-src 'unsafe-inline' file:; "
    "font-src file: data:; script-src 'unsafe-inline' file:; base-uri 'none'; form-action 'none'"
)


def build_page():
    """The whole preview page for WebKit.load_html, with its style sheet and script inline."""
    nonce = secrets.token_urlsafe(16)
    css = (DATA_DIR / "preview.css").read_text(encoding="utf-8")
    js = (DATA_DIR / "preview.js").read_text(encoding="utf-8")
    # "</" would end the <script> element early.
    strings = json.dumps(preview_strings(), ensure_ascii=False).replace("</", "<\\/")
    # Scripts from the file (raw HTML in Markdown) never run: the CSP lets in only our nonce.
    # Vendored KaTeX/Mermaid are loaded on demand from file: URIs; content inserted with innerHTML
    # never runs scripts, so allowing file: scripts only lets our own loader in.
    csp = (
        "default-src 'none'; img-src file: data:; media-src file: data:; style-src 'unsafe-inline' file:; "
        f"font-src file: data:; script-src 'nonce-{nonce}' file:; base-uri 'none'; form-action 'none'"
    )
    # Not Path.as_uri(): it imports urllib.request, about 50 ms at the first preview.
    vendor = json.dumps(GLib.filename_to_uri(str(DATA_DIR / "vendor")) + "/")
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        f"<style>{css}\n{_pygments_css()}</style></head>"
        f"<body><div id='root'></div><script nonce='{nonce}'>window.VERSO_I18N = {strings};\nwindow.VERSO_VENDOR = {vendor};\n{js}</script></body></html>"
    )
