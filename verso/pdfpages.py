"""Page numbers in an exported PDF. WebKit prints web pages without them and cannot add any, so they are
appended to its file the way PDF editors save changes: the new objects follow the old file, which stays as it is."""

import re

BASELINE = 28  # points above the bottom edge
SIZE = 9


class Unsupported(ValueError):
    """The file is not built the way WebKit's are; it is left alone."""


def _offsets(data):
    """{object number: position} from the classic table of a file with a single revision, and its trailer."""
    found = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", data)
    if not found:
        raise Unsupported("no startxref")
    start = int(found[1])
    if data[start:start + 4] != b"xref":
        raise Unsupported("compressed cross-reference")
    trailer_at = data.find(b"trailer", start)
    trailer = data[trailer_at + 7:found.start()]
    if trailer_at < 0 or b"/Prev" in trailer or b"/Encrypt" in trailer:
        raise Unsupported("trailer")
    offsets, tokens = {}, data[start + 4:trailer_at].split()
    at = 0
    while at + 1 < len(tokens):
        first, count = int(tokens[at]), int(tokens[at + 1])
        at += 2
        for number in range(first, first + count):
            if tokens[at + 2] == b"n":
                offsets[number] = int(tokens[at])
            at += 3
    return offsets, trailer, start


def _dictionary(data, offsets, number):
    """The text between "N 0 obj" and "endobj" of an object that is a plain dictionary."""
    at = offsets.get(number)
    match = re.compile(rb"\s*%d 0 obj\b(.*?)\bendobj" % number, re.S).match(data, at) if at is not None else None
    if match is None or b"stream" in match[1]:
        raise Unsupported(f"object {number}")
    return match[1].strip()


def _pages(data, offsets, number, depth=0):
    """The page objects under a node of the page tree, in reading order."""
    body = _dictionary(data, offsets, number)
    if re.search(rb"/Type\s*/Page\b(?!s)", body):
        return [(number, body)]
    kids = re.search(rb"/Kids\s*\[([^\]]*)\]", body)
    if kids is None or depth > 20:
        raise Unsupported("page tree")
    return [page for kid in re.findall(rb"(\d+)\s+0\s+R", kids[1]) for page in _pages(data, offsets, int(kid), depth + 1)]


def _width(text):
    """Of digits, spaces and slashes in Helvetica."""
    return sum(0.278 if c in " /" else 0.556 for c in text) * SIZE


def number_pages(data):
    """The PDF with "2 / 7" at the bottom of every page; Unsupported when it is not as expected."""
    offsets, trailer, start = _offsets(data)
    root = re.search(rb"/Root\s+(\d+)\s+0\s+R", trailer)
    size = re.search(rb"/Size\s+(\d+)", trailer)
    if not root or not size:
        raise Unsupported("trailer")
    tree = re.search(rb"/Pages\s+(\d+)\s+0\s+R", _dictionary(data, offsets, int(root[1])))
    if not tree:
        raise Unsupported("catalog")
    pages = _pages(data, offsets, int(tree[1]))
    following = int(size[1])
    font, opening = following, following + 1
    new = {
        font: b"<</Type /Font /Subtype /Type1 /BaseFont /Helvetica>>",
        opening: b"<</Length 2>>\nstream\nq\n\nendstream",
    }
    for index, (number, body) in enumerate(pages, 1):
        box = re.search(rb"/MediaBox\s*\[\s*([\d.-]+)\s+([\d.-]+)\s+([\d.-]+)\s+([\d.-]+)\s*\]", body)
        contents = re.search(rb"/Contents\s+(\d+\s+0\s+R)", body)
        if not box or not contents or len(re.findall(rb"/Font\s*<<", body)) > 1 or not re.search(rb"/Resources\s*<<", body):
            raise Unsupported(f"page {index}")
        left, bottom, right, _top = (float(v) for v in box.groups())
        text = f"{index} / {len(pages)}"
        x = (left + right - _width(text)) / 2
        stream = f"Q q 0.4 g BT /VersoPage {SIZE} Tf {x:.2f} {bottom + BASELINE:.2f} Td ({text}) Tj ET Q".encode()
        added = opening + index
        new[added] = b"<</Length %d>>\nstream\n%s\nendstream" % (len(stream), stream)
        body = body.replace(contents[0], b"/Contents [%d 0 R %s %d 0 R]" % (opening, contents[1], added), 1)
        named = b"/VersoPage %d 0 R" % font
        if re.search(rb"/Font\s*<<", body):
            body = re.sub(rb"/Font\s*<<", lambda m: m[0] + named + b" ", body, count=1)
        elif re.search(rb"/Font\b", body):
            raise Unsupported(f"fonts of page {index}")
        else:
            body = re.sub(rb"/Resources\s*<<", lambda m: m[0] + b"/Font <<" + named + b">> ", body, count=1)
        new[number] = body
    out, places = bytearray(data if data.endswith(b"\n") else data + b"\n"), {}
    for number, body in sorted(new.items()):
        places[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = len(out)
    out += b"xref\n"
    for number, place in sorted(places.items()):
        out += b"%d 1\n%010d 00000 n \n" % (number, place)
    trailer = re.sub(rb"/Size\s+\d+", b"/Size %d" % (following + len(pages) + 2), trailer.strip(), count=1)
    trailer = trailer[:trailer.rindex(b">>")] + b"\n/Prev %d>>" % start
    out += b"trailer\n%s\nstartxref\n%d\n%%%%EOF\n" % (trailer, table)
    return bytes(out)
