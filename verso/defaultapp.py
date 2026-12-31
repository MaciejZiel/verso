"""Making Verso the program that opens chosen kinds of files.

The choice is written to mimeapps.list, the file every desktop reads, and only when the user makes it. Turning a kind off
takes Verso out of the list again, so the program that opened these files before comes back.
"""

import os
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib

from . import settings

DESKTOP_ID = f"{settings.APP_ID}.desktop"
SECTION = "Default Applications"
# (name, title, the file name endings, MIME types, chosen from the start)
KINDS = (
    ("markdown", lambda: _("Markdown"), ".md", ("text/markdown", "text/x-markdown"), True),
    ("json", lambda: _("JSON"), ".json", ("application/json",), True),
    ("csv", lambda: _("Tables"), ".csv, .tsv", ("text/csv", "text/tab-separated-values"), False),
    ("config", lambda: _("Configuration"), ".yaml, .toml", ("application/yaml", "application/x-yaml", "application/toml"), True),
    ("text", lambda: _("Plain Text"), ".txt", ("text/plain",), True),
)
_asking = False


def config_path():
    """mimeapps.list of the desktop. In a Flatpak XDG_CONFIG_HOME is the application's own folder, not the desktop's."""
    if os.path.exists("/.flatpak-info"):
        folder = os.environ.get("HOST_XDG_CONFIG_HOME") or os.path.join(GLib.get_home_dir(), ".config")
    else:
        folder = GLib.get_user_config_dir()
    return os.path.realpath(os.path.join(folder, "mimeapps.list"))  # often a link into a dotfiles folder


def available():
    """False where the choice cannot be saved: in a snap, with a read-only file, or when run from the source tree."""
    if os.environ.get("SNAP"):
        return False
    if not os.path.exists("/.flatpak-info") and not _installed():
        return False
    path = config_path()
    while not os.path.exists(path):
        path = os.path.dirname(path)
    return os.access(path, os.W_OK)


def _installed():
    try:
        return Gio.DesktopAppInfo.new(DESKTOP_ID) is not None
    except TypeError:  # PyGObject: the constructor returned NULL
        return False


def _load(path):
    keys = GLib.KeyFile()
    try:
        keys.load_from_file(path, GLib.KeyFileFlags.KEEP_COMMENTS | GLib.KeyFileFlags.KEEP_TRANSLATIONS)
    except GLib.Error as error:
        if not error.matches(GLib.file_error_quark(), GLib.FileError.NOENT):
            raise
    return keys


def _programs(keys, mime):
    try:
        return [entry for entry in keys.get_string(SECTION, mime).split(";") if entry]
    except GLib.Error:
        return []


def is_default(kind):
    """Whether Verso opens files of this kind (a name from KINDS)."""
    try:
        keys = _load(config_path())
    except GLib.Error:
        return False
    return all(_programs(keys, mime)[:1] == [DESKTOP_ID] for mime in _types(kind))


def _types(kind):
    return next(entry[3] for entry in KINDS if entry[0] == kind)


def set_default(choices):
    """Saves {kind: bool}. Raises GLib.Error when the file cannot be read or written; it stays as it was then."""
    path = config_path()
    keys = _load(path)
    for kind, wanted in choices.items():
        for mime in _types(kind):
            before = _programs(keys, mime)
            programs = [entry for entry in before if entry != DESKTOP_ID]
            if wanted:
                programs.insert(0, DESKTOP_ID)
            if programs == before:
                continue
            if programs:
                keys.set_string(SECTION, mime, ";".join(programs) + ";")
            else:
                keys.remove_key(SECTION, mime)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    GLib.file_set_contents(path, keys.to_data()[0].encode())


def rows(chosen):
    """[(kind, Adw.SwitchRow)], switched on where chosen(kind, suggested) says so."""
    made = []
    for kind, title, endings, _types_, suggested in KINDS:
        made.append((kind, Adw.SwitchRow(title=title(), subtitle=endings, active=chosen(kind, suggested))))
    return made


def ask_once(window):
    """After the installation: asks which files Verso should open. Never again after an answer."""
    global _asking
    prefs = settings.get()
    if _asking or prefs.get_boolean("asked-default-app") or not available():
        return None
    if any(is_default(entry[0]) for entry in KINDS):  # chosen already, here or in the settings of the desktop
        prefs.set_boolean("asked-default-app", True)
        return None
    dialog = Adw.AlertDialog(heading=_("Open Your Files with Verso?"),
                             body=_("The files you choose will open in Verso when you double-click them. You can change it later in the preferences."))
    group = Adw.PreferencesGroup()
    choices = rows(lambda _kind, suggested: suggested)
    for _kind, row in choices:
        group.add(row)
    dialog.set_extra_child(group)
    dialog.add_response("later", _("_Not Now"))
    dialog.add_response("set", _("_Open with Verso"))
    dialog.set_response_appearance("set", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("set")
    dialog.set_close_response("later")

    def answered(_dialog, response):
        prefs.set_boolean("asked-default-app", True)
        if response != "set":
            return
        try:
            set_default({kind: True for kind, row in choices if row.get_active()})
        except (GLib.Error, OSError):
            window.toast(_("The choice could not be saved"))

    _asking = True  # a second file opened meanwhile does not ask again
    dialog.connect("response", answered)
    dialog.present(window)
    return dialog


def preferences_group(toast):
    """The same choice in the preferences, or None where it cannot be made."""
    if not available():
        return None
    group = Adw.PreferencesGroup(title=_("Open with Verso"), description=_("Files that open in Verso when you double-click them"))
    for kind, row in rows(lambda kind, _suggested: is_default(kind)):
        row.connect("notify::active", _on_switched, kind, toast)
        group.add(row)
    return group


def _on_switched(row, _pspec, kind, toast):
    if row.get_active() == is_default(kind):
        return
    try:
        set_default({kind: row.get_active()})
    except (GLib.Error, OSError):
        row.set_active(is_default(kind))
        toast(_("The choice could not be saved"))
