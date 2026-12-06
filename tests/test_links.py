from verso.links import link_target


def test_web_and_mail_links_go_to_the_default_app():
    for uri in ("https://gnome.org/", "http://example.com/a?b#c", "HTTPS://EXAMPLE.COM", "mailto:me@example.com"):
        assert link_target(uri) == "uri", uri


def test_files_with_a_preview_open_in_a_tab():
    assert link_target("file:///home/me/notes/next%20chapter.md") == "tab"
    assert link_target("file:///home/me/data.json#/items") == "tab"


def test_other_local_files_open_through_the_file_launcher():
    assert link_target("file:///home/me/report.pdf") == "file"
    assert link_target("file:///home/me/run.sh") == "file"
    assert link_target("file:///home/me/folder/") == "file"


def test_every_other_scheme_is_refused():
    for uri in ("javascript:alert(1)", "data:text/html,<script>x</script>", "ftp://example.com/f", "steam://run/1",
                "smb://host/share", "sftp://host/f", "vbscript:x", "about:blank", "verso:x", "", "notes.md"):
        assert link_target(uri) is None, uri
