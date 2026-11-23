"""Tests for breakouts.py (generic version): rooms sheet, registrations, CSV options, live plan.

Run:  python3 tests/test_breakouts.py
"""
import importlib.util, os, random, sys, tempfile

APPDIR = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
ROOT = os.path.dirname(APPDIR)
sys.path.insert(0, APPDIR)
from core import breakouts as B  # noqa
from core.webex import WebexClient  # noqa
from core.xlsx import build_xlsx  # noqa
os.environ["WXSNAP_DATA_DIR"] = tempfile.mkdtemp(prefix="wxsnap-test-")
from localapp import events  # noqa
from localapp.workspace import Workspace  # noqa


class _State:
    """Maps the old in-memory app state onto the event folder of a Workspace."""
    def __init__(self, shim):
        self.shim = shim

    def __setitem__(self, k, v):
        self.update(**{k: v})

    def update(self, **kw):
        w = self.shim.ws
        if "staff" in kw:
            if kw["staff"] is None:
                w.ev.remove_input("staff")
            else:
                w.ev.set_input("staff", open(event, "rb").read(), os.path.basename(event))
        if "snapshot" in kw:
            w.snapshot = kw["snapshot"]
        if "options" in kw:
            w.ev.data["settings"]["planOptions"] = kw["options"]
            w.ev.save()
        if "csv" in kw:
            if kw["csv"] is None:
                w.ev.remove_input("assignments")
            else:
                w.ev.set_input("assignments", kw["csv"], kw.get("csvName") or "plan.csv", note="made")
        if kw.get("liveCsv"):
            w.ev.set_input("assignments", kw["liveCsv"][0], kw["liveCsv"][1])
        if kw.get("regRaw", 1) is None or kw.get("regs", 1) is None:
            w.ev.remove_input("registrations")
        if "fallbackOff" in kw:
            w.ev.update_settings("live", {"fallbackOff": bool(kw["fallbackOff"])})


class _App:
    """The app-level functions the tests call, on a fresh event."""
    def __init__(self):
        self.ws = Workspace(events.create_event("Test"), WebexClient(), set(), lambda: "example.com")  # host connected as @example.com
        self._STATE = _State(self)

    def write_xlsx(self, path, sheets):
        with open(path, "wb") as f:
            f.write(build_xlsx(sheets))

    def assignments_info(self, upload=None):
        return self.ws.assignments_info(upload)

    def build_breakout_plan(self, upload=None, settings=None):
        if upload:
            self.ws.assignments_info(upload)
        return self.ws.build_plan(settings=settings, use_snapshot=True)

    def fallback_info(self, upload=None, settings=None, remove=False):
        if upload:
            self.ws.registrations_info(upload)
            self.ws.fallback_info(settings, use=True)
        return self.ws.fallback_info(settings, use=False if remove else None)


app = _App()

fails = 0
def check(name, cond, detail=""):
    global fails
    fails += not cond
    print("%-74s %s %s" % (name, "PASS" if cond else "FAIL", detail))

def table(rows):
    return [list(map(str, r)) for r in rows]

def raises(fn, needle):
    try:
        fn()
    except B.PlanError as e:
        return needle.lower() in str(e).lower(), str(e)[:90]
    return False, "no error"

def xlsx_rows(rows):
    path = os.path.join(tempfile.mkdtemp(), "x.xlsx")
    app.write_xlsx(path, [("Sheet", rows, [15] * len(rows[0]), {})])
    with open(path, "rb") as f:
        return B.read_table(f.read(), "x.xlsx")

# ---------------- A: rooms sheet ----------------
tmpl = B.read_table(B.staff_template_csv().encode("utf-8"), "t.csv")
st = B.parse_staff(tmpl)
check("template downloads and parses back (3 rooms, 2 tracks)",
      len(st["rooms"]) == 3 and st["tracks"] == ["Track A", "Track B"] and not st["prefixed"], str(st["tracks"]))
check("template header is the documented one", tmpl[0] == B.STAFF_TEMPLATE_HEADER, str(tmpl[0]))

event = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sessions-and-staff-sample.csv")
ev = B.parse_staff(B.read_table(open(event, "rb").read(), event))
check("event sheet: 17 rooms, 3 tracks (7/7/3), 34 staff",
      len(ev["rooms"]) == 17 and [sum(r["track"] == t for r in ev["rooms"]) for t in ev["tracks"]] == [7, 7, 3]
      and sum(len(r["staff"]) for r in ev["rooms"]) == 34)
check("event sheet: 'Room 1' repeats across tracks -> track prefix added",
      ev["prefixed"] and ev["rooms"][0]["label"] == "Negotiate the Deal - Room 1", ev["rooms"][0]["label"])

H = B.STAFF_TEMPLATE_HEADER
ok, d = raises(lambda: B.parse_staff(table([H, ["T", "", "Lead", "", "a@x.example", ""]])), "missing Name of Breakout Session")
check("error: missing room name", ok, d)
ol = B.parse_staff(table([H, ["T", "R1", "", "", "", ""], ["T", "R2", "", "", "b@x.example", ""], ["T", "R3", "Lee", "", "", ""]]))
check("lead and email 1 optional: rooms load, staff only where an email exists",
      [len(r["staff"]) for r in ol["rooms"]] == [0, 1, 0] and ol["rooms"][1]["staff"][0]["name"] == "b@x.example"
      and len(ol["warnings"]) == 1, str(ol["warnings"]))
ro = B.parse_staff(table([["Name of Breakout Room"], ["Room A"], ["Room B"]]))
check("only the room-name column -> OK", [r["label"] for r in ro["rooms"]] == ["Room A", "Room B"])
ok, d = raises(lambda: B.parse_staff(table([H, ["T", "R1", "L", "", "a@x.example", ""], ["", "R2", "M", "", "b@x.example", ""]])), "Some sessions have a Track")
check("error: track filled for some rooms only", ok, d)
ok, d = raises(lambda: B.parse_staff(table([H, ["", "R1", "L", "", "a@x.example", ""], ["", "R2", "M", "", "A@x.example", ""]])), "already listed")
check("error: same person in two rooms", ok, d)
ok, d = raises(lambda: B.parse_staff(table([H, ["T", "R1", "L", "", "a@x.example", ""], ["T", "R1", "M", "", "b@x.example", ""]])), "used twice")
check("error: duplicate room name within a track", ok, d)
ok, d = raises(lambda: B.parse_staff(table([["Foo", "Bar"], ["1", "2"]])), "template")
check("error: wrong file points to the template", ok, d)
nt = B.parse_staff(table([["Name of Breakout Room", "Session Lead", "Email address 1"],
                          ["Room A", "Lead A", "la@x.example"], ["Room B", "Lead B", "lb@x.example"], ["Room C", "Lead C", "lc@x.example"]]))
check("only the 3 required columns, no tracks -> OK", len(nt["rooms"]) == 3 and nt["tracks"] == [] and
      all(len(r["staff"]) == 1 for r in nt["rooms"]))
w = B.parse_staff(table([H, ["", "R1", "Lead", "Sup Person", "l@x.example", ""]]))
check("support name without email -> warning, room still loaded", len(w["rooms"]) == 1 and w["warnings"], w["warnings"][:1])

# ---------------- B: registrations ----------------
def regs_table(spec, header=("Full Name", "Email", "Company", "Preferred track")):
    rows = [list(header)]
    for i, (track, email) in enumerate(spec):
        rows.append(["Person %04d" % i, email or "p%04d@partner.example" % i, "Acme", track])
    return rows

tracks = ev["tracks"]
variants = ["Negotiate the Deal", "negotiate the deal ", "Present & Sell Customer Value",
            "present and sell customer value", "Activate and Deliver Services", "Activate & Deliver Services"]
spec = [(variants[i % 6], None) for i in range(300)] + [("Something else", None)] * 3 + [("", None)] * 2
info = B.parse_registrations(xlsx_rows(regs_table(spec)), tracks)
check("track spellings matched (case, spacing, '&' vs 'and')", sum(info["byTrack"].values()) == 300, str(info["byTrack"]))
check("unknown and empty tracks reported", info["unknownTracks"] == {"Something else": 3, "(empty)": 2}, str(info["unknownTracks"]))
check("columns detected", info["columns"] == {"email": "Email", "track": "Preferred track", "name": "Full Name"}, str(info["columns"]))
ok, d = raises(lambda: B.parse_registrations(table([["Email", "Track"], ["a@x.example", "Negotiate the Deal"]]), tracks), "Name column")
check("error: no name column", ok, d)
ok, d = raises(lambda: B.parse_registrations(table([["Name", "Email", "Country"], ["A", "a@x.example", "DE"]]), tracks), "preferred track")
check("error: rooms have tracks but registrations have no track column", ok, d)
fl = B.parse_registrations(table([["First Name", "Last Name", "E-mail"], ["Ann", "Lee", "ann@x.example"]]), [])
check("no tracks: First + Last name, track column not needed", fl["regs"][0]["name"] == "Ann Lee" and fl["columns"]["track"] == "")

# ---------------- C: options ----------------
reg_spec = ([("Negotiate the Deal", None)] * 95 + [("Present and Sell Customer Value", None)] * 42 +
            [("Activate and Deliver Services", None)] * 8 +
            [("Negotiate the Deal", "seller%d@example.com" % i) for i in range(6)] +
            [("Negotiate the Deal", "lead.staff@example.com")] +          # a session lead who also registered
            [("Negotiate the Deal", "not-an-email")])
reg = B.parse_registrations(table(regs_table(reg_spec)), tracks)

def used(plan):
    return {B.track_display(t["track"]): t["roomsUsed"] for t in plan["summary"]}

p0 = B.prepare(ev, reg)
check("no options: every room used (but never more rooms than people)",
      used(p0) == {"Negotiate the Deal": 7, "Present and Sell Customer Value": 7, "Activate and Deliver Services": 3}, str(used(p0)))
check("no options: example.com registrants included", sum(a["email"].endswith("@example.com") for r in p0["rooms"] for a in r["attendees"]) == 6)
p1 = B.prepare(ev, reg, exclude_domains=["example.com"])
skipped = {s["email"]: s["reason"] for s in p1["skipped"]}
check("exclude example.com: 6 skipped, session lead kept as staff",
      sum(r.startswith("Excluded domain") for r in skipped.values()) == 6
      and skipped.get("lead.staff@example.com", "").startswith("Session staff"))
p2 = B.prepare(ev, reg, exclude_domains=["example.com"], min_size=10)
check("min size 10: 95 -> 7 rooms (cap), 42 -> 4, 8 -> 1",
      used(p2) == {"Negotiate the Deal": 7, "Present and Sell Customer Value": 4, "Activate and Deliver Services": 1}, str(used(p2)))
check("min size 10: every room >= 10 where the track has >= 10",
      all(len(r["attendees"]) >= 10 for r in p2["rooms"] if r["track"] != "Activate and Deliver Services"))
p3 = B.prepare(ev, reg, exclude_domains=["example.com"], max_rooms=3)
check("max 3 rooms per track", set(used(p3).values()) == {3}, str(used(p3)))
p4 = B.prepare(ev, reg, exclude_domains=["example.com"], min_size=20, max_rooms=2)
check("min 20 + max 2: 95 -> 2, 42 -> 2, 8 -> 1", list(used(p4).values()) == [2, 2, 1], str(used(p4)))
check("unused rooms reported, their staff not in the CSV",
      len(p4["unusedRooms"]) == 12 and not any(s["email"] in B.build_csv(p4) for r in p4["unusedRooms"] for s in r["staff"]))
csv_text = B.build_csv(p2)
check("CSV byte format matches Webex template (BOM, header, LF)",
      csv_text.startswith("﻿Preassigned session name,Email address\n") and "\r" not in csv_text)
emails = [l.split(",")[1] for l in csv_text.split("\n")[1:] if l]
check("CSV: every email once", len(emails) == len(set(emails)), "%d rows" % len(emails))

# no-track sheet: all rooms one pool
ntr = B.parse_registrations(table([["Name", "Email"]] + [["P%d" % i, "p%d@x.example" % i] for i in range(25)]), [])
pn = B.prepare(nt, ntr, min_size=10)
check("no tracks, 25 people, min 10, 3 rooms -> 2 rooms", used(pn) == {"All sessions": 2}, str(used(pn)))
ok, d = raises(lambda: B.prepare(nt, B.parse_registrations(table([["Name", "Email"], ["A", "bad"]]), [])), "No registrations")
check("error: nothing to assign", ok, d)

# ---------------- auto-numbered rooms (one room per track) ----------------
au = B.parse_staff(table([H, ["Alpha", "Alpha Room", "Lead A", "Sup A", "la@x.example", "sa@x.example"],
                          ["Beta", "Beta 5", "", "", "", ""],
                          ["Gamma", "G1", "", "", "", ""], ["Gamma", "G2", "", "", "", ""]]))
check("single-room tracks become patterns, multi-room tracks don't",
      [r["auto"] for r in au["rooms"]] == [True, True, False, False] and au["rooms"][0]["label"] == "Alpha Room 1"
      and au["rooms"][1]["label"] == "Beta 5", str([r["label"] for r in au["rooms"]]))
au_reg = B.parse_registrations(table(regs_table([("Alpha", None)] * 47 + [("Beta", None)] * 23 + [("Gamma", None)] * 30)),
                               au["tracks"])
pa = B.prepare(au, au_reg)
labels = [r["label"] for r in pa["rooms"]]
check("no options: Alpha 47 -> 4 numbered rooms (~10 each), Beta 23 -> 2 starting at 5",
      labels[:6] == ["Alpha Room 1", "Alpha Room 2", "Alpha Room 3", "Alpha Room 4", "Beta 5", "Beta 6"]
      and labels[6:] == ["G1", "G2"], str(labels))
check("pattern room's lead and support only in the first numbered room",
      [len(r["staff"]) for r in pa["rooms"][:4]] == [2, 0, 0, 0])
pa15 = B.prepare(au, au_reg, min_size=15)
check("min 15: Alpha 47 -> 3, Beta 23 -> 1", used(pa15) == {"Alpha": 3, "Beta": 1, "Gamma": 2}, str(used(pa15)))
pam = B.prepare(au, au_reg, max_rooms=2)
check("max 2 per track caps numbered rooms", used(pam) == {"Alpha": 2, "Beta": 2, "Gamma": 2}, str(used(pam)))
one = B.parse_staff(table([["Name of Breakout Room"], ["Breakout"]]))
po = B.prepare(one, B.parse_registrations(table([["Name", "Email"]] + [["P%d" % i, "p%d@x.example" % i] for i in range(64)]), []),
               min_size=12)
check("whole sheet = one room name: 64 people, min 12 -> Breakout 1..5",
      [r["label"] for r in po["rooms"]] == ["Breakout %d" % i for i in range(1, 6)], str([r["label"] for r in po["rooms"]]))
clash = B.parse_staff(table([H, ["Alpha", "Room", "", "", "", ""], ["Beta", "Room 1", "", "", "", ""], ["Beta", "Room 2", "", "", "", ""]]))
check("numbered names that could clash with another track get the track prefix",
      clash["prefixed"] and clash["rooms"][0]["label"] == "Alpha - Room 1", clash["rooms"][0]["label"])

# ---------------- maximum rooms in total across tracks ----------------
pt = B.prepare(ev, reg, exclude_domains=["example.com"], min_size=10, max_rooms=6, max_scope="total")
check("total 6, min 10: 95/42/8 -> 3/2/1 (next room goes where rooms are fullest)",
      list(used(pt).values()) == [3, 2, 1], str(used(pt)))
pt2 = B.prepare(ev, reg, exclude_domains=["example.com"], max_rooms=10, max_scope="total")
check("total 10, no min: sums to 10, every track has a room", sum(used(pt2).values()) == 10 and min(used(pt2).values()) >= 1,
      str(used(pt2)))
pt3 = B.prepare(ev, reg, exclude_domains=["example.com"], min_size=10, max_rooms=50, max_scope="total")
check("total above what's needed changes nothing", used(pt3) == used(p2), str(used(pt3)))
ok, d = raises(lambda: B.prepare(ev, reg, max_rooms=2, max_scope="total"), "fewer than the 3 tracks")
check("error: total smaller than the number of tracks", ok, d)
check("no tracks: scope is always total", B.prepare(nt, ntr, max_rooms=2, max_scope="track")["options"]["maxScope"] == "total")
pat_t = B.prepare(au, au_reg, max_rooms=5, max_scope="total")
check("total 5 with numbered rooms: 47/23/30 -> 2/1/2", list(used(pat_t).values()) == [2, 1, 2], str(used(pat_t)))

# live plan with numbered rooms: rooms map back to their track, staff stays with room 1
lp_au = B.live_plan(B.read_table(B.build_csv(pa).encode("utf-8"), "a.csv"), au["rooms"],
                    [{"email": a["email"], "name": a["name"]} for r in pa["rooms"] for a in r["attendees"]][::3]
                    + [{"email": "la@x.example", "name": "Lead A"}])
trk = {t["track"]: t for t in lp_au["tracks"]}
check("live plan: numbered rooms keep their track", sorted(trk) == ["Alpha", "Beta", "Gamma"], str(sorted(trk)))
check("live plan: numbered rooms ordered by number, staff in room 1",
      [r["label"] for r in trk["Alpha"]["keep"] + trk["Alpha"]["close"]][0] == "Alpha Room 1"
      and any(s["present"] for k in trk["Alpha"]["keep"] + trk["Alpha"]["close"] for s in k["staff"]))
check("live plan: everyone present ends up in a room",
      sum(t["present"] for t in lp_au["tracks"]) == sum(sum(len(v) for v in t["final"].values()) for t in lp_au["tracks"]))

# ---------------- skipped people in the live plan ----------------
snap_sk = [{"email": a["email"], "name": a["name"]} for r in p2["rooms"] for a in r["attendees"]][:60]
snap_sk += [{"email": "", "name": "Sam Taylor DeskPro"}, {"email": None, "name": "Call-in User_3"},
            {"email": "seller1@example.com", "name": "Seller One"}, {"email": "lead.staff@example.com", "name": "Staff"},
            {"email": "walkin@x.example", "name": "Walk In"}]
lp_sk = B.live_plan(B.read_table(B.build_csv(p2).encode("utf-8"), "p.csv"), ev["rooms"], snap_sk,
                    ignore_domains=["example.com"])
check("skipped: no-email entries listed by name",
      lp_sk["noEmailList"] == ["Call-in User_3", "Sam Taylor DeskPro"], str(lp_sk["noEmailList"]))
check("skipped: excluded-domain attendee listed, session staff not",
      lp_sk["ignoredList"] == [["Seller One", "seller1@example.com"]], str(lp_sk["ignoredList"]))
check("skipped: walk-in still under 'not in the CSV'", lp_sk["notAssigned"] == [["Walk In", "walkin@x.example"]])
check("skipped: not counted in any room",
      sum(t["present"] for t in lp_sk["tracks"]) == 60, str(sum(t["present"] for t in lp_sk["tracks"])))
step = [x for x in B.action_steps(lp_sk) if x.startswith("Not part of this plan")]
check("skipped: one line in the action steps", len(step) == 1 and "2 entries without an email" in step[0]
      and "1 attendee at @example.com" in step[0], step[0] if step else "")

# full app path: the action plan workbook gets a Skipped sheet
import base64
home = tempfile.mkdtemp()
os.environ["HOME"] = home
app._STATE.update(staff=ev, snapshot={"meeting": {"title": "T"}, "rows": snap_sk,
                                       "takenAt": __import__("datetime").datetime.now().astimezone()},
                  options={"excludeDomains": ["example.com"], "minSize": 10})
res = app.build_breakout_plan({"name": "p.csv", "data": base64.b64encode(B.build_csv(p2).encode("utf-8")).decode()})
with open(res["file"], "rb") as f:
    import zipfile as _z
    zz = _z.ZipFile(f); names = zz.namelist(); wb = zz.read("xl/workbook.xml").decode()
check("app: action plan xlsx has a Skipped sheet and the summary line",
      'name="Skipped"' in wb and res["skippedSummary"].startswith("2 entries"), res["skippedSummary"])
sk_back = [r for r in B.read_table(open(res["file"], "rb").read(), "x.xlsx")]
check("app: first sheet (Action plan) mentions the skipped line",
      any("Not part of this plan" in c for r in sk_back for c in r))

# ---------------- During tab with only a host-made CSV (no Before tab) ----------------
def host_csv(seed=1):
    r = random.Random(seed)
    lines = ["Preassigned session name,Email address"]
    for grp, n in (("Negotiate", 7), ("Present", 7), ("Activate", 3)):
        for i in range(1, n + 1):
            room = "%s %d" % (grp, i)
            lines.append("%s,lead.%s%d@example.com" % (room, grp.lower(), i))
            for j in range(r.randint(12, 16)):
                lines.append("%s,%s%d_%d@partner.example" % (room, grp.lower(), i, j))
    return ("\ufeff" + "\n".join(lines) + "\n").encode("utf-8")

hc = host_csv()
app._STATE.update(staff=None, regs=None, regRaw=None, options={}, csv=None, csvName="", liveCsv=None)
info0 = app.assignments_info({"name": "host.csv", "data": base64.b64encode(hc).decode()})
check("CSV only: rooms, people, groups and staff detected",
      info0["mode"] == "csv" and info0["rooms"] == 17 and [g["rooms"] for g in info0["groups"]] == [7, 7, 3]
      and info0["domainPeople"] == 17 and info0["defaults"] == {"domain": "example.com", "minSize": 10},
      "rooms=%s groups=%s staff=%s" % (info0["rooms"], info0["groups"], info0["domainPeople"]))
hrows = B.read_table(hc, "host.csv")
assigned = [x[1] for x in hrows[1:]]
rnd = random.Random(5)
snap_h = [{"email": e, "name": "N " + e} for e in assigned if e.endswith("example.com") or rnd.random() < 0.45]
snap_h += [{"email": "", "name": "Room DeskPro"}, {"email": "boss@example.com", "name": "Host"}]
app._STATE["snapshot"] = {"meeting": {"title": "T"}, "rows": snap_h, "takenAt": __import__("datetime").datetime.now().astimezone()}
res_g = app.build_breakout_plan(settings={"domain": "example.com", "minSize": "10", "group": True})
check("CSV only, grouped: one track per group, nobody moved across groups",
      [t["track"] for t in res_g["tracks"]] == ["Negotiate", "Present", "Activate"]
      and all(m["from"].split()[0] == m["to"].split()[0] for m in res_g["moves"] + res_g["staffMoves"]), str(len(res_g["moves"])))
check("CSV only: example.com people in the CSV are staff (never moved as attendees)",
      not any(m["email"].endswith("example.com") for m in res_g["moves"])
      and all(m["email"].startswith("lead.") for m in res_g["staffMoves"]) and res_g["mode"] == "csv")
check("CSV only: host at example.com not in CSV is skipped, device listed",
      res_g["ignoredList"] == [["Host", "boss@example.com"]] and res_g["noEmailList"] == ["Room DeskPro"])
res_u = app.build_breakout_plan(settings={"domain": "example.com", "minSize": "10", "group": False})
check("CSV only, not grouped: all rooms one pool", [t["trackLabel"] for t in res_u["tracks"]] == ["All sessions"])
res_n = app.build_breakout_plan(settings={"domain": "", "minSize": "10", "group": True})
present_n = sum(t["present"] for t in res_n["tracks"])
check("CSV only, no domain: everyone in the CSV counts as an attendee",
      present_n == len([x for x in snap_h if x["email"] and x["email"] in set(assigned)]), str(present_n))
app._STATE["staff"] = ev
info_ev = app.assignments_info()
check("rooms sheet loaded but CSV from elsewhere -> still CSV mode", info_ev["mode"] == "csv")
app._STATE.update(liveCsv=None, csv=B.build_csv(p2).encode("utf-8"), csvName="mine.csv",
                  options={"excludeDomains": ["example.com"], "minSize": 10})
info_mine = app.assignments_info()
check("CSV from step C + rooms sheet -> sheet mode, from this session",
      info_mine["mode"] == "sheet" and info_mine["fromSession"] and info_mine["name"] == "mine.csv")

# group detection from room names
LBL = ["T1-02: Negotiate (Alex Rivera)", "T1-03: Negotiate (Tom Lindqvist)", "T2-01: Customer Value (Farah Kim)",
       "T2-02: Customer Value (Jo Novak)", "T3-01: Service Delivery (Mark Chen)", "T3-02: Service Delivery (Mona El Sayed)"]
gm, how = B.detect_groups(LBL)
check("groups: 'T1-02: Negotiate (Lead name)' -> Negotiate / Customer Value / Service Delivery",
      how == "name" and [gm[l] for l in LBL] == ["Negotiate"] * 2 + ["Customer Value"] * 2 + ["Service Delivery"] * 2, str(set(gm.values())))
gm2, how2 = B.detect_groups(["T1-01: Alex R", "T1-02: Tom L", "T2-01: Farah K", "T2-02: Jo N"])
check("groups: names differ per room -> fall back to the code (T1, T2)", how2 == "code" and sorted(set(gm2.values())) == ["T1", "T2"])
check("groups: 'Negotiate 1', 'Negotiate - Room 1', 'negotiate 2' (case) still work",
      B.detect_groups(["Negotiate 1", "negotiate 2", "Present 1", "Present 2"])[0]["negotiate 2"] == "Negotiate"
      and B.detect_groups(["Negotiate - Room 1", "Negotiate - Room 2", "Activate - Room 1"])[1] == "name")
check("groups: no grouping in 'Room 1..3' or 'Lobby/Garden/Roof'",
      B.detect_groups(["Room 1", "Room 2", "Room 3"])[1] == "" and B.detect_groups(["Lobby", "Garden", "Roof"])[1] == "")
mrows = [["Preassigned session name", "Email address"]] + [[l, "p%d_%d@x.example" % (i, j)] for i, l in enumerate(LBL) for j in range(12)]
mrows += [[l, "lead%d@example.com" % i] for i, l in enumerate(LBL)]
edited = dict(gm); edited[LBL[2]] = "Negotiate"            # host moves one room to another group
sr = B.rooms_from_csv(mrows, ["example.com"], edited)
check("edited groups are used as given", [r["track"] for r in sr][:3] == ["Negotiate"] * 3)
ok, d = raises(lambda: B.rooms_from_csv(mrows, ["example.com"], dict(gm, **{LBL[0]: ""})), "no group")
check("error: a room left without a group", ok, d)
snap_m = [{"email": "p%d_%d@x.example" % (i, j), "name": "x"} for i in range(6) for j in range(12) if j < (3 if i % 2 else 9)]
snap_m += [{"email": "lead%d@example.com" % i, "name": "Lead %d" % i} for i in range(6)]
lpm = B.live_plan(mrows, B.rooms_from_csv(mrows, ["example.com"], gm), snap_m, min_size=10, ignore_domains=["example.com"])
check("named groups: each group keeps 1 room, staff of the closed room join it (same group)",
      all(t["roomsAfter"] == 1 for t in lpm["tracks"]) and
      all(gm[m["from"]] == gm[m["to"]] for m in lpm["moves"] + lpm["staffMoves"]) and len(lpm["staffMoves"]) == 3,
      str([(t["track"], t["roomsAfter"]) for t in lpm["tracks"]]))
app._STATE.update(staff=None, options={}, csv=None, csvName="")
app.assignments_info({"name": "host.csv", "data": base64.b64encode(hc).decode()})
res_map = app.build_breakout_plan(settings={"domain": "example.com", "minSize": "10",
                                             "groups": {x["label"]: x["group"] for x in info0["roomGroups"]}})
check("app: groups sent from the page are used", [t["track"] for t in res_map["tracks"]] == ["Negotiate", "Present", "Activate"])
res_one = app.build_breakout_plan(settings={"domain": "example.com", "minSize": "10", "groups": None})
check("app: 'one group' from the page -> All rooms", [t["trackLabel"] for t in res_one["tracks"]] == ["All sessions"])

# ---------------- fallback: registration report with track picks ----------------
A1 = "Track 1: Negotiate the Deal - Pricing strategy, business models & profitability"
A2 = "Track 2: Present and Sell Customer Value - Customer stories, sales motions & renewals"
A3 = "Track 3: Activate and Deliver Services - Service activation, onboarding & adoption"
GROUPS3 = [{"name": "Negotiate", "numbers": {"1"}}, {"name": "Customer Value", "numbers": {"2"}},
           {"name": "Service Delivery", "numbers": {"3"}}]
check("suggest: long track answers -> Negotiate / Customer Value / Service Delivery",
      [B.suggest_group(a, GROUPS3) for a in (A1, A2, A3)] == ["Negotiate", "Customer Value", "Service Delivery"])
check("suggest: works from words alone (no room codes) and from 'Track 2' alone",
      [B.suggest_group(a, [dict(g, numbers=set()) for g in GROUPS3]) for a in (A1, A2, A3)] == ["Negotiate", "Customer Value", "Service Delivery"]
      and B.suggest_group("Track 2", GROUPS3) == "Customer Value" and B.suggest_group("Something else", GROUPS3) is None)
check("name matching: accents, case, 'Last, First', brackets; one-word names never match",
      B.name_key("Pike, Jordan") == B.name_key("JORDAN PIKE") and B.name_key("Michał Nowak") == B.name_key("Michal NOWAK")
      and B.name_key("Rhea Calder (RCAL)") == B.name_key("Rhea Calder") and B.name_key("Ben") == "")
reg_hdr = ["CCO_ID", "FIRST_NAME", "LAST_NAME", "EMAIL", "REG_FLAG_STATUS",
           "Q-01-Which breakout session best fits your role and focus?"]
reg = [["This data is strictly for internal usage."], reg_hdr,
       ["jp1", "Jordan", "Pike", "jordan.pike@partner1.example", "UNREG", A3],        # walk-in, matched by email
       ["oa1", "Olga", "Alvarez Garcia", "oalvarezg@partner3.example", "REG", A2],       # joined with another email
       ["ab1", "Anna", "Berg", "p0_11@x.example", "REG", A1],                         # preassigned under this email
       ["bn1", "Ben", "", "ben@else.example", "REG", A1],                             # one word: never by name
       ["nt1", "No", "Track", "no.track@y.example", "PENDING", ""],
       ["sk1", "Skip", "Me", "skip.me@y.example", "REG", "Other / not sure"],
       ["sl1", "Sam", "Lee", "sam.lee@a.example", "REG", A1],
       ["sl2", "Sam", "Lee", "sam.lee@b.example", "REG", A2]]
reg += [["f%d" % i, "Filler", "Person%d" % i, "filler%d@z.example" % i, "REG", (A1, A2, A3)[i % 3]] for i in range(30)]
reg_x = xlsx_rows(reg)
fb = B.parse_fallback(reg_x, GROUPS3)
check("fallback file: title row skipped, First + Last name, track column found (not the status column)",
      fb["columns"]["name"] == "FIRST_NAME + LAST_NAME" and fb["columns"]["email"] == "EMAIL" and fb["trackCol"] == 5
      and len(fb["people"]) == 38 and fb["blank"] == 1, str(fb["columns"]))
ok, d = raises(lambda: B.parse_fallback(reg_x, GROUPS3, track_col=3), "can't be used")
check("fallback file: the email column can't be chosen as the track", ok, d)
fmap = {A1: "Negotiate", A2: "Customer Value", A3: "Service Delivery", "Other / not sure": None}
walk = [("Jordan Pike", "jordan.pike@partner1.example"), ("Olga Alvarez Garcia", "oalvarezg@partner2.example"),
        ("Anna Berg", "anna@home.example"), ("Ben", "ben@home.example"), ("No Track", "no.track@y.example"),
        ("Skip Me", "skip.me@y.example"), ("Sam Lee", "sam@home.example"), ("Not Registered", "nobody@q.example")]
snap_f = snap_m + [{"email": e, "name": n} for n, e in walk]
lpf = B.live_plan(mrows, B.rooms_from_csv(mrows, ["example.com"], gm), snap_f, min_size=10, ignore_domains=["example.com"],
                  fallback={"people": fb["people"], "map": fmap, "source": "reg.xlsx"})
placed = {x["email"]: x for x in lpf["fallbackPlaced"]}
check("fallback: walk-in found by email goes to a room of the track they picked",
      gm.get(placed.get("jordan.pike@partner1.example", {}).get("room")) == "Service Delivery", str(placed.get("jordan.pike@partner1.example")))
check("fallback: found by name (other email) -> their picked track",
      gm.get(placed.get("oalvarezg@partner2.example", {}).get("room")) == "Customer Value"
      and "matched by name" in placed["oalvarezg@partner2.example"]["detail"])
check("fallback: preassigned under another email -> that room",
      placed.get("anna@home.example", {}).get("room") == LBL[0] and "Preassigned as p0_11@x.example" in placed["anna@home.example"]["detail"])
why = lpf["notAssignedWhy"]
check("fallback: one-word name, blank track, unlinked track, ambiguous name and unknown stay out, with a reason",
      sorted(e for _, e in lpf["notAssigned"]) == sorted(["ben@home.example", "no.track@y.example", "skip.me@y.example",
                                                         "sam@home.example", "nobody@q.example"])
      and "Not found" in why["ben@home.example"] and "No track picked" in why["no.track@y.example"]
      and "isn't linked" in why["skip.me@y.example"] and "different tracks" in why["sam@home.example"]
      and "Not found" in why["nobody@q.example"], str(why))
main_moves = [m for m in lpf["moves"] if m["from"] == B.MAIN_SESSION]
check("fallback: every placed person has one move from the main session, in their group, nobody lost",
      len(main_moves) == 3 == len(placed) and all(t["present"] == sum(len(v) for v in t["final"].values()) for t in lpf["tracks"])
      and all(gm[m["to"]] == m["track"] for m in main_moves))
steps_f = B.action_steps(lpf)
check("fallback: action plan explains placed and still-unplaced people",
      any("placed above" in x for x in steps_f) and any("couldn't place them" in x for x in steps_f)
      and any("Move 1 from '%s'" % B.MAIN_SESSION in x for x in steps_f))
lp_nofb = B.live_plan(mrows, B.rooms_from_csv(mrows, ["example.com"], gm), snap_f, min_size=10, ignore_domains=["example.com"])
check("without the fallback file the plan is unchanged (everyone not preassigned stays out)",
      len(lp_nofb["notAssigned"]) == len(walk) and not lp_nofb["fallbackPlaced"] and not any(m["from"] == B.MAIN_SESSION for m in lp_nofb["moves"]))
lp_one = B.live_plan(mrows, B.rooms_from_csv(mrows, ["example.com"], None), snap_f, min_size=10, ignore_domains=["example.com"],
                     fallback={"people": fb["people"], "map": {A1: "", A2: "", A3: ""}, "source": "reg.xlsx"})
check("fallback with one big group: matched people go to the single group", len(lp_one["fallbackPlaced"]) == 3)

# app level: upload in step 4, suggestions, plan + Excel sheet
import zipfile as _zf
app._STATE.update(staff=None, regs=None, regRaw=None, options={}, csv=None, csvName="", fallback=None, fallbackOff=False,
                  liveCsv=(("﻿" + "\n".join(",".join(r) for r in mrows) + "\n").encode("utf-8"), "named.csv"))
app._STATE["snapshot"] = {"meeting": {"title": "T"}, "rows": snap_f, "takenAt": __import__("datetime").datetime.now().astimezone()}
reg_path = os.path.join(tempfile.mkdtemp(), "reg.xlsx")
app.write_xlsx(reg_path, [("Report", reg, [15] * 6, {})])
up_reg = {"name": "Registration report.xlsx", "data": base64.b64encode(open(reg_path, "rb").read()).decode()}
gset = {"domain": "example.com", "minSize": "10", "groups": gm}
fi = app.fallback_info(up_reg, gset)
check("app: fallback upload -> track column and suggested group for each answer",
      fi["loaded"] and fi["trackCol"] == 5 and [g["name"] for g in fi["groups"]] == ["Negotiate", "Customer Value", "Service Delivery"]
      and {a["value"]: a["suggested"] for a in fi["answers"]} == {A1: "Negotiate", A2: "Customer Value", A3: "Service Delivery", "Other / not sure": None},
      str([(a["value"][:12], a["suggested"]) for a in fi["answers"]]))
fi1 = app.fallback_info(None, {"domain": "example.com", "minSize": "10", "groups": None})
check("app: one big group -> every answer suggested to it", all(a["suggested"] == "" for a in fi1["answers"]) and len(fi1["groups"]) == 1)
res_f = app.build_breakout_plan(settings=dict(gset, fallback={"use": True, "trackCol": 5,
                                                              "map": {A1: "Negotiate", A2: "Customer Value", A3: "Negotiate"}}))
check("app: the links chosen on the page are used (Track 3 sent to Negotiate here)",
      next(x for x in res_f["fallbackPlaced"] if x["email"] == "jordan.pike@partner1.example")["track"] == "Negotiate")
z = _zf.ZipFile(res_f["file"])
names_x = z.read("xl/workbook.xml").decode()
sheet5 = z.read("xl/worksheets/sheet5.xml").decode()
z.close()   # Windows can't replace a file that is still open (the next plan may get the same name)
check("app: 'Not preassigned' sheet shows where each was placed and why the rest weren't",
      "Not preassigned" in names_x and "Placed in " in sheet5 and "Stays in the main session" in sheet5 and "How / why" in sheet5)
res_nf = app.build_breakout_plan(settings=dict(gset, fallback=None))
check("app: plan without the fallback still works", not res_nf["fallbackPlaced"] and len(res_nf["notAssigned"]) == len(walk))
app.fallback_info(remove=True)
check("app: 'Don't use this file' removes it", app.fallback_info()["loaded"] is False)
app._STATE.update(fallback=None, fallbackOff=False, liveCsv=None, regRaw=None)

check("device_kind: room devices and browser guests recognized, people not",
      B.device_kind("0000aaaa-1111@rooms.webex.com") == "room" and B.device_kind("x@eu.rooms.webex.com") == "room"
      and B.device_kind("1111bbbb-2222@guest.webex.localhost") == "guest" and B.device_kind("jordan.pike@partner1.example") == ""
      and B.device_kind("someone@webex.com") == "" and B.device_kind("") == "")
snap_d = snap_f + [{"email": "0000aaaa-1111@rooms.webex.com", "name": "Board Room 7"},
                   {"email": "1111bbbb-2222@guest.webex.localhost", "name": "Ben"}]
lpd = B.live_plan(mrows, B.rooms_from_csv(mrows, ["example.com"], gm), snap_d, min_size=10, ignore_domains=["example.com"],
                  fallback={"people": fb["people"], "map": fmap, "source": "reg.xlsx"})
check("devices and guests: skipped with their kind, not in Not preassigned, not placed",
      lpd["deviceList"] == [["Board Room 7", "0000aaaa-1111@rooms.webex.com", "room"], ["Ben", "1111bbbb-2222@guest.webex.localhost", "guest"]]
      and not any("webex" in e for _, e in lpd["notAssigned"]) and len(lpd["notAssigned"]) == len(lpf["notAssigned"]))
check("devices and guests: named in the skipped summary",
      "1 room device" in B.skipped_summary(lpd) and "1 guest who joined from a browser" in B.skipped_summary(lpd), B.skipped_summary(lpd))
check("skipped summary: list joined with commas and 'and'",
      B.skipped_summary({"noEmailList": ["a"], "deviceList": [["r", "r@rooms.webex.com", "room"]], "ignoredList": [["x", "x@example.com"]],
                         "ignoredDomains": ["example.com"]}).count(" and ") == 1)
rows_dev = mrows + [[LBL[0], "board1@rooms.webex.com"]]
lp_dev = B.live_plan(rows_dev, B.rooms_from_csv(rows_dev, ["example.com"], gm), snap_d + [{"email": "board1@rooms.webex.com", "name": "Board"}],
                     min_size=10, ignore_domains=["example.com"])
check("a device named in the CSV is kept in its room (the host put it there)",
      "board1@rooms.webex.com" not in {x[1] for x in lp_dev["deviceList"]}
      and any(e == "board1@rooms.webex.com" for t in lp_dev["tracks"] for v in t["final"].values() for _, e in v))

bad = 0
for trial in range(150):
    rr = random.Random(900 + trial)
    hc_t = host_csv(trial); rows_t = B.read_table(hc_t, "h.csv")
    emails_t = [x[1] for x in rows_t[1:]]
    labels_t = []
    for x in rows_t[1:]:
        if x[0] not in labels_t: labels_t.append(x[0])
    gmap_t = B.detect_groups(labels_t)[0]
    gnames = sorted(set(gmap_t.values()))
    snap_t = [{"email": e, "name": e} for e in emails_t if (e.endswith("example.com") and rr.random() < 0.9) or rr.random() < rr.choice([0.1, 0.5, 1.0])]
    people_t = []
    for i in range(rr.randint(0, 60)):
        e = "walk%d@w.example" % i
        snap_t.append({"email": e, "name": "Walk In%d" % i})
        if rr.random() < 0.8:
            people_t.append({"name": "Walk In%d" % i, "email": e, "answer": rr.choice(gnames + [""])})
    ms = rr.choice([5, 10, 15])
    lp_t = B.live_plan(rows_t, B.rooms_from_csv(rows_t, ["example.com"], gmap_t), snap_t, min_size=ms, ignore_domains=["example.com"],
                       fallback={"people": people_t, "map": {g: g for g in gnames}, "source": "f"})
    for t in lp_t["tracks"]:
        sizes = [len(v) for v in t["final"].values()]
        if sum(sizes) != t["present"]: bad += 1
        if t["present"] >= ms and sizes and min(sizes) < ms: bad += 1
    exp = {p["email"]: p["answer"] for p in people_t if p["answer"]}
    got = {x["email"]: x for x in lp_t["fallbackPlaced"]}
    if set(got) != set(exp): bad += 1
    if any(gmap_t[x["room"]] != exp[x["email"]] for x in got.values()): bad += 1
    if len(got) + len([x for x in lp_t["notAssigned"] if x[1].startswith("walk")]) != len([x for x in snap_t if x["email"].startswith("walk")]): bad += 1
    if any(m["from"] != B.MAIN_SESSION and gmap_t[m["from"]] != gmap_t[m["to"]] for m in lp_t["moves"]): bad += 1
check("150 random fallback plans: placed in picked group, nobody lost, rooms >= minimum", bad == 0, "violations=%d" % bad)

bad = 0
for trial in range(200):
    rr = random.Random(100 + trial)
    hc_t = host_csv(trial); rows_t = B.read_table(hc_t, "h.csv")
    emails_t = [x[1] for x in rows_t[1:]]
    rate = rr.choice([0.1, 0.3, 0.6, 1.0])
    snap_t = [{"email": e, "name": e} for e in emails_t if (e.endswith("example.com") and rr.random() < 0.9) or rr.random() < rate]
    grp = rr.choice([True, False]); ms = rr.choice([5, 10, 15])
    srooms = B.rooms_from_csv(rows_t, ["example.com"], grp)
    lp_t = B.live_plan(rows_t, srooms, snap_t, min_size=ms, ignore_domains=["example.com"])
    for t in lp_t["tracks"]:
        sizes = [len(v) for v in t["final"].values()]
        if sum(sizes) != t["present"]: bad += 1
        if t["present"] >= ms and sizes and min(sizes) < ms: bad += 1
        kept = {k["label"] for k in t["keep"]}
        for c in t["close"]:
            if kept and c["staff"] and c["staffTo"] not in kept: bad += 1
    if any(m["email"].endswith("example.com") for m in lp_t["moves"]): bad += 1
    if grp and any(m["from"].split()[0] != m["to"].split()[0] for m in lp_t["moves"] + lp_t["staffMoves"]): bad += 1
check("200 random host CSVs: nobody lost, rooms >= minimum, staff kept, groups respected", bad == 0, "violations=%d" % bad)

# ---------------- live plan (random attendance) ----------------
csv_rows = B.read_table(B.build_csv(p2).encode("utf-8"), "plan.csv")
att = [e for e in emails if not e.endswith("example.com")]
staff_e = [e for e in emails if e.endswith("example.com")]
bad = 0
for trial in range(300):
    r = random.Random(trial)
    rate = r.choice([0.1, 0.3, 0.5, 0.8, 1.0])
    snap = [{"email": e, "name": "N " + e} for e in att if r.random() < rate]
    snap += [{"email": e, "name": e} for e in staff_e if r.random() < 0.9]
    snap += [{"email": "seller%d@example.com" % i, "name": "S"} for i in range(3)]
    snap += [{"email": "walkin%d@x.example" % i, "name": "W"} for i in range(r.randint(0, 4))]
    ms = r.choice([None, 5, 10])
    lp = B.live_plan(csv_rows, ev["rooms"], snap, min_size=ms, ignore_domains=["example.com"])
    mn = ms or B.DEFAULT_MIN_ROOM
    for t in lp["tracks"]:
        sizes = [len(v) for v in t["final"].values()]
        if sum(sizes) != t["present"]: bad += 1
        if t["present"] >= mn and sizes and min(sizes) < mn: bad += 1
        kept = {k["label"] for k in t["keep"]}
        for c in t["close"]:
            if kept and c["staff"] and c["staffTo"] not in kept: bad += 1
    if any(m["email"].endswith("example.com") for m in lp["moves"]): bad += 1
    if len(lp["notAssigned"]) != len([x for x in snap if x["email"].startswith("walkin")]): bad += 1
check("300 random snapshots: nobody lost, rooms >= minimum, staff stay in track", bad == 0, "violations=%d" % bad)

print("\nRESULT:", "ALL PASS" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
