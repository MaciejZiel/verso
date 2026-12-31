import os

import pytest
from gi.repository import GLib

from verso import defaultapp

VERSO = defaultapp.DESKTOP_ID


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "config" / "mimeapps.list"
    monkeypatch.setattr(defaultapp, "config_path", lambda: str(path))
    return path


def test_the_first_choice_creates_the_file(config):
    defaultapp.set_default({"markdown": True})
    assert config.read_text().splitlines()[:3] == ["[Default Applications]", f"text/markdown={VERSO};", f"text/x-markdown={VERSO};"]
    assert defaultapp.is_default("markdown")
    assert not defaultapp.is_default("json")


def test_turning_it_off_brings_back_the_earlier_program(config):
    config.parent.mkdir()
    before = "# mine\n[Added Associations]\nimage/png=gimp.desktop;\n\n[Default Applications]\napplication/json=code.desktop\nx-scheme-handler/http=firefox.desktop\n"
    config.write_text(before)
    defaultapp.set_default({"json": True})
    assert f"application/json={VERSO};code.desktop;" in config.read_text()
    defaultapp.set_default({"json": False})
    assert config.read_text() == before.replace("code.desktop", "code.desktop;")


def test_turning_it_off_without_an_earlier_program_leaves_no_trace(config):
    defaultapp.set_default({"text": True})
    defaultapp.set_default({"text": False})
    assert "text/plain" not in config.read_text()


def test_a_damaged_file_is_left_alone(config):
    config.parent.mkdir()
    config.write_text("this is not a key file\n")
    with pytest.raises(GLib.Error):
        defaultapp.set_default({"json": True})
    assert config.read_text() == "this is not a key file\n"
    assert not defaultapp.is_default("json")


def test_a_linked_file_stays_a_link(tmp_path, monkeypatch):
    real = tmp_path / "dotfiles" / "mimeapps.list"
    real.parent.mkdir()
    real.write_text("[Default Applications]\n")
    (tmp_path / "mimeapps.list").symlink_to(real)
    monkeypatch.setattr(GLib, "get_user_config_dir", lambda: str(tmp_path))
    defaultapp.set_default({"json": True})
    assert (tmp_path / "mimeapps.list").is_symlink()
    assert VERSO in real.read_text()


def test_every_type_is_in_the_desktop_file():
    path = os.path.join(os.path.dirname(__file__), "..", "data", "io.github.maciejziel.Verso.desktop.in.in")
    with open(path) as file:
        types = next(line for line in file if line.startswith("MimeType=")).strip().removeprefix("MimeType=").split(";")
    assert {mime for kind in defaultapp.KINDS for mime in kind[3]} <= set(types)
