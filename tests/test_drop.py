from verso.mdedit import destination, file_link, is_image_name, is_inside, relative_path, unique_name


def test_image_names():
    assert is_image_name("Photo.JPG") and is_image_name("a.webp") and is_image_name("diagram.svg")
    assert not is_image_name("notes.md") and not is_image_name("png")


def test_relative_paths():
    assert relative_path("/home/u/notes/images/a.png", "/home/u/notes") == "images/a.png"
    assert relative_path("/home/u/report.pdf", "/home/u/notes") == "../report.pdf"
    assert relative_path("/tmp/x.png", "/home/u/notes") == "../../../tmp/x.png"
    assert is_inside("/home/u/notes/a/b.png", "/home/u/notes")
    assert not is_inside("/home/u/b.png", "/home/u/notes")
    assert not is_inside("/home/u/notes2/b.png", "/home/u/notes")
    assert not is_inside("/home/u", "/home/u/notes")


def test_links_for_dropped_files():
    assert file_link("a.png", "images/a.png") == "![a](images/a.png)"
    assert file_link("my photo.jpg", "../my photo.jpg") == "![my photo](<../my photo.jpg>)"
    assert file_link("report (1).pdf", "report (1).pdf") == "[report (1).pdf](<report (1).pdf>)"
    assert file_link("[x].txt", "[x].txt") == "[\\[x\\].txt]([x].txt)"
    assert file_link("noext", "file:///tmp/noext") == "[noext](file:///tmp/noext)"


def test_destination():
    assert destination("https://x.org/a") == "https://x.org/a"
    assert destination("a b.png") == "<a b.png>"
    assert destination("a<b>.png") == "<a%3Cb%3E.png>"
    assert destination("a\nb") == "a%20b"
    assert destination("") == "<>"


def test_unique_names():
    taken = {"a.png", "a-2.png", "README"}
    assert unique_name("b.png", taken.__contains__) == "b.png"
    assert unique_name("a.png", taken.__contains__) == "a-3.png"
    assert unique_name("README", taken.__contains__) == "README-2"
    assert unique_name(".hidden", {".hidden"}.__contains__) == ".hidden-2"
