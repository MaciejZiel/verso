import re

import pytest

from verso import pdfpages


def pdf(pages=3, fonts=True):
    """A small file built as Skia (WebKit's PDF writer) does."""
    objects = {1: b"<</Type /Catalog\n/Pages 2 0 R>>",
               2: b"<</Type /Pages\n/Count %d\n/Kids [%s]>>" % (pages, b" ".join(b"%d 0 R" % (3 + 2 * i) for i in range(pages)))}
    for i in range(pages):
        font = b"\n/Font <</F4 9 0 R>>" if fonts else b""
        objects[3 + 2 * i] = (b"<</Type /Page\n/Resources <</ProcSet [/PDF /Text]" + font +
                              b">>\n/MediaBox [0 0 595 842]\n/Contents %d 0 R\n/Parent 2 0 R>>" % (4 + 2 * i))
        objects[4 + 2 * i] = b"<</Length 6>>\nstream\n1 0 0 rg\nendstream"
    out, places = b"%PDF-1.4\n", []
    for number, body in sorted(objects.items()):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(places) + 1) + b"".join(b"%010d 00000 n \n" % p for p in places)
    return out + b"trailer\n<</Size %d\n/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(places) + 1, start)


@pytest.mark.parametrize("fonts", [True, False])
def test_numbers_are_appended_and_the_file_before_stays(fonts):
    old = pdf(fonts=fonts)
    new = pdfpages.number_pages(old)
    assert new.startswith(old)
    assert re.findall(rb"\((\d / 3)\) Tj", new) == [b"1 / 3", b"2 / 3", b"3 / 3"]
    assert new.count(b"/VersoPage ") == 6
    table = int(re.findall(rb"startxref\s+(\d+)", new)[-1])
    assert new[table:table + 4] == b"xref"
    for number, place in re.findall(rb"(\d+) 1\n(\d{10}) 00000 n", new[table:]):
        assert new[int(place):].startswith(number + b" 0 obj")
    for length, stream in re.findall(rb"<</Length (\d+)>>\nstream\n(.*?)\nendstream", new[len(old):], re.S):
        assert int(length) == len(stream) or stream == b"q\n"


@pytest.mark.parametrize("data", [
    b"", b"not a pdf", pdf().replace(b"xref\n0", b"xrex\n0"), pdf().replace(b"/Kids", b"/Kidz"),
    pdf().replace(b"/MediaBox", b"/MediaBax"), pdf().replace(b"/Root 1", b"/Root 7"),
])
def test_other_files_are_refused(data):
    with pytest.raises(pdfpages.Unsupported):
        pdfpages.number_pages(data)
