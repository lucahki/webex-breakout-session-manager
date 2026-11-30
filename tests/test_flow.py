"""End-to-end flow: events, linking the meeting, sending rooms to Webex, plan + rebuild, check rooms.

Run:  python3 tests/test_flow.py
Starts the Webex mock on port 9995 and the app on port 8793 (both stopped at the end).
"""
import base64, json, os, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APPDIR = os.path.abspath(os.path.join(HERE, ".."))
MOCK_PORT, APP_PORT = 9995, 8793
MOCK = "http://127.0.0.1:%d/v1" % MOCK_PORT

fails = 0
def check(name, cond, detail=""):
    global fails
    fails += not cond
    print("%-74s %s %s" % (name, "PASS" if cond else "FAIL", str(detail)[:160]))

def post(path, body=None, token="good"):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (APP_PORT, path), data=json.dumps(dict(body or {}, token=token)).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def mock(path):
    return json.loads(urllib.request.urlopen(MOCK + path, timeout=5).read())

def up(name, text):
    return {"name": name, "data": "data:text/csv;base64," + base64.b64encode(text.encode()).decode()}

CSV = "Preassigned session name,Email address\n" + "".join("Room A,a%d@x.example\n" % i for i in range(1, 7)) + \
      "".join("Room B,b%d@x.example\n" % i for i in range(1, 7))

home = tempfile.mkdtemp()
mockp = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_webex.py"), str(MOCK_PORT)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
env = dict(os.environ, HOME=home, WXSNAP_DATA_DIR=os.path.join(home, "Webex Breakout Session Manager"), NO_BROWSER="1", PORT=str(APP_PORT), WXSNAP_NO_UPDATE_CHECK="1", WEBEX_API_BASE=MOCK)
appp = subprocess.Popen([sys.executable, os.path.join(APPDIR, "app.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
try:
    for _ in range(100):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/" % APP_PORT, timeout=1); break
        except Exception:
            time.sleep(0.1)
    page = urllib.request.urlopen("http://127.0.0.1:%d/" % APP_PORT).read().decode()
    check("page: Momentum CSS from the CDN with SRI, theme script, theme toggle",
          page.count('integrity="sha384-') == 3 and "/web/theme.js" in page and 'id="themeSeg"' in page)
    css = urllib.request.urlopen("http://127.0.0.1:%d/web/app.css" % APP_PORT).read().decode()
    import re
    bad = [v for v in re.findall(r"var\((--[a-z0-9-]+)", css) if not v.startswith(("--webex-snap-", "--mds-color-theme-"))]
    decl = [v for v in re.findall(r"^\s*(--[a-z0-9-]+)\s*:", css, re.M) if not v.startswith("--webex-snap-")]
    check("css: every variable is --webex-snap-* (mapped to Momentum tokens)", not bad and not decl, bad + decl)
    rules = re.sub(r"--webex-snap-[a-z0-9-]+\s*:[^;]+;", "", css)
    check("css: no hard-coded colors outside the variable definitions", not re.findall(r"#[0-9a-fA-F]{3,8}\b", rules),
          re.findall(r"#[0-9a-fA-F]{3,8}\b", rules)[:5])

    st, s = post("/api/state")
    check("first start: an event is created", st == 200 and s["event"]["name"] == "My first event" and s["version"])
    st, s = post("/api/events/create", {"name": "Flow Workshop"})
    check("new event becomes the open one", st == 200 and s["event"]["name"] == "Flow Workshop" and len(s["events"]) == 2)
    st, s = post("/api/events/rename", {"name": "Flow Workshop 2027"})
    check("rename event (folder renamed too)", st == 200 and s["event"]["name"] == "Flow Workshop 2027"
          and s["event"]["folder"].endswith("Flow Workshop 2027"))
    st, r = post("/api/meeting/link", {"query": "321 654 987"})
    check("link the Webex meeting by number", st == 200 and r["meeting"]["id"] == "seriesF" and r["meeting"]["title"] == "Flow Workshop", r)
    st, me = post("/api/me")
    st, r = post("/api/assignments", {"upload": up("rooms.csv", CSV)})
    check("the internal domain defaults to the connected host's own domain (none built in)",
          me.get("domain") == "example.org" and r["defaults"]["domain"] == "example.org", (me.get("domain"), r.get("defaults")))
    check("room CSV stored in the event", st == 200 and r["loaded"] and r["rooms"] == 2 and r["people"] == 12, r)

    # ---- D: send to Webex ----
    st, r = post("/api/push/preview", token="")
    check("sending needs a connection", st == 400 and "Connect" in r["error"], r)
    st, r = post("/api/push/preview")
    check("preview: the scheduled meeting and what it has now", st == 200 and r["meeting"]["id"] == "seriesF"
          and r["rooms"] == 2 and r["people"] == 12 and r["current"] == [], r)
    st, r = post("/api/push/send", {"meetingId": "seriesF", "sendEmail": False})
    puts = mock("/_puts")["puts"]
    check("send: one PUT with both rooms, no emails, read back without problems", st == 200 and len(puts) == 1
          and puts[0]["sendEmail"] is False and [x["name"] for x in puts[0]["items"]] == ["Room A", "Room B"]
          and r["problems"] == [] and r["readBack"] == 2, r)
    st, s = post("/api/state")
    check("event remembers it was sent", s["event"]["pushed"]["rooms"] == 2 and s["event"]["pushed"]["sendEmail"] is False)
    st, r = post("/api/push/preview")
    check("preview again: shows the sessions now in Webex", st == 200 and len(r["current"]) == 2, r.get("current"))

    # ---- during: find live meeting, plan, rebuild ----
    st, r = post("/api/live/find")
    live = r.get("meeting")
    check("find the live meeting from the event's meeting", st == 200 and live["id"] == "instF_I_1", r)
    mock("/_phase?n=1")
    st, r = post("/api/plan", {"meeting": live, "settings": {"domain": "", "minSize": "5", "groups": None}})
    check("plan takes its own snapshot: Room B closes, 3 move to Room A", st == 200 and r["presentTotal"] == 9
          and len(r["moves"]) == 3 and all(m["to"] == "Room A" for m in r["moves"]) and r["changes"] is None, r.get("error") or len(r.get("moves", [])))
    time.sleep(10.3)
    mock("/_phase?n=2")
    st, r = post("/api/plan", {"meeting": live, "settings": {"domain": "", "minSize": "5", "groups": None}})
    ch = r.get("changes") or {}
    check("rebuild: fresh snapshot, shows what changed", st == 200 and r["presentTotal"] == 11 and not r["moves"]
          and len(ch.get("dropped", [])) == 3 and ch.get("reopened") == ["Room B"], ch)
    st, r2 = post("/api/plan", {"meeting": live, "settings": {"domain": "", "minSize": "5", "groups": None}})
    check("a click right after reuses the snapshot (no new Webex call) and reports no changes",
          st == 200 and r2["changes"]["lines"] == [], r2.get("changes"))

    # ---- check rooms ----
    mock("/_phase?n=3")
    st, r = post("/api/check-rooms", {"meeting": live})
    check("check rooms: b1 in the wrong room, b2 still in the main session", st == 200
          and [(x["email"], x["isIn"], x["shouldBe"]) for x in r["wrongRoom"]] == [("b1@x.example", "Room A", "Room B")]
          and [(x["email"], x["shouldBe"]) for x in r["inMain"]] == [("b2@x.example", "Room B")], r.get("error") or r.get("wrongRoom"))
    check("check rooms: someone not in the plan, room counts, saved workbook",
          [x["email"] for x in r["unplanned"]] == ["z9@x.example"]
          and {x["room"]: x["present"] for x in r["rooms"]} == {"Room A": 7, "Room B": 4}
          and os.path.isfile(r["file"]) and r["fileName"].startswith("Session check - "), r.get("rooms"))
    check("everything for the event is in its folder", all(os.path.dirname(p) == s["event"]["folder"]
          for p in [r["file"]]) and os.path.isfile(os.path.join(s["event"]["folder"], "inputs", "assignments.csv")))

    # ---- step D by hand, and report-only files ----
    st, r = post("/api/push/imported", {"done": True})
    check("step D by hand: marked as imported", st == 200 and r["pushed"]["manual"] and r["pushed"]["csvName"] == "rooms.csv", r)
    other = "Preassigned session name,Email address\nRoom Z,z1@x.example\nRoom Z,z2@x.example\n"
    st, r = post("/api/report/file", {"which": "csv", "upload": up("other.csv", other)})
    check("After tab: a different room CSV just for the report", st == 200 and r["csv"]["name"] == "other.csv" and r["csv"]["own"]
          and r["csv"]["rooms"] == 1, r)
    st, a = post("/api/assignments")
    check("...the event's own room CSV is unchanged", a["name"] == "rooms.csv", a.get("name"))
    st, r = post("/api/report/file", {"which": "csv", "upload": up("bad.csv", "Name\nx\n")})
    check("...a file that isn't a room CSV is refused", st == 400, r)
    st, r = post("/api/report/file", {"which": "csv", "remove": True})
    check("...'Use the event's file' goes back to it", st == 200 and r["csv"]["name"] == "rooms.csv" and not r["csv"]["own"], r)
    st, r = post("/api/report/file", {"which": "regs", "upload": up("regs.csv", "Name,Email\nA B,a1@x.example\n")})
    check("...a registration report just for the report", st == 200 and r["regs"]["own"] and r["regs"]["people"] == 1, r)

    # ---- odd requests get a clear answer, not a crash ----
    def raw(body, headers=None):
        req = urllib.request.Request("http://127.0.0.1:%d/api/state" % APP_PORT, data=body, method="POST",
                                     headers=dict({"Content-Type": "application/json"}, **(headers or {})))
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
    check("bodies that aren't a JSON object -> 400", [raw(b) for b in (b"[1,2]", b"5", b"null", b"{bad", b"\xff\xfe")] == [400] * 5)
    check("a request from another web page (other port) is refused", raw(b"{}", {"Origin": "http://127.0.0.1:1"}) == 403)
    time.sleep(10.3)
    st, r = post("/api/snapshot", {"meeting": 5})
    st2, r2 = post("/api/snapshot", {"meeting": live})
    check("a snapshot click without a meeting doesn't use up the 10 s wait", st == 400 and st2 == 200, r2.get("error"))
    st, s0 = post("/api/events/rename", {"name": "flow workshop 2027"})
    check("rename that only changes upper/lower case", st == 200 and s0["event"]["name"] == "flow workshop 2027", s0.get("error"))
    st, s0 = post("/api/events/rename", {"name": "Flow Workshop 2027"})
    st, r = post("/api/open", {"file": os.path.join(os.path.dirname(s0["event"]["folder"]), "flow workshop 2027", "x.xlsx")})
    check("rename back; the event keeps its folder", st in (200, 400) and os.path.isdir(s0["event"]["folder"]))

    # ---- webinars: preassignments like a meeting (a real webinar kept them attendees); live tools are off ----
    st, s1 = post("/api/events/create", {"name": "A webinar"})
    st, r = post("/api/meeting/link", {"query": "888777666"})
    check("a webinar can be linked and is recognized", st == 200 and r["meeting"]["scheduledType"] == "webinar"
          and r["meeting"]["webcastView"] is False, r)
    post("/api/assignments", {"upload": up("rooms.csv", CSV)})
    st, p = post("/api/push/preview")
    check("webinar preview: allowed and flagged as a webinar", st == 200 and p["webinar"] is True and p["people"] == 12, p)
    st, r = post("/api/push/send", {"meetingId": "webinarW", "sendEmail": False})
    check("...sent and read back, with the same confirmation as a meeting", st == 200 and r["webinar"] is True
          and r["readBack"] == 2 and not r["problems"] and len(mock("/_puts")["wputs"]) == 1, r)
    st, r = post("/api/push/send", {"meetingId": "seriesF", "sendEmail": False})
    check("a meeting is still sent as before (Webex is asked what it is)", st == 200 and r["webinar"] is False, r)
    webinar_live = {"id": "webinarW_I_1", "title": "Sample Webinar", "scheduledType": "webinar"}
    time.sleep(10.3)
    st, r = post("/api/snapshot", {"meeting": webinar_live})
    check("live tools refuse a webinar: snapshot", st == 400 and "webinar" in r["error"], r)
    st, r = post("/api/plan", {"meeting": webinar_live})
    check("...action plan", st == 400 and "webinar" in r["error"], r)
    st, r = post("/api/check-rooms", {"meeting": webinar_live})
    check("...session check", st == 400 and "webinar" in r["error"], r)
    st, r = post("/api/meeting/unlink")
    st, r = post("/api/meeting/link", {"query": "888777000"})
    check("a webinar in webcast view is recognized", st == 200 and r["meeting"]["webcastView"] is True, r)
    st, r = post("/api/push/preview")
    check("...preassignments are refused (no breakout sessions in webcast view)", st == 400 and "webcast" in r["error"], r)
    st, r = post("/api/push/send", {"meetingId": "webinarX", "sendEmail": False})
    check("...also when sent directly", st == 400 and "webcast" in r["error"], r)
    st, r = post("/api/registrations/webex")
    check("registrations from a webinar without a registration form: a clear message", st == 400
          and "registration form" in r["error"], r)

    # ---- registrations straight from Webex ----
    st, s1 = post("/api/events/create", {"name": "Webex registrations"})
    st, r = post("/api/registrations/webex")
    check("loading registrations needs a linked meeting", st == 400 and "Link the event" in r["error"], r)
    post("/api/meeting/link", {"query": "321654987"})
    st, r = post("/api/registrations/webex", token="bad")
    check("...and a valid token", st == 400 and "token" in r["error"], r)
    st, r = post("/api/registrations/webex")
    calls = mock("/_regcalls")["calls"]
    check("without a sessions sheet: the approved registrations are loaded (pending, rejected left out)",
          st == 200 and r["people"] == 131 and r["webex"]["approved"] == 131 and r["webex"]["pending"] == 1
          and r["webex"]["rejected"] == 1 and r["source"].startswith("Webex registrations"), r)
    check("...in 90-day windows, splitting a window that came back full (%d requests)" % len(calls),
          len(calls) > 5 and len(calls) <= 40 and all(c.get("registrationTimeFrom") and c.get("max") == "100" for c in calls))
    with open(os.path.join(HERE, "fixtures", "sessions-and-staff-sample.csv"), encoding="utf-8-sig") as f:
        post("/api/staff", {"upload": up("sessions.csv", f.read())})
    st, r = post("/api/registrations")
    check("with a sessions sheet: the track question is found as the Track column",
          st == 200 and r["columns"]["track"] == "Which track would you like to join?" and not r["unknownTracks"]
          and sum(t["count"] for t in r["byTrack"]) == 131, r)
    check("...answers given only as an option id are turned into the option's text",
          not r["unknownTracks"] and r["rows"] == 131, r.get("unknownTracks"))
    st, r = post("/api/prepare", {"options": {"excludeDomain": False}})
    check("...and the session assignments can be created from them", st == 200 and r["rooms"] > 0, r.get("error"))
    st, s2 = post("/api/state")
    check("...the registrations are saved in the event as an Excel file",
          s2["event"]["files"]["registrations"]["name"].endswith(".xlsx"))
    st, r = post("/api/registrations", {"upload": up("regs.csv", "Name,Email,Track\nA B,ab@example.org,Negotiate the Deal\n")})
    check("uploading a file instead replaces them (and no longer says 'from Webex')", st == 200 and r["rows"] == 1 and not r["webex"], r)
    post("/api/events/open", {"id": "Flow Workshop 2027"})

    # ---- switching events keeps files apart ----
    st, s2 = post("/api/events/open", {"id": "My first event"})
    st, r = post("/api/assignments")
    check("switch back: the first event has no room CSV", st == 200 and not r["loaded"])
    st, s3 = post("/api/events/open", {"id": "Flow Workshop 2027"})
    check("switch again: everything is still there", s3["event"]["meeting"]["id"] == "seriesF" and "assignments" in s3["event"]["files"])
    st, r = post("/api/open", {"file": "/etc/hosts"})
    check("'Open file' refuses files that aren't the app's", st == 400)
finally:
    for p in (appp, mockp):
        p.terminate()
        try:
            p.wait(5)
        except Exception:
            p.kill()

print("\nRESULT:", "ALL PASS" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
