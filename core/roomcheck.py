"""After breakouts start: who isn't in the room the plan put them in. Also: what changed between two plans."""

import re

MAIN = "Main session"


def _norm(label):
    return re.sub(r"\s+", " ", (label or "").strip()).lower()


def where_people_are(sessions, participants):
    """{email: {"name", "room" or None (main session)}} for everyone in the meeting now, plus the open room names."""
    names = {s.get("id"): str(s.get("name") or "").strip() for s in sessions if isinstance(s, dict)}
    out = {}
    for p in participants:
        if not isinstance(p, dict):
            continue
        email = str(p.get("email") or "").strip().lower()
        st = p.get("state")
        if not email or st not in ("joined", "breakoutSession"):
            continue
        room = None
        if st == "breakoutSession":
            room = names.get(p.get("breakoutSessionId")) or "Unknown session"
        prev = out.get(email)
        if prev and prev["room"] and not room:
            continue          # the same person on two devices: the room connection wins
        out[email] = {"name": str(p.get("displayName") or "").strip(), "room": room}
    return out, [n for n in names.values() if n]


def check_rooms(expected, sessions, participants):
    """expected: {email: {"room": label, "name": name}} from the plan (or the room CSV)."""
    now, open_rooms = where_people_are(sessions, participants)
    exp = {e.strip().lower(): v for e, v in expected.items()}
    labels = []
    for v in exp.values():
        if v["room"] not in labels:
            labels.append(v["room"])
    canon = {_norm(lb): lb for lb in labels}

    def label_of(room):
        return canon.get(_norm(room), room) if room else None

    wrong, in_main, unplanned = [], [], []
    stats = {lb: {"room": lb, "expected": 0, "present": 0, "ok": 0, "elsewhere": 0, "absent": 0} for lb in labels}
    for e, v in exp.items():
        stats[v["room"]]["expected"] += 1
        here = now.get(e)
        if not here:
            stats[v["room"]]["absent"] += 1
            continue
        cur = label_of(here["room"])
        if cur == v["room"]:
            stats[v["room"]]["ok"] += 1
        elif cur is None:
            stats[v["room"]]["elsewhere"] += 1
            in_main.append({"name": here["name"] or v.get("name") or e, "email": e, "shouldBe": v["room"]})
        else:
            stats[v["room"]]["elsewhere"] += 1
            wrong.append({"name": here["name"] or v.get("name") or e, "email": e, "isIn": cur, "shouldBe": v["room"]})
    for e, here in now.items():
        cur = label_of(here["room"])
        if cur in stats:
            stats[cur]["present"] += 1
        if e not in exp and cur:
            unplanned.append({"name": here["name"] or e, "email": e, "isIn": cur,
                              "why": "Not in the plan (joined late, or not registered)"})
    key = lambda x: (x.get("shouldBe") or x.get("isIn") or "", x["name"].lower())
    open_norm = {_norm(r) for r in open_rooms}
    kept = [lb for lb in labels if stats[lb]["expected"]]
    return {
        "wrongRoom": sorted(wrong, key=key), "inMain": sorted(in_main, key=key),
        "unplanned": sorted(unplanned, key=lambda x: (x["isIn"], x["name"].lower())),
        "rooms": [stats[lb] for lb in kept],
        "openRooms": open_rooms,
        "unknownRooms": sorted(r for r in open_rooms if _norm(r) not in canon),
        "missingRooms": [lb for lb in kept if _norm(lb) not in open_norm] if open_rooms else [],
        "inRoomsTotal": sum(1 for x in now.values() if x["room"]),
        "inMainTotal": sum(1 for x in now.values() if not x["room"]),
    }


def plan_digest(lp):
    """What a plan asks the host to do, in a form that can be saved and compared with the next plan."""
    moves = [[m.get("email") or m.get("name"), m.get("name") or m.get("email"), m["from"], m["to"]] for m in lp["moves"]]
    moves += [[m.get("email") or m.get("name"), m.get("name") or m.get("email"), m["from"], m["to"]]
              for m in lp["staffMoves"] if m.get("present")]
    closed = [c["room"] for t in lp["tracks"] for c in t["close"]]
    final = {}
    for t in lp["tracks"]:
        for k in t["keep"]:
            for x in k["staff"] + k.get("extraStaff", []):
                if x.get("email"):
                    final[x["email"].lower()] = {"room": k["label"], "name": x.get("name") or ""}
            for n, e in t["final"][k["label"]]:
                if e:
                    final[e.lower()] = {"room": k["label"], "name": n}
    return {"moves": moves, "closed": closed, "final": final}


def plan_changes(prev, cur):
    """Compare two plan digests. Returns {"lines": [...], "newMoves": [...], "dropped": [...]}."""
    if not prev or not isinstance(prev.get("moves"), list) or not isinstance(prev.get("closed"), list):
        return None
    if any(not isinstance(m, list) or len(m) != 4 for m in prev["moves"]):
        return None
    pm = {(m[0], m[2], m[3]): m for m in prev["moves"]}
    cm = {(m[0], m[2], m[3]): m for m in cur["moves"]}
    new = [cm[k] for k in cm if k not in pm]
    dropped = [pm[k] for k in pm if k not in cm]
    now_closing = [r for r in cur["closed"] if r not in prev["closed"]]
    reopened = [r for r in prev["closed"] if r not in cur["closed"]]
    lines = []
    if new:
        lines.append("%d new move%s" % (len(new), "" if len(new) == 1 else "s"))
    if dropped:
        lines.append("%d earlier move%s no longer needed" % (len(dropped), "" if len(dropped) == 1 else "s"))
    if now_closing:
        lines.append("now also closing " + ", ".join(now_closing))
    if reopened:
        lines.append("keep open after all: " + ", ".join(reopened))
    return {"lines": lines,
            "newMoves": [{"name": m[1], "from": m[2], "to": m[3]} for m in new],
            "dropped": [{"name": m[1], "from": m[2], "to": m[3]} for m in dropped],
            "nowClosing": now_closing, "reopened": reopened}
