"""Webex meetings: find meetings, take attendee snapshots, read and set breakout sessions.

Every function takes the WebexClient and the token; nothing is stored here.
"""

import datetime as _dt
import re
import time
import urllib.parse

from .webex import WebexError, PAGE_PAUSE

PAGE_SIZE = 100       # API maximum
ENDED_DAYS = 30       # "Show my recent meetings" looks this far back
SERIES_DAYS = 90      # a meeting number looks this far back for its ended sessions
MAX_SESSIONS = 100    # Webex limit on breakout sessions per meeting

STATE_LABEL = {"joined": "In meeting", "breakoutSession": "In breakout session",
               "lobby": "In lobby", "end": "Left"}


def meeting_summary(m, how=""):
    return {
        "id": m.get("id"),
        "title": m.get("title") or "(untitled meeting)",
        "meetingNumber": m.get("meetingNumber") or "",
        "start": m.get("start") or "",
        "end": m.get("end") or "",
        "state": m.get("state") or "",
        "meetingType": m.get("meetingType") or "",
        "hostEmail": m.get("hostEmail") or "",
        "scheduledType": m.get("scheduledType") or "",
        "webLink": m.get("webLink") or "",
        "how": how,
    }


def digits(s):
    return re.sub(r"\D", "", s or "")


def _parse_query(query):
    query = (query or "").strip()
    if not query:
        raise WebexError("Enter the meeting number or the meeting link.")
    is_link = query.lower().startswith("http") or "webex.com" in query.lower()
    number = "" if is_link else digits(query)
    if not is_link and len(number) < 6:
        raise WebexError("That doesn't look like a Webex meeting number.")
    return query, is_link, number


def reraise_if_serious(e):
    """Lookups may skip a 'not found' style error and try the next method, but
    rate limits, server errors, network errors and time-outs stop everything."""
    if e.status is None or e.status == 429 or e.status >= 500 or e.status == 401:
        raise e


def get_me(client, token):
    me, _ = client.get(token, "/people/me")
    emails = me.get("emails") or [""]
    return {"displayName": me.get("displayName", ""), "email": emails[0]}


def list_live_meetings(client, token):
    items = client.get_all(token, "/meetings", {"meetingType": "meeting", "state": "inProgress", "max": 100})
    items.sort(key=lambda m: m.get("start") or "", reverse=True)
    return [meeting_summary(m, "live") for m in items]


def lookup_meeting(client, token, query):
    """The meeting (series or scheduled meeting) for a number or link, without looking for instances."""
    query, is_link, number = _parse_query(query)
    data, _ = client.get(token, "/meetings", {"webLink": query} if is_link else {"meetingNumber": number})
    found = data.get("items") or []
    if not found:
        raise WebexError("No meeting found for '%s'. Use the number of a meeting you host." % query)
    return meeting_summary(found[0], "scheduled")


def resolve_live_meeting(client, token, query):
    """Turn a meeting number or link into the live meeting instance to snapshot."""
    query, is_link, number = _parse_query(query)

    # 1) Is it in the list of live meetings you host?
    if number:
        try:
            for m in list_live_meetings(client, token):
                if digits(m["meetingNumber"]) == number:
                    return m
        except WebexError as e:
            reraise_if_serious(e)

    # 2) Look the meeting up, then find its in-progress instance.
    data, _ = client.get(token, "/meetings", {"webLink": query} if is_link else {"meetingNumber": number})
    found = data.get("items") or []
    if not found:
        raise WebexError("No meeting found for '%s'. Use the number of a meeting you host." % query)
    m = found[0]

    if number == "" and m.get("meetingNumber"):
        number = digits(m["meetingNumber"])
        try:
            for live in list_live_meetings(client, token):
                if digits(live["meetingNumber"]) == number:
                    return live
        except WebexError as e:
            reraise_if_serious(e)

    series_id = m.get("meetingSeriesId") or (m.get("id") if m.get("meetingType") == "meetingSeries" else None)
    if series_id and m.get("scheduledType") != "personalRoomMeeting":
        try:
            inst, _ = client.get(token, "/meetings", {"meetingSeriesId": series_id, "meetingType": "meeting",
                                                      "state": "inProgress", "max": 10})
            live = inst.get("items") or []
            if live:
                live.sort(key=lambda x: x.get("start") or "", reverse=True)
                return meeting_summary(live[0], "live")
        except WebexError as e:
            reraise_if_serious(e)

    if m.get("scheduledType") == "personalRoomMeeting":
        raise WebexError(
            "This is a Personal Room. Webex can only look it up once it appears in "
            "your live meetings list (up to ~15 minutes after it starts). "
            "Click 'Show my live meetings' and pick it from there.")

    # 3) Fallback: give the participants API the scheduled meeting / series id;
    #    Webex then uses the latest session of that meeting.
    return meeting_summary(m, "latest")


def _role(p):
    if p.get("host"):
        return "Host"
    if p.get("coHost"):
        return "Co-host"
    return "Attendee"


def participants(client, token, meeting_id):
    return client.get_all(token, "/meetingParticipants", {"meetingId": meeting_id, "max": PAGE_SIZE})


def snapshot(client, token, meeting, include_breakout):
    """Everyone in the meeting right now. Returns {takenAt, rows, counts, totalReturned, raw}."""
    taken_at = _dt.datetime.now().astimezone()
    items = participants(client, token, meeting["id"])
    return snapshot_from(items, taken_at, include_breakout)


def snapshot_from(items, taken_at, include_breakout):
    wanted = {"joined"} | ({"breakoutSession"} if include_breakout else set())
    counts = {}
    rows, seen_ids, seen_emails = [], set(), set()
    for p in items:
        if not isinstance(p, dict):
            continue
        st = p.get("state") or "unknown"
        counts[st] = counts.get(st, 0) + 1
        if st not in wanted:
            continue
        pid = p.get("id")
        email = str(p.get("email") or "").strip()
        if pid in seen_ids or (email and email.lower() in seen_emails):
            continue
        seen_ids.add(pid)
        if email:
            seen_emails.add(email.lower())
        rows.append({"name": str(p.get("displayName") or "").strip(), "email": email,
                     "role": _role(p), "state": STATE_LABEL.get(st, st)})
    rows.sort(key=lambda r: (r["role"] == "Attendee", r["name"].lower()))
    return {"takenAt": taken_at, "rows": rows, "counts": counts, "totalReturned": len(items),
            "includeBreakout": bool(include_breakout)}


# ---- after the meeting -------------------------------------------------------

def _iso_utc(d):
    return d.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ended_params(days):
    now = _dt.datetime.now(_dt.timezone.utc)
    return {"meetingType": "meeting", "state": "ended", "max": 100,
            "from": _iso_utc(now - _dt.timedelta(days=days)), "to": _iso_utc(now)}


def _newest_first(items):
    items.sort(key=lambda m: m.get("start") or "", reverse=True)
    return [meeting_summary(m, "ended") for m in items]


def list_ended_meetings(client, token, days=ENDED_DAYS):
    """Meetings you hosted that ended in the last `days` days, newest first."""
    return _newest_first(client.get_all(token, "/meetings", _ended_params(days)))


def find_ended_meetings(client, token, query):
    """The ended sessions of a meeting number or link (newest first)."""
    query, is_link, number = _parse_query(query)
    data, _ = client.get(token, "/meetings", {"webLink": query} if is_link else {"meetingNumber": number})
    found = data.get("items") or []
    m = found[0] if found else None
    if m and m.get("meetingType") == "meeting" and m.get("state") == "ended":
        return [meeting_summary(m, "ended")]
    if m and not number:
        number = digits(m.get("meetingNumber"))
    series_id = (m.get("meetingSeriesId") or (m.get("id") if m.get("meetingType") == "meetingSeries" else None)) if m else None
    if series_id and m.get("scheduledType") != "personalRoomMeeting":
        params = dict(_ended_params(SERIES_DAYS), meetingSeriesId=series_id)
        try:
            items = client.get_all(token, "/meetings", params)
            if items:
                return _newest_first(items)
        except WebexError as e:
            reraise_if_serious(e)
    # Personal Rooms (and anything else): look through your recent ended meetings.
    if number:
        time.sleep(PAGE_PAUSE)
        hits = [x for x in list_ended_meetings(client, token) if digits(x["meetingNumber"]) == number]
        if hits:
            return hits
    if not m:
        raise WebexError("No meeting found for '%s'. Use the number of a meeting you host." % query)
    raise WebexError("Webex has no ended session of this meeting in the last %d days. A meeting appears "
                     "about 15 minutes after it ends." % (ENDED_DAYS if not series_id else SERIES_DAYS))


# ---- breakout sessions ---------------------------------------------------------

def breakout_sessions(client, token, meeting_id):
    """Scheduled meeting: the preassigned sessions. Live instance: the sessions open now.
    Ended instance: the sessions that were held."""
    data, _ = client.get(token, "/meetings/%s/breakoutSessions" % urllib.parse.quote(meeting_id or "", safe=""))
    return data.get("items") or []


def preassignment_target(client, token, query):
    """The scheduled meeting whose breakout sessions can be set, plus what it has now."""
    m = lookup_meeting(client, token, query)
    if m["scheduledType"] == "webinar":
        raise WebexError("This is a Webex Webinar. This version is made for Webex Meetings: in a webinar, Webex "
                         "turns preassigned attendees into panelists, so the app doesn't send preassignments to webinars.")
    if m["scheduledType"] == "personalRoomMeeting":
        raise WebexError("Webex can't preassign breakout sessions for a Personal Room meeting. "
                         "Use a scheduled meeting, or import the CSV by hand.")
    if m["state"] in ("inProgress", "ended") and m["meetingType"] == "meeting":
        raise WebexError("This meeting has already started, and Webex only accepts preassignments "
                         "before the meeting starts.")
    if m["state"] == "inProgress":
        raise WebexError("This meeting is running right now. Webex only accepts preassignments before "
                         "the meeting starts.")
    time.sleep(PAGE_PAUSE)
    try:
        current = breakout_sessions(client, token, m["id"])
    except WebexError as e:
        reraise_if_serious(e)
        current = []
    return {"meeting": m, "current": [{"name": s.get("name") or "", "invitees": len(s.get("invitees") or [])}
                                      for s in current]}


def push_preassignments(client, token, meeting_id, sessions, send_email):
    """Set the meeting's breakout sessions. sessions: [{"name", "invitees": [emails]}].
    Then read them back and compare. Returns {"sent", "readBack", "problems"}."""
    if not sessions:
        raise WebexError("There are no sessions to send.")
    if len(sessions) > MAX_SESSIONS:
        raise WebexError("Webex allows at most %d breakout sessions; this plan has %d." % (MAX_SESSIONS, len(sessions)))
    seen, names = {}, set()
    for s in sessions:
        name = (s.get("name") or "").strip()
        if not name:
            raise WebexError("A session has no name; give every session a name in the CSV.")
        if name.lower() in names:
            raise WebexError("The session name '%s' is used twice; Webex needs a different name for each session." % name)
        names.add(name.lower())
        for e in s["invitees"]:
            k = e.strip().lower()
            if k in seen:
                raise WebexError("%s is in two sessions (%s and %s); Webex allows one session per person."
                                 % (e, seen[k], s["name"]))
            seen[k] = s["name"]
    body = {"sendEmail": bool(send_email),
            "items": [{"name": s["name"], "invitees": list(s["invitees"])} for s in sessions]}
    client.put_json(token, "/meetings/%s/breakoutSessions" % urllib.parse.quote(meeting_id, safe=""), body)
    time.sleep(PAGE_PAUSE)
    back = breakout_sessions(client, token, meeting_id)
    got = {str(s.get("name") or "").strip().lower(): {str(e).strip().lower() for e in (s.get("invitees") or [])}
           for s in back if isinstance(s, dict)}
    shown = {str(s.get("name") or "").strip().lower(): str(s.get("name") or "").strip() for s in back if isinstance(s, dict)}
    problems = []
    for s in sessions:
        want = {e.strip().lower() for e in s["invitees"]}
        have = got.get(s["name"].strip().lower())
        if have is None:
            problems.append("Session '%s' isn't in Webex." % s["name"])
        elif have != want:
            problems.append("Session '%s': Webex has %d people, the plan has %d." % (s["name"], len(have), len(want)))
    extra = sorted(shown[k] for k in set(got) - {s["name"].strip().lower() for s in sessions})
    if extra:
        problems.append("Webex also has these sessions, which aren't in the plan: %s." % ", ".join(extra))
    return {"sent": len(sessions), "people": len(seen), "readBack": len(back), "problems": problems}
