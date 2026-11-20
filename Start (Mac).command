#!/bin/bash
# Double-click to start Webex Breakout Session Manager. Close this window to quit.
# (Everything is inside { } so the app can update this file while it runs.)
{
cd "$(dirname "$0")" || exit 1
for PY in python3 /usr/bin/python3; do
  if command -v "$PY" >/dev/null 2>&1 && "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)' 2>/dev/null; then
    "$PY" app.py
    exit
  fi
done
echo ""
echo "Python 3 is needed but was not found."
echo "A macOS window may have just offered to install the 'command line developer tools' - accept it,"
echo "or install Python 3 from Self Service / python.org, then double-click this file again."
echo ""
read -n 1 -s -r -p "Press any key to close..."
exit
}
