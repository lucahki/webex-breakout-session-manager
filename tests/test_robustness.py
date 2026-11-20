"""Odd, broken and hostile inputs: every case must end quickly with a clear message, never a crash or a hang.

Run:  python3 tests/test_robustness.py
"""
import datetime as dt, io, os, sys, time, zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, ROOT)
from core import breakouts as B, meetings as M, report as R, roomcheck as RC  # noqa
from core.webex import WebexError  # noqa
from core.xlsx import build_xlsx  # noqa

fails = 0
def check(name, cond, detail=""):
    global fails
    fails += not cond
    print("%-74s %s %s" % (name, "PASS" if cond else "FAIL", str(detail)[:140]))

def plan_error(fn):
    try:
        fn()
    except B.PlanError as e:
        return str(e)
    except Exception as e:  # anything else is a bug
        return "CRASH %s: %s" % (type(e).__name__, e)
    return "no error"

def xlsx_with(sheet_xml, extra=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return buf.getvalue()

# ---- files that can't be read: a clear message, not a crash ----
cases = {
    "UTF-16 'Unicode Text' export": None,
    "random bytes named .csv": (os.urandom(50000), "x.csv"),
    "unclosed quote / huge cell": (b'Name,Email\n"' + b"a" * 200000 + b'",x@y.example\n', "x.csv"),
    "random bytes named .xlsx": (os.urandom(5000), "x.xlsx"),
    "xlsx with broken XML": (xlsx_with("<worksheet><sheetData><row>"), "x.xlsx"),
    "xlsx with broken shared strings": (xlsx_with("<worksheet/>", {"xl/sharedStrings.xml": "<sst><si>"}), "x.xlsx"),
    "old .xls": (b"\xd0\xcf\x11\xe0", "x.xls"),
}
u16 = "Name of Breakout Room\tSession Lead\tEmail address 1\r\nRoom A\tJane\tjane@x.example\r\nRoom B\tAnn\tann@x.example\r\n"
rows = B.read_table(u16.encode("utf-16"), "x.csv")
check("UTF-16 'Unicode Text' export is read", [r[0] for r in rows] == ["Name of Breakout Room", "Room A", "Room B"], rows[:2])
for name, args in cases.items():
    if args is None:
        continue
    msg = plan_error(lambda: B.read_table(*args))
    check("unreadable file -> message: " + name, not msg.startswith(("CRASH", "no error")), msg)
check("a .csv whose first column is 'PK...' is still a CSV",
      B.read_table(b"PK Room,Email\nA,a@b.example\n", "x.csv") == [["PK Room", "Email"], ["A", "a@b.example"]])

# ---- size limits ----
old = B.MAX_XML
B.MAX_XML = 1000
msg = plan_error(lambda: B.read_table(xlsx_with("<worksheet>" + " " * 5000 + "</worksheet>"), "x.xlsx"))
B.MAX_XML = old
check("zip bomb: a sheet bigger than the limit is refused before it's read", "too large" in msg, msg)
far = "<worksheet><sheetData>" + "".join('<row r="%d"><c r="A%d" t="inlineStr"><is><t>n%d@x.example</t></is></c><c r="XFD%d" s="1"/></row>'
                                         % (i, i, i, i) for i in range(1, 3001)) + "</sheetData></worksheet>"
t = time.monotonic(); rows = B.read_table(xlsx_with(far), "x.xlsx"); secs = time.monotonic() - t
check("styled empty cells in column XFD don't blow up memory or time", secs < 3 and max(len(r) for r in rows) == 1, "%.1fs" % secs)
t = time.monotonic()
wide = ("Name,Email,Track" + "," * 200000 + "x\n" + "".join("P%d,p%d@x.example,A\n" % (i, i) for i in range(2000))).encode()
plan_error(lambda: B.parse_registrations(B.read_table(wide, "x.csv"), ["A"]))
check("a header with 200,000 columns is read quickly", time.monotonic() - t < 5, "%.1fs" % (time.monotonic() - t))
t = time.monotonic(); B.group_key("#" * 100000)
check("a room name of 100,000 '#' doesn't hang the group detection", time.monotonic() - t < 1)

# ---- right answers ----
msg = plan_error(lambda: B.parse_staff(B.read_table(b"Name of Breakout Room,Session Lead,Email address 1\n,,\nRoom A,Jane,bad-email\n", "x.csv")))
check("error messages use the spreadsheet's row numbers (blank row 2 counted)", msg.startswith("Row 3:"), msg)
st = B.parse_staff(B.read_table(b"Name of Breakout Room,Email\nLeadership Room,lead@gmail.example\nSales Room,s@gmail.example\n", "x.csv"))
check("a data row with 'lead' and 'mail' in it isn't taken for the header", [r["name"] for r in st["rooms"]] == ["Leadership Room", "Sales Room"])
st = B.parse_staff(B.read_table(b"Track,Name of Breakout Room,Session Lead,Email address 1\nTrack A,R1,L1,l1@x.example\ntrack  a,R2,L2,l2@x.example\n", "x.csv"))
check("'Track A' and 'track  a' are one track with two rooms", st["tracks"] == ["Track A"] and not any(r["auto"] for r in st["rooms"]))
st = B.parse_staff(B.read_table(b"Name of Breakout Room\nRoom 01\n", "x.csv"))
check("numbered rooms keep leading zeros (Room 01, Room 02)", [B.numbered_label(st["rooms"][0], i) for i in range(3)] == ["Room 01", "Room 02", "Room 03"])
msg = plan_error(lambda: B.parse_staff(B.read_table(b"Name of Breakout Room,Session Lead,Session Support,Email address 1,Email address 2\nR,A,B,j@x.example,j@x.example\n", "x.csv")))
check("lead and support with the same email: clear message", "both the lead and the support" in msg, msg)
csv_rows = B.read_table(b"Preassigned session name,Email address\nR1,a@x.example\nR2,a@x.example\nR1,b@x.example\nR2,c@x.example\n", "x.csv")
snap = [{"email": e, "name": e[0]} for e in ("a@x.example", "b@x.example", "c@x.example")]
lp = B.live_plan(csv_rows, [], snap, min_size=2)
check("same person in two rooms of the CSV counts once, with a warning",
      lp["presentTotal"] == 3 and sum(t["present"] for t in lp["tracks"]) == 3 and any("more than one session" in w for w in lp["warnings"]),
      lp["warnings"])
lp = B.live_plan(csv_rows, [], snap + [{"email": "z@x.example", "name": "Zed Q"}], min_size=1,
                 fallback={"people": [{"name": "Zed Q", "email": "z@x.example", "answer": "A"}], "map": {"A": ["x"]}, "source": "f"})
check("a malformed track link from the page is ignored, not a crash", "z@x.example" in [e for _, e in lp["notAssigned"]])

# ---- odd data from Webex ----
junk = [None, 5, "x", {}, {"email": None}, {"email": 7, "state": "joined"}, {"email": "a@x.example", "state": "breakoutSession", "breakoutSessionId": None}]
now = dt.datetime.now().astimezone()
for name, fn in [("room check", lambda: RC.check_rooms({"a@x.example": {"room": "Room A", "name": ""}}, [None, {"id": "s"}, "x"], junk)),
                 ("snapshot", lambda: M.snapshot_from(junk, now, True)),
                 ("attendance report", lambda: R.build_report({}, junk, [None, {}], None, None, now)),
                 ("rebuild with an unreadable earlier plan", lambda: RC.plan_changes({"moves": [["a"]], "closed": None}, {"moves": [], "closed": []}))]:
    try:
        fn(); ok = True
    except Exception as e:
        ok = False; name += " (%s: %s)" % (type(e).__name__, e)
    check("junk records from Webex don't crash the " + name, ok)

class NoSend:
    def put_json(self, *a):
        raise AssertionError("sent")
for name, sessions in [("no rooms", []), ("101 rooms", [{"name": "R%d" % i, "invitees": []} for i in range(101)]),
                       ("one person in two rooms (different case)", [{"name": "A", "invitees": ["x@y.example"]}, {"name": "B", "invitees": ["X@y.example"]}]),
                       ("two rooms with the same name", [{"name": "A", "invitees": ["x@y.example"]}, {"name": "a", "invitees": ["z@y.example"]}]),
                       ("a room without a name", [{"name": " ", "invitees": ["x@y.example"]}])]:
    try:
        M.push_preassignments(NoSend(), "t", "m", sessions, False); ok = False
    except WebexError:
        ok = True
    except AssertionError:
        ok = False
    check("send to Webex refused before sending: " + name, ok)

# ---- the Webex client never follows redirects (they would carry the token elsewhere) ----
import threading  # noqa
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa
from core.webex import WebexClient  # noqa
got = []
class Redir(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        got.append(self.headers.get("Authorization"))
        if self.path.startswith("/v1/go"):
            self.send_response(302); self.send_header("Location", "http://localhost:%d/v1/stolen" % srv.server_address[1])
        else:
            self.send_response(200)
        self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
srv = ThreadingHTTPServer(("127.0.0.1", 0), Redir)
threading.Thread(target=srv.serve_forever, daemon=True).start()
c = WebexClient("http://127.0.0.1:%d/v1" % srv.server_address[1])
try:
    with c.operation():
        c.get("SECRET", "/go")
    ok = False
except WebexError as e:
    ok = "redirect" in str(e)
check("a redirect from Webex is refused and the token isn't sent on", ok and got == ["Bearer SECRET"], got)
srv.shutdown()

print("\nRESULT:", "ALL PASS" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
