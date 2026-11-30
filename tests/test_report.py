"""Tests for the post-meeting attendance report (report.py + the After tab routes).

Run:  python3 tests/test_report.py
Starts the Webex mock on port 9996 and the app on port 8792 (both stopped at the end).
"""
import base64, datetime as dt, json, os, re, subprocess, sys, tempfile, time, urllib.request, zipfile
import xml.etree.ElementTree as ET

APPDIR = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APPDIR)
from core import report as R  # noqa
from core import breakouts as B  # noqa

fails = 0
def check(name, cond, detail=""):
    global fails
    fails += not cond
    print("%-74s %s %s" % (name, "PASS" if cond else "FAIL", detail))

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
def read_book(path):
    """{sheet name: [[cell text or number]]} for the app's own xlsx files."""
    z = zipfile.ZipFile(path)
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    out = {}
    for i, sh in enumerate(wb.iter(NS + "sheet"), start=1):
        root = ET.fromstring(z.read("xl/worksheets/sheet%d.xml" % i))
        rows = []
        for row in root.iter(NS + "row"):
            cells = []
            for c in row.iter(NS + "c"):
                t = c.find(NS + "is")
                if t is not None:
                    cells.append("".join(x.text or "" for x in t.iter(NS + "t")))
                else:
                    v = c.find(NS + "v")
                    cells.append(float(v.text) if v is not None else "")
            rows.append(cells)
        out[sh.get("name")] = rows
    return out

def as_dicts(rows):
    return [dict(zip(rows[0], r)) for r in rows[1:]]

# ---------------- unit: times ----------------
check("parse_time: Z, fractions, offset", R.parse_time("2026-11-18T09:00:00.123Z") is not None
      and R.parse_time("2026-11-18T09:00:00+01:00").hour == 9 and R.parse_time("2026-11-18T09:00:00Z").tzinfo is not None)
check("parse_time: 1970 placeholder, empty and junk are unknown",
      R.parse_time("1970-01-01T00:00:00.000Z") is None and R.parse_time("") is None and R.parse_time("soon") is None)
u = lambda h, m: dt.datetime(2026, 11, 18, h, m, tzinfo=dt.timezone.utc)
check("union_seconds: overlaps counted once", R.union_seconds([(u(9, 0), u(10, 0)), (u(9, 30), u(10, 30)), (u(11, 0), u(11, 10))]) == 100 * 60)
check("union_seconds: ignores missing and reversed", R.union_seconds([(u(9, 0), None), (u(10, 0), u(9, 0))]) == 0)

# ---------------- unit: build_report with the mock's meeting ----------------
sys.path.insert(0, HERE)
import mock_webex as M  # noqa
meeting = dict(M.ENDED[0])
csv_text = "\n".join(["Preassigned session name,Email address",
                      "T1-01,alice@example.org", "T1-01,bob@example.org", "T1-01,lead1@example.com", "T1-01,erin@example.org",
                      "T1-02,frank@example.org", "T2-01,dave@example.org", "T2-01,lead2@example.com", "T3-01,gina@example.org"])
rows = B.read_table(csv_text.encode(), "rooms.csv")
staff_rooms = B.rooms_from_csv(rows, ["example.com"])
csv_rooms = [{"label": r["label"], "assigned": r["assigned"], "staff": r["staff"]}
             for r in B.parse_assignment_csv(rows, staff_rooms)]
reg_text = "\n".join(["Full Name,Email,Which track would you like?",
                      "Alice Andersen,alice@example.org,Track 1", "Bob Berg,bob@example.org,Track 1",
                      '"Diaz, Carol",carol.d@other.example,Track 2', "Erin Eck,erin@example.org,Track 1",
                      "Henry Holm,henry@example.org,Track 3"])
fb = B.parse_fallback(B.read_table(reg_text.encode(), "regs.csv"))
regs = {"people": fb["people"], "source": "regs.csv", "column": fb["columns"]["track"]}
out = R.build_report(meeting, M.ENDED_PEOPLE, M.ROOMS_HELD, csv_rooms, regs)
sheets = {n: r for n, r, _w, _o in out["sheets"]}
check("sheets: Attendees, Breakout rooms, Rooms, Connections, Registered didn't join, About",
      list(sheets) == ["Attendees", "Breakout sessions", "Sessions", "Connections", "Registered, didn't join", "About"], str(list(sheets)))
att = {d["Email"].lower() or d["Name"]: d for d in as_dicts(sheets["Attendees"])}
check("attendees: same email merged (Bob's app + phone = one entry)", len(att) == 9 and "bob@example.org" in att, str(len(att)))
a = att["alice@example.org"]
check("alice: 114 min in meeting over 2 connections, 55 min in rooms, 59 in main",
      (a["Minutes in meeting"], a["Connections"], a["Minutes in breakout sessions"], a["Minutes in main session"]) == (114.0, 2, 55.0, 59.0),
      str((a["Minutes in meeting"], a["Connections"], a["Minutes in breakout sessions"], a["Minutes in main session"])))
check("alice: rooms in order, went to preassigned room", a["Breakout sessions attended"] == "T1-01; T1-02" and a["Went to preassigned session?"] == "Yes")
b = att["bob@example.org"]
check("bob: overlapping app + phone count once (120 min)", b["Minutes in meeting"] == 120.0 and b["Connections"] == 2)
check("bob: preassigned T1-01, went to T1-02", b["Preassigned session"] == "T1-01" and b["Went to preassigned session?"] == "No, went to T1-02")
check("dave: in the meeting, no breakout room", att["dave@example.org"]["Went to preassigned session?"] == "No breakout session")
check("carol: walk-in matched to registration by name, track shown",
      att["carol@walkin.example"]["Registered?"] == "Yes (by name)" and att["carol@walkin.example"]["Track picked"] == "Track 2")
check("entry types: room device, guest, no email",
      att["boardroom7@rooms.webex.com"]["Entry type"] == "Room device"
      and att["abc123@guest.webex.localhost"]["Entry type"].startswith("Guest")
      and att["Call-in User_3"]["Entry type"].startswith("No email"))
check("roles: host and co-host", att["host@example.org"]["Role"] == "Host" and att["lead1@example.com"]["Role"] == "Co-host")
check("first/last times are local datetimes", isinstance(a["First joined"], dt.datetime) and a["First joined"] == R.local(u(9, 1)))
check("dial-in with unknown leave time: first joined kept, meeting end used for minutes",
      att["Call-in User_3"]["Minutes in meeting"] == 118.0, str(att["Call-in User_3"]["Minutes in meeting"]))
br = as_dicts(sheets["Breakout sessions"])
check("breakout rows: one per stint, rooms in CSV order, then by join time",
      [(x["Session"], x["Name"]) for x in br] == [("T1-01", "Alice Andersen"), ("T1-01", "Lead One"), ("T1-02", "Bob Berg"),
                                                ("T1-02", "Alice Andersen"), ("T2-01", "Carol Diaz")],
      str([(x["Session"], x["Name"]) for x in br]))
check("breakout rows: minutes per stint", {(x["Email"].lower(), x["Session"]): x["Minutes"] for x in br}[("alice@example.org", "T1-02")] == 25.0)
rooms = {d["Session"]: d for d in as_dicts(sheets["Sessions"])}
check("rooms: held rooms + CSV room that wasn't held", set(rooms) == {"T1-01", "T1-02", "T2-01", "T2-02", "T3-01 (not held)"}, str(list(rooms)))
r1 = rooms["T1-01"]
check("T1-01: 2 people, 4 preassigned, 2 came, staff Lead1 came",
      (r1["People who joined"], r1["Preassigned"], r1["Preassigned who came"], r1["Session staff who came"]) == (2, 4, 2, "lead1@example.com"),
      str((r1["People who joined"], r1["Preassigned"], r1["Preassigned who came"], r1["Session staff who came"])))
check("T2-01: staff lead2 not seen; Carol came from elsewhere",
      rooms["T2-01"]["Session staff not seen"] == "lead2@example.com" and rooms["T2-01"]["Came from elsewhere"] == 1)
check("T2-02 held but empty", rooms["T2-02"]["People who joined"] == 0)
ns = as_dicts(sheets["Registered, didn't join"])
check("registered but didn't join: Erin and Henry", sorted(x["Email"] for x in ns) == ["erin@example.org", "henry@example.org"])
check("summary: preassigned went yes 2 / other 1 / none 1", out["summary"]["went"] == {"yes": 2, "other": 1, "none": 1}, str(out["summary"]["went"]))
check("connections sheet: 11 connections", len(sheets["Connections"]) - 1 == 11, str(len(sheets["Connections"]) - 1))

plain = R.build_report(meeting, M.ENDED_PEOPLE, None)
check("without CSV/registrations: no compare columns, no no-show sheet",
      "Preassigned session" not in plain["sheets"][0][1][0] and len(plain["sheets"]) == 5 and plain["summary"]["went"] is None)
check("without the rooms list: rooms still come from the attendees", plain["summary"]["rooms"] == 3)
unk = R.build_report(meeting, M.ENDED_PEOPLE, None, csv_rooms)
check("rooms list unavailable: CSV rooms nobody joined aren't called 'not held'",
      "T3-01 (nobody joined)" in [x["room"] for x in unk["summary"]["roomStats"]], str([x["room"] for x in unk["summary"]["roomStats"]]))
empty = R.build_report(meeting, [], [])
check("empty meeting: no crash", empty["summary"]["entries"] == 0)
nob = R.build_report(meeting, [dict(p, breakoutSessionsAttended=[]) for p in M.ENDED_PEOPLE], M.ROOMS_HELD)
check("no breakout times anywhere: flagged", nob["summary"]["noBreakoutData"])
junk = R.build_report(meeting, [None, {"email": "x@y.example", "devices": [None, {"joinedTime": "bad"}],
                                       "breakoutSessionsAttended": [None, {"name": ""}]}], [None, {}])
check("junk records from Webex: no crash", junk["summary"]["entries"] == 1)
check("people-only registration parser", len(B.parse_people(B.read_table(b"Name,Email\nA B,a@b.example\n", "x.csv"))) == 1)

# ---------------- unit: the shape of real Webex data (seen in a webinar) ----------------
# A connection's times stop when the person goes into a breakout session; the session is recorded
# separately; a second round of sessions has new ids but the same names; a rejoin is a new record.
T = lambda h, m: "2026-11-18T%02d:%02d:00.000Z" % (h, m)
W = lambda j, l: {"deviceType": "web", "joinedTime": j, "leftTime": l}
real = [
    {"id": "q1", "displayName": "Ann Field", "email": "ann@example.org", "joinedTime": T(9, 0), "leftTime": T(9, 10),
     "devices": [W(T(9, 0), T(9, 10))], "breakoutSessionsAttended": [{"id": "s1", "name": "Sales", "joinedTime": T(9, 10), "leftTime": T(9, 20)}]},
    {"id": "q2", "displayName": "Ann Field", "email": "ann@example.org", "joinedTime": T(9, 20), "leftTime": T(9, 25),
     "devices": [W(T(9, 20), T(9, 25))], "breakoutSessionsAttended": [{"id": "s3", "name": "Sales", "joinedTime": T(9, 25), "leftTime": T(9, 40)}]},
]
held = [{"id": "s1", "name": "Sales"}, {"id": "s2", "name": "Tech"}, {"id": "s3", "name": "Sales"}, {"id": "s4", "name": "Tech"}]
ro = R.build_report({"id": "x", "title": "W", "start": T(9, 0), "end": T(9, 40)}, real, held)
ann = as_dicts({n: r for n, r, _w, _o in ro["sheets"]}["Attendees"])[0]
check("real shape: time in sessions counts as time in the meeting (40 = 25 + 15)",
      (ann["Minutes in meeting"], ann["Minutes in breakout sessions"], ann["Minutes in main session"]) == (40.0, 25.0, 15.0),
      str((ann["Minutes in meeting"], ann["Minutes in breakout sessions"], ann["Minutes in main session"])))
check("real shape: last left is when the last session ended", ann["Last left"] == R.local(u(9, 40)), str(ann["Last left"]))
check("real shape: two rounds of a session with the same name are one session",
      ann["Breakout sessions attended"] == "Sales" and ro["summary"]["rooms"] == 2, str(ro["summary"]))

# ---------------- end to end: real app process against the mock ----------------
MOCK_PORT, APP_PORT = 9996, 8792
home = tempfile.mkdtemp()
mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_webex.py"), str(MOCK_PORT)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
env = dict(os.environ, HOME=home, WXSNAP_DATA_DIR=os.path.join(home, "Webex Breakout Session Manager"), NO_BROWSER="1", PORT=str(APP_PORT), WXSNAP_NO_UPDATE_CHECK="1",
           WEBEX_API_BASE="http://127.0.0.1:%d/v1" % MOCK_PORT)
appp = subprocess.Popen([sys.executable, os.path.join(APPDIR, "app.py")], env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

def post(path, body):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (APP_PORT, path), data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def up(name, text):
    return {"name": name, "data": "data:text/csv;base64," + base64.b64encode(text.encode()).decode()}

try:
    for _ in range(80):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/" % APP_PORT, timeout=1); break
        except Exception:
            time.sleep(0.1)
    page = urllib.request.urlopen("http://127.0.0.1:%d/" % APP_PORT).read().decode()
    check("page has the After the meeting tab", 'data-tab="after"' in page and 'id="aReport"' in page)
    st, r = post("/api/ended/list", {"token": "good"})
    check("e2e: recent ended meetings, newest first", st == 200 and [m["id"] for m in r["meetings"]] == ["endE_I_1", "endP_I_2"]
          and r["meetings"][0]["end"], str(r)[:120])
    st, r = post("/api/ended/find", {"token": "good", "query": "555 666 777"})
    check("e2e: meeting number -> its ended sessions", st == 200 and [m["id"] for m in r["meetings"]] == ["endE_I_1", "endE_I_0"], str(r)[:120])
    st, r = post("/api/ended/find", {"token": "good", "query": "999000111"})
    check("e2e: Personal Room number found through the recent list", st == 200 and [m["id"] for m in r["meetings"]] == ["endP_I_2"], str(r)[:120])
    st, r = post("/api/ended/find", {"token": "good", "query": "123456789"})
    check("e2e: unknown number -> clear error", st == 400 and "No meeting found" in r["error"], r.get("error", ""))
    st, r = post("/api/report/sources", {})
    check("e2e: no sources loaded yet", st == 200 and "csv" not in r and "regs" not in r)
    post("/api/assignments", {"upload": up("rooms.csv", csv_text)}); st, r = post("/api/report/sources", {})
    check("e2e: room CSV loaded", st == 200 and r["csv"]["rooms"] == 4 and r["csv"]["people"] == 8, str(r)[:150])
    post("/api/registrations", {"upload": up("regs.csv", reg_text)}); st, r = post("/api/report/sources", {})
    check("e2e: registration report loaded with its track column", st == 200 and r["regs"]["people"] == 5
          and r["regs"]["column"].startswith("Which track"), str(r)[:150])
    st, r = post("/api/assignments", {"upload": up("bad.csv", "Name\nx\n")})
    check("e2e: a file that isn't a room CSV is refused", st == 400 and "Email" in r["error"], r.get("error", ""))
    st, r = post("/api/report", {"token": "good", "meeting": {"id": "endE_I_1", "title": "Sample Workshop", "state": "ended",
                                                             "start": M.ENDED[0]["start"], "end": M.ENDED[0]["end"]},
                                 "compare": {"domain": "example.com"}})
    check("e2e: report built", st == 200 and r["entries"] == 9 and r["inRooms"] == 4 and r["rooms"] == 4, str(r)[:200])
    check("e2e: saved in the event folder as 'Meeting report - ...xlsx'", st == 200 and os.path.dirname(r["file"]) == os.path.join(home, "Webex Breakout Session Manager", "Events", "My first event")
          and r["fileName"].startswith("Meeting report - Sample Workshop - "))
    book = read_book(r["file"])
    check("e2e: workbook has all six sheets", list(book) == ["Attendees", "Breakout sessions", "Sessions", "Connections",
                                                             "Registered, didn't join", "About"], str(list(book)))
    z = zipfile.ZipFile(r["file"])
    check("e2e: date cells use the date format", 'formatCode="yyyy-mm-dd hh:mm:ss"' in z.read("xl/styles.xml").decode()
          and 's="2"' in z.read("xl/worksheets/sheet1.xml").decode())
    st2, r2 = post("/api/report", {"token": "good", "meeting": {"id": "endE_I_1", "title": "x"}})
    check("e2e: second report within 10 s is refused", st2 == 400 and "wait" in r2["error"], r2.get("error", ""))
    time.sleep(10.2)
    st, r = post("/api/report", {"token": "good", "meeting": {"id": "other_I_9", "title": "No rooms"}})
    check("e2e: meeting without breakout list still works (note added)", st == 200 and any("breakout sessions" in n for n in r["notes"]), str(r)[:200])
    time.sleep(10.2)
    st, r = post("/api/report", {"token": "bad", "meeting": {"id": "endE_I_1", "title": "x"}})
    check("e2e: bad token -> token message", st == 400 and "access token" in r["error"], r.get("error", ""))
finally:
    for p in (appp, mock):
        p.terminate()
        try:
            p.wait(5)
        except Exception:
            p.kill()

print("\nRESULT:", "ALL PASS" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
