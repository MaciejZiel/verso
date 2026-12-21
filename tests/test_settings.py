from verso import settings


def test_default_mode_key_per_kind():
    assert settings.default_mode_key("markdown") == "default-mode-markdown"
    assert settings.default_mode_key("html") == "default-mode-web"
    assert settings.default_mode_key("svg") == "default-mode-web"
    for kind in ("json", "jsonl", "yaml", "toml", "xml", "ini", "csv"):
        assert settings.default_mode_key(kind) == "default-mode-data"
