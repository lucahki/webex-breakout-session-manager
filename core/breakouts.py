"""
Breakout-room planning for Webex Breakout Session Manager.

Everything here is local logic; this module never talks to Webex.

Before the meeting
  A. parse_staff()          rooms sheet: Track (optional), Name of Breakout Room,
                            Session Lead, Session Support (optional),
                            Email address 1, Email address 2 (optional)
  B. parse_registrations()  name + email (+ preferred track when the rooms have tracks)
  C. prepare() / build_csv() the CSV you import into Webex
                            (scheduler > Preassign breakout sessions > Import from CSV)

During the meeting
  live_plan()               imported CSV + live snapshot -> who to move where
  parse_fallback()          optional registration report with each person's track pick,
                            used to place people who are here but weren't preassigned
"""

import csv
import io
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
import zlib

DEFAULT_MIN_ROOM = 10          # used during the meeting when no minimum was set
WEBEX_MAX_SESSIONS = 100       # Webex limit on breakout sessions per meeting
DEFAULT_CSV_HEADER = ["Preassigned session name", "Email address"]

STAFF_TEMPLATE_HEADER = ["Track", "Name of Breakout Session", "Session Lead", "Session Support",
                         "Email address 1", "Email address 2"]
STAFF_TEMPLATE_ROWS = [
    ["Track A", "Track A - Session 1", "Jane Doe", "John Roe", "jane.doe@example.com", "john.roe@example.com"],
    ["Track A", "Track A - Session 2", "Ana Lima", "", "ana.lima@example.com", ""],
    ["Track B", "Track B - Session 1", "Sam Lee", "Kim Park", "sam.lee@example.com", "kim.park@example.com"],
]


class PlanError(Exception):
    pass


MAX_COLS = 300                    # columns read per row (registration exports can be wide)
MAX_ROWS = 50000                  # rows per file
MAX_XML = 80 * 1024 * 1024        # uncompressed size of one part of an .xlsx
MAX_CELL = 2000                   # characters kept per cell


class Rows(list):
    """Rows of a file, with the spreadsheet row number of each one (blank rows are left out)."""
    numbers = None


def row_no(rows, i):
    """Spreadsheet row number of rows[i] (falls back to the position for plain lists)."""
    n = getattr(rows, "numbers", None)
    return n[i] if n and i < len(n) else i + 1


# --------------------------------------------------------------------------
# Reading .xlsx / .csv uploads (standard library only)
# --------------------------------------------------------------------------

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref or "")
    if not letters:
        return None
    n = 0
    for ch in letters.group(0):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


_BAD_XLSX = "This file isn't a valid .xlsx workbook. Save it as .xlsx or .csv and try again."


def _read_xlsx(data):
    try:
        return _read_xlsx_unsafe(data)
    except PlanError:
        raise
    except (zipfile.BadZipFile, ET.ParseError, RuntimeError, NotImplementedError, EOFError, ValueError,
            KeyError, OSError, MemoryError, zlib.error):
        raise PlanError(_BAD_XLSX)


def _xml(z, name):
    info = z.getinfo(name)
    if info.file_size > MAX_XML:
        raise PlanError("This workbook is too large to read. Save only the sheet you need, or save it as .csv.")
    return ET.fromstring(z.read(name))


def _read_xlsx_unsafe(data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PlanError(_BAD_XLSX)
    names = set(z.namelist())

    shared = []
    if "xl/sharedStrings.xml" in names:
        root = _xml(z, "xl/sharedStrings.xml")
        for si in root:
            if _local(si.tag) != "si":
                continue
            # text runs only: <t> directly in <si> or in <r>, not phonetic guides (<rPh>)
            parts = []
            for el in si:
                tag = _local(el.tag)
                if tag == "t":
                    parts.append(el.text or "")
                elif tag == "r":
                    parts.extend(t.text or "" for t in el if _local(t.tag) == "t")
            shared.append("".join(parts))

    # first sheet in workbook order
    sheet_path = None
    try:
        wb = _xml(z, "xl/workbook.xml")
        rels = _xml(z, "xl/_rels/workbook.xml.rels")
        rel_map = {r.get("Id"): r.get("Target") for r in rels}
        for el in wb.iter():
            if _local(el.tag) == "sheet":
                rid = next((v for k, v in el.attrib.items() if _local(k) == "id"), None)
                target = rel_map.get(rid)
                if target:
                    target = target.lstrip("/")
                    sheet_path = target if target.startswith("xl/") else "xl/" + target
                break
    except KeyError:
        pass
    if not sheet_path or sheet_path not in names:
        sheets = sorted(n for n in names if n.startswith("xl/worksheets/sheet"))
        if not sheets:
            raise PlanError("No worksheet found in this workbook.")
        sheet_path = sheets[0]

    rows, numbers = Rows(), []
    root = _xml(z, sheet_path)
    rnum = 0
    for row in root.iter():
        if _local(row.tag) != "row":
            continue
        try:
            rnum = int(row.get("r")) if row.get("r") else rnum + 1
        except ValueError:
            rnum += 1
        values = {}
        nxt = 0
        for c in row:
            if _local(c.tag) != "c":
                continue
            idx = _col_index(c.get("r"))
            if idx is None:
                idx = nxt
            nxt = idx + 1
            if idx >= MAX_COLS:
                continue
            t = c.get("t")
            text = ""
            if t == "inlineStr":
                text = "".join(x.text or "" for x in c.iter() if _local(x.tag) == "t")
            else:
                v = next((x for x in c if _local(x.tag) == "v"), None)
                raw = v.text if v is not None and v.text is not None else ""
                if t == "s":
                    try:
                        k = int(raw)
                        text = shared[k] if k >= 0 else ""
                    except (ValueError, IndexError):
                        text = ""
                elif t == "b":
                    text = "TRUE" if raw == "1" else "FALSE"
                else:
                    text = raw
                    if re.fullmatch(r"-?\d+\.0+", text):
                        text = text.split(".")[0]
            text = text.strip()[:MAX_CELL]
            if text:
                values[idx] = text          # empty cells don't widen the row
        if values:
            width = max(values) + 1
            rows.append([values.get(i, "") for i in range(width)])
            numbers.append(rnum)
            if len(rows) > MAX_ROWS:
                raise PlanError("This file has more than %d rows, which is more than the app can handle." % MAX_ROWS)
    rows.numbers = numbers
    return rows


def _read_csv(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):     # "Unicode Text" exports from Excel
        encs = ("utf-16",)
    else:
        encs = ("utf-8-sig", "cp1252", "latin-1")
    text = None
    for enc in encs:
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None or "\x00" in text[:4096]:
        raise PlanError("This file isn't a readable CSV. Save it as .csv (UTF-8) or .xlsx and try again.")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = Rows()
    rows.numbers = []
    try:
        for n, r in enumerate(csv.reader(io.StringIO(text), dialect), start=1):
            rows.append([c.strip()[:MAX_CELL] for c in r[:MAX_COLS]])
            rows.numbers.append(n)
            if len(rows) > MAX_ROWS:
                raise PlanError("This file has more than %d rows, which is more than the app can handle." % MAX_ROWS)
    except csv.Error:
        raise PlanError("This file isn't a readable CSV (check for an unclosed quote). Save it again as .csv or .xlsx.")
    return rows


def read_table(data, filename):
    name = (filename or "").lower()
    if name.endswith(".xls"):
        raise PlanError("Old .xls files aren't supported. In Excel use File > Save As > .xlsx, then upload again.")
    if name.endswith((".xlsx", ".xlsm")) or data[:4] == b"PK\x03\x04":
        rows = _read_xlsx(data)
    else:
        rows = _read_csv(data)
    out = Rows()
    out.numbers = []
    for r, n in zip(rows, rows.numbers):
        while r and not r[-1]:
            r.pop()                         # trailing empty cells
        if any(c for c in r):
            out.append(r)
            out.numbers.append(n)
    return out


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[a-z]{2,}$", re.I)


def norm_email(s):
    s = (s or "").strip().strip("<>").strip()
    if s.lower().startswith("mailto:"):
        s = s[7:]
    return s.strip().lower()


def is_email(s):
    return bool(_EMAIL_RE.match(s or ""))


def norm_domains(domains):
    out = []
    for d in domains or ():
        d = (d or "").strip().lower().lstrip("@").strip()
        if d:
            out.append(d)
    return tuple(out)


def in_domains(email, domains):
    dom = email.rsplit("@", 1)[-1]
    return any(dom == d or dom.endswith("." + d) for d in domains)


def _norm_text(s):
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def match_track(value, tracks):
    """Match a registrant's preferred track to one of the tracks from step A.
    Exact (ignoring case, spacing, punctuation, '&' vs 'and') first, then a
    single unambiguous containment or word-overlap match."""
    v = _norm_text(value)
    if not v or not tracks:
        return None
    normed = [(_norm_text(t), t) for t in tracks]
    for n, t in normed:
        if v == n:
            return t
    pv = " %s " % v
    contained = [t for n, t in normed if n and (pv in " %s " % n or (" %s " % n) in pv)]
    if len(contained) == 1:
        return contained[0]
    vw = set(v.split())
    scored = []
    for n, t in normed:
        tw = set(n.split())
        if tw:
            scored.append((len(vw & tw) / float(len(vw | tw)), t))
    scored.sort(reverse=True)
    if scored and scored[0][0] >= 0.5 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def _find_header(rows, must):
    for i, r in enumerate(rows[:20]):
        low = [c.lower() for c in r]
        if all(any(m in c for c in low) for m in must):
            return i, low
    return None, None


def _cell(r, j):
    return r[j].strip() if j is not None and j < len(r) else ""


def track_display(track):
    return track or "All sessions"


# --------------------------------------------------------------------------
# A. Rooms and session staff
# --------------------------------------------------------------------------

def staff_template_csv():
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(STAFF_TEMPLATE_HEADER)
    for r in STAFF_TEMPLATE_ROWS:
        w.writerow(r)
    return "﻿" + buf.getvalue()


def _name_pattern(name):
    """'Room' -> ('Room ', 1, 1); 'Room 5' -> ('Room ', 5, 1); 'Room 05' -> ('Room ', 5, 2) (keeps the zero)."""
    m = re.match(r"^(.*?)(\d+)$", name)
    if m and m.group(1).strip():
        d = m.group(2)
        return m.group(1), int(d), len(d) if d.startswith("0") else 1
    return name + " ", 1, 1


def _pattern_re(base):
    return re.compile(r"^%s\s*(\d+)$" % re.escape(base.strip()), re.I)


def numbered_label(room, i):
    """Label of the i-th (0-based) room generated from an auto-numbered room."""
    return "%s%0*d" % (room["labelBase"], room.get("digits", 1), room["start"] + i)


def _is_name_col(header):
    """The column with the breakout session's name: 'Name of Breakout Session' (or the older
    'Name of Breakout Room'), but not 'Session Lead' / 'Session Support' / an email column."""
    if "mail" in header:
        return False
    if "room" in header:
        return True
    return "session" in header and not any(k in header for k in ("lead", "support", "staff"))


def parse_staff(rows):
    """Returns {"rooms": [...], "tracks": [...], "warnings": [...], "prefixed": bool}.
    Only 'Name of Breakout Room' is required. A track (or a sheet without
    tracks) with a single room is a name pattern: step C numbers the rooms
    (Room 1, Room 2, ...) as needed. Raises PlanError listing every problem."""
    hi, low = None, None
    best = 0
    for i, r in enumerate(rows[:20]):
        lr = [c.lower() for c in r]
        if any("@" in c for c in lr):         # data rows have email addresses; headers don't
            continue
        if not any(_is_name_col(c) for c in lr):
            continue
        score = sum(any(k in c for c in lr) for k in ("track", "lead", "support", "mail")) + 1
        if score > best:
            hi, low, best = i, lr, score
    if hi is None:
        raise PlanError("Couldn't find the header row. The sheet needs at least a 'Name of Breakout Session' "
                        "column. Download the template to see the expected format.")

    def col(pred):
        return next((j for j, c in enumerate(low) if pred(c)), None)

    c_track = col(lambda c: "track" in c)
    c_room = col(_is_name_col)
    c_lead = col(lambda c: "lead" in c and "mail" not in c)
    c_sup = col(lambda c: "support" in c and "mail" not in c)
    emails = [j for j, c in enumerate(low) if "mail" in c]
    c_e1 = next((j for j in emails if "lead" in low[j] or low[j].rstrip().endswith("1")), emails[0] if emails else None)
    rest = [j for j in emails if j != c_e1]
    c_e2 = next((j for j in rest if "support" in low[j] or low[j].rstrip().endswith("2")), rest[0] if rest else None)

    errors, warnings, rooms = [], [], []
    seen_email = {}
    track_names = {}       # one spelling per track: 'Track A' and 'track  a' are the same track
    for k, r in enumerate(rows[hi + 1:], start=hi + 1):
        i = row_no(rows, k)
        track, name = _cell(r, c_track), _cell(r, c_room)
        if track:
            track = track_names.setdefault(_norm_text(track) or track.lower(), track)
        lead, sup = _cell(r, c_lead), _cell(r, c_sup)
        e1, e2 = norm_email(_cell(r, c_e1)), norm_email(_cell(r, c_e2))
        if not any((track, name, lead, sup, e1, e2)):
            continue
        if not name:
            errors.append("Row %d: missing Name of Breakout Session." % i)
            continue
        bad = [e for e in (e1, e2) if e and not is_email(e)]
        if bad:
            errors.append("Row %d: '%s' isn't a valid email address." % (i, bad[0]))
            continue
        staff, no_email = [], []
        for person, email, role in ((lead, e1, "Session lead"), (sup, e2, "Session support")):
            if email:
                staff.append({"name": person or email, "email": email, "role": role})
            elif person:
                no_email.append(person)
                warnings.append("Row %d: %s '%s' has no email address, so they can't be preassigned."
                                % (i, role.lower(), person))
        for s in staff:
            if s["email"] in seen_email and seen_email[s["email"]] == i:
                errors.append("Row %d: %s is both the lead and the support. Use a different email for one of them."
                              % (i, s["email"]))
            elif s["email"] in seen_email:
                errors.append("Row %d: %s is already listed in row %d. Webex allows each person in one session only."
                              % (i, s["email"], seen_email[s["email"]]))
            else:
                seen_email[s["email"]] = i
        rooms.append({"row": i, "track": track, "name": name, "staff": staff, "noEmail": no_email})

    if not rooms and not errors:
        errors.append("No sessions found below the header row.")
    with_track = [r for r in rooms if r["track"]]
    if with_track and len(with_track) != len(rooms):
        rows_missing = [str(r["row"]) for r in rooms if not r["track"]]
        errors.append("Some sessions have a Track and some don't (rows %s). Fill in the Track for every session, "
                      "or leave it empty for all of them." % ", ".join(rows_missing[:15]))

    # A track with only one room is a name pattern (numbered in step C).
    per_track = {}
    for r in rooms:
        per_track.setdefault(r["track"].lower(), []).append(r)
    for r in rooms:
        r["auto"] = len(per_track[r["track"].lower()]) == 1
        if r["auto"]:
            r["base"], r["start"], r["digits"] = _name_pattern(r["name"])

    # Webex session names must be unique. Names that repeat (or could repeat once
    # numbered) across tracks get the track as a prefix.
    prefixed = False
    by_name = {}
    for r in rooms:
        by_name.setdefault(r["name"].lower(), []).append(r)
    for same in by_name.values():
        if len(same) > 1:
            same_track = {}
            for r in same:
                same_track.setdefault(r["track"].lower(), []).append(r["row"])
            for t, rws in same_track.items():
                if len(rws) > 1:
                    errors.append("Rows %s: the session name '%s' is used twice%s."
                                  % (", ".join(map(str, rws)), same[0]["name"],
                                     " in the same track" if t else ""))
            prefixed = True
    for a in (r for r in rooms if r["auto"]):
        pat = _pattern_re(a["base"])
        for b in rooms:
            if b is a or b["track"].lower() == a["track"].lower():
                continue
            if pat.match(b["name"]) or (b["auto"] and b["base"].strip().lower() == a["base"].strip().lower()):
                prefixed = True
    if errors:
        raise PlanError(" ".join(errors))
    for r in rooms:
        pre = ("%s - " % r["track"]) if (prefixed and r["track"]) else ""
        if r["auto"]:
            r["labelBase"] = pre + r["base"]
            r["label"] = numbered_label(r, 0)
        else:
            r["label"] = pre + r["name"]
    if prefixed:
        warnings.append("Some session names repeat across tracks, so the Webex session names include the track, "
                        "e.g. '%s'." % next(r["label"] for r in rooms if r["track"]))
    fixed = sum(1 for r in rooms if not r["auto"])
    if fixed > WEBEX_MAX_SESSIONS:
        warnings.append("%d sessions listed; Webex allows at most %d breakout sessions per meeting."
                        % (fixed, WEBEX_MAX_SESSIONS))

    tracks = []
    for r in rooms:
        if r["track"] not in tracks:
            tracks.append(r["track"])
    return {"rooms": rooms, "tracks": [t for t in tracks if t], "warnings": warnings, "prefixed": prefixed}


# --------------------------------------------------------------------------
# B. Registrations
# --------------------------------------------------------------------------

_TRACK_HEADER_HINTS = ("track", "group", "breakout", "session", "choice", "topic", "workshop", "prefer")


def parse_registrations(rows, tracks):
    """tracks: list of track names from step A ([] when rooms have no tracks)."""
    hi, low = _find_header(rows, ["mail"])
    if hi is None:
        raise PlanError("Couldn't find an Email column in the registration file.")
    header = rows[hi]
    data = rows[hi + 1:]
    c_email = next(j for j, c in enumerate(low) if "mail" in c)

    c_full = next((j for j, c in enumerate(low) if j != c_email and c.strip() in
                   ("name", "full name", "fullname", "attendee name", "registrant name", "participant name")), None)
    if c_full is None:
        c_full = next((j for j, c in enumerate(low) if j != c_email and "name" in c
                       and not any(k in c for k in ("first", "last", "sur", "given", "family", "company",
                                                     "account", "user", "room", "track", "session"))), None)
    c_first = next((j for j, c in enumerate(low) if "first" in c or "given" in c), None)
    c_last = next((j for j, c in enumerate(low) if "last" in c or "surname" in c or "family" in c), None)
    if c_full is None and c_first is None and c_last is None:
        raise PlanError("Couldn't find a Name column in the registration file (e.g. 'Name', or 'First Name' "
                        "and 'Last Name').")

    c_track = None
    if tracks:
        best, best_score = None, 0.0
        width = max(len(r) for r in rows[hi:])
        for j in range(width):
            if j in (c_email, c_full, c_first, c_last):
                continue
            vals = [r[j] for r in data if j < len(r) and r[j].strip()]
            if not vals:
                continue
            score = sum(1 for v in vals if match_track(v, tracks)) / float(len(vals))
            if j < len(low) and any(h in low[j] for h in _TRACK_HEADER_HINTS):
                score += 0.05
            if score > best_score:
                best, best_score = j, score
        if best is None or best_score < 0.3:
            raise PlanError("The sessions in step 1 have tracks, but no column in the registration file matches "
                            "them. Add a column with each person's preferred track, using one of: %s."
                            % "; ".join(tracks))
        c_track = best

    regs = []
    for k, r in enumerate(data, start=hi + 1):
        i = row_no(rows, k)
        name = _cell(r, c_full) or " ".join(x for x in (_cell(r, c_first), _cell(r, c_last)) if x)
        email_raw = _cell(r, c_email)
        track_raw = _cell(r, c_track)
        if not (name or email_raw or track_raw):
            continue
        regs.append({"row": i, "name": name, "email_raw": email_raw, "email": norm_email(email_raw),
                     "track_raw": track_raw, "track": match_track(track_raw, tracks) if tracks else ""})

    def h(j):
        return header[j] if j is not None and j < len(header) else ""
    cols = {"email": h(c_email), "track": h(c_track),
            "name": h(c_full) or " + ".join(x for x in (h(c_first), h(c_last)) if x)}

    unknown = {}
    for x in regs:
        if tracks and not x["track"]:
            key = x["track_raw"] or "(empty)"
            unknown[key] = unknown.get(key, 0) + 1
    by_track = {}
    for x in regs:
        if x["track"] or not tracks:
            by_track[x["track"]] = by_track.get(x["track"], 0) + 1
    return {"regs": regs, "columns": cols, "unknownTracks": unknown, "byTrack": by_track,
            "noEmail": sum(1 for x in regs if not is_email(x["email"]))}


# --------------------------------------------------------------------------
# C. Registrations -> preassignment CSV
# --------------------------------------------------------------------------

def rooms_needed(n, available, min_size=None, max_rooms=None):
    """Rooms to open for n people, given the rooms available.
    - max_rooms caps the rooms used.
    - min_size: as many rooms as possible with at least min_size people each.
    - neither: every available room, but never more rooms than people."""
    if n <= 0 or available <= 0:
        return 0
    cap = min(available, max_rooms) if max_rooms else available
    if min_size:
        return max(1, min(cap, n // min_size))
    return min(cap, n)


def allocate_total(people, wanted, total):
    """Share `total` rooms between tracks: one each first, then the next room
    always goes to the track with the most people per room (never more than
    the track wants)."""
    alloc = [1 if w > 0 else 0 for w in wanted]
    need = sum(alloc)
    if need > total:
        raise PlanError("A maximum of %d session%s in total is fewer than the %d tracks that have attendees. "
                        "Raise the maximum, or set it per track." % (total, "" if total == 1 else "s", need))
    while sum(alloc) < total:
        best = None
        for i, (n, w) in enumerate(zip(people, wanted)):
            if alloc[i] < w and (best is None or n / float(alloc[i]) > people[best] / float(alloc[best])):
                best = i
        if best is None:
            break
        alloc[best] += 1
    return alloc


def prepare(staff, reg_info, exclude_domains=(), min_size=None, max_rooms=None, max_scope="track"):
    """max_scope: 'track' (max_rooms per track) or 'total' (across all tracks).
    Without tracks the two are the same."""
    rooms = staff["rooms"]
    tracks = staff["tracks"]
    if not tracks or max_scope not in ("track", "total"):
        max_scope = "track" if tracks else "total"
    exclude_domains = norm_domains(exclude_domains)
    staff_emails = {s["email"] for rm in rooms for s in rm["staff"]}

    skipped, kept = [], {}
    for r in reg_info["regs"]:
        why = None
        if not is_email(r["email"]):
            why = "No valid email address"
        elif r["email"] in staff_emails:
            why = "Session staff (placed in their own session)"
        elif exclude_domains and in_domains(r["email"], exclude_domains):
            why = "Excluded domain (@%s)" % r["email"].rsplit("@", 1)[-1]
        elif tracks and not r["track"]:
            why = "Track not recognized" if r["track_raw"] else "No track chosen"
        if why:
            skipped.append(dict(r, reason=why))
            continue
        prev = kept.get(r["email"])
        if prev:
            skipped.append(dict(prev, reason="Registered again (row %d) - the later registration was used%s"
                                % (r["row"], " with a different track" if prev["track"] != r["track"] else "")))
        kept[r["email"]] = r

    groups = []
    for tr in (tracks if tracks else [""]):
        people = sorted((r for r in kept.values() if (r["track"] if tracks else "") == tr),
                        key=lambda r: ((r["name"] or r["email"]).lower(), r["email"]))
        avail = [rm for rm in rooms if rm["track"] == tr]
        auto = len(avail) == 1 and avail[0].get("auto")
        eff_min = min_size or (DEFAULT_MIN_ROOM if auto else None)
        available = WEBEX_MAX_SESSIONS if auto else len(avail)
        wanted = rooms_needed(len(people), available, eff_min)
        cap = max_rooms if (max_rooms and max_scope == "track") else None
        groups.append({"track": tr, "people": people, "avail": avail, "auto": auto, "min": eff_min,
                       "available": available, "wanted": wanted,
                       "k": rooms_needed(len(people), available, eff_min, cap)})
    if max_rooms and max_scope == "total" and sum(g["k"] for g in groups) > max_rooms:
        alloc = allocate_total([len(g["people"]) for g in groups], [g["k"] for g in groups], max_rooms)
        for g, k in zip(groups, alloc):
            g["k"] = k

    plan_rooms, summary, unused = [], [], []
    for g in groups:
        people, avail, k = g["people"], g["avail"], g["k"]
        if g["auto"]:
            tpl = avail[0]
            used = [dict(tpl, label=numbered_label(tpl, i), staff=tpl["staff"] if i == 0 else [],
                         noEmail=tpl["noEmail"] if i == 0 else []) for i in range(k)]
            if not k:
                unused.append(tpl)
        else:
            used = avail[:k]
            unused.extend(avail[k:])
        buckets = [[] for _ in used]
        for i, p in enumerate(people):
            buckets[i % len(used)].append(p)
        for rm, b in zip(used, buckets):
            plan_rooms.append(dict(rm, attendees=b))
        sizes = [len(b) for b in buckets]
        notes = []
        if g["auto"] and k:
            notes.append("Sessions numbered automatically%s." % (
                "" if (min_size or k < g["wanted"]) else
                " (about %d people each, since no minimum session size is set)" % DEFAULT_MIN_ROOM))
        if k < g["wanted"]:
            notes.append("Limited by the maximum number of sessions%s." % (" in total" if max_scope == "total" and tracks else ""))
        elif g["min"] and not g["auto"] and len(people) // g["min"] > len(avail) and used:
            notes.append("All available sessions used.")
        if g["min"] and people and len(people) < g["min"]:
            notes.append("Fewer than %d people, so one session below the minimum." % g["min"])
        summary.append({"track": g["track"], "registrants": len(people),
                        "roomsAvailable": None if g["auto"] else len(avail), "auto": bool(g["auto"]),
                        "roomsUsed": k, "minSize": min(sizes) if sizes else 0, "maxSize": max(sizes) if sizes else 0,
                        "note": " ".join(notes)})
    if not kept:
        raise PlanError("No registrations could be assigned. Check the Skipped list.")
    if len(plan_rooms) > WEBEX_MAX_SESSIONS:
        raise PlanError("This plan needs %d sessions; Webex allows at most %d breakout sessions. "
                        "Set a maximum number of sessions or a larger minimum session size."
                        % (len(plan_rooms), WEBEX_MAX_SESSIONS))
    return {"rooms": plan_rooms, "summary": summary, "skipped": skipped, "unusedRooms": unused,
            "columns": reg_info["columns"], "totalRows": len(reg_info["regs"]), "hasTracks": bool(tracks),
            "options": {"excludeDomains": list(exclude_domains), "minSize": min_size, "maxRooms": max_rooms,
                        "maxScope": max_scope}}


def build_csv(plan):
    """Same format as the template Webex offers for download: UTF-8 with BOM,
    header 'Preassigned session name,Email address', LF line endings."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(DEFAULT_CSV_HEADER)
    for rm in plan["rooms"]:
        for e in [s["email"] for s in rm["staff"]] + [a["email"] for a in rm["attendees"]]:
            w.writerow([rm["label"], e])
    return "﻿" + buf.getvalue()


# --------------------------------------------------------------------------
# During the meeting: imported CSV + live snapshot -> action plan
# --------------------------------------------------------------------------

def parse_assignment_csv(rows, staff_rooms):
    """Rooms from the imported CSV, matched back to the rooms sheet. Numbered
    rooms ('Room 2', 'Room 3', ...) belong to the track of their pattern row.
    Each room gets an 'order' key that follows the rooms sheet."""
    hi, low = _find_header(rows, ["mail"])
    if hi is None:
        raise PlanError("This doesn't look like the breakout CSV (no Email column).")
    c_email = next(j for j, c in enumerate(low) if "mail" in c)
    c_room = next((j for j, c in enumerate(low) if j != c_email), None)
    by_label = {rm["label"].lower(): (i, rm) for i, rm in enumerate(staff_rooms)}
    patterns = [(i, rm, _pattern_re(rm["labelBase"])) for i, rm in enumerate(staff_rooms) if rm.get("auto")]
    rooms, order = {}, []
    for r in rows[hi + 1:]:
        label = _cell(r, c_room)
        email = norm_email(_cell(r, c_email))
        if not label or not email:
            continue
        if label not in rooms:
            idx, rm = by_label.get(label.lower(), (None, None))
            if rm is not None:
                info = {"track": rm["track"], "room": rm["name"] if not rm.get("auto") else label,
                        "staff": rm["staff"], "order": (idx, rm.get("start", 0))}
            else:
                hit = next(((i, t, m) for i, t, p in patterns for m in [p.match(label)] if m), None)
                if hit:
                    info = {"track": hit[1]["track"], "room": label, "staff": [],
                            "order": (hit[0], int(hit[2].group(1)))}
                else:
                    info = {"track": "", "room": label, "staff": [], "order": (10 ** 5 + len(order), 0)}
            rooms[label] = dict(info, label=label, assigned=[])
            order.append(label)
        rooms[label]["assigned"].append(email)
    if not rooms:
        raise PlanError("No session assignments found in this CSV.")
    return [rooms[l] for l in order]


def _without_numbers(text):
    """Drop every word that contains a digit ('T1-02:', '3', '#3'), then tidy separators."""
    words = [w for w in text.split() if not re.search(r"\d", w)]
    return re.sub(r"\s+", " ", " ".join(words)).strip(" :-#_.,/|\t")


def group_key(label):
    """Group name implied by a room name. The parts that change from room to room
    are ignored: anything in brackets (often the lead's name) and words with digits.
      'T1-02: Negotiate (Alex Rivera)' -> 'Negotiate'
      'Negotiate the Deal - Room 3'    -> 'Negotiate the Deal'
      'Negotiate 3', 'Negotiate #3', 'Room3'   -> 'Negotiate', 'Negotiate', 'Room'"""
    label = label[:200]
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}", " ", label)
    if " - " in s:
        for part in s.split(" - "):
            t = _without_numbers(part)
            if t:
                return t
    t = _without_numbers(s)
    if t:
        return t
    m = re.match(r"^\s*([^\d]*?)[\s#_-]*\d+\s*$", label)
    return m.group(1).strip() if m and m.group(1).strip() else label.strip()


def code_key(label):
    """'T1-02: ...' -> 'T1' (room code prefix), else ''."""
    m = re.match(r"^\s*([A-Za-z]*\d+)[-_.]\d+", label)
    return m.group(1) if m else ""


def detect_groups(labels):
    """Returns (room -> group, how). how is 'name', 'code' or '' when the names
    don't show a grouping (then every room is listed under its own name part)."""
    def useful(keys):
        distinct = {k.lower() for k in keys}
        return 1 < len(distinct) < len(keys)

    def canon(keys):  # same group name regardless of case: keep the first spelling
        first = {}
        return [first.setdefault(k.lower(), k) for k in keys]

    by_name = canon([group_key(l) for l in labels])
    if useful(by_name):
        return dict(zip(labels, by_name)), "name"
    codes = [code_key(l) for l in labels]
    if all(codes) and useful(codes):
        return dict(zip(labels, canon(codes))), "code"
    return dict(zip(labels, by_name)), ""


def _group_list(labels, mapping):
    out = []
    for lb in labels:
        g = mapping[lb]
        hit = next((x for x in out if x["name"] == g), None)
        if hit:
            hit["rooms"] += 1
        else:
            out.append({"name": g, "rooms": 1})
    return out


def assignment_overview(csv_rows, staff_rooms=None, staff_domains=()):
    """What step 4 of the During tab shows after the CSV is loaded."""
    staff_domains = norm_domains(staff_domains)
    rooms = parse_assignment_csv(csv_rows, staff_rooms or [])
    labels = [r["label"] for r in rooms]
    emails = [e for r in rooms for e in r["assigned"]]
    matched = sum(1 for r in rooms if r["order"][0] < 10 ** 5) if staff_rooms else 0
    mapping, how = detect_groups(labels)
    staff = sorted({e for e in emails if staff_domains and in_domains(e, staff_domains)})
    return {"rooms": len(rooms), "people": len(set(emails)), "labels": labels,
            "matchedSheet": matched, "detectedBy": how,
            "groups": _group_list(labels, mapping) if how else [],
            "roomGroups": [{"label": lb, "group": mapping[lb]} for lb in labels],
            "sheetTracks": [{"label": r["label"], "group": track_display(r["track"])} for r in rooms] if matched else [],
            "domainPeople": len(staff), "dupes": len(emails) - len(set(emails))}


def rooms_from_csv(csv_rows, staff_domains=(), groups=None, names=None):
    """Rooms built from the assignment CSV alone, when step A wasn't used.
    - People at staff_domains are the room's session staff.
    - groups: {room name: group name} (moves stay within a group); None = one group.
      True = use the groups detected from the room names."""
    staff_domains = norm_domains(staff_domains)
    names = names or {}
    rooms = parse_assignment_csv(csv_rows, [])
    if groups is True:
        groups = detect_groups([r["label"] for r in rooms])[0]
    if groups:
        low = {str(k).strip().lower(): str(v).strip() for k, v in groups.items()}
        missing = [r["label"] for r in rooms if not low.get(r["label"].strip().lower())]
        if missing:
            raise PlanError("These sessions have no group: %s. Give every session a group, or treat all sessions as one group."
                            % "; ".join(missing[:10]))
    out = []
    for i, r in enumerate(rooms):
        staff = [{"name": names.get(e) or e, "email": e, "role": "Session staff"}
                 for e in r["assigned"] if staff_domains and in_domains(e, staff_domains)]
        track = low[r["label"].strip().lower()] if groups else ""
        out.append({"row": i + 2, "label": r["label"], "name": r["label"], "track": track,
                    "staff": staff, "noEmail": [], "auto": False})
    return out


# --------------------------------------------------------------------------
# Fallback: a registration report with each person's track pick (step 4)
# --------------------------------------------------------------------------

MAIN_SESSION = "Main session (not assigned)"
_LETTER_MAP = {"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"}
_NOT_TRACK_HINTS = ("status", "flag", "id", "country", "company", "organization", "organisation", "region",
                    "city", "phone", "title", "job", "date", "time", "type", "language", "partner", "account")


def name_key(name):
    """Full name for matching: no accents, case, brackets or punctuation, any word order
    ('Pike, Jordan' == 'Jordan PIKE'). '' for one-word names (too risky to match)."""
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", name or "").lower()
    s = "".join(_LETTER_MAP.get(ch, ch) for ch in s)
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    words = re.sub(r"[^a-z]+", " ", s).split()
    return " ".join(sorted(words)) if len(words) >= 2 else ""


def _person_columns(rows, what):
    """Header row and the email / name columns of a people list."""
    hi, low = _find_header(rows, ["mail"])
    if hi is None:
        raise PlanError("Couldn't find an Email column in the %s." % what)
    c_email = next(j for j, c in enumerate(low) if "mail" in c)
    c_full = next((j for j, c in enumerate(low) if j != c_email and c.strip() in
                   ("name", "full name", "fullname", "attendee name", "registrant name", "participant name")), None)
    if c_full is None:
        c_full = next((j for j, c in enumerate(low) if j != c_email and "name" in c
                       and not any(k in c for k in ("first", "last", "sur", "given", "family", "company",
                                                     "account", "user", "room", "track", "session"))), None)
    c_first = next((j for j, c in enumerate(low) if "first" in c or "given" in c), None)
    c_last = next((j for j, c in enumerate(low) if "last" in c or "surname" in c or "family" in c), None)
    if c_full is None and c_first is None and c_last is None:
        raise PlanError("Couldn't find a Name column in the %s (e.g. 'Name', or 'First Name' and 'Last Name')." % what)
    return hi, low, c_email, c_full, c_first, c_last


def _word_hit(word, words):
    """'deliver' ~ 'delivery', 'negotiate' ~ 'negotiation' (shared start of 5+ letters)."""
    for w in words:
        if w == word:
            return True
        n = min(len(w), len(word))
        if n >= 5 and w[:n] == word[:n]:
            return True
        if len(w) >= 6 and len(word) >= 6 and w[:6] == word[:6]:
            return True
    return False


_FILLER = {"and", "the", "of", "with", "for", "to", "a", "an", "in", "on", "track", "group", "session",
           "room", "breakout", "your", "my"}


def _answer_number(answer):
    m = re.search(r"\b(?:track|group|session|stream|room|t)\s*#?\s*0*(\d+)\b", answer or "", re.I)
    return m.group(1) if m else ""


def suggest_group(answer, groups):
    """Which group a registration answer most likely means, or None.
    groups: [{"name": track name, "numbers": {"1", ...}}]. 'Track 2: Present and Sell
    Customer Value' -> 'Customer Value' (number 2 from room codes T2-xx, and the word 'value')."""
    names = [g["name"] for g in groups if g["name"]]
    if not (answer or "").strip() or not names:
        return None
    hit = match_track(answer, names)
    if hit:
        return hit
    aw = [w for w in _norm_text(answer).split() if w not in _FILLER]
    num = _answer_number(answer)
    scored = []
    for g in groups:
        if not g["name"]:
            continue
        gw = [w for w in _norm_text(g["name"]).split() if w not in _FILLER and not w.isdigit()]
        words = sum(1 for w in gw if _word_hit(w, aw)) / float(len(gw)) if gw else 0.0
        score = words + (1.0 if num and num in g.get("numbers", ()) else 0.0)
        scored.append((score, g["name"]))
    scored.sort(key=lambda x: -x[0])
    if scored and scored[0][0] >= 0.5 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def group_numbers(labels):
    """{'T1'} -> {'1'}: the number in a room code, used to link 'Track 1' to T1-xx rooms."""
    out = set()
    for lb in labels:
        m = re.match(r"^\s*[A-Za-z]*0*(\d+)$", code_key(lb))
        if m:
            out.add(m.group(1))
    return out


def parse_fallback(rows, groups=None, track_col=None):
    """A registration report (any layout) with name, email and the track each person picked.
    track_col: column index chosen by the user; otherwise the best-looking column is used."""
    hi, low, c_email, c_full, c_first, c_last = _person_columns(rows, "registration file")
    header = rows[hi]
    data = rows[hi + 1:]
    width = max(len(r) for r in rows[hi:])
    used = {c_email, c_full, c_first, c_last}
    groups = groups or []
    candidates, scored = [], []
    for j in range(width):
        if j in used:
            continue
        vals = [r[j].strip() for r in data if j < len(r) and r[j].strip()]
        if not vals or sum(1 for v in vals if "@" in v) > len(vals) / 2.0:
            continue
        candidates.append(j)
        distinct = set(vals)
        if len(distinct) > 60 or (len(vals) >= 20 and len(distinct) > len(vals) / 3.0):
            continue                                  # free text or IDs, not a choice
        h = low[j] if j < len(low) else ""
        score = 0.3 * len(vals) / float(max(1, len(data)))
        if any(k in h for k in _TRACK_HEADER_HINTS):
            score += 1.0
        if any(re.search(r"\b%s\b" % k, h) for k in _NOT_TRACK_HINTS):
            score -= 1.0
        if groups:
            score += sum(1 for v in distinct if suggest_group(v, groups)) / float(len(distinct))
        scored.append((j, score))
    if track_col is not None and str(track_col) != "":
        try:
            c_track = int(track_col)
        except (TypeError, ValueError):
            c_track = -1
        if c_track not in candidates:
            raise PlanError("That column can't be used for the track.")
    else:
        scored.sort(key=lambda x: (-x[1], x[0]))
        if not scored or scored[0][1] <= 0:
            raise PlanError("Couldn't find a column with the track each person picked. The file needs a column "
                            "such as 'Track' or 'Which breakout session...'.")
        c_track = scored[0][0]

    people, counts = [], {}
    for r in data:
        name = _cell(r, c_full) or " ".join(x for x in (_cell(r, c_first), _cell(r, c_last)) if x)
        email = norm_email(_cell(r, c_email))
        answer = _cell(r, c_track)
        if not (name or email):
            continue
        people.append({"name": name, "email": email if is_email(email) else "", "answer": answer})
        counts[answer] = counts.get(answer, 0) + 1

    def h(j):
        return header[j] if j is not None and j < len(header) else ""
    columns = {"email": h(c_email), "track": h(c_track),
               "name": h(c_full) or " + ".join(x for x in (h(c_first), h(c_last)) if x)}
    choices = [{"index": j, "header": h(j) or "Column %d" % (j + 1)} for j in candidates]
    answers = sorted(({"value": a, "count": n} for a, n in counts.items() if a), key=lambda x: (-x["count"], x["value"]))
    return {"people": people, "columns": columns, "trackCol": c_track, "choices": choices,
            "answers": answers, "blank": counts.get("", 0)}


def parse_people(rows, what="registration file"):
    """Just the people (name, email) of a list with any layout; 'answer' is empty."""
    hi, _low, c_email, c_full, c_first, c_last = _person_columns(rows, what)
    people = []
    for r in rows[hi + 1:]:
        name = _cell(r, c_full) or " ".join(x for x in (_cell(r, c_first), _cell(r, c_last)) if x)
        email = norm_email(_cell(r, c_email))
        if name or email:
            people.append({"name": name, "email": email if is_email(email) else "", "answer": ""})
    return people


def match_fallback(not_assigned, fallback, csv_room_of, present, staff_emails, tracks):
    """Decide, for each person who is here but not in the CSV, where the fallback file puts them.
    fallback: {"people": [...], "map": {answer: track or None}, "source": file name}
    Returns {email: {"kind": "room"|"track"|None, "room"/"track", "detail"}}."""
    src = fallback.get("source") or "the registration file"
    by_email, by_name = {}, {}
    for p in fallback["people"]:
        if p["email"]:
            by_email.setdefault(p["email"], p)
        k = name_key(p["name"])
        if k:
            by_name.setdefault(k, []).append(p)
    mapping = {(a or "").strip(): t for a, t in (fallback.get("map") or {}).items()}
    out = {}
    for name, email in not_assigned:
        p, how = by_email.get(email), "email"
        if p is None:
            how = "name"
            cands = by_name.get(name_key(name), [])
            emails = {c["email"] for c in cands}
            if len(cands) > 1 and len(emails) > 1:
                answers = {c["answer"] for c in cands}
                in_csv = [c for c in cands if c["email"] in csv_room_of]
                if len(in_csv) == 1:
                    p = in_csv[0]
                elif len(answers) == 1:
                    p = cands[0]
                else:
                    out[email] = {"kind": None, "detail": "Name matches %d people in %s with different tracks"
                                                          % (len(cands), src)}
                    continue
            elif cands:
                p = cands[0]
        if p is None:
            out[email] = {"kind": None, "detail": "Not found in %s (by email or name)" % src}
            continue
        matched = "matched by email" if how == "email" else "matched by name to %s" % (p["email"] or "a row without email")
        if how == "name" and p["email"] and p["email"] != email:
            if p["email"] in staff_emails:
                out[email] = {"kind": None, "detail": "Name matches session staff %s" % p["email"]}
                continue
            if p["email"] in present:
                out[email] = {"kind": None, "detail": "Same name as %s, who is already in the meeting" % p["email"]}
                continue
            if p["email"] in csv_room_of:
                out[email] = {"kind": "room", "room": csv_room_of[p["email"]],
                              "detail": "Preassigned as %s; joined as %s (%s)" % (p["email"], email, matched)}
                continue
        answer = (p["answer"] or "").strip()
        if not answer:
            out[email] = {"kind": None, "detail": "No track picked in %s (%s)" % (src, matched)}
            continue
        track = mapping.get(answer)
        if not isinstance(track, str) or track not in tracks:
            out[email] = {"kind": None, "detail": "Picked '%s', which isn't linked to a group (%s)" % (answer, matched)}
            continue
        out[email] = {"kind": "track", "track": track,
                      "detail": "Picked '%s' in %s (%s)" % (answer, src, matched)}
    return out


DEVICE_REASONS = {"room": "Room device (Webex Room, Desk or Board, signed in as a device)",
                  "guest": "Guest who joined from a browser without signing in"}


def device_kind(email):
    """'room' for Webex room devices (...@rooms.webex.com), 'guest' for browser guests
    (...@guest.webex.localhost), '' for people."""
    dom = (email or "").rsplit("@", 1)[-1].lower() if "@" in (email or "") else ""
    if dom == "rooms.webex.com" or dom.endswith(".rooms.webex.com"):
        return "room"
    if dom.endswith(".webex.localhost") or dom == "webex.localhost" or (dom.startswith("guest.") and "webex" in dom):
        return "guest"
    return ""


def live_plan(csv_rows, staff_rooms, snapshot_rows, min_size=None, ignore_domains=(), fallback=None):
    """fallback: optional {"people", "map", "source"} from parse_fallback(), used to place
    people who are here but not in the CSV (see match_fallback)."""
    min_size = min_size or DEFAULT_MIN_ROOM
    ignore_domains = norm_domains(ignore_domains)
    rooms = parse_assignment_csv(csv_rows, staff_rooms)
    seen_in, dupes = set(), []
    for rm in rooms:
        keep = []
        for e in rm["assigned"]:
            if e in seen_in:
                dupes.append(e)
            else:
                seen_in.add(e)
                keep.append(e)
        rm["assigned"] = keep

    def rorder(rm):
        return rm["order"]

    present = {}
    for p in snapshot_rows:
        e = norm_email(p.get("email"))
        if e:
            present[e] = p.get("name") or e
    staff_emails = {s["email"] for rm in staff_rooms for s in rm["staff"]}
    staff_emails |= {s["email"] for rm in rooms for s in rm["staff"]}
    assigned_anywhere = set()
    for rm in rooms:
        rm["staffPresent"] = [dict(s, present=s["email"] in present) for s in rm["staff"]]
        rm["attendeesAssigned"] = [e for e in rm["assigned"] if e not in staff_emails]
        rm["here"] = sorted(([present[e], e] for e in rm["attendeesAssigned"] if e in present),
                            key=lambda x: (x[0].lower(), x[1]))
        assigned_anywhere.update(rm["assigned"])

    # room devices and browser guests aren't people to plan for (unless the CSV names them)
    device_list = sorted(([n, e, device_kind(e)] for e, n in present.items()
                          if device_kind(e) and e not in assigned_anywhere and e not in staff_emails),
                         key=lambda x: (x[2] != "room", x[0].lower()))
    devices = {x[1] for x in device_list}
    not_assigned = sorted(([n, e] for e, n in present.items()
                           if e not in assigned_anywhere and e not in staff_emails and e not in devices
                           and not (ignore_domains and in_domains(e, ignore_domains))),
                          key=lambda x: x[0].lower())
    ignored_present = sum(1 for e in present if e not in staff_emails and ignore_domains
                          and in_domains(e, ignore_domains) and e not in assigned_anywhere)
    no_email_list = sorted(((p.get("name") or "").strip() or "(no name)" for p in snapshot_rows
                            if not norm_email(p.get("email"))), key=lambda n: n.lower())
    no_email_present = len(no_email_list)
    ignored_list = sorted(([n, e] for e, n in present.items()
                           if e not in staff_emails and e not in assigned_anywhere and e not in devices
                           and ignore_domains and in_domains(e, ignore_domains)), key=lambda x: x[0].lower())

    fb_result, pre_extra, fb_track = {}, {}, {}
    if fallback and not_assigned:
        csv_room_of = {}
        for rm in rooms:
            for e in rm["assigned"]:
                csv_room_of.setdefault(e, rm["label"])
        fb_result = match_fallback(not_assigned, fallback, csv_room_of, present, staff_emails,
                                   {rm["track"] for rm in rooms})
        for person in not_assigned:
            r = fb_result.get(person[1])
            if r and r["kind"] == "room":
                pre_extra.setdefault(r["room"], []).append(person)
            elif r and r["kind"] == "track":
                fb_track.setdefault(r["track"], []).append(person)

    track_names = []
    for rm in sorted(rooms, key=rorder):
        if rm["track"] not in track_names:
            track_names.append(rm["track"])

    tracks_out, moves, warnings, staff_moves = [], [], [], []
    if dupes:
        warnings.append("%d %s in more than one session in the CSV; the plan uses the first session for them: %s."
                        % (len(dupes), "person is" if len(dupes) == 1 else "people are",
                           ", ".join(sorted(set(dupes))[:10]) + (", ..." if len(set(dupes)) > 10 else "")))
    for tname in track_names:
        trooms = [rm for rm in rooms if rm["track"] == tname]
        extra_room = [(rm, p) for rm in sorted(trooms, key=rorder) for p in pre_extra.get(rm["label"], [])]
        extra_track = fb_track.get(tname, [])
        n = sum(len(rm["here"]) for rm in trooms) + len(extra_room) + len(extra_track)
        k = rooms_needed(n, len(trooms), min_size)
        ranked = sorted(trooms, key=lambda rm: (-len(rm["here"]), rorder(rm)))
        keep, close = ranked[:k], ranked[k:]
        final = {rm["label"]: list(rm["here"]) for rm in keep}

        def smallest():
            return min(keep, key=lambda rm: (len(final[rm["label"]]), rorder(rm)))

        for rm in sorted(close, key=rorder):
            for person in rm["here"]:
                dst = smallest()
                final[dst["label"]].append(person)
                moves.append({"track": tname, "name": person[0], "email": person[1],
                              "from": rm["label"], "to": dst["label"], "why": "Session closed"})
        kept = {rm["label"] for rm in keep}
        for rm, person in sorted(extra_room, key=lambda x: x[0]["label"] not in kept):
            dst = rm if rm["label"] in kept else smallest()
            final[dst["label"]].append(person)
            moves.append({"track": tname, "name": person[0], "email": person[1], "from": MAIN_SESSION,
                          "to": dst["label"], "why": fb_result[person[1]]["detail"] +
                          ("" if dst is rm else "; that session is closed")})
        for person in extra_track:
            dst = smallest()
            final[dst["label"]].append(person)
            moves.append({"track": tname, "name": person[0], "email": person[1], "from": MAIN_SESSION,
                          "to": dst["label"], "why": fb_result[person[1]]["detail"]})
        guard = n + 1
        while keep and guard > 0:
            guard -= 1
            lo = smallest()
            hi_rm = min(keep, key=lambda rm: (-len(final[rm["label"]]), rorder(rm)))
            if len(final[lo["label"]]) >= min_size or len(final[hi_rm["label"]]) - 1 < min_size:
                break
            src_list = final[hi_rm["label"]]
            orig = {tuple(x) for x in hi_rm["here"]}
            idx = next((i for i in range(len(src_list) - 1, -1, -1) if tuple(src_list[i]) in orig),
                       len(src_list) - 1)
            person = src_list.pop(idx)
            final[lo["label"]].append(person)
            moves.append({"track": tname, "name": person[0], "email": person[1],
                          "from": hi_rm["label"], "to": lo["label"], "why": "Bring session up to %d" % min_size})

        staff_count = {rm["label"]: len(rm["staff"]) for rm in keep}
        extra_staff = {rm["label"]: [] for rm in keep}
        staff_to = {}
        for rm in sorted(close, key=rorder):
            if not keep or not rm["staffPresent"]:
                staff_to[rm["label"]] = None
                continue
            dst = min(keep, key=lambda k_: (staff_count[k_["label"]], rorder(k_)))
            staff_to[rm["label"]] = dst["label"]
            staff_count[dst["label"]] += len(rm["staffPresent"])
            for s in rm["staffPresent"]:
                extra_staff[dst["label"]].append(dict(s, fromRoom=rm["label"]))
                staff_moves.append({"track": tname, "name": s["name"] or s["email"], "email": s["email"],
                                    "role": s["role"], "from": rm["label"], "to": dst["label"],
                                    "present": s["present"]})
        if 0 < n < min_size:
            warnings.append("%s: only %d attendee%s present, so one session will have fewer than %d people."
                            % (track_display(tname), n, "" if n == 1 else "s", min_size))
        tracks_out.append({
            "track": tname, "trackLabel": track_display(tname), "present": n,
            "roomsBefore": len(trooms), "roomsAfter": k,
            "keep": [{"label": rm["label"], "room": rm["room"], "before": len(rm["here"]),
                      "after": len(final[rm["label"]]), "staff": rm["staffPresent"],
                      "extraStaff": extra_staff[rm["label"]]} for rm in sorted(keep, key=rorder)],
            "close": [{"label": rm["label"], "room": rm["room"], "before": len(rm["here"]),
                       "staff": rm["staffPresent"], "staffTo": staff_to.get(rm["label"])}
                      for rm in sorted(close, key=rorder)],
            "final": final,
        })

    last = {}
    for m in moves:
        if m["email"] in last:
            last[m["email"]]["to"] = m["to"]
            m["drop"] = True
        else:
            last[m["email"]] = m
    moves = [m for m in moves if not m.get("drop") and m["from"] != m["to"]]

    placed_to = {m["email"]: m for m in moves if m["from"] == MAIN_SESSION}
    fb_placed = [{"name": n_, "email": e_, "track": placed_to[e_]["track"], "room": placed_to[e_]["to"],
                  "detail": fb_result[e_]["detail"]} for n_, e_ in not_assigned if e_ in placed_to]
    not_assigned = [x for x in not_assigned if x[1] not in placed_to]
    why_not = {e_: fb_result[e_]["detail"] for _, e_ in not_assigned if e_ in fb_result}

    return {"tracks": tracks_out, "moves": moves, "staffMoves": staff_moves, "notAssigned": not_assigned,
            "ignoredPresent": ignored_present, "noEmailPresent": no_email_present,
            "noEmailList": no_email_list, "ignoredList": ignored_list, "deviceList": device_list,
            "ignoredDomains": list(ignore_domains),
            "fallbackPlaced": fb_placed, "notAssignedWhy": why_not,
            "fallbackSource": (fallback or {}).get("source") or "" if fallback else "",
            "presentTotal": len(snapshot_rows), "warnings": warnings, "minSize": min_size}


def skipped_summary(plan):
    """'3 entries without an email (usually video devices or phone dial-ins) and 12 attendees at @example.com'"""
    parts = []
    n = len(plan.get("noEmailList") or [])
    if n:
        parts.append("%d entr%s without an email (usually video devices or phone dial-ins)" % (n, "y" if n == 1 else "ies"))
    dev = plan.get("deviceList") or []
    r = sum(1 for x in dev if x[2] == "room")
    if r:
        parts.append("%d room device%s" % (r, "" if r == 1 else "s"))
    g = len(dev) - r
    if g:
        parts.append("%d guest%s who joined from a browser without signing in" % (g, "" if g == 1 else "s"))
    m = len(plan.get("ignoredList") or [])
    if m:
        parts.append("%d attendee%s at %s" % (m, "" if m == 1 else "s",
                                              ", ".join("@" + d for d in plan.get("ignoredDomains") or [])))
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1] if parts else ""


def action_steps(plan):
    """Human-readable steps, grouped so whole batches can be moved at once."""
    steps = ["Before clicking 'Start breakout sessions', open the Breakout sessions dialog in Webex. "
             "Only one host or cohost can have it open at a time."]
    for t in plan["tracks"]:
        closed = ", ".join(c["room"] for c in t["close"]) or "none"
        steps.append("%s: %d attendees here -> keep %d of %d sessions (close: %s)."
                     % (track_display(t["track"]), t["present"], t["roomsAfter"], t["roomsBefore"], closed))
        groups = {}
        for m in plan["moves"]:
            if m["track"] == t["track"]:
                groups.setdefault((m["from"], m["to"]), []).append(m["name"] or m["email"])
        for (src, dst), names in sorted(groups.items()):
            steps.append("    Move %d from '%s' to '%s': %s" % (len(names), src, dst, "; ".join(names)))
        for c in t["close"]:
            here = [s["name"] or s["email"] for s in c["staff"] if s["present"]]
            away = [s["name"] or s["email"] for s in c["staff"] if not s["present"]]
            if c.get("staffTo"):
                if here:
                    steps.append("    Move the staff of '%s' (%s) to '%s'." % (c["label"], ", ".join(here), c["staffTo"]))
                if away:
                    steps.append("    Not in the meeting yet: %s (staff of '%s'). When they join, move them to '%s'."
                                 % (", ".join(away), c["label"], c["staffTo"]))
            elif c["staff"]:
                steps.append("    The staff of '%s' (%s) stay in the main session: no session in this track is open."
                             % (c["label"], ", ".join(here + away)))
            steps.append("    Delete session '%s' once it's empty." % c["label"])
        for k in t["keep"]:
            missing = [s["name"] or s["email"] for s in k["staff"] if not s["present"]]
            if missing:
                steps.append("    Heads-up: in '%s', not in the meeting yet: %s." % (k["label"], ", ".join(missing)))
    placed = plan.get("fallbackPlaced") or []
    src = plan.get("fallbackSource") or "the registration file"
    if placed:
        steps.append("%d attendee(s) weren't in the CSV but are placed above (moves from '%s') using %s: "
                     "the track they picked, or the session they were preassigned to under another email. "
                     "See the 'Not preassigned' sheet for how each one was matched." % (len(placed), MAIN_SESSION, src))
    if plan["notAssigned"]:
        if plan.get("fallbackSource"):
            steps.append("%d attendee(s) are in the meeting but not in the CSV, and %s couldn't place them. "
                         "They'll stay in the main session unless you assign them - see the 'Not preassigned' "
                         "sheet for why." % (len(plan["notAssigned"]), src))
        else:
            steps.append("%d attendee(s) are in the meeting but not in the CSV (not registered, or joined with a "
                         "different email). They'll stay in the main session unless you assign them - see the "
                         "'Not preassigned' sheet." % len(plan["notAssigned"]))
    skipped = skipped_summary(plan)
    if skipped:
        steps.append("Not part of this plan (they stay in the main session): %s. See the 'Skipped' sheet." % skipped)
    steps.append("Then click 'Start breakout sessions'.")
    return steps
