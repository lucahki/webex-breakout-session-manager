"""What each button does, for the open event. Files come from and go to the event folder."""

import base64
import datetime as _dt
import re
import time

from core import breakouts, meetings, registrants, report, roomcheck, workbooks
from core.webex import WebexError, PAGE_PAUSE
from core.xlsx import build_xlsx

SNAPSHOT_COOLDOWN = 10   # seconds between snapshots
REPORT_COOLDOWN = 10     # seconds between two reports
REUSE_SNAPSHOT = 10      # "Build plan" reuses a snapshot taken less than this many seconds ago


def decode_upload(up, what):
    if not up or not up.get("data"):
        raise WebexError("Choose the %s file first." % what)
    try:
        data = base64.b64decode(up["data"].split(",", 1)[-1])
    except Exception:
        raise WebexError("Couldn't read the %s file." % what)
    if len(data) > 15 * 1024 * 1024:
        raise WebexError("The %s file is too large." % what)
    return data, up.get("name") or "upload"


def opt_int(v, what, lo=1, hi=10000):
    if v in (None, ""):
        return None
    try:
        n = int(str(v).strip())
    except ValueError:
        raise WebexError("%s must be a whole number (or left empty)." % what)
    if n < lo or n > hi:
        raise WebexError("%s must be between %d and %d (or left empty)." % (what, lo, hi))
    return n


def domains_of(text):
    return [d for d in re.split(r"[,\s;]+", text if isinstance(text, str) else "") if d]


def stamp():
    return _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H.%M.%S")


def plan_error(e):
    return WebexError(str(e))


class Workspace:
    def __init__(self, event, client, saved_files, host_domain=None):
        self.ev = event
        self.client = client
        self.saved = saved_files        # set of paths "Open file" may open
        self.host_domain = host_domain or (lambda: "")   # the connected host's email domain
        self.snapshot = None            # last snapshot this run: {"meeting", "takenAt", "rows", ...}
        self.live_meeting = None
        self.last_check = None

    # ---- helpers -----------------------------------------------------------
    def _save(self, filename, data):
        path = self.ev.write_output(filename, data)
        self.saved.add(path)
        return path

    def _file_out(self, path):
        import os
        return {"file": path, "fileName": os.path.basename(path)}

    def _table(self, kind):
        data, name, _ = self.ev.input(kind)
        if data is None:
            return None, None
        try:
            return breakouts.read_table(data, name), name
        except breakouts.PlanError as e:
            raise plan_error(e)

    # ---- A: rooms and session staff -----------------------------------------
    def staff(self):
        rows, _ = self._table("staff")
        if rows is None:
            return None
        try:
            return breakouts.parse_staff(rows)
        except breakouts.PlanError:
            return None

    def staff_info(self, upload=None, remove=False):
        if remove:
            self.ev.remove_input("staff")
        if upload:
            data, name = decode_upload(upload, "sessions and staff")
            try:
                breakouts.parse_staff(breakouts.read_table(data, name))
            except breakouts.PlanError as e:
                raise plan_error(e)
            self.ev.set_input("staff", data, name)
        st = self.staff()
        if not st:
            return {"loaded": False}
        _, name, _ = self.ev.input("staff")
        rooms = st["rooms"]
        by_track = []
        for t in (st["tracks"] or [""]):
            rs = [r for r in rooms if r["track"] == t]
            by_track.append({"track": t, "rooms": len(rs), "auto": len(rs) == 1 and bool(rs[0].get("auto"))})
        return {"loaded": True, "source": name, "tracks": st["tracks"], "byTrack": by_track,
                "warnings": st["warnings"], "count": len(rooms),
                "rooms": [{"label": r["label"], "track": r["track"], "auto": bool(r.get("auto")),
                           "next": breakouts.numbered_label(r, 1) if r.get("auto") else "",
                           "staff": [s["name"] or s["email"] for s in r["staff"]] +
                                    ["%s (no email)" % n for n in r.get("noEmail", [])]} for r in rooms]}

    # ---- B: registrations ---------------------------------------------------
    def regs(self):
        st = self.staff()
        data, name, _ = self.ev.input("registrations")
        if not st or data is None:
            return None, None
        try:
            return breakouts.parse_registrations(breakouts.read_table(data, name), st["tracks"]), st
        except breakouts.PlanError as e:
            raise plan_error(e)

    def registrations_info(self, upload=None, remove=False):
        if remove:
            self.ev.remove_input("registrations")
        if upload:
            data, name = decode_upload(upload, "registration")
            try:
                table = breakouts.read_table(data, name)
                st = self.staff()
                if st:
                    breakouts.parse_registrations(table, st["tracks"])
                else:
                    breakouts.parse_people(table)
            except breakouts.PlanError as e:
                raise plan_error(e)
            self.ev.set_input("registrations", data, name)
        data, name, finfo = self.ev.input("registrations")
        if data is None:
            return {"loaded": False, "staffLoaded": bool(self.staff())}
        webex = self.ev.data.get("registrationsWebex") if (finfo or {}).get("note") == "webex" else None
        webex = webex if isinstance(webex, dict) else None
        try:
            info, st = self.regs()
        except WebexError as e:
            return {"loaded": True, "source": name, "staffLoaded": True, "error": str(e), "webex": webex}
        if info is None:   # no rooms sheet: still usable during and after the meeting
            people = len(breakouts.parse_people(breakouts.read_table(data, name)))
            return {"loaded": True, "source": name, "staffLoaded": False, "people": people, "webex": webex}
        return {"loaded": True, "source": name, "webex": webex, "staffLoaded": True, "rows": len(info["regs"]), "columns": info["columns"],
                "byTrack": [{"track": t, "count": info["byTrack"].get(t, 0)} for t in (st["tracks"] or [""])],
                "unknownTracks": sorted(info["unknownTracks"].items(), key=lambda kv: -kv[1]),
                "noEmail": info["noEmail"], "hasTracks": bool(st["tracks"])}

    def registrations_from_webex(self, token):
        """Load the registrations of the linked meeting or webinar from Webex, instead of an uploaded export."""
        q = (self.ev.data.get("meeting") or {}).get("query")
        if not q:
            raise WebexError("Link the event to its Webex meeting first (at the top of the page).")
        m = meetings.lookup_meeting(self.client, token, q)
        time.sleep(PAGE_PAUSE)
        fetched = registrants.fetch_registrants(self.client, token, m["seriesId"])
        table = registrants.registrants_table(fetched)
        counts, what = table["counts"], "webinar" if meetings.is_webinar(m) else "meeting"
        if len(table["rows"]) < 2:
            left = counts["pending"] + counts["rejected"]
            raise WebexError("Webex has no approved registrations for this %s%s." % (
                what, " (%d pending or rejected: approve them in Webex first)" % left if left else ""))
        data = build_xlsx([("Registrations", table["rows"], [16, 18, 32, 10, 22] + [30] * len(table["questions"]), {})])
        name = "Webex registrations - %s.xlsx" % stamp()
        st = self.staff()
        try:
            rows = breakouts.read_table(data, name)
            if st:
                breakouts.parse_registrations(rows, st["tracks"])
            else:
                breakouts.parse_people(rows)
        except breakouts.PlanError as e:
            if st and st["tracks"] and "match" in str(e):
                qs = ", ".join("\u201c%s\u201d" % t for t in table["questions"]) or "none"
                raise WebexError("The sessions in step 1 have tracks, but no registration question in Webex has the "
                                 "track names as answers (questions found: %s). Add a question whose answers are: %s; "
                                 "or upload a registration file with a track column." % (qs, "; ".join(st["tracks"])))
            raise plan_error(e)
        self.ev.set_input("registrations", data, name, note="webex")
        self.ev.data["registrationsWebex"] = {"at": workbooks.fmt_time(_dt.datetime.now().astimezone()),
                                              "title": m["title"], "what": what, "approved": counts["approved"],
                                              "pending": counts["pending"], "rejected": counts["rejected"]}
        self.ev.save()
        return self.registrations_info()

    # ---- C: create the room assignments --------------------------------------
    def prepare(self, opts):
        st = self.staff()
        if not st:
            raise WebexError("Load the breakout sessions and staff sheet first (step 1).")
        info, _ = self.regs()
        if not info:
            raise WebexError("Load the registration file first (step 2).")
        exclude = []
        if opts.get("excludeDomain"):
            exclude = domains_of(opts.get("domain"))
            if not exclude:
                raise WebexError("Enter the email domain to leave out, e.g. example.com.")
        min_size = opt_int(opts.get("minSize"), "Minimum session size")
        max_rooms = opt_int(opts.get("maxRooms"), "Maximum number of sessions", hi=breakouts.WEBEX_MAX_SESSIONS)
        scope = "total" if opts.get("maxScope") == "total" else "track"
        try:
            plan = breakouts.prepare(st, info, exclude, min_size, max_rooms, scope)
        except breakouts.PlanError as e:
            raise plan_error(e)
        self.ev.data["settings"]["prepare"] = {"excludeDomain": bool(opts.get("excludeDomain")),
                                               "domain": opts.get("domain") or "", "minSize": opts.get("minSize") or "",
                                               "maxRooms": opts.get("maxRooms") or "", "maxScope": scope}
        self.ev.data["settings"]["planOptions"] = plan["options"]
        s = stamp()
        csv_text = breakouts.build_csv(plan)
        csv_name = "Breakout Session preassignments - %s.csv" % s
        csv_path = self._save(csv_name, csv_text.encode("utf-8"))
        self.ev.set_input("assignments", csv_text.encode("utf-8"), csv_name, note="made")
        self.ev.data["pushed"] = None      # new assignments: they haven't been put in Webex yet
        self.ev.save()
        _, staff_name, _ = self.ev.input("staff")
        _, regs_name, _ = self.ev.input("registrations")
        xlsx_path = self._save("Breakout Session plan - %s.xlsx" % s,
                               build_xlsx(workbooks.prepare_sheets(plan, staff_name, regs_name)))
        reasons = {}
        for x in plan["skipped"]:
            key = x["reason"].split(" (")[0].split(" - ")[0]
            reasons[key] = reasons.get(key, 0) + 1
        return {"summary": plan["summary"], "hasTracks": plan["hasTracks"], "skipped": len(plan["skipped"]),
                "reasons": reasons, "unused": [r["label"] for r in plan["unusedRooms"]],
                "rooms": len(plan["rooms"]),
                "rows": sum(len(r["staff"]) + len(r["attendees"]) for r in plan["rooms"]),
                "csv": csv_path, "csvName": csv_name, "xlsx": xlsx_path,
                "xlsxName": "Breakout Session plan - %s.xlsx" % s}

    # ---- D: send the room assignments to Webex --------------------------------
    def _sessions_from_csv(self):
        rows, name = self._table("assignments")
        if rows is None:
            raise WebexError("Create the session assignments first (step 3), or add the session CSV.")
        try:
            rooms = breakouts.parse_assignment_csv(rows, [])
        except breakouts.PlanError as e:
            raise plan_error(e)
        return [{"name": r["label"], "invitees": list(r["assigned"])} for r in sorted(rooms, key=lambda r: r["order"])], name

    def push_preview(self, token):
        q = (self.ev.data.get("meeting") or {}).get("query")
        if not q:
            raise WebexError("Link the event to its Webex meeting first (at the top of the page).")
        sessions, name = self._sessions_from_csv()
        target = meetings.preassignment_target(self.client, token, q)
        return {"meeting": target["meeting"], "current": target["current"], "csvName": name,
                "webinar": target["webinar"],
                "rooms": len(sessions), "people": sum(len(s["invitees"]) for s in sessions)}

    def push(self, token, meeting_id, send_email):
        sessions, name = self._sessions_from_csv()
        res = meetings.push_preassignments(self.client, token, meeting_id, sessions, send_email)
        self.ev.data["pushed"] = {"at": workbooks.fmt_time(_dt.datetime.now().astimezone()), "meetingId": meeting_id,
                                  "rooms": res["sent"], "people": res["people"], "sendEmail": bool(send_email),
                                  "csvName": name, "problems": res["problems"], "webinar": res["webinar"]}
        self.ev.save()
        return res

    def mark_imported(self, done=True):
        """The host imported the CSV in Webex by hand (step D, first option)."""
        if done:
            _, name, _ = self.ev.input("assignments")
            self.ev.data["pushed"] = {"at": workbooks.fmt_time(_dt.datetime.now().astimezone()), "manual": True,
                                      "csvName": name}
        else:
            self.ev.data["pushed"] = None
        self.ev.save()
        return {"pushed": self.ev.data["pushed"]}

    # ---- the meeting linked to the event --------------------------------------
    def link_meeting(self, token, query):
        m = meetings.lookup_meeting(self.client, token, query)
        self.ev.data["meeting"] = {"query": query.strip(), "title": m["title"], "meetingNumber": m["meetingNumber"],
                                   "id": m["id"], "meetingType": m["meetingType"], "start": m["start"],
                                   "scheduledType": m["scheduledType"], "webcastView": m["webcastView"]}
        self.ev.save()
        return self.ev.data["meeting"]

    def unlink_meeting(self):
        self.ev.data["meeting"] = None
        self.ev.save()

    # ---- during the meeting: snapshot ----------------------------------------
    def find_live(self, token, query=None):
        q = query or (self.ev.data.get("meeting") or {}).get("query")
        if not q:
            raise WebexError("Link the event to its Webex meeting first, or pick it from your live meetings.")
        m = meetings.resolve_live_meeting(self.client, token, q)
        self.live_meeting = m
        return m

    def _take_snapshot(self, token, meeting, include_breakout):
        meetings.refuse_live_webinar(meeting)
        snap = meetings.snapshot(self.client, token, meeting, include_breakout)
        self.client._cooldowns["snapshot"] = snap["takenMono"] = time.monotonic()
        path = self._save("Webex attendees - %s - %s.xlsx" % (meeting.get("title", "meeting"),
                                                                snap["takenAt"].strftime("%Y-%m-%d %H.%M.%S")),
                          build_xlsx(workbooks.snapshot_sheets(meeting, snap)))
        self.snapshot = dict(snap, meeting=meeting, file=path)
        return self.snapshot

    def take_snapshot(self, token, meeting, include_breakout):
        snap = self._take_snapshot(token, meeting, include_breakout)
        return dict(self._file_out(snap["file"]), takenAt=workbooks.fmt_time(snap["takenAt"]), count=len(snap["rows"]),
                    totalReturned=snap["totalReturned"], stateCounts=snap["counts"], rows=snap["rows"])

    # ---- during the meeting: the action plan ----------------------------------
    def _plan_defaults(self):
        o = self.ev.data["settings"].get("planOptions") or {}
        return {"domain": ", ".join(o.get("excludeDomains") or []) or (self.host_domain() if not o else ""),
                "minSize": o.get("minSize") or breakouts.DEFAULT_MIN_ROOM}

    def live_settings(self):
        s = dict(self._plan_defaults())
        s.update({k: v for k, v in self.ev.settings("live").items() if v is not None})
        return s

    def assignments_info(self, upload=None, domain=None):
        if upload:
            data, name = decode_upload(upload, "breakout CSV")
            try:
                breakouts.parse_assignment_csv(breakouts.read_table(data, name), [])
            except breakouts.PlanError as e:
                raise plan_error(e)
            self.ev.set_input("assignments", data, name)
        data, name, info = self.ev.input("assignments")
        st = self.staff()
        out = {"defaults": self._plan_defaults(), "settings": self.live_settings(), "sheetLoaded": bool(st)}
        if data is None:
            return dict(out, loaded=False)
        if domain is None:
            domain = out["settings"]["domain"]
        try:
            ov = breakouts.assignment_overview(breakouts.read_table(data, name), st["rooms"] if st else None, domains_of(domain))
        except breakouts.PlanError as e:
            raise plan_error(e)
        return dict(out, loaded=True, name=name, fromSession=(info or {}).get("note") == "made",
                    mode="sheet" if ov["matchedSheet"] else "csv", **ov)

    def _plan_setup(self, settings, names=None):
        rows, name = self._table("assignments")
        if rows is None:
            raise WebexError("Add the session assignment CSV that was imported into Webex.")
        settings = settings or {}
        saved = self.live_settings()
        domains = domains_of(settings["domain"] if "domain" in settings else saved["domain"])
        min_size = opt_int(settings.get("minSize", saved.get("minSize")), "Minimum session size") or self._plan_defaults()["minSize"]
        st = self.staff()
        try:
            sheet_rooms = st["rooms"] if st else None
            ov = breakouts.assignment_overview(rows, sheet_rooms, domains)
            if ov["matchedSheet"]:
                staff_rooms, mode = sheet_rooms, "sheet"
            else:
                groups = settings["groups"] if "groups" in settings else saved.get("groups", True)
                if not isinstance(groups, dict):
                    groups = bool(settings.get("group", groups)) and bool(ov["groups"])
                staff_rooms = breakouts.rooms_from_csv(rows, domains, groups or None, names)
                mode = "csv"
        except breakouts.PlanError as e:
            raise WebexError(str(e))
        return {"rows": rows, "name": name, "staffRooms": staff_rooms, "mode": mode,
                "domains": domains, "minSize": min_size}

    def _plan_groups(self, setup):
        rooms = breakouts.parse_assignment_csv(setup["rows"], setup["staffRooms"])
        out = []
        for rm in sorted(rooms, key=lambda r: r["order"]):
            g = next((x for x in out if x["name"] == rm["track"]), None)
            if g is None:
                g = {"name": rm["track"], "label": breakouts.track_display(rm["track"]), "labels": []}
                out.append(g)
            g["labels"].append(rm["label"])
        for g in out:
            g["numbers"] = breakouts.group_numbers(g.pop("labels"))
        return out

    @staticmethod
    def _suggest(answers, groups):
        real = [g for g in groups if g["name"]]
        return [dict(a, suggested=groups[0]["name"] if len(groups) == 1 else breakouts.suggest_group(a["value"], real))
                for a in answers]

    def _fallback_source(self):
        if self.ev.settings("live").get("fallbackOff"):
            return None, None
        data, name, _ = self.ev.input("registrations")
        return data, name

    def fallback_info(self, settings=None, track_col=None, use=None):
        if use is not None:
            self.ev.update_settings("live", {"fallbackOff": not use})
        data, name = self._fallback_source()
        if data is None:
            return {"loaded": False, "available": self.ev.input("registrations")[0] is not None}
        groups = []
        if self.ev.input("assignments")[0] is not None:
            try:
                groups = self._plan_groups(self._plan_setup(settings))
            except WebexError:
                groups = []
        if track_col in (None, ""):
            track_col = (self.ev.settings("live").get("fallback") or {}).get("trackCol")
        try:
            table = breakouts.read_table(data, name)
            try:
                fb = breakouts.parse_fallback(table, groups, track_col)
            except breakouts.PlanError:
                if track_col in (None, ""):
                    raise
                fb = breakouts.parse_fallback(table, groups)     # column from an earlier file
        except breakouts.PlanError as e:
            raise plan_error(e)
        saved_map = (self.ev.settings("live").get("fallback") or {}).get("map") or {}
        answers = self._suggest(fb["answers"], groups)
        names = {g["name"] for g in groups}
        for a in answers:
            if a["value"] in saved_map and (saved_map[a["value"]] is None or saved_map[a["value"]] in names):
                a["chosen"] = saved_map[a["value"]]
        return {"loaded": True, "name": name, "people": len(fb["people"]),
                "columns": fb["columns"], "trackCol": fb["trackCol"], "choices": fb["choices"],
                "answers": answers, "blank": fb["blank"],
                "groups": [{"name": g["name"], "label": g["label"]} for g in groups]}

    def _fallback_for_plan(self, setup, fsettings):
        if not fsettings or not fsettings.get("use", True):
            return None
        data, name = self._fallback_source()
        if data is None:
            return None
        groups = self._plan_groups(setup)
        try:
            fb = breakouts.parse_fallback(breakouts.read_table(data, name), groups, fsettings.get("trackCol"))
        except breakouts.PlanError as e:
            raise plan_error(e)
        mapping = fsettings.get("map")
        if not isinstance(mapping, dict):
            mapping = {a["value"]: a["suggested"] for a in self._suggest(fb["answers"], groups)}
        return {"people": fb["people"], "map": mapping, "source": name, "column": fb["columns"]["track"]}

    def save_live_settings(self, settings):
        keep = {k: settings[k] for k in ("domain", "minSize", "groups", "groupsKey") if k in settings}
        if "fallback" in settings and settings["fallback"]:
            keep["fallback"] = {"trackCol": settings["fallback"].get("trackCol"), "map": settings["fallback"].get("map")}
        self.ev.update_settings("live", keep)

    def build_plan(self, token=None, meeting=None, settings=None, use_snapshot=False):
        """Takes a fresh snapshot (unless one was taken seconds ago), then builds the plan."""
        settings = settings or {}
        if not use_snapshot:
            if not meeting:
                raise WebexError("Find the live meeting first.")
            fresh = (self.snapshot and self.snapshot["meeting"].get("id") == meeting.get("id")
                     and time.monotonic() - self.snapshot.get("takenMono", 0) < REUSE_SNAPSHOT)
            if not fresh:
                self._take_snapshot(token, meeting, False)
        snap = self.snapshot
        if not snap:
            raise WebexError("Take a snapshot first, then build the plan.")
        names = {(p.get("email") or "").strip().lower(): p.get("name") for p in snap["rows"]}
        setup = self._plan_setup(settings, names)
        fallback = self._fallback_for_plan(setup, settings.get("fallback"))
        try:
            lp = breakouts.live_plan(setup["rows"], setup["staffRooms"], snap["rows"], min_size=setup["minSize"],
                                     ignore_domains=setup["domains"], fallback=fallback)
        except breakouts.PlanError as e:
            raise WebexError(str(e))
        steps = breakouts.action_steps(lp)
        taken = workbooks.fmt_time(snap["takenAt"])
        digest = roomcheck.plan_digest(lp)
        prev = self.ev.data.get("lastPlan")
        changes = roomcheck.plan_changes(prev, digest) if prev and prev.get("csv") == setup["name"] else None
        if changes:
            changes["previous"] = prev.get("takenAt", "")
        self.save_live_settings(settings)
        self.ev.data["lastPlan"] = dict(digest, takenAt=taken, csv=setup["name"])
        self.ev.save()
        path = self._save("Breakout action plan - %s.xlsx" % stamp(), build_xlsx(workbooks.action_plan_sheets(
            lp, steps, taken, setup["name"], setup["mode"], setup["domains"], fallback, changes)))
        return dict(self._file_out(path), steps=steps,
                    tracks=[{k: v for k, v in t.items() if k != "final"} for t in lp["tracks"]],
                    moves=lp["moves"], staffMoves=lp["staffMoves"], notAssigned=lp["notAssigned"],
                    warnings=lp["warnings"], fallbackPlaced=lp["fallbackPlaced"], notAssignedWhy=lp["notAssignedWhy"],
                    fallbackSource=lp["fallbackSource"], takenAt=taken, presentTotal=lp["presentTotal"],
                    ignoredPresent=lp["ignoredPresent"], minSize=lp["minSize"], noEmailPresent=lp["noEmailPresent"],
                    noEmailList=lp["noEmailList"], ignoredList=lp["ignoredList"], deviceList=lp["deviceList"],
                    skippedSummary=breakouts.skipped_summary(lp), csvName=setup["name"], mode=setup["mode"],
                    changes=changes)

    # ---- during the meeting: check the rooms after breakouts start --------------
    def _expected_rooms(self):
        last = self.ev.data.get("lastPlan")
        if last and last.get("final"):
            return last["final"], "the action plan of %s" % last.get("takenAt", "")
        rows, name = self._table("assignments")
        if rows is None:
            raise WebexError("Add the session CSV (or build the action plan) first, so there is something to compare with.")
        rooms = breakouts.parse_assignment_csv(rows, [])
        return {e: {"room": r["label"], "name": ""} for r in rooms for e in r["assigned"]}, "the session CSV %s" % name

    def check_rooms(self, token, meeting):
        if not meeting or not meeting.get("id"):
            raise WebexError("Find the live meeting first.")
        meetings.refuse_live_webinar(meeting)
        expected, basis = self._expected_rooms()
        sessions = meetings.breakout_sessions(self.client, token, meeting["id"])
        import time as _t
        _t.sleep(PAGE_PAUSE)
        people = meetings.participants(self.client, token, meeting["id"])
        res = roomcheck.check_rooms(expected, sessions, people)
        taken = workbooks.fmt_time(_dt.datetime.now().astimezone())
        path = self._save("Session check - %s.xlsx" % stamp(),
                          build_xlsx(workbooks.room_check_sheets(meeting, res, taken, basis)))
        return dict(res, **self._file_out(path), takenAt=taken, basis=basis)

    # ---- after the meeting: attendance report ------------------------------------
    def _report_kind(self, which):
        """The report uses its own file when one was chosen in the After tab, else the event's."""
        own = {"csv": "reportAssignments", "regs": "reportRegistrations"}[which]
        return own if self.ev.data["files"].get(own) else {"csv": "assignments", "regs": "registrations"}[which]

    def report_file(self, which, upload=None, remove=False):
        own = {"csv": "reportAssignments", "regs": "reportRegistrations"}[which]
        if remove:
            self.ev.remove_input(own)
        if upload:
            data, name = decode_upload(upload, "session CSV" if which == "csv" else "registration")
            try:
                table = breakouts.read_table(data, name)
                if which == "csv":
                    breakouts.parse_assignment_csv(table, [])
                else:
                    breakouts.parse_people(table)
            except breakouts.PlanError as e:
                raise plan_error(e)
            self.ev.set_input(own, data, name)
        return self.report_sources()

    def _report_csv_rooms(self, domain):
        rows, name = self._table(self._report_kind("csv"))
        if rows is None:
            return None, ""
        st = self.staff()
        try:
            sheet_rooms = st["rooms"] if st else None
            ov = breakouts.assignment_overview(rows, sheet_rooms, domains_of(domain))
            staff_rooms = sheet_rooms if ov["matchedSheet"] else breakouts.rooms_from_csv(rows, domains_of(domain))
            rooms = breakouts.parse_assignment_csv(rows, staff_rooms)
        except breakouts.PlanError as e:
            raise plan_error(e)
        return [{"label": r["label"], "assigned": r["assigned"],
                 "staff": [{"name": s.get("name") or "", "email": s.get("email") or ""} for s in r["staff"]]}
                for r in rooms], name

    def _report_regs(self):
        table, name = self._table(self._report_kind("regs"))
        if table is None:
            return None
        try:
            try:
                fb = breakouts.parse_fallback(table)
                return {"people": fb["people"], "source": name, "column": fb["columns"]["track"]}
            except breakouts.PlanError:
                return {"people": breakouts.parse_people(table), "source": name, "column": ""}
        except breakouts.PlanError as e:
            raise plan_error(e)

    def report_sources(self):
        out = {"defaultDomain": self.live_settings()["domain"]}
        rows, name = self._table(self._report_kind("csv"))
        if rows is not None:
            rooms = breakouts.parse_assignment_csv(rows, [])
            out["csv"] = {"name": name, "rooms": len(rooms), "people": len({e for r in rooms for e in r["assigned"]}),
                          "own": self._report_kind("csv") == "reportAssignments"}
        try:
            regs = self._report_regs()
        except WebexError as e:
            regs, out["regsError"] = None, str(e)
        if regs is not None:
            out["regs"] = {"name": regs["source"], "people": len(regs["people"]), "column": regs["column"],
                           "own": self._report_kind("regs") == "reportRegistrations"}
        return out

    def attendance_report(self, token, meeting, compare=None):
        compare = compare or {}
        mid = meeting.get("id") or ""
        notes = []
        if meeting.get("state") and meeting["state"] != "ended":
            notes.append("This meeting wasn't marked as ended when the report was taken; times may be incomplete.")
        sessions = None
        try:
            sessions = meetings.breakout_sessions(self.client, token, mid)
        except WebexError as e:
            meetings.reraise_if_serious(e)
            notes.append("Webex didn't return the list of breakout sessions, so sessions nobody joined aren't listed. (%s)" % e)
        import time as _t
        _t.sleep(PAGE_PAUSE)
        people = meetings.participants(self.client, token, mid)
        csv_rooms, csv_name = (None, "")
        if compare.get("useCsv", True):
            csv_rooms, csv_name = self._report_csv_rooms(compare.get("domain", self.live_settings()["domain"]))
        regs = self._report_regs() if compare.get("useRegs", True) else None
        if csv_name:
            notes.append("Compared with the session CSV '%s'." % csv_name)
        taken_at = _dt.datetime.now().astimezone()
        built = report.build_report(meeting, people, sessions, csv_rooms, regs, taken_at, notes)
        fname = "Meeting report - %s - %s.xlsx" % (meeting.get("title", "meeting"), taken_at.strftime("%Y-%m-%d %H.%M.%S"))
        path = self._save(fname, build_xlsx(built["sheets"]))
        return dict(built["summary"], **self._file_out(path), records=len(people), csvName=csv_name,
                    regsName=(regs or {}).get("source", ""), notes=notes, sheets=[s[0] for s in built["sheets"]])
