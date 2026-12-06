"""Fails when a Python module in verso/ (or one of its packages) or a data file in verso/data/ (outside
vendor/, installed whole) is missing from install_data() in verso/meson.build."""
import re
import sys
from pathlib import Path

package = Path(sys.argv[1])
build = (package / "meson.build").read_text()
listed = set(re.findall(r"'([\w/]+\.py)'", build)) | set(re.findall(r"'(data/[^']+)'", build))
present = {path.relative_to(package).as_posix() for path in package.rglob("*.py")}
present |= {path.relative_to(package).as_posix() for path in (package / "data").rglob("*")
            if path.is_file() and "vendor" not in path.relative_to(package / "data").parts}
missing = sorted(present - listed)
if missing:
    print("Not installed by meson:", ", ".join(missing))
    sys.exit(1)
