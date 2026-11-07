from verso.completion import link_target, link_text, path_suggestions


def test_link_target_in_links_and_images():
    assert link_target("See [notes](") == ""
    assert link_target("See [notes](docs/ch") == "docs/ch"
    assert link_target("![a cat](images/c") == "images/c"
    assert link_target("[a](one.md) and [b](tw") == "tw"


def test_link_target_outside_links():
    assert link_target("plain text") is None
    assert link_target("[a](one.md) done") is None
    assert link_target("call(x") is None
    assert link_target("[a](two words") is None


def test_link_target_skips_urls_anchors_and_absolute_paths():
    assert link_target("[a](https://gno") is None
    assert link_target("[a](mailto:x") is None
    assert link_target("[a](#head") is None
    assert link_target("[a](/etc/") is None
    assert link_target("[a](~/") is None


def test_suggestions_folders_first_and_prefix(tmp_path):
    (tmp_path / "images").mkdir()
    (tmp_path / "Intro.md").write_text("")
    (tmp_path / "index.md").write_text("")
    (tmp_path / "notes.md").write_text("")
    assert path_suggestions(tmp_path, "") == [("images", True), ("index.md", False), ("Intro.md", False), ("notes.md", False)]
    assert path_suggestions(tmp_path, "in") == [("index.md", False), ("Intro.md", False)]


def test_suggestions_in_subfolders_and_parent(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("")
    (tmp_path / "my pics").mkdir()
    (tmp_path / "my pics" / "cat.png").write_text("")
    assert path_suggestions(tmp_path, "docs/g") == [("guide.md", False)]
    assert path_suggestions(tmp_path / "docs", "../docs/") == [("guide.md", False)]
    assert path_suggestions(tmp_path, "my%20pics/") == [("cat.png", False)]


def test_suggestions_hide_dot_files_until_typed(tmp_path):
    (tmp_path / ".hidden").write_text("")
    (tmp_path / "shown").write_text("")
    assert path_suggestions(tmp_path, "") == [("shown", False)]
    assert path_suggestions(tmp_path, ".h") == [(".hidden", False)]


def test_suggestions_missing_folder_and_limit(tmp_path):
    assert path_suggestions(tmp_path, "nowhere/") == []
    for number in range(5):
        (tmp_path / f"f{number}").write_text("")
    assert len(path_suggestions(tmp_path, "f", limit=3)) == 3


def test_link_text_escapes():
    assert link_text("my pics", True) == "my%20pics/"
    assert link_text("a (1).png", False) == "a%20%281%29.png"
    assert link_text("zdjęcie 100%.png", False) == "zdjęcie%20100%25.png"
