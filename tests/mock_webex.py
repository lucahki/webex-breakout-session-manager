"""Mock of the Webex REST endpoints the app uses, for local testing."""
import datetime, json, sys, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 9999
BASE = "http://127.0.0.1:%d/v1" % PORT
LOG = []
STATE = {"throttled": False, "phase": 1, "pre": [], "puts": [], "wpre": [], "wputs": [], "regCalls": []}

# ---- "Flow Workshop" (meeting 321654987): before / during / check-rooms flow ----
FLOW_SERIES = {"id": "seriesF", "meetingType": "meetingSeries", "title": "Flow Workshop", "meetingNumber": "321654987",
               "state": "active", "start": "2026-12-01T09:00:00Z"}
FLOW_LIVE = {"id": "instF_I_1", "title": "Flow Workshop", "meetingNumber": "321654987", "meetingType": "meeting",
             "state": "inProgress", "start": "2026-12-01T09:00:00Z"}
FLOW_ROOMS = [{"id": "L1", "name": "Room A"}, {"id": "L2", "name": "Room B"}]

# ---- webinars: "Sample Webinar" (888777666) takes preassignments; "Big Webcast" (888777000) uses webcast view ----
WEBINAR = dict(FLOW_SERIES, id="webinarW", title="Sample Webinar", meetingNumber="888777666", scheduledType="webinar")
WEBCAST = dict(FLOW_SERIES, id="webinarX", title="Big Webcast", meetingNumber="888777000", scheduledType="webinar",
               enabledWebcastView=True)
BY_ID = {"seriesF": FLOW_SERIES, "webinarW": WEBINAR, "webinarX": WEBCAST}

# ---- registrations of the Flow Workshop series: 130 in two days (more than one page), a few older ones ----
TRACKS = ["Negotiate the Deal", "Present and Sell Customer Value", "Activate and Deliver Services"]
FORM = {"customizedQuestions": [
    {"id": 11, "question": "Company size", "type": "singleLineTextBox"},
    {"id": 12, "question": "Which track would you like to join?", "type": "dropdownList",
     "options": [{"id": 100 + i, "value": t} for i, t in enumerate(TRACKS)]}]}
_NOW = datetime.datetime.now(datetime.timezone.utc)

def _reg(i, when, status="approved", by_option=False):
    t = TRACKS[i % 3]
    ans = {"optionId": 100 + i % 3} if by_option else {"optionId": 100 + i % 3, "answer": t}
    return {"id": "r%03d" % i, "status": status, "firstName": "Reg", "lastName": "Person %03d" % i,
            "email": "reg%03d@example.org" % i, "registrationTime": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "customizedQuestions": [{"questionId": 11, "answers": [{"answer": "=1+1"}]},
                                    {"questionId": 12, "answers": [ans]}]}

REGISTRANTS = ([_reg(i, _NOW - datetime.timedelta(minutes=20 * i + 5), by_option=(i % 10 == 0)) for i in range(130)]
               + [_reg(200, _NOW - datetime.timedelta(days=200)), _reg(201, _NOW - datetime.timedelta(days=3), "pending"),
                  _reg(202, _NOW - datetime.timedelta(days=4), "rejected")])

def _iso(s):
    return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)

def flow_people():
    p = lambda e, st="joined", bo=None: dict({"id": "f_" + e, "email": e + "@x.example", "displayName": e.upper(), "state": st},
                                             **({"breakoutSessionId": bo} if bo else {}))
    ph = STATE["phase"]
    if ph == 1:      # Room B has only 3 of its 6 people: it closes, they move to Room A
        return [p("a%d" % i) for i in range(1, 7)] + [p("b%d" % i) for i in range(1, 4)]
    if ph == 2:      # two more joined: Room B now has 5, enough to stay open
        return [p("a%d" % i) for i in range(1, 7)] + [p("b%d" % i) for i in range(1, 6)]
    # phase 3: breakouts started
    return ([p("a%d" % i, "breakoutSession", "L1") for i in range(1, 7)] + [p("b1", "breakoutSession", "L1"), p("b2")]
            + [p("b%d" % i, "breakoutSession", "L2") for i in range(3, 6)] + [p("z9", "breakoutSession", "L2")])

def make_participants(mid):
    people = []
    for i in range(1000):
        if i < 900: st = "joined"
        elif i < 940: st = "lobby"
        elif i < 970: st = "end"
        else: st = "breakoutSession"
        email = "user%04d@example.org" % i
        name = "Person %04d" % i
        if i % 97 == 0: email = ""            # guest without email
        if i == 5: name = 'Zoë "Z" <O\'Brien> & Co \x07'
        if i == 6: name = "李 小龍 🎉"
        p = {"id": "%s_%04d" % (mid, i), "displayName": name, "email": email, "state": st,
             "host": i == 0, "coHost": i in (1, 2), "devices": [{"deviceType": "mac"}]}
        people.append(p)
    # duplicate email record (same person, second record)
    people.append(dict(people[10], id="%s_dup" % mid))
    return people

LIVE = [{"id": "instA_I_1", "title": "Team Sync / Q4: Planning", "meetingNumber": "111222333",
         "start": "2026-11-16T18:00:00Z", "state": "inProgress", "meetingType": "meeting"}]

# ---- ended meeting with breakout rooms (post-meeting report) ----
ENDED = [{"id": "endE_I_1", "title": "Sample Workshop", "meetingNumber": "555666777", "meetingType": "meeting",
          "state": "ended", "start": "2026-11-18T09:00:00Z", "end": "2026-11-18T11:00:00Z"},
         {"id": "endP_I_2", "title": "My Personal Room", "meetingNumber": "999000111", "meetingType": "meeting",
          "state": "ended", "start": "2026-11-17T15:00:00Z", "end": "2026-11-17T15:30:00Z"}]
ENDED_SERIES = [dict(ENDED[0]), dict(ENDED[0], id="endE_I_0", start="2026-11-11T09:00:00Z", end="2026-11-11T09:20:00Z")]
ROOMS_HELD = [{"id": "b1", "name": "T1-01"}, {"id": "b2", "name": "T1-02"}, {"id": "b3", "name": "T2-01"},
              {"id": "b4", "name": "T2-02"}]

def T(h, m):
    return "2026-11-18T%02d:%02d:00.000Z" % (h, m)

def dev(j, l, kind="webex_meeting_center_mac", **kw):
    d = {"deviceType": kind, "audioType": "voip", "joinedTime": j, "leftTime": l}
    d.update(kw)
    return d

def bo(room, j, l):
    rid = next(r["id"] for r in ROOMS_HELD if r["name"] == room)
    return {"id": rid, "name": room, "joinedTime": j, "leftTime": l}

ENDED_PEOPLE = [
    {"id": "p0", "displayName": "Hana Host", "email": "host@example.org", "host": True,
     "joinedTime": T(9, 0), "leftTime": T(11, 0), "devices": [dev(T(9, 0), T(11, 0))]},
    {"id": "p1", "displayName": "Alice Andersen", "email": "Alice@Example.org", "joinedTime": T(9, 1), "leftTime": T(11, 0),
     "devices": [dev(T(9, 1), T(10, 0)), dev(T(10, 5), T(11, 0), "webex_meeting_center_web")],
     "breakoutSessionsAttended": [bo("T1-01", T(9, 30), T(10, 0)), bo("T1-02", T(10, 5), T(10, 30))]},
    {"id": "p2a", "displayName": "Bob Berg", "email": "bob@example.org", "joinedTime": T(9, 0), "leftTime": T(11, 0),
     "devices": [dev(T(9, 0), T(11, 0))], "breakoutSessionsAttended": [bo("T1-02", T(9, 30), T(10, 30))]},
    {"id": "p2b", "displayName": "Bob Berg", "email": "bob@example.org", "joinedTime": T(9, 0), "leftTime": T(11, 0),
     "devices": [dev(T(9, 0), T(11, 0), "tp_endpoint", audioType="pstn", callType="callIn", durationSecond=7200)]},
    {"id": "p3", "displayName": "Carol Diaz", "email": "carol@walkin.example", "joinedTime": T(9, 10), "leftTime": T(10, 40),
     "devices": [dev(T(9, 10), T(10, 40))], "breakoutSessionsAttended": [bo("T2-01", T(9, 31), T(10, 30))]},
    {"id": "p4", "displayName": "Lead One", "email": "lead1@example.com", "coHost": True, "joinedTime": T(8, 55), "leftTime": T(11, 0),
     "devices": [dev(T(8, 55), T(11, 0))], "breakoutSessionsAttended": [bo("T1-01", T(9, 30), T(10, 30))]},
    {"id": "p5", "displayName": "Dave Dahl", "email": "dave@example.org", "joinedTime": T(9, 0), "leftTime": T(9, 20),
     "devices": [dev(T(9, 0), T(9, 20))]},
    {"id": "p6", "displayName": "Board Room 7", "email": "boardroom7@rooms.webex.com", "joinedTime": T(9, 0), "leftTime": T(11, 0),
     "devices": [dev(T(9, 0), T(11, 0), "tp_endpoint")]},
    {"id": "p7", "displayName": "Ben", "email": "abc123@guest.webex.localhost", "joinedTime": T(9, 5), "leftTime": T(9, 50),
     "devices": [dev(T(9, 5), T(9, 50), "webex_meeting_center_web")]},
    {"id": "p8", "displayName": "Call-in User_3", "email": "", "joinedTime": T(9, 2), "leftTime": "1970-01-01T00:00:00.000Z",
     "devices": [dev(T(9, 2), "1970-01-01T00:00:00.000Z", "phone", audioType="pstn", callType="callIn")]},
]

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, obj, headers=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("TrackingID", "MOCK_123")
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query))
        LOG.append(self.path)
        if u.path == "/v1/_phase":
            STATE["phase"] = int(q.get("n", 1)); return self.send(200, {"phase": STATE["phase"]})
        if u.path == "/v1/_puts":
            return self.send(200, {"puts": STATE["puts"], "wputs": STATE["wputs"]})
        if u.path == "/v1/_regcalls":
            return self.send(200, {"calls": STATE["regCalls"]})
        if self.headers.get("Authorization") != "Bearer good":
            return self.send(401, {"message": "The request requires a valid access token set in the Authorization request header."})
        if u.path == "/v1/people/me":
            return self.send(200, {"displayName": "Test Host", "emails": ["host@example.org"]})
        if u.path.startswith("/v1/meetings/") and u.path.endswith("/registration"):
            mid = urllib.parse.unquote(u.path.split("/")[3])
            if mid == "seriesF":
                return self.send(200, FORM)
            return self.send(404, {"message": "Registration is not enabled"})
        if u.path.startswith("/v1/meetings/") and u.path.endswith("/registrants"):
            mid = urllib.parse.unquote(u.path.split("/")[3])
            STATE["regCalls"].append(dict(q))
            if mid != "seriesF":
                return self.send(404, {"message": "Meeting not found"})
            a, b = _iso(q["registrationTimeFrom"]), _iso(q["registrationTimeTo"])
            if not (datetime.timedelta(0) < b - a <= datetime.timedelta(days=90)):
                return self.send(400, {"message": "The interval must be within 90 days"})
            hits = [r for r in REGISTRANTS if a <= _iso(r["registrationTime"]) < b]
            return self.send(200, {"items": hits[:min(100, int(q.get("max", 10)))]})     # no paging, like the docs
        if u.path.startswith("/v1/meetings/") and u.path.count("/") == 3:
            mid = urllib.parse.unquote(u.path.split("/")[3])
            if mid in BY_ID:
                return self.send(200, BY_ID[mid])
            return self.send(404, {"message": "Meeting not found"})
        if u.path.startswith("/v1/meetings/") and u.path.endswith("/breakoutSessions"):
            mid = urllib.parse.unquote(u.path.split("/")[3])
            if mid == "seriesF":
                return self.send(200, {"items": STATE["pre"]})
            if mid == "webinarW":
                return self.send(200, {"items": STATE["wpre"]})
            if mid == "instF_I_1":
                return self.send(200, {"items": FLOW_ROOMS})
            if mid == "endE_I_1":
                return self.send(200, {"items": ROOMS_HELD})
            return self.send(404, {"message": "Meeting not found"})
        if u.path == "/v1/meetings":
            if q.get("meetingNumber") == "888777666":
                return self.send(200, {"items": [WEBINAR]})
            if q.get("meetingNumber") == "888777000":
                return self.send(200, {"items": [WEBCAST]})
            if q.get("meetingNumber") == "321654987":
                return self.send(200, {"items": [FLOW_SERIES]})
            if q.get("meetingSeriesId") == "seriesF" and q.get("state") == "inProgress":
                return self.send(200, {"items": [FLOW_LIVE]})
            if q.get("meetingNumber") == "555666777":
                return self.send(200, {"items": [{"id": "seriesE", "meetingType": "meetingSeries", "title": "Sample Workshop", "meetingNumber": "555666777"}]})
            if q.get("meetingNumber") == "999000111":
                return self.send(200, {"items": [{"id": "prP", "meetingType": "meetingSeries", "scheduledType": "personalRoomMeeting", "title": "My Personal Room", "meetingNumber": "999000111"}]})
            if q.get("meetingSeriesId") == "seriesE" and q.get("state") == "ended":
                assert q.get("from") and q.get("to")
                return self.send(200, {"items": ENDED_SERIES})
            if q.get("meetingType") == "meeting" and q.get("state") == "ended" and not q.get("meetingSeriesId"):
                assert q.get("from") and q.get("to")
                return self.send(200, {"items": ENDED})
            if q.get("meetingNumber") == "111222333":
                return self.send(200, {"items": [{"id": "seriesA", "meetingType": "meetingSeries", "title": "Team Sync / Q4: Planning", "meetingNumber": "111222333"}]})
            if q.get("meetingNumber") == "444555666":
                return self.send(200, {"items": [{"id": "schedB", "meetingSeriesId": "seriesB", "meetingType": "scheduledMeeting", "title": "Team B", "meetingNumber": "444555666"}]})
            if q.get("meetingNumber") == "777888999":
                return self.send(200, {"items": [{"id": "schedC", "meetingSeriesId": "seriesC", "meetingType": "scheduledMeeting", "title": "Team C", "meetingNumber": "777888999", "start": "2026-11-16T19:00:00Z"}]})
            if q.get("meetingNumber"):
                return self.send(200, {"items": []})
            if q.get("meetingSeriesId") == "seriesB" and q.get("state") == "inProgress":
                return self.send(200, {"items": [{"id": "instB_I_9", "title": "Team B", "meetingNumber": "444555666", "start": "2026-11-16T19:30:00Z", "state": "inProgress"}]})
            if q.get("meetingSeriesId"):
                return self.send(200, {"items": []})
            if q.get("meetingType") == "meeting" and q.get("state") == "inProgress":
                return self.send(200, {"items": LIVE})
            return self.send(200, {"items": []})
        if u.path == "/v1/meetingParticipants":
            mid = q["meetingId"]
            if mid == "forbidden":
                return self.send(403, {"message": "User is not the host"})
            if mid == "endE_I_1":
                return self.send(200, {"items": ENDED_PEOPLE})
            if mid == "instF_I_1":
                return self.send(200, {"items": flow_people()})
            people = make_participants(mid)
            mx = int(q.get("max", 10)); cur = int(q.get("cursor", 0))
            if cur == 300 and not STATE["throttled"]:
                STATE["throttled"] = True
                return self.send(429, {"message": "Too many requests"}, {"Retry-After": "1"})
            page = people[cur:cur + mx]
            hdr = {}
            if cur + mx < len(people):
                nq = dict(q, cursor=str(cur + mx))
                hdr["Link"] = '<%s/meetingParticipants?%s>; rel="next"' % (BASE, urllib.parse.urlencode(nq))
            return self.send(200, {"items": page}, hdr)
        self.send(404, {"message": "nope"})

    def do_PUT(self):
        u = urllib.parse.urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.headers.get("Authorization") != "Bearer good":
            return self.send(401, {"message": "bad token"})
        if u.path == "/v1/meetings/seriesF/breakoutSessions":
            STATE["puts"].append(body)
            STATE["pre"] = [{"id": "p%d" % i, "name": x["name"], "invitees": x.get("invitees", [])}
                            for i, x in enumerate(body.get("items", []))]
            return self.send(200, {"items": STATE["pre"]})
        if u.path == "/v1/meetings/webinarW/breakoutSessions":
            STATE["wputs"].append(body)
            STATE["wpre"] = [{"id": "w%d" % i, "name": x["name"], "invitees": x.get("invitees", [])}
                             for i, x in enumerate(body.get("items", []))]
            return self.send(200, {"items": STATE["wpre"]})
        self.send(404, {"message": "nope"})

if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
