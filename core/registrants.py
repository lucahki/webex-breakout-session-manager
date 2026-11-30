"""Registrations straight from Webex, as the same kind of table an uploaded registration export gives.

GET /meetings/{seriesId}/registration   the form: custom question titles and their options
GET /meetings/{seriesId}/registrants    who registered, with their answers

Webex only returns registrants for a registration-time window (7 days by default, at most 90 per
request), and doesn't document paging past 100. So the app asks for 90-day windows covering the
past year, and splits a window in half when it comes back with exactly 100 people and no next page.
Every call is bounded: at most MAX_REQUESTS requests.
"""

import datetime as _dt
import time
import urllib.parse

from .webex import WebexError, PAGE_PAUSE

PAGE_SIZE = 100          # API maximum
WINDOW_DAYS = 89         # Webex allows at most 90 days per request
LOOKBACK_DAYS = 365      # registrations older than this aren't fetched
MAX_REQUESTS = 40        # hard cap for one click (form + windows + splits)
MAX_SPLITS = 9           # a 89-day window split 9 times is about 4 hours
HEADER = ["First Name", "Last Name", "Email", "Status", "Registered"]


def _iso(d):
    return d.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _path(series_id, tail):
    return "/meetings/%s/%s" % (urllib.parse.quote(series_id or "", safe=""), tail)


class _Budget:
    def __init__(self, client, token):
        self.client, self.token, self.used = client, token, 0

    def get_all(self, path, params):
        if self.used >= MAX_REQUESTS:
            raise WebexError("Stopped after %d requests: Webex returned more registrations than this app can "
                             "fetch in one go. Download the registration report from Webex and upload it instead."
                             % self.used)
        if self.used:
            time.sleep(PAGE_PAUSE)
        self.used += 1
        return self.client.get_all(self.token, path, params)


def registration_form(client, token, series_id):
    """[{"id", "question", "options": {optionId: text}}] for the custom questions."""
    try:
        form, _ = client.get(token, _path(series_id, "registration"))
    except WebexError as e:
        if e.status == 404:
            raise WebexError("Webex has no registration form for this meeting or webinar. Turn on registration "
                             "for it in Webex, or upload the registration export instead.", e.status)
        if e.status == 400:
            raise WebexError("Webex couldn't give the registrations of this meeting or webinar (registration may "
                             "be off). Upload the registration export instead. (%s)" % e, e.status)
        raise
    out = []
    for q in form.get("customizedQuestions") or []:
        if not isinstance(q, dict):
            continue
        opts = {str(o.get("id")): str(o.get("value") or "").strip()
                for o in (q.get("options") or []) if isinstance(o, dict)}
        out.append({"id": str(q.get("id")), "question": str(q.get("question") or "").strip(), "options": opts})
    return out


def _fetch_window(budget, series_id, a, b, depth, found):
    items = budget.get_all(_path(series_id, "registrants"),
                           {"max": PAGE_SIZE, "registrationTimeFrom": _iso(a), "registrationTimeTo": _iso(b)})
    for r in items:
        if isinstance(r, dict):
            key = r.get("id") or (str(r.get("email") or "").lower(), r.get("registrationTime"))
            found[key] = r
    if len(items) == PAGE_SIZE:       # maybe cut off at one page: ask again in two halves
        if depth >= MAX_SPLITS:
            raise WebexError("More than %d people registered within a few hours, and Webex didn't page them. "
                             "Download the registration report from Webex and upload it instead." % PAGE_SIZE)
        mid = a + (b - a) / 2
        _fetch_window(budget, series_id, a, mid, depth + 1, found)
        _fetch_window(budget, series_id, mid, b, depth + 1, found)


def fetch_registrants(client, token, series_id, now=None):
    """Everyone who registered in the past year. Returns {"questions", "registrants", "requests"}."""
    if not series_id:
        raise WebexError("Webex keeps registrations on the meeting series, and this meeting has none.")
    questions = registration_form(client, token, series_id)
    budget = _Budget(client, token)
    budget.used = 1
    end = (now or _dt.datetime.now(_dt.timezone.utc)) + _dt.timedelta(days=1)
    start = end - _dt.timedelta(days=LOOKBACK_DAYS)
    found = {}
    b = end
    while b > start:
        a = max(start, b - _dt.timedelta(days=WINDOW_DAYS))
        _fetch_window(budget, series_id, a, b, 0, found)
        b = a
    return {"questions": questions, "registrants": list(found.values()), "requests": budget.used}


def _answer_text(entry, options):
    parts = []
    for ans in (entry.get("answers") or []):
        if not isinstance(ans, dict):
            continue
        text = str(ans.get("answer") or "").strip() or options.get(str(ans.get("optionId")), "")
        if text:
            parts.append(text)
    return "; ".join(parts)


def registrants_table(fetched):
    """The registrations as rows (header first), plus counts. Only approved registrations are kept:
    pending ones aren't approved yet and rejected ones won't be let in."""
    questions = fetched["questions"]
    titles, used = [], set()
    for q in questions:
        t = q["question"] or "Question"
        n, base = 2, t
        while t.lower() in used or t.lower() in (h.lower() for h in HEADER):
            t = "%s (%d)" % (base, n)
            n += 1
        used.add(t.lower())
        titles.append(t)
    rows = [HEADER + titles]
    counts = {"approved": 0, "pending": 0, "rejected": 0, "other": 0}
    regs = sorted(fetched["registrants"], key=lambda r: str(r.get("registrationTime") or ""))
    for r in regs:
        status = str(r.get("status") or "").strip().lower()
        counts[status if status in counts else "other"] += 1
        if status != "approved":
            continue
        answers = {str(e.get("questionId")): e for e in (r.get("customizedQuestions") or []) if isinstance(e, dict)}
        row = [str(r.get("firstName") or "").strip(), str(r.get("lastName") or "").strip(),
               str(r.get("email") or "").strip(), status, str(r.get("registrationTime") or "")]
        for q in questions:
            e = answers.get(q["id"])
            row.append(_answer_text(e, q["options"]) if e else "")
        rows.append(row)
    return {"rows": rows, "counts": counts, "questions": titles}
