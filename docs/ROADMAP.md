# Roadmap

## Now (2.0): local app, shipped as a zip, updates itself
- Runs on each user's laptop (standard-library Python, no installs). Distributed as the release zip
  (`tools/release.py`); installed copies update from GitHub Releases (`localapp/updater.py`).
- Code layout already fits a hosted version later: `core/` takes the token and inputs and returns data
  or file contents, with no global state and nothing written to disk; `localapp/` is one front end.

## Next (2.1): Webex Webinars
Same Meetings API (`scheduledType: "webinar"`). 2.0 recognizes a webinar, warns, and refuses to send
preassignments. To support it: detect it when linking (no toggle); warn before sending that Webex makes
preassigned attendees panelists; during the webinar the live list only has panelists and unmuted attendees,
so the plan and session check need a test webinar first (2-3 real attendees) to see what Webex returns.
Also for meetings and webinars: load registrations (with custom-question answers, e.g. the track) from
`GET /meetings/{seriesId}/registrants` instead of an uploaded export.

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
