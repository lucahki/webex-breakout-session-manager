"""
Post-meeting attendance report (no network access here: app.py fetches the data).

Input is what Webex's REST API returns for an ENDED meeting instance:
  - GET /meetingParticipants?meetingId=<instance>   each person, with
      joinedTime / leftTime            first join and last leave of the meeting
      devices[]                        one entry per connection (joinedTime, leftTime, durationSecond, ...)
      breakoutSessionsAttended[]       {id, name, joinedTime, leftTime} per breakout room stint
  - GET /meetings/<instance>/breakoutSessions        the rooms that were held

build_report() turns that into the sheets of the report workbook, optionally
compared with the room assignment CSV and a registration report.
"""

import datetime as _dt
import re

from . import breakouts

_EPOCH_YEAR = 1971   # Webex uses 1970-01-01T00:00:00Z for "not known yet"


def parse_time(s):
    """Webex ISO time -> aware datetime, or None ('', missing, 1970 placeholder, junk)."""
    if not s or not isinstance(s, str):
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    m = re.match(r"^(.*T\d\d:\d\d:\d\d)\.(\d+)(.*)$", t)
    if m:                                # fractions as exactly 6 digits, for older Pythons
        t = m.group(1) + "." + (m.group(2) + "000000")[:6] + m.group(3)
    try:
        d = _dt.datetime.fromisoformat(t)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    if d.year < _EPOCH_YEAR:
        return None
    return d


def local(d):
    """Aware datetime -> naive local time (what Excel shows)."""
    return d.astimezone().replace(tzinfo=None) if d else None


def union_seconds(intervals):
    """Total seconds covered by [(start, end)], counting overlaps once."""
    spans = sorted((a, b) for a, b in intervals if a and b and b > a)
    total, cur_a, cur_b = 0.0, None, None
    for a, b in spans:
        if cur_b is None or a > cur_b:
            if cur_b is not None:
                total += (cur_b - cur_a).total_seconds()
            cur_a, cur_b = a, b
        elif b > cur_b:
            cur_b = b
    if cur_b is not None:
        total += (cur_b - cur_a).total_seconds()
    return total


def minutes(seconds):
    return round(seconds / 60.0, 1)


def _role(p):
    if p.get("host"):
        return "Host"
    if p.get("coHost"):
        return "Co-host"
    return "Attendee"


_ROLE_RANK = {"Host": 0, "Co-host": 1, "Attendee": 2}


def entry_type(email):
    if not email:
        return "No email (video device or phone dial-in)"
    kind = breakouts.device_kind(email)
    if kind == "room":
        return "Room device"
    if kind == "guest":
        return "Guest (browser, not signed in)"
    return "Person"


def merge_participants(items, meeting_end=None):
    """One record per person (same email = same person; no email = one record each)."""
    people, order = {}, []
    for n, p in enumerate(items or []):
        if not isinstance(p, dict):
            continue
        email = str(p.get("email") or "").strip()
        key = email.lower() if email else "#%d" % n
        rec = people.get(key)
        if rec is None:
            rec = {"name": str(p.get("displayName") or "").strip(), "email": email, "role": "Attendee",
                   "connections": [], "breakouts": [], "joins": [], "lefts": []}
            people[key] = rec
            order.append(key)
        if not rec["name"]:
            rec["name"] = (p.get("displayName") or "").strip()
        role = _role(p)
        if _ROLE_RANK[role] < _ROLE_RANK[rec["role"]]:
            rec["role"] = role
        pj, pl = parse_time(p.get("joinedTime")), parse_time(p.get("leftTime"))
        if pj:
            rec["joins"].append(pj)
        if pl:
            rec["lefts"].append(pl)
        devices = [d for d in (p.get("devices") or []) if isinstance(d, dict)]
        got = False
        for d in devices:
            j, l = parse_time(d.get("joinedTime")), parse_time(d.get("leftTime"))
            if not j:
                continue
            got = True
            rec["connections"].append({
                "joined": j, "left": l or meeting_end,
                "device": d.get("deviceType") or "", "audio": d.get("audioType") or "",
                "callType": d.get("callType") or "",
                "seconds": d.get("durationSecond") if isinstance(d.get("durationSecond"), (int, float)) else None,
                "leftKnown": bool(l)})
        if not got and pj:                       # no device details: use the participant's own times
            rec["connections"].append({"joined": pj, "left": pl or meeting_end, "device": "", "audio": "",
                                       "callType": "", "seconds": None, "leftKnown": bool(pl)})
        for b in (p.get("breakoutSessionsAttended") or []):
            if not isinstance(b, dict):
                continue
            j, l = parse_time(b.get("joinedTime")), parse_time(b.get("leftTime"))
            rec["breakouts"].append({"id": b.get("id") or "", "room": (b.get("name") or "").strip() or "(unnamed session)",
                                     "joined": j, "left": l})
    out = []
    for key in order:
        r = people[key]
        r["connections"].sort(key=lambda c: c["joined"])
        r["breakouts"].sort(key=lambda b: (b["joined"] is None, b["joined"] or _dt.datetime.min.replace(tzinfo=_dt.timezone.utc)))
        # Webex ends a connection's times when the person goes into a breakout session and records the
        # session separately (seen in a real webinar), so the time in the meeting is connections + sessions.
        bo_spans = [(b["joined"], b["left"]) for b in r["breakouts"] if b["joined"] and b["left"]]
        joins = r["joins"] + [c["joined"] for c in r["connections"]] + [a for a, _ in bo_spans]
        lefts = r["lefts"] + [c["left"] for c in r["connections"] if c["left"]] + [b for _, b in bo_spans]
        r["first"] = min(joins) if joins else None
        r["last"] = max(lefts) if lefts else None
        secs = union_seconds([(c["joined"], c["left"]) for c in r["connections"]] + bo_spans)
        if not secs and r["first"] and r["last"]:
            secs = max(0.0, (r["last"] - r["first"]).total_seconds())
        r["seconds"] = secs
        r["breakoutSeconds"] = union_seconds([(b["joined"], b["left"]) for b in r["breakouts"]])
        rooms = []
        for b in r["breakouts"]:
            if b["room"] not in rooms:
                rooms.append(b["room"])
        r["rooms"] = rooms
        r["type"] = entry_type(r["email"])
        out.append(r)
    return out


def _key(s):
    return " ".join((s or "").lower().split())


def build_report(meeting, participants, sessions=None, csv_rooms=None, registrations=None,
                 taken_at=None, notes=()):
    """
    meeting:       {"title", "meetingNumber", "id", "start", "end", ...}
    participants:  raw items from GET /meetingParticipants (ended instance)
    sessions:      raw items from GET /meetings/<id>/breakoutSessions, or None if unavailable
    csv_rooms:     [{"label", "assigned": [emails], "staff": [{"name", "email"}]}] from the room CSV, or None
    registrations: {"people": [{"name", "email", "answer"}], "source", "column"} or None
    Returns {"sheets": [(name, rows, widths, opts)], "summary": {...}}.
    """
    taken_at = taken_at or _dt.datetime.now().astimezone()
    m_start, m_end = parse_time(meeting.get("start")), parse_time(meeting.get("end"))
    people = merge_participants(participants, m_end)
    people.sort(key=lambda r: (_ROLE_RANK[r["role"]], r["type"] != "Person", r["name"].lower(), r["email"].lower()))

    # ---- room CSV --------------------------------------------------------------------------------------
    assigned_room, staff_room, csv_order = {}, {}, []
    for rm in (csv_rooms or []):
        csv_order.append(rm["label"])
        for e in rm.get("assigned") or []:
            assigned_room.setdefault(e.lower(), rm["label"])
        for s in rm.get("staff") or []:
            if s.get("email"):
                staff_room.setdefault(s["email"].lower(), rm["label"])
    have_csv = csv_rooms is not None

    # ---- registrations -----------------------------------------------------------------------------------
    regs = (registrations or {}).get("people") if registrations else None
    reg_by_email, reg_by_name = {}, {}
    for g in regs or []:
        if g.get("email"):
            reg_by_email.setdefault(g["email"].lower(), g)
        k = breakouts.name_key(g.get("name"))
        if k:
            reg_by_name.setdefault(k, []).append(g)

    def reg_match(r):
        if r["email"] and r["email"].lower() in reg_by_email:
            return reg_by_email[r["email"].lower()], "Yes (by email)"
        k = breakouts.name_key(r["name"])
        hits = reg_by_name.get(k) if k else None
        if hits and len(hits) == 1:
            return hits[0], "Yes (by name)"
        if hits:
            return hits[0], "Probably (name matches %d registrations)" % len(hits)
        return None, "No"

    # ---- rooms that were held ----------------------------------------------------------------------------
    held = []                      # labels in display order
    for s in sessions or []:
        if isinstance(s, dict):
            nm = (s.get("name") or "").strip()
            if nm and nm not in held:
                held.append(nm)
    for r in people:
        for rm in r["rooms"]:
            if rm not in held:
                held.append(rm)
    # follow the CSV order where we can
    pos = {_key(l): i for i, l in enumerate(csv_order)}
    first_seen = {l: i for i, l in enumerate(held)}
    held.sort(key=lambda l: (pos.get(_key(l), 10 ** 6), first_seen[l]))

    # ---- Attendees sheet ---------------------------------------------------------------------------------
    head = ["Name", "Email", "Role", "Entry type", "First joined", "Last left", "Minutes in meeting",
            "Minutes in breakout sessions", "Minutes in main session", "Connections", "Breakout sessions attended"]
    widths = [30, 36, 10, 24, 18, 18, 11, 12, 11, 11, 50]
    if have_csv:
        head += ["Preassigned session", "Went to preassigned session?"]
        widths += [36, 30]
    if regs is not None:
        head += ["Registered?", "Track picked"]
        widths += [22, 36]
    att = [head]
    went_count = {"yes": 0, "other": 0, "none": 0}
    matched_regs = set()
    for r in people:
        row = [r["name"], r["email"], r["role"], r["type"], local(r["first"]) or "", local(r["last"]) or "",
               minutes(r["seconds"]), minutes(r["breakoutSeconds"]),
               minutes(max(0.0, r["seconds"] - r["breakoutSeconds"])), len(r["connections"]),
               "; ".join(r["rooms"])]
        if have_csv:
            pre = assigned_room.get(r["email"].lower(), "") if r["email"] else ""
            if not pre:
                went = ""
            elif any(_key(x) == _key(pre) for x in r["rooms"]):
                went = "Yes"
                went_count["yes"] += 1
            elif r["rooms"]:
                went = "No, went to " + "; ".join(r["rooms"])
                went_count["other"] += 1
            else:
                went = "No breakout session"
                went_count["none"] += 1
            row += [pre, went]
        if regs is not None:
            g, how = reg_match(r)
            if g is not None:
                matched_regs.add(id(g))
            row += [how, (g or {}).get("answer", "")]
        att.append(row)

    # ---- Breakout rooms sheet (one row per stint) --------------------------------------------------------
    bhead = ["Session", "Name", "Email", "Joined session", "Left session", "Minutes"]
    bwid = [40, 30, 36, 18, 18, 10]
    if have_csv:
        bhead += ["Preassigned session"]
        bwid += [40]
    brows = []
    room_pos = {_key(l): i for i, l in enumerate(held)}
    for r in people:
        for b in r["breakouts"]:
            secs = (b["left"] - b["joined"]).total_seconds() if b["joined"] and b["left"] and b["left"] > b["joined"] else 0
            row = [b["room"], r["name"], r["email"], local(b["joined"]) or "", local(b["left"]) or "", minutes(secs)]
            if have_csv:
                row.append(assigned_room.get(r["email"].lower(), "") if r["email"] else "")
            brows.append((room_pos.get(_key(b["room"]), 10 ** 6), b["joined"] or m_start, r["name"].lower(), row))
    brows.sort(key=lambda x: (x[0], x[1] or _dt.datetime.min.replace(tzinfo=_dt.timezone.utc), x[2]))
    bsheet = [bhead] + [x[3] for x in brows]

    # ---- Rooms sheet ---------------------------------------------------------------------------------------
    rhead = ["Session", "People who joined", "Average minutes per person", "First joined", "Last left"]
    rwid = [40, 12, 14, 18, 18]
    if have_csv:
        rhead += ["Preassigned", "Preassigned who came", "Came from elsewhere", "Session staff who came",
                  "Session staff not seen"]
        rwid += [12, 14, 14, 40, 40]
    by_room = {}
    for r in people:
        for b in r["breakouts"]:
            by_room.setdefault(_key(b["room"]), {}).setdefault(id(r), (r, []))[1].append(b)
    csv_by_key = {_key(rm["label"]): rm for rm in (csv_rooms or [])}
    rrows = [rhead]
    labels = list(held) + [l for l in csv_order if _key(l) not in {_key(h) for h in held}]
    room_stats = []
    for label in labels:
        k = _key(label)
        visits = by_room.get(k, {})
        secs = [union_seconds([(b["joined"], b["left"]) for b in bs]) for _r, bs in visits.values()]
        joins = [b["joined"] for _r, bs in visits.values() for b in bs if b["joined"]]
        lefts = [b["left"] for _r, bs in visits.values() for b in bs if b["left"]]
        n = len(visits)
        if k in {_key(h) for h in held}:
            shown = label
        else:
            shown = label + (" (not held)" if sessions is not None else " (nobody joined)")
        row = [shown, n,
               minutes(sum(secs) / n) if n else 0, local(min(joins)) if joins else "", local(max(lefts)) if lefts else ""]
        if have_csv:
            rm = csv_by_key.get(k)
            assigned = {e.lower() for e in (rm or {}).get("assigned", [])}
            came = {(r["email"] or "").lower() for r, _bs in visits.values()}
            staff = (rm or {}).get("staff") or []
            seen = [s for s in staff if s.get("email") and s["email"].lower() in came]
            unseen = [s for s in staff if not (s.get("email") and s["email"].lower() in came)]
            row += [len(assigned) if rm else "", len(assigned & came) if rm else "",
                    len(came - assigned) if rm else n,
                    "; ".join(s.get("name") or s["email"] for s in seen),
                    "; ".join(s.get("name") or s.get("email") or "" for s in unseen)]
        rrows.append(row)
        room_stats.append({"room": row[0], "people": n, "avg": row[2]})

    # ---- Connections sheet ---------------------------------------------------------------------------------
    chead = ["Name", "Email", "Joined", "Left", "Minutes", "Device", "Audio", "Call type"]
    crows = [chead]
    for r in people:
        for c in r["connections"]:
            if c["seconds"] is not None:
                secs = c["seconds"]
            elif c["left"] and c["left"] > c["joined"]:
                secs = (c["left"] - c["joined"]).total_seconds()
            else:
                secs = 0
            crows.append([r["name"], r["email"], local(c["joined"]) or "",
                          local(c["left"]) if c["leftKnown"] else "", minutes(secs),
                          c["device"], c["audio"], c["callType"]])

    sheets = [
        ("Attendees", att, widths, {}),
        ("Breakout sessions", bsheet, bwid, {}),
        ("Sessions", rrows, rwid, {}),
        ("Connections", crows, [30, 36, 18, 18, 10, 30, 10, 12], {}),
    ]

    # ---- Registered but didn't join ------------------------------------------------------------------------
    no_show = []
    if regs is not None:
        seen_emails = set()
        nsrows = [["Name", "Email", "Track picked"]]
        for g in regs:
            if id(g) in matched_regs:
                continue
            e = (g.get("email") or "").lower()
            if e and e in seen_emails:
                continue
            seen_emails.add(e)
            nsrows.append([g.get("name") or "", g.get("email") or "", g.get("answer") or ""])
            no_show.append(g)
        sheets.append(("Registered, didn't join", nsrows, [30, 36, 50], {}))

    # ---- About ---------------------------------------------------------------------------------------------
    persons = [r for r in people if r["type"] == "Person"]
    in_rooms = [r for r in people if r["breakouts"]]
    about = [
        ["Field", "Value"],
        ["Meeting", meeting.get("title", "")],
        ["Meeting number", meeting.get("meetingNumber", "")],
        ["Meeting ID", meeting.get("id", "")],
        ["Meeting started", local(m_start) or meeting.get("start", "")],
        ["Meeting ended", local(m_end) or meeting.get("end", "")],
        ["Report taken", taken_at.strftime("%Y-%m-%d %H:%M:%S %Z")],
        ["Times shown in", "This laptop's time zone (%s)" % (taken_at.tzname() or "local")],
        ["Entries", len(people)],
        ["People (with an email, not devices or guests)", len(persons)],
        ["Joined at least one breakout session", len(in_rooms)],
        ["Breakout sessions held", len(held)],
        ["Connections (joins)", len(crows) - 1],
    ]
    if have_csv:
        about += [["Preassigned people who went to their session", went_count["yes"]],
                  ["Preassigned people who went to another session", went_count["other"]],
                  ["Preassigned people in the meeting who joined no session", went_count["none"]]]
    if regs is not None:
        about += [["Registration report", (registrations or {}).get("source", "")],
                  ["Registered but didn't join", len(no_show)]]
    about += [
        ["Minutes in meeting", "Time connected, in the main session or a breakout session, counting overlapping "
                               "connections (e.g. app + phone) once."],
        ["Minutes in main session", "Minutes in meeting minus minutes in breakout sessions."],
        ["Source", "Webex REST API: GET /meetingParticipants and GET /meetings/{id}/breakoutSessions "
                   "for the ended meeting."],
    ]
    for n in notes:
        about.append(["Note", n])
    sheets.append(("About", about, [44, 90], {"freeze": False, "autofilter": False}))

    summary = {
        "entries": len(people), "people": len(persons), "inRooms": len(in_rooms), "rooms": len(held),
        "connections": len(crows) - 1, "roomStats": room_stats,
        "went": went_count if have_csv else None,
        "noShow": len(no_show) if regs is not None else None,
        "noBreakoutData": bool(people) and not in_rooms,
    }
    return {"sheets": sheets, "summary": summary}
