# Webex Breakout Session Manager

A small app for Webex meetings and webinars with breakout sessions. It runs on your own laptop and opens in your browser.

- **Before the meeting:** turn a sessions sheet and the registration export into breakout session assignments, then send them to Webex (or import the CSV yourself).
- **During the meeting:** see who is actually there, get a step-by-step plan to rebalance the sessions before you start them, and check afterwards that everyone is in the right session.
- **After the meeting:** an Excel report with everyone's join and leave times, including in each breakout session.

Nothing needs to be installed except Python 3, which most Macs already have (on Windows, install it from python.org or the Microsoft Store). Your Webex token is never saved to disk.

## Getting started

1. Unzip the folder anywhere, for example in Documents.
2. **Mac:** double-click **`Start (Mac).command`**.
   - If macOS says it "cannot be opened because it is from an unidentified developer", right-click the file, choose **Open**, then click **Open** again. You only do this once.
   - If macOS offers to install the "command line developer tools", accept, then double-click the file again.
   - **Windows:** first right-click the zip and choose **Extract All…** (the app doesn't run from inside the zip), then double-click **`Start (Windows).bat`** in the extracted folder.
   - If Windows says "Windows protected your PC", click **More info**, then **Run anyway**. You only do this once.
   - Windows doesn't come with Python: if the window says Python wasn't found, install Python 3 from <https://www.python.org/downloads/> or the Microsoft Store, then double-click the file again.
3. A small window opens, and the app opens in your browser at `http://127.0.0.1:8765`. Keep the small window open while you use the app; close it to quit.
4. **Connect:** go to <https://developer.webex.com/docs/getting-started>, sign in with your Webex account, copy your **Personal Access Token** and paste it into the app. The token lasts 12 hours, so get a new one each day. Use the token of the meeting's **host**.

### Updates

When a new version is available, a banner at the top offers **Update now**. The app downloads it, checks that it works, keeps a copy of the current version, and restarts by itself. Your events and files are not touched. Don't update during a meeting.

## Events

Everything you do belongs to an **event** (for example "Team Workshop 2027"), shown at the top of the page. Each event has its own folder:

`Documents → Webex Breakout Session Manager → Events → <event name>`

It holds the files you uploaded and everything the app makes (Excel files and CSVs). Click **Files** to open it. (On Windows, if your Documents folder is in OneDrive, the folder is there too.) Upload a file once and every tab uses it, even after you close and reopen the app. Use **New event** for the next event, and the list next to it to switch.

**Link the meeting.** Type the Webex meeting or webinar number (or paste the link) under the event name and click **Link meeting**. The app then finds the live meeting, the place to send the sessions, the registrations, and the ended sessions for the report by itself. It recognizes a webinar by itself (see [Webinars](#webinars)).

## Before the meeting

**1. Breakout sessions and staff.** Upload a .csv or .xlsx with one row per breakout session. Click **Template** for the format.

| Column | Required? | Notes |
|---|---|---|
| Track | optional | Groups sessions by topic. Fill it in for every session or for none. |
| Name of Breakout Session | **required** | Becomes the Webex session name. If the same name appears in several tracks (e.g. "Session 1"), the track is added in front. |
| Session Lead | optional | |
| Session Support | optional | |
| Email address 1 | optional | The session lead's email. Staff without an email can't be preassigned (the app warns you). |
| Email address 2 | optional | The session support's email. |

Each person can be in one session only. The app lists every row that needs fixing.

**Numbered sessions:** if a track has only one session, its name is a pattern: "Session" becomes Session 1, Session 2, …; "Session 5" becomes Session 5, Session 6, … The app creates as many as needed (about 10 attendees per session unless you set a minimum or maximum).

**2. Registrations.** Either upload the registration export (.csv or .xlsx), or click **Load from Webex** to get the registrations of the linked meeting or webinar straight from Webex.
- An uploaded file needs a **name** and an **email** column, and, if the sessions have tracks, each person's **preferred track**.
- **Load from Webex** reads the registrations of the past year, with the answers to the registration questions. If the sessions have tracks, one registration question must have the track names as answers (a drop-down list works best); the app finds it by itself. Only **approved** registrations are used: the app says how many are pending approval or rejected. Click it again for people who registered since. The registrations are saved in the event as `Webex registrations - <date>.xlsx`.

Small differences in the track are accepted (upper/lower case, extra spaces, "&" for "and"). The app shows how many chose each track and which values it couldn't match. The same registrations are used during the meeting (to place people who weren't preassigned) and after it (who didn't join).

**3. Create the session assignments.**
- **Leave out registrants at …** (on by default, filled in with your own email domain when you connect, e.g. your company's). Session staff are always included.
- **Minimum session size** and **Maximum number of sessions** (per track or in total, when there are tracks). Leave both empty to use every session, filled evenly.
- Skipped: rows with no valid email, unmatched tracks, left-out domains. If someone registered twice, the later registration wins.
- Saved in the event folder: `Breakout Session preassignments - <date>.csv` (Webex's format) and `Breakout Session plan - <date>.xlsx` (Summary, Sessions, Assignments, Skipped).

**4. Put the breakout session preassignments in Webex.** Choose one:
- **I'll import the CSV in Webex myself:** on your Webex site, open the meeting → **Edit** → **Advanced settings → Scheduling options** → **Enable breakout sessions** → **Preassign breakout sessions** → **Import from CSV**, then **Create** and **Save**.
- **Send them to Webex for me:** click **Check the meeting in Webex**. The app shows the meeting and the breakout sessions it has now. Choose whether Webex should email the host and invitees, then **Send** and confirm. The app reads the sessions back from Webex to check they match. This only works before the meeting starts, and not for Personal Room meetings.

Either way, everyone in the CSV is invited to the meeting. For a webinar, see [Webinars](#webinars).

## During the meeting

1. **Find the live meeting.** One click if the meeting is linked; otherwise **Show my live meetings** and pick it. Webex can take up to 15 minutes to list a meeting as live; the app then uses the meeting's latest session.
2. **Snapshot** (optional). An Excel list of everyone in the meeting now: name, email, role (host, co-host, attendee) and status. Tick "also include people in breakout sessions" if needed.
3. **Breakout action plan.** Shortly before you click **Start breakout sessions**, click **Build action plan**. The app takes a fresh snapshot and compares it with the session CSV. For each track (or group), it keeps as many sessions as possible with at least the minimum size, keeping the fullest sessions so as few people as possible move. It tells you exactly what to do in Webex's **Breakout sessions** dialog:
   - **Moves**, grouped "from session → to session" with the names, so you can select a batch and click **Move to session** once.
   - **Sessions to close**, and where their lead and support go.
   - **Missing staff**, and **people not in the CSV**.

   People keep joining? Click **Rebuild plan**: it takes a new snapshot and shows only what changed since the last plan. The full plan is saved as `Breakout action plan - <date>.xlsx`.
4. **Check the sessions.** After you start the breakouts, click **Check the sessions** to see who is in another session than planned, who is still in the main session, and who is in a session but not in the plan. It only reads from Webex. Saved as `Session check - <date>.xlsx`.

**Using only this tab.** The CSV doesn't have to come from this app: any CSV in Webex's format (session name, email address) works.
- **Internal email domain** (default: your own email domain, from the token you connected with): people at this domain in the CSV are the **session staff** of their session. They aren't counted as attendees, and if their session closes the plan moves them to another open session in the same group. Leave it empty to count everyone as an attendee.
- **Groups of sessions:** the app recognizes groups from the session names (it ignores text in brackets and words with digits: "T1-02: Negotiate (Alex Rivera)" → Negotiate), or from session codes ("T1-02" → T1). Check them, edit them or treat all sessions as one group, then **Confirm groups**. The app remembers your choice for this event.
- **Minimum session size:** 10 by default.

**People who weren't preassigned.** If the event has a registration report (step 2), the app uses it for anyone who is in the meeting but not in the CSV: it looks them up by **email**, then by **full name** (ignoring accents, case, brackets and word order; one-word names are never matched). Someone preassigned under another email goes to that session; others go to a session of the track they picked. Check the **Place in** list, or choose **Don't place** for an answer.

**Left out of the plan** (listed by name, with the reason): entries with no email (video devices, phone dial-ins), room devices (@rooms.webex.com), guests who joined from a browser without signing in, and people at the internal domain who aren't session staff.

## After the meeting

1. **Choose the meeting:** one click finds the ended sessions of the linked meeting, or pick from your meetings of the last 30 days. Webex lists a meeting about 15 minutes after it ends; a meeting started more than once has one entry per session.
2. **Get attendance report.** It compares with the event's session CSV and registration report (untick either to leave it out). Saved as `Meeting report - <meeting title> - <date>.xlsx`:

| Sheet | One row per | Shows |
|---|---|---|
| Attendees | person | role, entry type, first joined, last left, minutes in the meeting, in breakout sessions and in the main session, connections, sessions attended; with the CSV: preassigned session and whether they went there; with registrations: registered? and track picked |
| Breakout sessions | person per session visit | session, joined, left, minutes |
| Sessions | breakout session | people, average minutes, first join and last leave; with the CSV: preassigned, who came, staff who came / not seen |
| Connections | join | joined, left, minutes, device and audio type |
| Registered, didn't join | registration | only with a registration report |
| About | | meeting details, counts, how minutes are counted |

Minutes count overlapping connections once (e.g. the Webex app plus a phone for audio). Times are in this laptop's time zone. Only the host's token works.

## Webinars

The app works with Webex Webinars too (tested with a real webinar in November 2026). What's different:

- **Before the webinar: the same as for a meeting.** Registrations from Webex, session assignments, and sending them to Webex all work. Preassigned attendees stay attendees. (Webex's documentation says they become panelists; in the test they didn't.)
- **Preassignment is the only way to place people.** When the breakout sessions start, preassigned attendees are sent to their session. But in a webinar the host can't move anyone between sessions or place someone who wasn't preassigned. To let people who weren't preassigned join a session, turn on **Let anyone join all sessions** when you start the breakout sessions; preassigned people can then switch sessions too.
- **During the webinar: the live tools are off.** While a webinar runs, Webex doesn't give the app the list of who is in it (not even the host), so the "During the meeting" tab explains this instead of showing the snapshot, action plan and session check.
- **After the webinar: the attendance report works**, with everyone's times and the breakout sessions each person joined. This is the only way to see who went where: during a webinar, the host only sees who is in a session by joining it.
- **Webcast view** (for very large webinars) doesn't support breakout sessions. The app recognizes it and won't send preassignments.

## Good to know

- **Only the meeting host can do this.** Webex lets only the host (or a Webex admin) read the attendee list and set breakout sessions.
- **Who is counted.** Snapshots include people in the **joined** state in the main meeting; people in the lobby, or who left, are not included.
- **Personal Room meetings** can only be picked from **Show my live meetings**, and Webex can't preassign their breakout sessions.
- **Theme:** System / Light / Dark, top right.

## Will this affect the meeting?

The app is built so that it cannot flood Webex with requests:

- **It only reads during the meeting.** The one thing it changes in Webex is the breakout preassignments, before the meeting, and only after you confirm. It never admits, mutes, moves or removes anyone, and it contacts Webex only when you click a button (plus one check for app updates when it starts).
- **Each click makes a small, fixed number of requests.** A snapshot of 1,000 people takes about 10 requests, with a short pause between each.
- **Retries are strictly limited:** at most 3 tries per request, and one click always ends within 90 seconds.
- **It backs off when asked:** if Webex says "slow down" for long, the app stops all requests until that time has passed.
- **It can't loop:** paging stops after 30 pages, or as soon as Webex returns the same page twice.
- **One thing at a time:** extra clicks, or a second browser tab, are refused instead of sending more requests. Two snapshots (or two reports) must be at least 10 seconds apart.

## Troubleshooting

| What you see | What to do |
|---|---|
| "Webex did not accept the access token" | The token has expired or was pasted incompletely. Copy a new one. |
| "Only the meeting host (or a Webex admin)…" | Use the host's token. |
| "Could not reach Webex" | Check your internet connection or VPN. |
| 0 people in the meeting | Check that the meeting is running and that you picked the live session. |
| "Can't reach the app" | Its window was closed, or the tab is from an earlier run. Double-click the Start file again. |
| The browser didn't open | Open `http://127.0.0.1:8765` yourself. The small window shows the exact address. |
| The page looks unstyled | The styles and icons load from the internet (jsdelivr.net). The app still works without them. |
| An update went wrong | The app keeps the previous version: ask whoever sent you the app, or unzip the original zip again. Your events are in Documents and stay where they are. |

## For developers

- `app.py` starts the app. `core/` is the shared logic (Webex client with the safety limits, meetings, session planning, report, workbooks; standard library only, no global state, writes nothing to disk). `localapp/` is the local front end (web server, events, self-update). `web/` is the page (Momentum Design icons and Webex color tokens from the jsDelivr CDN, `--webex-snap-*` CSS variables, System/Light/Dark theme).
- Tests: `python3 tests/run_all.py` (on Windows: `py tests/run_all.py`; uses mock Webex and GitHub servers; no network).
- Release: bump `VERSION`, add a section to `CHANGELOG.md`, commit, then `python3 tools/release.py publish`. Installed copies offer the update. `python3 tools/release.py build` only makes `dist/Webex-Breakout-Session-Manager.zip`, the file to send to colleagues.
- Webex APIs: `GET /people/me`, `GET /meetings`, `GET /meetings/{id}`, `GET /meetingParticipants`, `GET /meetings/{id}/breakoutSessions`, `GET /meetings/{seriesId}/registration` and `GET /meetings/{seriesId}/registrants` (registrations), and `PUT /meetings/{id}/breakoutSessions` (preassignments, after confirmation).
- A git checkout never updates itself (use `git pull`). `PORT=9000 python3 app.py` changes the port; `WXSNAP_DATA_DIR` changes where events are kept.

## License

MIT, see [LICENSE](LICENSE).
