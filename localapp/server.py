"""The local web server: serves the page in web/ and the /api/* routes, on 127.0.0.1 only."""

import json

import os
import platform
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core import APP_DIR, APP_NAME, VERSION, breakouts, meetings
from core.webex import WebexClient, WebexError, build_ssl_context
from . import events, updater
from .workspace import Workspace, SNAPSHOT_COOLDOWN, REPORT_COOLDOWN

DEFAULT_PORT = 8765
WEB_DIR = os.path.join(APP_DIR, "web")
WEB_FILES = {"app.css": "text/css", "app.js": "text/javascript", "theme.js": "text/javascript",
             "favicon.svg": "image/svg+xml"}

STATE = {"client": None, "ws": None, "saved": set(), "restart": False, "httpd": None, "moved": {}, "hostDomain": ""}


def client():
    if STATE["client"] is None:
        STATE["client"] = WebexClient(os.environ.get("WEBEX_API_BASE", "https://webexapis.com/v1"), None)
    return STATE["client"]


def ws():
    """The workspace of the open event (the last one used, or a new one on first start)."""
    if STATE["ws"] is None:
        evs = events.list_events()
        ev = events.open_event(evs[0]["id"]) if evs else events.create_event("My first event")
        STATE["ws"] = Workspace(ev, client(), STATE["saved"], lambda: STATE["hostDomain"])
    return STATE["ws"]


def switch_event(ev):
    if STATE["ws"] is None or STATE["ws"].ev is not ev:     # reopening the open event keeps its workspace
        STATE["ws"] = Workspace(ev, client(), STATE["saved"], lambda: STATE["hostDomain"])
    return STATE["ws"]


def open_path(path, reveal=False):
    path = os.path.abspath(path)
    for old, new in STATE["moved"].items():          # files made before the event was renamed
        if path.startswith(old + os.sep) and not os.path.exists(path):
            path = new + path[len(old):]
    ev_folder = os.path.abspath(ws().ev.folder)
    if path not in STATE["saved"] and path != ev_folder and os.path.dirname(path) != ev_folder:
        raise WebexError("Unknown file.")
    if not os.path.exists(path):
        raise WebexError("That file isn't there anymore.")
    system = platform.system()
    if system == "Darwin":
        subprocess.Popen(["open", "-R", path] if reveal else ["open", path])
    elif system == "Windows":
        if reveal:
            subprocess.Popen(["explorer", "/select,", path])
        else:
            os.startfile(path)  # noqa
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path) if reveal else path])


def app_state():
    w = ws()
    return {"version": VERSION, "appName": APP_NAME, "event": w.ev.summary(), "events": events.list_events(),
            "dataDir": events.data_dir(), "update": updater.status(), "backup": updater.backup_info(),
            "liveMeeting": w.live_meeting}


# Routes that call Webex: (handler, cooldown name, cooldown seconds, "what" for the message)
def _webex_routes():
    return {
        "/api/me": (lambda w, t, r: _remember_me(meetings.get_me(w.client, t)), None),
        "/api/meeting/link": (lambda w, t, r: {"meeting": w.link_meeting(t, r.get("query") or "")}, None),
        "/api/live/list": (lambda w, t, r: {"meetings": meetings.list_live_meetings(w.client, t)}, None),
        "/api/live/find": (lambda w, t, r: {"meeting": w.find_live(t, r.get("query"))}, None),
        "/api/resolve": (lambda w, t, r: {"meeting": w.find_live(t, r.get("query"))}, None),
        "/api/snapshot": (lambda w, t, r: w.take_snapshot(t, _need_meeting(r), bool(r.get("includeBreakout"))),
                          ("snapshot", SNAPSHOT_COOLDOWN, "taking a snapshot")),
        "/api/plan": (lambda w, t, r: w.build_plan(t, _need_meeting(r), r.get("settings") or {}), None),
        "/api/check-rooms": (lambda w, t, r: w.check_rooms(t, _need_meeting(r)), None),
        "/api/push/preview": (lambda w, t, r: w.push_preview(t), None),
        "/api/push/send": (lambda w, t, r: w.push(t, r.get("meetingId") or "", bool(r.get("sendEmail"))), None),
        "/api/registrations/webex": (lambda w, t, r: w.registrations_from_webex(t), None),
        "/api/ended/list": (lambda w, t, r: {"meetings": meetings.list_ended_meetings(w.client, t)}, None),
        "/api/ended/find": (lambda w, t, r: {"meetings": meetings.find_ended_meetings(
            w.client, t, r.get("query") or (w.ev.data.get("meeting") or {}).get("query"))}, None),
        "/api/report": (lambda w, t, r: w.attendance_report(t, _need_meeting(r), r.get("compare") or {}),
                        ("report", REPORT_COOLDOWN, "getting a report")),
    }


_STR = ("token", "query", "name", "id", "file", "meetingId", "which", "domain")
_DICT = ("meeting", "settings", "compare", "options")


def _clean(raw):
    """Keep only fields of the expected type, so odd requests get a clear message instead of a crash."""
    if not isinstance(raw, dict):
        raise WebexError("The request wasn't understood.")
    req = {}
    for k, v in raw.items():
        if k in _STR:
            if isinstance(v, str):
                req[k] = v
        elif k in _DICT:
            if isinstance(v, dict):
                req[k] = v
        elif k == "upload" or k in ("csv", "regs"):
            if isinstance(v, dict) and isinstance(v.get("data"), str) and isinstance(v.get("name", ""), str):
                req[k] = v
        elif k == "trackCol":
            if isinstance(v, int) and not isinstance(v, bool) or (isinstance(v, str) and v.strip().isdigit()):
                req[k] = int(v)
        elif k in ("use",):
            if isinstance(v, bool):
                req[k] = v
        else:
            req[k] = v
    s = req.get("settings")
    if s is not None:
        s = dict(s)
        if not isinstance(s.get("fallback"), (dict, type(None))):
            s.pop("fallback")
        if "groups" in s and not isinstance(s["groups"], (dict, type(None))):
            s.pop("groups")
        if isinstance(s.get("fallback"), dict) and not isinstance(s["fallback"].get("map"), (dict, type(None))):
            s["fallback"] = dict(s["fallback"], map=None)
        for k in ("domain", "minSize", "groupsKey"):
            if k in s and not isinstance(s[k], (str, int)) or isinstance(s.get(k), bool):
                s.pop(k)
        req["settings"] = s
    return req


NEEDS_MEETING = ("/api/snapshot", "/api/plan", "/api/check-rooms", "/api/report")


def _remember_me(me):
    """The host's email domain (kept in memory only) is the default internal domain."""
    email = me.get("email") or ""
    STATE["hostDomain"] = email.rsplit("@", 1)[1].lower() if "@" in email else ""
    me["domain"] = STATE["hostDomain"]
    return me


def _need_meeting(req):
    m = req.get("meeting") or {}
    if not isinstance(m.get("id"), str) or not m["id"]:
        raise WebexError("Pick a meeting first.")
    return m


def _local_route(route, req):
    w = ws()
    if route == "/api/state":
        return app_state()
    if route == "/api/events/create":
        try:
            switch_event(events.create_event(req.get("name") or ""))
        except ValueError as e:
            raise WebexError(str(e))
        return app_state()
    if route == "/api/events/open":
        try:
            switch_event(events.open_event(req.get("id") or ""))
        except ValueError as e:
            raise WebexError(str(e))
        return app_state()
    if route == "/api/events/rename":
        try:
            ev, old = events.rename_event(w.ev, req.get("name") or "")
        except ValueError as e:
            raise WebexError(str(e))
        if old != ev.folder:
            for k, v in list(STATE["moved"].items()):
                if v == old:
                    STATE["moved"][k] = ev.folder
            STATE["moved"][old] = ev.folder
        return app_state()
    if route == "/api/meeting/unlink":
        w.unlink_meeting()
        return app_state()
    if route == "/api/open":
        open_path(req.get("file") or w.ev.folder, reveal=bool(req.get("reveal")))
        return {"ok": True}
    if route == "/api/staff":
        return w.staff_info(req.get("upload"), bool(req.get("remove")))
    if route == "/api/registrations":
        return w.registrations_info(req.get("upload"), bool(req.get("remove")))
    if route == "/api/prepare":
        return w.prepare(req.get("options") or {})
    if route == "/api/assignments":
        return w.assignments_info(req.get("upload"), req.get("domain"))
    if route == "/api/fallback":
        return w.fallback_info(req.get("settings"), req.get("trackCol"), req.get("use"))
    if route == "/api/live/settings":
        w.save_live_settings(req.get("settings") or {})
        return {"ok": True}
    if route == "/api/report/sources":
        return w.report_sources()
    if route == "/api/report/file":
        return w.report_file("regs" if req.get("which") == "regs" else "csv", req.get("upload"), bool(req.get("remove")))
    if route == "/api/push/imported":
        return w.mark_imported(bool(req.get("done", True)))
    if route == "/api/update/check":
        return updater.check(force=bool(req.get("force")))
    if route in ("/api/update/apply", "/api/update/rollback"):
        # Hold the Webex lock from here until the restart, so no Webex request starts and gets cut off.
        if not client().lock.acquire(blocking=False):
            raise WebexError("Wait for the current Webex request to finish, then try again.")
        try:
            res = updater.apply() if route == "/api/update/apply" else updater.rollback()
        except RuntimeError as e:
            client().lock.release()
            raise WebexError(str(e))
        except Exception:
            client().lock.release()
            raise
        _restart_soon()
        return res
    return None


def _restart_soon():
    STATE["restart"] = True
    threading.Timer(0.5, lambda: STATE["httpd"].shutdown()).start()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    if os.name == "nt":
        # On Windows, SO_REUSEADDR (Python's default here) lets a second copy of the app bind the
        # same port as a running one. Ask for the port exclusively, so a second copy moves to the next port.
        allow_reuse_address = False

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()


class Handler(BaseHTTPRequestHandler):
    server_version = "BreakoutSessionManager/%s" % VERSION
    timeout = 30          # a client that stops sending can't hold a thread forever

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    def _allowed_host(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json", extra=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text", "application/json")) else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._allowed_host():
            return self._send(403, '{"error":"forbidden"}')
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html")
        if path.startswith("/web/") and path[5:] in WEB_FILES:
            with open(os.path.join(WEB_DIR, path[5:]), "rb") as f:
                return self._send(200, f.read(), WEB_FILES[path[5:]])
        if path == "/api/version":
            return self._send(200, json.dumps({"version": VERSION}))
        if path == "/templates/rooms-and-staff.csv":
            return self._send(200, breakouts.staff_template_csv().encode("utf-8"), "text/csv",
                              {"Content-Disposition": 'attachment; filename="Sessions and staff - template.csv"'})
        self._send(404, '{"error":"not found"}')

    def do_POST(self):
        if not self._allowed_host():
            return self._send(403, '{"error":"forbidden"}')
        origin = self.headers.get("Origin")
        if origin:
            o = urllib.parse.urlparse(origin)
            if o.hostname not in ("127.0.0.1", "localhost") or o.port != self.server.server_address[1]:
                return self._send(403, '{"error":"forbidden"}')
        try:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise WebexError("The request wasn't understood.")
            if length < 0:
                raise WebexError("The request wasn't understood.")
            if length > 25 * 1024 * 1024:
                raise WebexError("Upload too large.")
            try:
                req = _clean(json.loads(self.rfile.read(length).decode("utf-8") or "{}"))
            except (ValueError, UnicodeDecodeError):
                raise WebexError("The request wasn't understood.")
            token = (req.get("token") or "").strip()
            if token.lower().startswith("bearer "):
                token = token[7:].strip()
            route = urllib.parse.urlparse(self.path).path
            result = _local_route(route, req)
            if result is None:
                spec = _webex_routes().get(route)
                if spec is None:
                    return self._send(404, '{"error":"not found"}')
                fn, cd = spec
                if not token:
                    raise WebexError("Connect to Webex first (paste your access token at the top of the page).")
                if route in NEEDS_MEETING:
                    _need_meeting(req)        # before the cooldown starts
                kw = {"cooldown_name": cd[0], "cooldown": cd[1], "what": cd[2]} if cd else {}
                with client().operation(**kw):
                    result = fn(ws(), token, req)
            self._send(200, json.dumps(result, default=str))
        except (WebexError, ValueError) as e:
            self._send(400, json.dumps({"error": str(e)}))
        except Exception as e:  # pragma: no cover
            self._send(500, json.dumps({"error": "Unexpected error: %s" % e}))


def _start_server(preferred):
    for port in list(range(preferred, preferred + 20)) + [0]:
        try:
            return Server(("127.0.0.1", port), Handler)
        except OSError:
            continue
    raise SystemExit("Could not start the local server.")


def selftest():
    """Used by the updater before switching to a new version."""
    import tempfile
    from core import report, roomcheck, workbooks, xlsx  # noqa: F401  (imports must work)
    for f in ["index.html"] + list(WEB_FILES):
        if f != "favicon.svg":
            assert os.path.isfile(os.path.join(WEB_DIR, f)), f
    assert xlsx.build_xlsx([("S", [["a"], [1]], [10], {})])[:2] == b"PK"
    os.environ["WXSNAP_DATA_DIR"] = tempfile.mkdtemp(prefix="wxsnap-selftest-")
    ev = events.create_event("Self test")
    ev.set_input("assignments", breakouts.DEFAULT_CSV_HEADER[0].encode() + b",Email address\nRoom 1,a@b.example\n", "t.csv")
    assert Workspace(ev, WebexClient(), set()).assignments_info()["loaded"]
    httpd = _start_server(18950)
    httpd.server_close()
    print("SELFTEST OK %s" % VERSION)


def main():
    if "--selftest" in sys.argv:
        return selftest()
    c = client()
    c.ssl_context = build_ssl_context()
    updater.SSL_CTX = c.ssl_context
    port = int(os.environ.get("PORT", DEFAULT_PORT))
    httpd = _start_server(port)
    STATE["httpd"] = httpd
    port = httpd.server_address[1]
    url = "http://127.0.0.1:%d/" % port
    ws()
    print("")
    print("  %s %s is running at %s" % (APP_NAME, VERSION, url))
    print("  Your files are saved in: %s" % events.events_dir())
    print("  Leave this window open while you use the app. Close it (or press Ctrl+C) to quit.")
    print("", flush=True)
    updater.check_in_background()
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    if STATE["restart"]:
        _restart(port)


def _restart(port):
    """Start the (updated) app again in this same window."""
    print("  Restarting with the new version...", flush=True)
    time.sleep(0.3)
    env = dict(os.environ, NO_BROWSER="1", PORT=str(port))
    args = [sys.executable, os.path.join(APP_DIR, "app.py")]
    if os.name == "nt":
        sys.exit(subprocess.call(args, env=env))
    os.execve(sys.executable, args, env)
