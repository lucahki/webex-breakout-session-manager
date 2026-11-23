"""End-to-end safety tests: real app processes against a misbehaving Webex mock."""
import json, os, subprocess, sys, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

import atexit, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "app.py"))
SP = os.environ.get("TEST_HOME_PARENT") or tempfile.mkdtemp(prefix="wxsnap-safety-")
os.makedirs(os.path.join(SP, "home"), exist_ok=True)
MOCK = "http://127.0.0.1:9998"
try:
    urllib.request.urlopen(MOCK + "/_stats", timeout=1)
except Exception:   # start the misbehaving Webex mock for this run
    _mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_bad.py"), "9998"])
    atexit.register(_mock.terminate)
    for _ in range(50):
        try: urllib.request.urlopen(MOCK + "/_stats", timeout=1); break
        except Exception: time.sleep(0.1)
PY = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable   # the Python a Mac ships with (3.9)

def post(port, path, body, timeout=200):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

def stats(): return json.loads(urllib.request.urlopen(MOCK + "/_stats").read())

def start_app(port, base=MOCK + "/v1"):
    env = dict(os.environ, HOME=os.path.join(SP, "home"), WXSNAP_DATA_DIR=os.path.join(SP, "home", "Webex Breakout Session Manager"), NO_BROWSER="1", WXSNAP_NO_UPDATE_CHECK="1", PORT=str(port), WEBEX_API_BASE=base)
    p = subprocess.Popen([PY, APP], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for _ in range(200):
        try: urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=1); return p
        except Exception: time.sleep(0.1)
    raise RuntimeError("app did not start")

MEETING = {"id": "m1", "title": "T"}
# mode -> (max requests allowed, max seconds allowed, must succeed?)
SCENARIOS = {
    "always500":       (3, 15, False),
    "always503":       (3, 15, False),
    "always429_short": (3, 15, False),
    "always429_long":  (1, 3, False),
    "429_noheader":    (3, 20, False),
    "401":             (1, 3, False),
    "404":             (1, 3, False),
    "selfloop":        (2, 5, False),
    "cycle":           (3, 5, False),
    "infinite":        (30, 20, False),
    "offhost":         (1, 3, False),
    "badjson":         (1, 3, False),
    "html200":         (1, 3, False),
    "jsonlist":        (1, 3, False),
    "hang":            (3, 95, False),
    "trickle":         (3, 95, False),
    "flaky_then_ok":   (3, 15, True),
}

def run(i_mode):
    i, mode = i_mode
    port = 18000 + i
    app = start_app(port)
    try:
        t = time.monotonic()
        code, body = post(port, "/api/snapshot", {"token": mode, "meeting": MEETING})
        return mode, code, body, time.monotonic() - t
    finally:
        app.terminate()

urllib.request.urlopen(MOCK + "/_reset")
results = {}
with ThreadPoolExecutor(len(SCENARIOS)) as ex:
    for mode, code, body, secs in ex.map(run, enumerate(SCENARIOS)):
        results[mode] = (code, body, secs)
time.sleep(1)
counts = stats()

fails = 0
print("%-16s %5s %6s %5s  %s" % ("scenario", "calls", "secs", "ok?", "message shown to user"))
for mode, (max_calls, max_secs, must_succeed) in SCENARIOS.items():
    code, body, secs = results[mode]
    n = counts.get(mode, 0)
    good = n <= max_calls and secs <= max_secs and ((code == 200) == must_succeed)
    fails += not good
    msg = body.get("error") or ("OK - %s people" % body.get("count"))
    print("%-16s %5d %6.1f %5s  %s" % (mode, n, secs, "PASS" if good else "FAIL", msg[:110]))

# --- app-wide protections -------------------------------------------------
print()
def check(name, cond, detail=""):
    global fails
    fails += not cond
    print("%-62s %s %s" % (name, "PASS" if cond else "FAIL", detail))

# 1) After a long Retry-After, ALL further calls are refused without touching Webex.
app = start_app(18100)
try:
    urllib.request.urlopen(MOCK + "/_reset")
    post(18100, "/api/snapshot", {"token": "always429_long", "meeting": MEETING})
    before = stats().get("always429_long", 0)
    c1, b1 = post(18100, "/api/me", {"token": "always429_long"})
    c2, b2 = post(18100, "/api/live/list", {"token": "ok"})
    after = sum(stats().values())
    check("429 'wait 120s' pauses every later call (0 new requests)", after == before and c1 == 400 and c2 == 400, b2.get("error", "")[:60])
finally:
    app.terminate()

# 2) Snapshot cooldown: rapid clicks don't reach Webex.
app = start_app(18101)
try:
    urllib.request.urlopen(MOCK + "/_reset")
    codes = [post(18101, "/api/snapshot", {"token": "ok", "meeting": MEETING})[0] for _ in range(5)]
    check("5 rapid snapshot clicks -> 1 runs, 4 refused by cooldown", codes == [200, 400, 400, 400, 400] and stats().get("ok") == 1, str(codes))
finally:
    app.terminate()

# 3) Concurrency: 10 simultaneous requests (e.g. several tabs) -> only one reaches Webex.
app = start_app(18102)
try:
    urllib.request.urlopen(MOCK + "/_reset")
    with ThreadPoolExecutor(10) as ex:
        res = list(ex.map(lambda _: post(18102, "/api/me", {"token": "always503"}), range(10)))
    busy = sum("still running" in (b.get("error") or "") for _, b in res)
    check("10 simultaneous requests -> 9 refused as busy, <=3 Webex calls", busy == 9 and stats().get("always503", 0) <= 3, "busy=%d calls=%d" % (busy, stats().get("always503", 0)))
finally:
    app.terminate()

# 4) Meeting lookup stops on server errors instead of trying fallbacks.
app = start_app(18103)
try:
    urllib.request.urlopen(MOCK + "/_reset")
    c, b = post(18103, "/api/resolve", {"token": "always500", "query": "123456789"})
    check("Find meeting with Webex down -> stops after 1 request's retries", c == 400 and stats().get("always500", 0) <= 3, "calls=%d" % stats().get("always500", 0))
finally:
    app.terminate()

# 5) Webex unreachable (nothing listening).
app = start_app(18104, base="http://127.0.0.1:9/v1")
try:
    t = time.monotonic(); c, b = post(18104, "/api/me", {"token": "x"})
    check("Webex unreachable -> 3 attempts, fails fast", c == 400 and time.monotonic() - t < 15, "%.1fs: %s" % (time.monotonic() - t, b.get("error", "")[:50]))
finally:
    app.terminate()

print("\nRESULT:", "ALL PASS" if not fails else "%d FAILED" % fails)
