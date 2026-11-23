"""Self-update: an installed copy finds a newer release, tests it, swaps it in, restarts; and can go back.

Run:  python3 tests/test_update.py
Uses a fake GitHub API on port 9994 and runs an installed copy of the app on port 8794.
"""
import json, os, subprocess, sys, tempfile, threading, time, urllib.request, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import release  # noqa

GH_PORT, APP_PORT = 9994, 8794
fails = 0
def check(name, cond, detail=""):
    global fails
    fails += not cond
    print("%-74s %s %s" % (name, "PASS" if cond else "FAIL", str(detail)[:200]))

tmp = tempfile.mkdtemp(prefix="wxsnap-update-")
old_zip = release.build(os.path.join(tmp, "old"), version_override="1.0.0")
new_zip = release.build(os.path.join(tmp, "new"), version_override="9.9.0")
install_parent = os.path.join(tmp, "install")
with zipfile.ZipFile(old_zip) as z:
    z.extractall(install_parent)
APP = os.path.join(install_parent, release.TOP)
os.chmod(os.path.join(APP, "Start (Mac).command"), 0o755)

# a broken release: passes the version check but its code doesn't start
broken_zip = os.path.join(tmp, "broken.zip")
with zipfile.ZipFile(new_zip) as zi, zipfile.ZipFile(broken_zip, "w") as zo:
    for info in zi.infolist():
        data = zi.read(info.filename)
        if info.filename.endswith("/VERSION"):
            data = b"9.9.1\n"
        if info.filename.endswith("/localapp/server.py"):
            data += b"\nthis is not python(\n"
        zo.writestr(info, data)
evil_zip = os.path.join(tmp, "evil.zip")
with zipfile.ZipFile(evil_zip, "w") as zo:
    zo.writestr(release.TOP + "/VERSION", "9.9.2\n")
    zo.writestr(release.TOP + "/../../evil.txt", "x")

RELEASE = {"tag": "v9.9.0", "zip": new_zip}
class GH(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/repos/test/app/releases/latest":
            body = json.dumps({"tag_name": RELEASE["tag"], "body": "- New things", "assets": [
                {"name": "Webex-Breakout-Session-Manager.zip", "browser_download_url": "http://127.0.0.1:%d/asset.zip" % GH_PORT}]}).encode()
            ctype = "application/json"
        elif self.path == "/asset.zip":
            body = open(RELEASE["zip"], "rb").read(); ctype = "application/zip"
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
gh = ThreadingHTTPServer(("127.0.0.1", GH_PORT), GH)
threading.Thread(target=gh.serve_forever, daemon=True).start()

def post(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (APP_PORT, path), data=json.dumps(body or {}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def version_now():
    try:
        return json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/version" % APP_PORT, timeout=1).read())["version"]
    except Exception:
        return None

def wait_version(v, secs=30):
    end = time.time() + secs
    while time.time() < end:
        if version_now() == v:
            return True
        time.sleep(0.3)
    return False

home = os.path.join(tmp, "home"); os.makedirs(home)
env = dict(os.environ, HOME=home, WXSNAP_DATA_DIR=os.path.join(home, "Webex Breakout Session Manager"), NO_BROWSER="1", PORT=str(APP_PORT), WXSNAP_UPDATE_API="http://127.0.0.1:%d" % GH_PORT,
           WXSNAP_UPDATE_REPO="test/app")
env.pop("WXSNAP_NO_UPDATE_CHECK", None)
appp = subprocess.Popen([sys.executable, os.path.join(APP, "app.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
try:
    check("installed copy starts (version 1.0.0)", wait_version("1.0.0"))
    st, r = post("/api/state")
    ev_folder = r["event"]["folder"]
    with open(os.path.join(ev_folder, "keep-me.txt"), "w") as f:
        f.write("event data")
    st, u = post("/api/update/check", {"force": True})
    check("update check finds 9.9.0 with its notes", st == 200 and u["available"] and u["latest"] == "9.9.0" and "New things" in u["notes"], u)
    st, r = post("/api/update/apply")
    check("apply: downloaded, self-tested, installed", st == 200 and r.get("version") == "9.9.0", r)
    check("app restarts by itself with the new version", wait_version("9.9.0"))
    check("files on disk are the new version", open(os.path.join(APP, "VERSION")).read().strip() == "9.9.0")
    check("event data is untouched", open(os.path.join(ev_folder, "keep-me.txt")).read() == "event data")
    st, s = post("/api/state")
    check("a backup of 1.0.0 is kept", st == 200 and s["backup"] and s["backup"]["version"] == "1.0.0", s.get("backup"))
    st, u = post("/api/update/check", {"force": True})
    check("no update offered once up to date", st == 200 and not u["available"], u)

    RELEASE.update(tag="v9.9.1", zip=broken_zip)
    post("/api/update/check", {"force": True})
    st, r = post("/api/update/apply")
    check("broken release: refused by the self-test, nothing changed", st == 400 and "self-test" in r["error"]
          and open(os.path.join(APP, "VERSION")).read().strip() == "9.9.0" and version_now() == "9.9.0", r.get("error", "")[:120])
    RELEASE.update(tag="v9.9.2", zip=evil_zip)
    post("/api/update/check", {"force": True})
    st, r = post("/api/update/apply")
    check("zip with a path outside the folder: refused", st == 400 and "unsafe" in r["error"]
          and not os.path.exists(os.path.join(tmp, "evil.txt")), r.get("error", "")[:120])

    st, r = post("/api/update/rollback")
    check("go back to the previous version", st == 200 and r["version"] == "1.0.0" and wait_version("1.0.0"), r)
    check("files on disk are 1.0.0 again", open(os.path.join(APP, "VERSION")).read().strip() == "1.0.0")
finally:
    if os.name == "nt":   # on Windows each restart is a child process (no exec), so stop the whole tree
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(appp.pid)], capture_output=True)
    appp.terminate()
    try:
        appp.wait(5)
    except Exception:
        appp.kill()
    gh.shutdown()

# the developer's git checkout never updates itself
sys.path.insert(0, ROOT)
from localapp import updater  # noqa
check("a git checkout never self-updates", "git" in updater.disabled_reason() or os.environ.get("WXSNAP_NO_UPDATE_CHECK"))

print("\nRESULT:", "ALL PASS" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
