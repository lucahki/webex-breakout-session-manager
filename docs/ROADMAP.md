# Roadmap

## Now (2.0): local app, shipped as a zip, updates itself
- Runs on each user's laptop (standard-library Python, no installs). Distributed as the release zip
  (`tools/release.py`); installed copies update from GitHub Releases (`localapp/updater.py`).
- Code layout already fits a hosted version later: `core/` takes the token and inputs and returns data
  or file contents, with no global state and nothing written to disk; `localapp/` is one front end.

## 2.1: Webex Webinars
Same Meetings API (`scheduledType: "webinar"`; list calls with `meetingType=meeting` already return webinars).
Done: link a webinar; send preassignments (same confirmation as a meeting); refuse webcast view
(`enabledWebcastView`); load registrations from Webex (`/registration` + `/registrants`, 90-day windows over a
year, a full window of 100 split in half because paging isn't documented), for meetings and webinars; live
tools (snapshot, plan, session check) refused for webinars, with an explanation; report minutes fixed.

What a real webinar showed (November 2026, host + 3 attendees, 2 preassigned):
- A one-time webinar's `scheduledMeeting` id equals its series id. The live instance was listed ~4 minutes
  after the start.
- `PUT /breakoutSessions` worked and read back. Preassigned attendees stayed **attendees** (Webex's docs say
  panelists): not in `/meetingInvitees?panelist=true`, not under Panelists in the client.
- Live `/meetingParticipants` returned **nobody** (not even the host), with the instance id and the series id,
  before and during breakout sessions; live `/breakoutSessions` returned none.
- In the client: preassigned attendees are sent to their session ("join now" / "join later"); the host can't
  move attendees or place someone who wasn't preassigned; with "Let anyone join all sessions" anyone can pick a
  session; the host only sees who is in a session by joining it.
- After the webinar: every participant, one record per rejoin; a record's device times stop when the person
  goes into a breakout session, and `breakoutSessionsAttended` has the session times separately. Starting the
  sessions twice gives two rounds with new session ids and the same names.
Still open: whether `sendEmail: false` suppresses all emails; registrants paging past 100.

## Later, maybe
- **Hosted version** (Webex embedded/sidebar app, and a remote MCP server for Claude, ChatGPT or Gemini).
  Needs a server everyone can reach, Webex sign-in (OAuth integration, secret only on the server),
  per-user sessions, saved events on the server, a data-retention decision and a privacy review.
  Ask IT/security first which hosting is allowed.
- **Webex sign-in for the local app.** Every Webex OAuth flow needs the client secret, which can't be
  kept secret in a public repo or zip, so the local app keeps the personal access token for now.
- **Moving people automatically** with the Web SDK (`meeting.breakouts.assign`), before breakouts start.
  Untested: needs a proof of concept in a test meeting (browser rules for http://127.0.0.1, which account joins).
- **MCP tools** (read-only first): `find_meetings`, `attendance_report`, `breakout_rooms`, `snapshot`,
  `check_rooms`. Return counts by default and per-person detail only on request.
- Tooling for server parts: uv with `pyproject.toml` + `uv.lock` (`uv export > requirements.txt` for pip).

## Open questions
- Real meeting data: is someone who leaves a session and comes back one visit or two? How long does Webex
  keep ended-meeting data?
- Does `PUT /meetings/{id}/breakoutSessions` replace all existing sessions? (The app reads them back and
  reports any differences.) Does `sendEmail: false` suppress every invitation email?
