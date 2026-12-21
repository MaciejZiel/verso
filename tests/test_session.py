import json

import pytest


@pytest.fixture
def store(tmp_path, monkeypatch):
    from verso import session

    monkeypatch.setattr(session, "data_dir", lambda: tmp_path / "verso")
    return session


def test_draft_roundtrip(store):
    draft_id = store.new_draft_id()
    store.write_draft(draft_id, "Zażółć\njaźń")
    assert store.read_draft(draft_id) == "Zażółć\njaźń"
    store.delete_draft(draft_id)
    store.wait_for_writes()
    assert store.read_draft(draft_id) is None


def test_draft_id_cannot_escape_folder(store):
    assert store.read_draft("../../etc/passwd") is None
    with pytest.raises(ValueError):
        store.write_draft("../x", "nope")


def test_session_roundtrip_and_damaged_file(store):
    docs = [{"uri": "file:///a.md", "draft": None, "encoding": "UTF-8", "newline": "LF", "etag": "1:2"}]
    store.save_session(docs, 0)
    assert store.load_session() == {"documents": docs, "selected": 0}
    (store.data_dir() / "session.json").write_text("{not json")
    assert store.load_session() == {"documents": [], "selected": 0}


def test_prune_keeps_referenced(store):
    keep, drop = store.new_draft_id(), store.new_draft_id()
    store.write_draft(keep, "a")
    store.write_draft(drop, "b")
    store.prune_drafts({keep})
    assert store.read_draft(keep) == "a" and store.read_draft(drop) is None


def test_no_temp_files_left(store):
    store.save_session([], 0)
    leftovers = [p.name for p in store.data_dir().iterdir() if p.name.startswith(".")]
    assert leftovers == []


def test_async_write_then_delete_keeps_order(store):
    draft_id = store.new_draft_id()
    store.write_draft_async(draft_id, "x" * 100_000)
    store.delete_draft(draft_id)
    store.wait_for_writes()
    assert store.read_draft(draft_id) is None


@pytest.mark.parametrize("content", ["[]", "null", '{"documents": "x"}', '{"documents": [{"uri": 5}, 3, null]}', '{"documents": [], "selected": true}'])
def test_damaged_session_shapes(store, content):
    store.data_dir().mkdir(parents=True, exist_ok=True)
    (store.data_dir() / "session.json").write_text(content)
    assert store.load_session() == {"documents": [], "selected": 0}


def test_entry_fields_are_sanitized(store):
    store.data_dir().mkdir(parents=True, exist_ok=True)
    (store.data_dir() / "session.json").write_text('{"documents": [{"uri": "file:///a", "encoding": 7, "extra": 1}], "selected": 0}')
    assert store.load_session()["documents"] == [{"uri": "file:///a", "draft": None, "encoding": None, "newline": None, "etag": None}]


def test_word_goal_is_kept_only_when_valid(store):
    store.data_dir().mkdir(parents=True, exist_ok=True)
    entries = [{"uri": "file:///a", "goal": 1000}, {"uri": "file:///b", "goal": True}, {"uri": "file:///c", "goal": -5},
               {"uri": "file:///d", "goal": "9"}]
    (store.data_dir() / "session.json").write_text(json.dumps({"documents": entries, "selected": 0}))
    goals = [entry.get("goal") for entry in store.load_session()["documents"]]
    assert goals == [1000, None, None, None]


def test_spell_language_is_kept_only_when_valid(store):
    store.data_dir().mkdir(parents=True, exist_ok=True)
    entries = [{"uri": "file:///a", "spell": "pl_PL"}, {"uri": "file:///b", "spell": "en_GB-ise"}, {"uri": "file:///c", "spell": 5},
               {"uri": "file:///d", "spell": "../x y"}, {"uri": "file:///e", "spell": ""}, {"uri": "file:///f"}]
    (store.data_dir() / "session.json").write_text(json.dumps({"documents": entries, "selected": 0}))
    spells = [entry.get("spell") for entry in store.load_session()["documents"]]
    assert spells == ["pl_PL", "en_GB-ise", None, None, None, None]


def test_split_panes_roundtrip(store):
    docs = [{"uri": "file:///a.md", "draft": None, "encoding": "UTF-8", "newline": "LF", "etag": None},
            {"uri": "file:///b.md", "draft": None, "encoding": "UTF-8", "newline": "LF", "etag": None, "pane": 1}]
    store.save_session(docs, 1, 0)
    assert store.load_session() == {"documents": docs, "selected": 1, "other_selected": 0}
    store.save_session(docs[:1], 0)
    assert "other_selected" not in json.loads((store.data_dir() / "session.json").read_text())


@pytest.mark.parametrize("pane", [0, 2, True, "1", None, 1.0])
def test_only_pane_one_is_kept(store, pane):
    store.data_dir().mkdir(parents=True, exist_ok=True)
    entry = {"uri": "file:///a", "pane": pane}
    (store.data_dir() / "session.json").write_text(json.dumps({"documents": [entry], "selected": 0, "other_selected": -1}))
    data = store.load_session()
    assert "pane" not in data["documents"][0] and "other_selected" not in data


@pytest.mark.parametrize("panes, expected", [
    ([0, 1, 1], [0, 1, 1]),
    ([1, 1], [0, 0]),  # an empty first pane: no split view
    ([0, None, 1], [0, None, 1]),
    ([0, 1, None], [0, 1, None]),
    ([None, 1, 1], [None, 0, 0]),  # the only document of the first pane is gone
    ([], []),
])
def test_pane_layout(panes, expected):
    from verso import session

    assert session.pane_layout(panes) == expected


def test_selection_indexes_follow_dropped_entries(store):
    store.data_dir().mkdir(parents=True, exist_ok=True)
    entries = [{"uri": 5}, {"uri": "file:///x"}, None, {"uri": "file:///y", "pane": 1}]
    (store.data_dir() / "session.json").write_text(json.dumps({"documents": entries, "selected": 3, "other_selected": 1}))
    data = store.load_session()
    assert [e["uri"] for e in data["documents"]] == ["file:///x", "file:///y"]
    assert data["selected"] == 1 and data["other_selected"] == 0


def test_failed_draft_write_reports_the_error_later(store, monkeypatch):
    def fail(_path, _text):
        raise OSError(28, "No space left on device")

    queued, messages = [], []
    monkeypatch.setattr(store, "_atomic_write", fail)
    monkeypatch.setattr(store.GLib, "idle_add", queued.append)
    store.write_draft_async(store.new_draft_id(), "text", on_error=messages.append)
    store.wait_for_writes()
    for callback in queued:  # the main loop runs them after the except block is long gone
        callback()
    assert messages == ["No space left on device"]
