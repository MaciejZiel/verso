"""Meson install script: byte-compiles the installed package.

/app is read-only when Verso runs, so without this Python compiled every module again at each start.
The compiled files are checked by content, not by date: OSTree resets every file's date.
"""

import compileall
import os
import py_compile
import sys

folder = sys.argv[1]  # the installed package, without DESTDIR
destdir = os.environ.get("DESTDIR", "")
staged = os.path.join(destdir, folder.lstrip("/")) if destdir else folder
ok = compileall.compile_dir(
    staged, ddir=folder, quiet=1, force=True, invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH
)
sys.exit(not ok)
