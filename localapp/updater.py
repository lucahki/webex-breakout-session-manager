"""Self-update from GitHub Releases (standard library only, no git needed).

- check():    one request to GitHub's API (short timeout); silent if offline.
- apply():    download the release zip, test-run the new version in a separate
              process (--selftest), back up the current files, then swap them in.
- rollback(): put the backed-up version back.

Only published releases are offered, never work in progress on the main branch.
A git checkout (the developer's copy) is never updated this way: use git pull.
Event data lives outside the app folder, so it is never touched.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile

from core import APP_DIR, VERSION
from . import events

REPO = os.environ.get("WXSNAP_UPDATE_REPO", "lucahki/webex-breakout-session-manager")
API = os.environ.get("WXSNAP_UPDATE_API", "https://api.github.com").rstrip("/")
ALLOWED_HOSTS = ("api.github.com", "github.com", "githubusercontent.com")
MAX_ZIP = 30 * 1024 * 1024
SKIP = {".git", "__pycache__", ".DS_Store", "dist"}

_state = {"checked": False, "available": False, "latest": "", "notes": "", "url": "", "error": "",
          "busy": False, "checkedAt": 0}
_lock = threading.Lock()
SSL_CTX = None


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def is_git_checkout():
    return os.path.isdir(os.path.join(APP_DIR, ".git"))


def disabled_reason():
    if os.environ.get("WXSNAP_NO_UPDATE_CHECK"):
        return "Update checks are turned off."
    if is_git_checkout() and not os.environ.get("WXSNAP_UPDATE_TEST"):
        return "This copy is a git checkout; update it with git pull."
    return ""


def _host_ok(url):
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    test_api = urllib.parse.urlparse(API).hostname
    return host == test_api or any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def _open(url, timeout, accept="application/vnd.github+json"):
    if not _host_ok(url):
        raise RuntimeError("Unexpected update address.")
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "webex-breakout-session-manager/%s" % VERSION})
    resp = urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX if url.startswith("https") else None)
    if not _host_ok(resp.geturl()):
        resp.close()
        raise RuntimeError("Unexpected update address.")
    return resp


def status():
    with _lock:
        return dict(_state, current=VERSION, disabled=disabled_reason())


def check(force=False):
    """Ask GitHub for the latest release. Never raises."""
    why = disabled_reason()
    if why:
        return status()
    with _lock:
        if not force and _state["checked"] and time.time() - _state["checkedAt"] < 3600:
            return dict(_state, current=VERSION, disabled="")
    try:
        with _open("%s/repos/%s/releases/latest" % (API, REPO), timeout=6) as r:
            rel = json.loads(r.read(1024 * 1024).decode("utf-8"))
        latest = (rel.get("tag_name") or "").lstrip("vV")
        asset = next((a for a in rel.get("assets") or [] if (a.get("name") or "").lower().endswith(".zip")), None)
        with _lock:
            _state.update(checked=True, checkedAt=time.time(), error="", latest=latest,
                          notes=(rel.get("body") or "")[:4000], url=(asset or {}).get("browser_download_url", ""),
                          available=bool(asset) and vtuple(latest) > vtuple(VERSION))
    except Exception as e:
        with _lock:
            _state.update(checked=True, checkedAt=time.time(), available=False,
                          error="Couldn't check for updates (%s)." % getattr(e, "reason", e))
    return status()


def check_in_background():
    if not disabled_reason():
        threading.Thread(target=check, daemon=True).start()


# ---- applying an update ----------------------------------------------------------

def _app_files(root):
    """Relative paths of the app's files under root (what a release replaces)."""
    man = os.path.join(root, "MANIFEST.json")
    if os.path.isfile(man):
        try:
            with open(man, encoding="utf-8") as f:
                return [p for p in json.load(f)["files"]]
        except (OSError, ValueError, KeyError):
            pass
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP]
        for f in files:
            if f in SKIP or f.endswith((".pyc", ".part")):
                continue
            out.append(os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/"))
    return out


def _copy_tree(files, src, dst):
    for rel in files:
        s = os.path.join(src, *rel.split("/"))
        if not os.path.isfile(s):
            continue
        t = os.path.join(dst, *rel.split("/"))
        os.makedirs(os.path.dirname(t), exist_ok=True)
        shutil.copy2(s, t + ".part")
        events.replace_file(t + ".part", t)


def _extract(zip_path, dest):
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        tops = {n.split("/", 1)[0] for n in names}
        if len(tops) != 1:
            raise RuntimeError("The update file has an unexpected layout.")
        top = tops.pop()
        for info in z.infolist():
            n = info.filename
            if n.endswith("/"):
                continue
            rel = n.split("/", 1)[1] if "/" in n else ""
            if not rel or rel.startswith("/") or ".." in rel.split("/"):
                raise RuntimeError("The update file contains an unsafe path.")
            t = os.path.join(dest, *rel.split("/"))
            os.makedirs(os.path.dirname(t), exist_ok=True)
            with z.open(info) as fi, open(t, "wb") as fo:
                shutil.copyfileobj(fi, fo)
            mode = (info.external_attr >> 16) & 0o777
            if mode & 0o111:
                os.chmod(t, os.stat(t).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return top


def selftest(folder):
    """Run the new version's self-test in a separate process. True if it passes."""
    try:
        r = subprocess.run([sys.executable, os.path.join(folder, "app.py"), "--selftest"],
                           capture_output=True, text=True, timeout=90,
                           env=dict(os.environ, WXSNAP_NO_UPDATE_CHECK="1", NO_BROWSER="1"))
        return "SELFTEST OK" in r.stdout, (r.stdout + r.stderr)[-1500:]
    except Exception as e:
        return False, str(e)


def apply():
    """Download, test and install the latest release. Returns {"ok", "version"} or raises RuntimeError."""
    if disabled_reason():
        raise RuntimeError(disabled_reason())
    st = status()
    if not st["available"] or not st["url"]:
        raise RuntimeError("There is no update to install.")
    with _lock:
        if _state["busy"]:
            raise RuntimeError("An update is already being installed.")
        _state["busy"] = True
    try:
        base = os.path.join(events.data_dir(), "app-updates")
        work = os.path.join(base, "new-" + st["latest"])
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
        zip_path = os.path.join(base, "release-%s.zip" % st["latest"])
        with _open(st["url"], timeout=60, accept="application/octet-stream") as r, open(zip_path, "wb") as f:
            size = 0
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ZIP:
                    raise RuntimeError("The update file is unexpectedly large.")
                f.write(chunk)
        _extract(zip_path, work)
        with open(os.path.join(work, "VERSION"), encoding="utf-8") as f:
            got = f.read().strip()
        if vtuple(got) != vtuple(st["latest"]) or not os.path.isfile(os.path.join(work, "app.py")):
            raise RuntimeError("The update file doesn't contain version %s." % st["latest"])
        ok, log = selftest(work)
        if not ok:
            raise RuntimeError("The new version didn't pass its self-test, so nothing was changed.\n" + log)
        # back up the current version (complete before anything changes), then swap the files in
        backup = os.path.join(base, "backup-" + VERSION)
        old_files = _app_files(APP_DIR)
        tmp_backup = backup + ".part"
        shutil.rmtree(tmp_backup, ignore_errors=True)
        _copy_tree(old_files, APP_DIR, tmp_backup)
        with open(os.path.join(tmp_backup, "MANIFEST.json"), "w", encoding="utf-8") as f:
            json.dump({"version": VERSION, "files": sorted(set(old_files) | {"MANIFEST.json"})}, f)
        shutil.rmtree(backup, ignore_errors=True)
        os.replace(tmp_backup, backup)
        with open(os.path.join(base, "last-backup.txt"), "w", encoding="utf-8") as f:
            f.write(backup)
        new_files = _app_files(work)
        try:
            _copy_tree(new_files, work, APP_DIR)
        except Exception as e:
            try:
                _restore(backup, new_files)   # put the old version back exactly
            except Exception as e2:
                raise RuntimeError("The update couldn't be installed (%s), and putting the current version back "
                                   "also failed (%s). Unzip the original app again." % (e, e2))
            raise RuntimeError("The update couldn't be installed (%s), so the current version was kept." % e)
        for rel in set(old_files) - set(new_files):
            try:
                os.remove(os.path.join(APP_DIR, *rel.split("/")))
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)
        try:
            os.remove(zip_path)
        except OSError:
            pass
        return {"ok": True, "version": got}
    except OSError as e:
        raise RuntimeError("The update couldn't be downloaded or unpacked (%s). Nothing was changed." % e)
    finally:
        with _lock:
            _state["busy"] = False


def backup_info():
    p = os.path.join(events.data_dir(), "app-updates", "last-backup.txt")
    try:
        with open(p, encoding="utf-8") as f:
            folder = f.read().strip()
        with open(os.path.join(folder, "VERSION"), encoding="utf-8") as f:
            return {"folder": folder, "version": f.read().strip()}
    except OSError:
        return None


def _restore(folder, extra_files=()):
    """Copy a backed-up version over the app folder, and remove files that version doesn't have."""
    old = _app_files(folder)
    cur = set(_app_files(APP_DIR)) | set(extra_files)
    _copy_tree(old, folder, APP_DIR)
    for rel in cur - set(old):
        try:
            os.remove(os.path.join(APP_DIR, *rel.split("/")))
        except OSError:
            pass


def rollback():
    b = backup_info()
    if not b:
        raise RuntimeError("There is no earlier version to go back to.")
    if is_git_checkout():
        raise RuntimeError("This copy is a git checkout; use git to change versions.")
    with _lock:
        if _state["busy"]:
            raise RuntimeError("An update is being installed; wait for it to finish.")
        _state["busy"] = True
    try:
        _restore(b["folder"])
    except OSError as e:
        raise RuntimeError("Couldn't put version %s back (%s)." % (b["version"], e))
    finally:
        with _lock:
            _state["busy"] = False
    return {"ok": True, "version": b["version"]}
