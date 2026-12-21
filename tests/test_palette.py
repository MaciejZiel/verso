from verso.palette import Entry, fold, match_score, rank


def entries(*titles):
    return [Entry(title, None) for title in titles]


def titles(found):
    return [entry.title for entry in found]


def test_fold_ignores_case_and_accents():
    assert fold("Źródło Łódź") == "zrodlo lodz"


def test_empty_query_keeps_everything_in_order():
    items = entries("Save", "Open", "Print…")
    assert rank("", items) == items
    assert rank("   ", items) == items


def test_no_match():
    assert match_score("xyz", "Save As…") is None
    assert rank("xyz", entries("Save", "Open")) == []


def test_prefix_beats_word_start_beats_substring_beats_fuzzy():
    prefix = match_score("wrap", "Wrap Lines")
    word = match_score("wrap", "Toggle Wrap")
    inside = match_score("rap", "Wrap Lines")
    fuzzy = match_score("wl", "Wrap Lines")
    assert prefix > word > inside > fuzzy > 0


def test_ranking_orders_by_score_then_original_order():
    found = rank("save", entries("Export as HTML…", "Save As…", "Autosave", "Save"))
    assert titles(found) == ["Save As…", "Save", "Autosave"]


def test_every_word_must_match():
    items = entries("Find and Replace…", "Find…", "Replace All")
    assert titles(rank("find rep", items)) == ["Find and Replace…"]
    assert titles(rank("rep find", items)) == ["Find and Replace…"]


def test_fuzzy_letters_in_order():
    assert match_score("fcsm", "Focus Mode") is not None
    assert match_score("msf", "Focus Mode") is None


def test_fuzzy_prefers_word_starts():
    assert match_score("wl", "Wrap Lines") > match_score("wl", "Swollen") > 0


def test_extra_text_matches_but_ranks_below_title():
    items = [Entry("notes.md", None, extra="~/Projects/docs"), Entry("Docs Settings", None)]
    assert titles(rank("docs", items)) == ["Docs Settings", "notes.md"]
    assert titles(rank("notes docs", items)) == ["notes.md"]


def test_accented_titles_match_plain_query():
    assert titles(rank("zrodlo", entries("Widok: Źródło", "Podgląd"))) == ["Widok: Źródło"]
