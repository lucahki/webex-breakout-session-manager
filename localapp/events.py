"""Events: one folder per event, holding its input files, settings and outputs.

    <data dir>/Events/<event name>/
        event.json          settings (never the token)
        inputs/             the files you uploaded (rooms sheet, registrations, room CSV)
        *.xlsx, *.csv       everything the app made for this event

The data folder is outside the app folder, so updating the app never touches it.
"""

import datetime as _dt
import json
import os
import re
import threading
import time

INPUT_KINDS = ("staff", "registrations", "assignments", "reportAssignments", "reportRegistrations")
_LOCK = threading.RLock()
_NAMES = ("Webex Breakout Session Manager", "Webex Attendee Snapshot")   # current name, earlier name


def _windows_documents():
    """The Documents folder Explorer shows. On many Windows laptops it is moved to OneDrive
    (e.g. C:\\Users\\me\\OneDrive - Company\\Documents), so ~\\Documents isn't it."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:   # 5 = CSIDL_PERSONAL
            return buf.value
    except Exception:
        pass
    return None


def _documents(home):
    docs = os.path.join(home, "Documents")
    if os.name == "nt":
        real = _windows_documents()
        # keep using ~\Documents if this app already keeps its events there
        if real and os.path.isdir(real) and not any(os.path.isdir(os.path.join(docs, n, "Events")) for n in _NAMES):
            return real
    return docs


def replace_file(src, dst):
    """os.replace that tolerates Windows briefly holding a file: antivirus, the search indexer or
    OneDrive often open a file right after it's written, and Windows can't replace an open file."""
    for attempt in range(10):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if os.name != "nt" or attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))


def data_dir():
    d = os.environ.get("WXSNAP_DATA_DIR")
    if not d:
        home = os.path.expanduser("~")
        docs = _documents(home)
        base = docs if os.path.isdir(docs) else home
        d = os.path.join(base, _NAMES[0])
        old = os.path.join(base, _NAMES[1])      # the app's earlier name
        if not os.path.exists(d) and os.path.isdir(os.path.join(old, "Events")):
            try:
                os.rename(old, d)
            except OSError:
                d = old
    os.makedirs(d, exist_ok=True)
    return d


def events_dir():
    d = os.path.join(data_dir(), "Events")
    os.makedirs(d, exist_ok=True)
    return d


def safe_name(s, fallback="Event"):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", s or "")
    s = re.sub(r"\s+", " ", s).strip().strip(".")
    return (s[:60] or fallback).strip()


def now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _tmp(path):
    return "%s.%d-%d.part" % (path, os.getpid(), threading.get_ident())


class Event:
    """One event folder. Every change happens under _LOCK, and each folder has one Event object
    in this app (see _OPEN), so two requests can't overwrite each other's changes."""

    def __init__(self, folder):
        self.folder = folder
        self.data = {}
        self.load()

    # ---- storage ---------------------------------------------------------
    @property
    def id(self):
        return os.path.basename(self.folder)

    def path(self, *parts):
        return os.path.join(self.folder, *parts)

    def load(self):
        try:
            with open(self.path("event.json"), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        for k in ("files", "settings"):
            if not isinstance(data.get(k), dict):
                data[k] = {}
        data["files"] = {k: v for k, v in data["files"].items()
                         if isinstance(v, dict) and isinstance(v.get("file"), str) and isinstance(v.get("name"), str)}
        if not isinstance(data.get("name"), str) or not data["name"]:
            data["name"] = self.id
        self.data = data

    def save(self):
        with _LOCK:
            tmp = _tmp(self.path("event.json"))
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1, ensure_ascii=False)
            replace_file(tmp, self.path("event.json"))

    @property
    def name(self):
        return self.data.get("name") or self.id

    def settings(self, section):
        v = self.data["settings"].get(section)
        if not isinstance(v, dict):
            v = self.data["settings"][section] = {}
        return v

    def update_settings(self, section, values):
        with _LOCK:
            self.settings(section).update(values)
            self.save()

    # ---- input files -----------------------------------------------------
    def set_input(self, kind, data, original_name, note=""):
        assert kind in INPUT_KINDS
        ext = os.path.splitext(original_name)[1].lower() or ".csv"
        if ext not in (".csv", ".xlsx"):
            ext = ".csv"
        fname = "%s%s" % (kind, ext)
        with _LOCK:
            if not os.path.isdir(self.folder):
                raise ValueError("This event's folder isn't there anymore.")
            os.makedirs(self.path("inputs"), exist_ok=True)
            old = self.data["files"].get(kind)
            tmp = _tmp(self.path("inputs", fname))
            with open(tmp, "wb") as f:
                f.write(data)
            replace_file(tmp, self.path("inputs", fname))
            if old and old["file"] != fname:
                try:
                    os.remove(self.path("inputs", old["file"]))
                except OSError:
                    pass
            self.data["files"][kind] = {"file": fname, "name": original_name, "added": now_iso(), "note": note}
            self.save()

    def input(self, kind):
        """(bytes, original name, info) or (None, None, None)."""
        with _LOCK:
            info = self.data["files"].get(kind)
            if not info:
                return None, None, None
            try:
                with open(self.path("inputs", info["file"]), "rb") as f:
                    return f.read(), info["name"], info
            except OSError:
                return None, None, None

    def remove_input(self, kind):
        with _LOCK:
            info = self.data["files"].pop(kind, None)
            if info:
                try:
                    os.remove(self.path("inputs", info["file"]))
                except OSError:
                    pass
            self.save()

    # ---- outputs ---------------------------------------------------------
    def write_output(self, filename, data):
        stem, ext = os.path.splitext(filename)
        stem = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", stem)).strip()[:120] or "file"
        with _LOCK:
            if not os.path.isdir(self.folder):
                raise ValueError("This event's folder isn't there anymore.")
            path = self.path(stem + ext)
            tmp = _tmp(path)
            with open(tmp, "wb") as f:
                f.write(data)
            replace_file(tmp, path)
            return path

    def summary(self):
        with _LOCK:
            files = {k: {"name": v["name"], "added": v.get("added", ""), "note": v.get("note", "")}
                     for k, v in self.data["files"].items()}
            return {"id": self.id, "name": self.name, "created": self.data.get("created", ""),
                    "meeting": self.data.get("meeting"), "files": files, "folder": self.folder,
                    "pushed": self.data.get("pushed"),
                    "settings": {"prepare": self.data["settings"].get("prepare")}}


_OPEN = {}   # folder -> Event: one object per event folder


def _event(folder):
    with _LOCK:
        ev = _OPEN.get(folder)
        if ev is None or ev.folder != folder:
            ev = _OPEN[folder] = Event(folder)
        return ev


def list_events():
    out = []
    with _LOCK:
        for n in os.listdir(events_dir()):
            p = os.path.join(events_dir(), n)
            if os.path.isdir(p) and os.path.exists(os.path.join(p, "event.json")):
                ev = _OPEN.get(p) or Event(p)
                out.append({"id": ev.id, "name": ev.name, "created": str(ev.data.get("created", "")),
                            "opened": str(ev.data.get("opened", ""))})
    out.sort(key=lambda e: e["opened"] or e["created"], reverse=True)
    return out


def create_event(name):
    name = safe_name(name if isinstance(name, str) else "", "")
    if not name:
        raise ValueError("Give the event a name.")
    with _LOCK:
        base, n = name, 2
        while True:      # mkdir is atomic, so two app windows can't take the same name
            folder = os.path.join(events_dir(), name)
            try:
                os.mkdir(folder)
                break
            except FileExistsError:
                name = "%s (%d)" % (base, n)
                n += 1
        os.makedirs(os.path.join(folder, "inputs"), exist_ok=True)
        ev = _event(folder)
        ev.data.update(name=name, created=now_iso(), opened=now_iso())
        ev.save()
        return ev


def open_event(event_id):
    """event_id is a folder name exactly as list_events() gave it."""
    if not isinstance(event_id, str) or not event_id or event_id in (".", "..") or "/" in event_id \
            or "\\" in event_id or "\x00" in event_id:
        raise ValueError("That event doesn't exist anymore.")
    with _LOCK:
        if event_id not in os.listdir(events_dir()):
            raise ValueError("That event doesn't exist anymore.")
        folder = os.path.join(events_dir(), event_id)
        if not os.path.isfile(os.path.join(folder, "event.json")):
            raise ValueError("That event doesn't exist anymore.")
        ev = _event(folder)
        ev.data["opened"] = now_iso()
        ev.save()
        return ev


def rename_event(ev, new_name):
    """Returns (event, old folder). Changing only upper/lower case works too."""
    new_name = safe_name(new_name if isinstance(new_name, str) else "", "")
    if not new_name:
        raise ValueError("Give the event a name.")
    with _LOCK:
        old = ev.folder
        if new_name == ev.id:
            return ev, old
        target = os.path.join(events_dir(), new_name)
        same = os.path.exists(target) and os.path.samefile(target, old)   # case-only change on macOS
        if os.path.exists(target) and not same:
            raise ValueError("There is already an event called '%s'." % new_name)
        if same:
            step = _tmp(old)
            os.rename(old, step)
            os.rename(step, target)
        else:
            os.rename(old, target)
        _OPEN.pop(old, None)
        ev.folder = target
        _OPEN[target] = ev
        ev.data["name"] = new_name
        ev.save()
        return ev, old
