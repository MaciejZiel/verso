#!/usr/bin/env bash
# Starts the installed Verso package on an invisible screen, answers its first question and takes pictures into deb-check/.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p deb-check
XDG_RUNTIME_DIR=$(mktemp -d) XDG_CONFIG_HOME=$(mktemp -d) XDG_DATA_HOME=$(mktemp -d)
export XDG_RUNTIME_DIR XDG_CONFIG_HOME XDG_DATA_HOME
export GDK_BACKEND=x11 GSK_RENDERER=cairo LIBGL_ALWAYS_SOFTWARE=1 GTK_A11Y=none GSETTINGS_BACKEND=memory
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1  # a container has no user namespaces for it
timeout 90 dbus-run-session -- xvfb-run -a -s "-screen 0 1280x900x24" python3 tools/check_deb.py deb-check
