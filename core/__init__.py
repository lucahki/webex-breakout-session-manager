"""Shared core of Webex Breakout Session Manager: Webex calls, room planning and reports.

Core functions take the token and their inputs and return data or file contents.
They keep no global state and write nothing to disk; the local app (localapp/)
decides where files go. Standard library only, so the zip runs on a stock Mac.
"""
import os as _os

APP_NAME = "Webex Breakout Session Manager"
APP_DIR = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))


def _read_version():
    try:
        with open(_os.path.join(APP_DIR, "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "0.0.0"
    except OSError:
        return "0.0.0"


VERSION = _read_version()
