"""The sheets of each workbook the app produces: lists of (name, rows, widths, opts) for xlsx.build_xlsx."""

from . import breakouts
from .meetings import STATE_LABEL

PLAIN = {"freeze": False, "autofilter": False}


def fmt_time(d):
    return d.strftime("%Y-%m-%d %H:%M:%S %Z")


def snapshot_sheets(meeting, snap):
    rows = [["Name", "Email", "Role", "Status"]] + [[r["name"], r["email"], r["role"], r["state"]] for r in snap["rows"]]
    states = ", ".join("%s: %d" % (STATE_LABEL.get(k, k), v) for k, v in sorted(snap["counts"].items()))
    about = [
        ["Field", "Value"],
        ["Meeting", meeting.get("title", "")],
        ["Meeting number", meeting.get("meetingNumber", "")],
        ["Meeting ID", meeting.get("id", "")],
        ["Meeting started", meeting.get("start", "")],
        ["Snapshot taken", fmt_time(snap["takenAt"])],
        ["People in this list", len(snap["rows"])],
        ["Included", "Joined (main session)" + (" + breakout sessions" if snap["includeBreakout"] else "")],
        ["All participant records returned by Webex", sum(snap["counts"].values())],
        ["Breakdown by status", states],
    ]
    return [("Attendees", rows, [32, 40, 12, 18], {}), ("About", about, [40, 70], PLAIN)]


def prepare_sheets(plan, staff_source, regs_source):
    has_tracks = plan["hasTracks"]
    summary = [["Track" if has_tracks else "", "Registrants assigned", "Sessions available", "Sessions used",
                "People per session", "Note"]]
    for t in plan["summary"]:
        size = ("%d" % t["minSize"]) if t["minSize"] == t["maxSize"] else ("%d-%d" % (t["minSize"], t["maxSize"]))
        summary.append([breakouts.track_display(t["track"]), t["registrants"],
                        "numbered" if t["auto"] else t["roomsAvailable"],
                        t["roomsUsed"], size if t["roomsUsed"] else "-", t["note"]])
    o = plan["options"]
    summary += [[""],
                ["Registration rows read", plan["totalRows"]], ["Skipped", len(plan["skipped"])],
                ["Excluded domains", ", ".join("@" + d for d in o["excludeDomains"]) or "none"],
                ["Minimum session size", o["minSize"] or "not set"],
                ["Maximum sessions" + ((" per track" if o["maxScope"] == "track" else " in total") if has_tracks else ""),
                 o["maxRooms"] or "not set"],
                ["Sessions and staff sheet", staff_source],
                ["Registration file", regs_source],
                ["Columns used", "Name: %s | Email: %s%s" % (plan["columns"]["name"], plan["columns"]["email"],
                                                             (" | Track: %s" % plan["columns"]["track"]) if has_tracks else "")]]
    if plan["unusedRooms"]:
        summary.append(["Sessions not used", ", ".join(r["label"] for r in plan["unusedRooms"])])
    room_rows = [["Preassigned session name", "Track", "Session lead", "Session support", "Attendees"]]
    assign_rows = [["Preassigned session name", "Role", "Name", "Email", "Track"]]
    for rm in plan["rooms"]:
        lead = next((x["name"] for x in rm["staff"] if x["role"] == "Session lead"), "")
        sup = next((x["name"] for x in rm["staff"] if x["role"] == "Session support"), "")
        room_rows.append([rm["label"], rm["track"], lead, sup, len(rm["attendees"])])
        for x in rm["staff"]:
            assign_rows.append([rm["label"], x["role"], x["name"], x["email"], rm["track"]])
        for a in rm["attendees"]:
            assign_rows.append([rm["label"], "Attendee", a["name"], a["email"], rm["track"]])
    skipped_rows = [["Row", "Name", "Email", "Track as entered", "Reason"]]
    for x in sorted(plan["skipped"], key=lambda x: x["row"]):
        skipped_rows.append([x["row"], x["name"], x["email_raw"], x["track_raw"], x["reason"]])
    return [
        ("Summary", summary, [36, 22, 16, 12, 16, 50], PLAIN),
        ("Sessions", room_rows, [46, 34, 26, 26, 11], {}),
        ("Assignments", assign_rows, [46, 16, 28, 36, 34], {}),
        ("Skipped", skipped_rows, [7, 28, 36, 34, 52], {}),
    ]


def action_plan_sheets(lp, steps, taken, csv_name, mode, domains, fallback, changes=None):
    step_rows = [["#", "What to do"]] + [[i + 1, st.strip()] for i, st in enumerate(steps)]
    step_rows += [[""], ["", "Based on the snapshot taken %s (%d people in the meeting)." % (taken, lp["presentTotal"])],
                  ["", "Session assignments from %s. %s Minimum session size: %d." % (
                      csv_name, "Session staff and tracks from the sessions sheet (Before the meeting, step 1)." if mode == "sheet"
                      else ("Session staff: people at %s in the CSV." % ", ".join("@" + d for d in domains)
                            if domains else "No session staff (no internal domain set)."), lp["minSize"])],
                  ["", "People who join after the snapshot go to their preassigned session; if that session was deleted, "
                       "they stay in the main session."]]
    if fallback:
        step_rows.append(["", "People not in the CSV were looked up in %s (by email, then by full name), "
                              "using the column '%s' for their track." % (fallback["source"], fallback["column"])])
    if changes and changes.get("previous"):
        step_rows.append(["", "Changes since the plan of %s: %s" % (changes["previous"], "; ".join(changes["lines"]) or "none")])
    move_rows = [["Track", "Name", "Email", "Move from", "Move to", "Reason"]]
    for m in sorted(lp["staffMoves"], key=lambda m: (m["track"], m["from"])):
        move_rows.append([m["track"], m["name"], m["email"], m["from"], m["to"],
                          "%s of closed session%s" % (m["role"], "" if m["present"] else " - move when they join")])
    for m in sorted(lp["moves"], key=lambda m: (m["track"], m["from"], m["to"], m["name"].lower())):
        move_rows.append([m["track"], m["name"], m["email"], m["from"], m["to"], m["why"]])

    def st(x):
        return "%s (%s)" % (x.get("name") or x.get("email"), "here" if x["present"] else "NOT here")
    room_rows = [["Track", "Session", "Status", "Attendees present (before)", "Attendees (after)",
                  "Session lead / staff", "Session support", "Staff joining from closed sessions / staff moving to"]]
    for t in lp["tracks"]:
        for k in t["keep"] + t["close"]:
            lead = "; ".join(st(x) for x in k["staff"] if x.get("role") in ("Session lead", "Session staff"))
            sup = next((st(x) for x in k["staff"] if x.get("role") == "Session support"), "")
            if "after" in k:
                extra = "; ".join("%s from %s" % (st(x), x["fromRoom"]) for x in k.get("extraStaff", []))
            else:
                extra = ("-> " + k["staffTo"]) if k.get("staffTo") else ("stay in main session" if k["staff"] else "")
            room_rows.append([t["track"], k["label"], "Keep" if "after" in k else "Close",
                              k["before"], k.get("after", 0), lead, sup, extra])
    final_rows = [["Session", "Role", "Name", "Email"]]
    for t in lp["tracks"]:
        for k in t["keep"]:
            for x in k["staff"] + k.get("extraStaff", []):
                final_rows.append([k["label"], x.get("role", "Staff") + ("" if x["present"] else " (not here yet)"),
                                   x.get("name"), x.get("email")])
            for n, e in sorted(t["final"][k["label"]], key=lambda x: x[0].lower()):
                final_rows.append([k["label"], "Attendee", n, e])
    na_rows = [["Name", "Email", "Result", "How / why"]]
    na_rows += [[x["name"], x["email"], "Placed in " + x["room"], x["detail"]]
                for x in sorted(lp["fallbackPlaced"], key=lambda x: (x["room"], x["name"].lower()))]
    na_rows += [[n, e, "Stays in the main session",
                 lp["notAssignedWhy"].get(e) or "Not in the CSV (not registered, or joined with a different email)"]
                for n, e in lp["notAssigned"]]
    sk_rows = [["Name", "Email", "Why not in the plan"]]
    sk_rows += [[n, "", "No email - usually a video device or phone dial-in"] for n in lp["noEmailList"]]
    sk_rows += [[n, e, breakouts.DEVICE_REASONS[k]] for n, e, k in lp["deviceList"]]
    sk_rows += [[n, e, "Excluded domain (@%s)" % e.rsplit("@", 1)[-1]] for n, e in lp["ignoredList"]]
    return [
        ("Action plan", step_rows, [5, 150], PLAIN),
        ("Moves", move_rows, [34, 28, 36, 46, 46, 22], {}),
        ("Sessions", room_rows, [34, 46, 9, 14, 12, 32, 32, 60], {}),
        ("Final sessions", final_rows, [46, 26, 28, 36], {}),
        ("Not preassigned", na_rows, [32, 40, 46, 90], {}),
        ("Skipped", sk_rows, [36, 40, 52], {}),
    ]


def room_check_sheets(meeting, check, taken, basis):
    wrong = [["Name", "Email", "Is in", "Should be in"]]
    wrong += [[x["name"], x["email"], x["isIn"], x["shouldBe"]] for x in check["wrongRoom"]]
    wrong += [[x["name"], x["email"], "Main session", x["shouldBe"]] for x in check["inMain"]]
    rooms = [["Session", "Should have", "In the session", "Of those, planned here", "Planned but elsewhere", "Not in the meeting"]]
    rooms += [[r["room"], r["expected"], r["present"], r["ok"], r["elsewhere"], r["absent"]] for r in check["rooms"]]
    extra = [["Name", "Email", "Is in", "Why"]]
    extra += [[x["name"], x["email"], x["isIn"], x["why"]] for x in check["unplanned"]]
    about = [["Field", "Value"], ["Meeting", meeting.get("title", "")], ["Checked", taken], ["Compared with", basis],
             ["Sessions open in Webex", len(check["openRooms"])], ["People in breakout sessions", check["inRoomsTotal"]],
             ["In the main session", check["inMainTotal"]]]
    if check["unknownRooms"]:
        about.append(["Sessions open in Webex but not in the plan", ", ".join(check["unknownRooms"])])
    if check["missingRooms"]:
        about.append(["Sessions in the plan but not open in Webex", ", ".join(check["missingRooms"])])
    return [("To fix", wrong, [30, 38, 46, 46], {}), ("Sessions", rooms, [46, 12, 12, 20, 20, 18], {}),
            ("Not in the plan", extra, [30, 38, 46, 60], {}), ("About", about, [40, 80], PLAIN)]
