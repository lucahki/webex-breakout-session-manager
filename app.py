#!/usr/bin/env python3
"""
Webex Breakout Session Manager
------------------------------
A small local app for Webex meetings: plan breakout sessions before the meeting,
rebalance and check them during it, and get attendance reports afterwards.

Runs entirely on your laptop with Python 3.8+ (no extra packages). Your Webex
access token is never written to disk; it is only sent to webexapis.com.

Start it with:  python3 app.py        (or double-click the Start file)
"""
import os
import sys

if sys.version_info < (3, 8):
    print("Python 3.8 or newer is needed (this is %d.%d)." % sys.version_info[:2])
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True   # keep the app folder clean, so updates can replace it

from localapp import server  # noqa: E402

if __name__ == "__main__":
    server.main()
