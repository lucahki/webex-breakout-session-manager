/* Webex Breakout Session Manager - page logic. Talks only to the local app (127.0.0.1). */
"use strict";
const $ = (id) => document.getElementById(id);
const I = (name, extra) => '<i class="icon icon-' + name + (extra ? " " + extra : "") + '" aria-hidden="true"></i>';
let token = "";
let me = null;
let state = null;          // /api/state
let liveMeeting = null;    // the live meeting instance (During tab)
let endedMeeting = null;   // the ended session (After tab)

function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c])); }
const MSG_ICON = {error: "error-legacy-filled", warn: "warning-filled", info: "info-circle-filled", good: "check-circle-filled"};
function msgHtml(text, kind, html) {
  kind = kind || "error";
  return '<div class="msg ' + kind + '">' + I(MSG_ICON[kind]) + '<div>' + (html ? text : esc(text)) + '</div></div>';
}
function msg(where, text, kind, html) { $(where).innerHTML = text ? msgHtml(text, kind, html) : ""; }
function okLine(html) { return '<div class="ok">' + I("check-circle-filled") + '<span>' + html + '</span></div>'; }
function fmtTime(iso) { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleString([], {dateStyle: "medium", timeStyle: "short"}); }
function plural(n, one, many) { return n + " " + (n === 1 ? one : (many || one + "s")); }

const NOT_RUNNING = "Can't reach the app. It isn't running anymore: its window was probably closed, " +
  "or this tab is left over from an earlier run. Double-click 'Start (Mac).command' (or 'Start (Windows).bat') again, " +
  "then use the browser tab it opens.";
async function api(path, body) {
  let r;
  try {
    r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"},
                           body: JSON.stringify(Object.assign({token}, body || {}))});
  } catch (e) { throw new Error(NOT_RUNNING); }
  const data = await r.json().catch(() => ({error: "Unexpected response from the app."}));
  if (!r.ok) throw new Error(data.error || ("Error " + r.status));
  return data;
}
async function busy(btn, label, fn) {
  const was = btn.disabled, keep = document.createElement("span"), ind = document.createElement("span");
  keep.hidden = true;
  while (btn.firstChild) keep.appendChild(btn.firstChild);      // the button's own label stays in the page
  ind.innerHTML = I("refresh-regular", "spinning") + esc(label);
  btn.append(keep, ind); btn.disabled = true; btn.setAttribute("aria-busy", "true");
  try { return await fn(); } finally {
    ind.remove(); while (keep.firstChild) btn.appendChild(keep.firstChild); keep.remove();
    btn.removeAttribute("aria-busy"); btn.disabled = was;
    refreshButtons();
  }
}
/* buttons whose state depends on what's loaded: recomputed after every request */
function refreshButtons() {
  if (!state) return;
  const m = state.event.meeting;
  $("liveFind").disabled = !m; $("aFind").disabled = !m;
  renderPushNeeds(); renderRegWebexNeeds(); updatePlanButton();
}
/* the open event changes when switching: answers that arrive later for the old event are dropped */
let evSeq = 0;
function guard() { const s = evSeq; return () => s !== evSeq; }
function readFile(input) {
  return new Promise((resolve, reject) => {
    const f = input.files && input.files[0];
    if (!f) return resolve(null);
    const r = new FileReader();
    r.onload = () => resolve({name: f.name, data: r.result});
    r.onerror = () => reject(new Error("Couldn't read " + f.name));
    r.readAsDataURL(f);
  });
}
function fileRow(label, path, name) {
  const id = "f" + Math.random().toString(36).slice(2);
  setTimeout(() => {
    $(id + "o").onclick = () => api("/api/open", {file: path}).catch(e => alert(e.message));
    $(id + "r").onclick = () => api("/api/open", {file: path, reveal: true}).catch(e => alert(e.message));
  });
  return '<div class="file-row">' + I(name.endsWith(".csv") ? "document-regular" : "file-excel-regular") + esc(label) + ' <b>' + esc(name) + '</b>' +
    '<button class="btn small" type="button" id="' + id + 'o">Open</button><button class="btn ghost small" type="button" id="' + id + 'r">' + I("open-in-folder-regular") + 'Show in folder</button></div>';
}
function setEnabled(id, on) { $(id).classList.toggle("disabled", !on); $(id).inert = !on; }

/* a small promise-based dialog */
function ask(title, bodyHtml, okLabel, opts) {
  opts = opts || {};
  return new Promise(resolve => {
    const d = $("dlg");
    $("dlgTitle").innerHTML = (opts.icon ? I(opts.icon) : "") + esc(title);
    $("dlgBody").innerHTML = bodyHtml;
    $("dlgOk").textContent = okLabel || "OK";
    $("dlgCancel").hidden = !!opts.noCancel;
    $("dlgCancel").onclick = () => d.close("cancel");
    d.onclose = () => resolve(d.returnValue === "ok" ? (opts.collect ? opts.collect() : true) : false);
    d.returnValue = "";
    d.showModal();
  });
}

/* what's different in a webinar (tested with a real webinar, November 2026) */
const WEBINAR_SESSIONS_NOTE = "<b>In a webinar, preassignment is the only way to place people.</b> Once the breakout sessions start, " +
  "preassigned attendees are sent to their session (they stay attendees), but the host can't move anyone or place someone who wasn't preassigned. " +
  "To let people who weren't preassigned join a session, turn on <b>Let anyone join all sessions</b> when you start the breakout sessions " +
  "(preassigned people can then switch sessions too).";
const WEBINAR_LIVE_NOTE = "<b>Not available for webinars.</b> While a webinar runs, Webex doesn't give this app the list of who is in it " +
  "(not even the host), and the host can't move attendees between breakout sessions. So the snapshot, action plan and session check only work for meetings. " +
  "After the webinar, the <b>attendance report</b> shows everyone and the breakout sessions each person joined.";

/* ================= state, events, meeting link ================= */
async function loadState() {
  state = await api("/api/state");
  $("ver").textContent = "v" + state.version;
  renderEvent();
  renderUpdate(state.update);
  renderFoot();
  return state;
}
function renderEvent() {
  const ev = state.event;
  $("evName").textContent = ev.name;
  $("evSwitch").disabled = state.events.length < 2;
  $("evSwitch").setAttribute("data-tip", state.events.length < 2 ? "Switch event (there's only this one so far)" : "Switch to another event (" + (state.events.length - 1) + " more)");
  const m = ev.meeting;
  $("evMeeting").innerHTML = m
    ? I("meetings-regular") + '<span>' + (m.scheduledType === "webinar" ? "Webex webinar" : "Webex meeting") + ': <b>' + esc(m.title) + '</b>' + (m.meetingNumber ? ' &middot; ' + esc(m.meetingNumber) : '') +
      (m.start ? ' &middot; ' + esc(fmtTime(m.start)) : '') + '</span><button class="btn ghost small" type="button" id="evUnlink">' + I("unlink-regular") + 'Change</button>'
    : I("meetings-regular") + '<span class="names">No Webex meeting linked yet. Link it to find the live meeting, send sessions to Webex and get reports with one click.</span>';
  $("evLinkRow").hidden = !!m;
  if (m && m.scheduledType === "webinar") $("evMeeting").innerHTML += msgHtml(m.webcastView
    ? "<b>This webinar uses webcast view.</b> Webex doesn't support breakout sessions in webcast view: turn it off in the webinar's settings in Webex, then link the webinar again."
    : "<b>This is a Webex webinar.</b> Before: everything works as for a meeting. During: the live tools are off, because Webex doesn't list " +
      "who is in a running webinar and the host can't move attendees, so preassign everyone beforehand. After: the attendance report works.",
    m.webcastView ? "error" : "info", true);
  renderDuringWebinar();
  if (m) $("evUnlink").onclick = () => api("/api/meeting/unlink").then(s => { state = s; renderEvent(); }).catch(e => msg("mEv", e.message));
  const f = ev.files, facts = [];
  if (f.staff) facts.push(I("document-regular") + "Sessions sheet: " + esc(f.staff.name));
  if (f.registrations) facts.push(I("people-regular") + "Registrations: " + esc(f.registrations.name));
  if (f.assignments) facts.push(I("breakout-session-regular") + "Session CSV: " + esc(f.assignments.name));
  if (ev.pushed) facts.push(I("send-regular") + (ev.pushed.manual ? "Imported in Webex " : "Sent to Webex ") + esc(ev.pushed.at));
  $("evFacts").innerHTML = facts.map(x => '<span class="tag">' + x + '</span>').join("");
  $("nC").classList.toggle("done", !!(f.assignments && f.assignments.note === "made"));
  $("liveFindLbl").textContent = m ? "Find the live meeting" : "Find the live meeting (link it above first)";
  $("aFindLbl").textContent = m ? "Find the sessions of " + m.title : "Find the sessions (link the meeting above first)";
  $("liveFind").disabled = !m; $("aFind").disabled = !m;
  renderPushNeeds(); renderRegWebexNeeds(); renderPushManual();
}
$("evSwitch").onclick = async () => {
  const others = state.events.filter(e => e.id !== state.event.id);
  const id = await ask("Switch event", '<div class="choice">' + others.map((e, i) =>
    '<label><input type="radio" name="evPick" value="' + esc(e.id) + '"' + (i === 0 ? " checked" : "") + '><span><b>' + esc(e.name) + '</b>' +
    '<small>' + (e.opened ? "Last opened " + esc(fmtTime(e.opened)) : "") + '</small></span></label>').join("") + '</div>', "Open",
    {icon: "calendar-month-regular", collect: () => (document.querySelector('input[name="evPick"]:checked') || {}).value});
  if (id) switchTo("/api/events/open", {id});
};
$("evNew").onclick = async () => {
  const name = await ask("New event", '<p class="hint top">One event holds its files, settings and reports in its own folder.</p>' +
    '<input type="text" id="newEvName" placeholder="e.g. Team Workshop 2027" style="width:100%" aria-label="Event name">', "Create",
    {icon: "calendar-add-regular", collect: () => $("newEvName").value});
  if (name !== false) switchTo("/api/events/create", {name});
};
$("evRename").onclick = async () => {
  const name = await ask("Rename event", '<input type="text" id="renName" value="' + esc(state.event.name) + '" style="width:100%" aria-label="Event name">', "Rename",
    {icon: "edit-regular", collect: () => $("renName").value});
  if (name !== false && name.trim()) api("/api/events/rename", {name}).then(s => { state = s; renderEvent(); }).catch(e => msg("mEv", e.message));
};
$("evFolder").onclick = () => api("/api/open", {file: state.event.folder}).catch(e => msg("mEv", e.message));
async function switchTo(path, body) {
  msg("mEv", "");
  try { state = await api(path, body); } catch (e) { msg("mEv", e.message); return; }
  evSeq++;
  clearLive(); clearEnded();
  ["snapResult", "planResult", "checkResult", "aResult", "prepResult", "pushPreview", "staffInfo", "regInfo", "csvInfo", "fbInfo",
   "m1", "m2", "m3", "m4", "mA", "mB", "mC", "mD", "mG", "mF", "mA1", "mA2", "mA2s"].forEach(id => $(id).innerHTML = "");
  liveDefaultsSet = false; groupKeyLoaded = ""; planBuilt = false; $("planLbl").textContent = "Build action plan";
  aDomainSet = false; fbOverride = {}; fbData = null; liveInfo = null; groupsConfirmed = false; $("groupBox").hidden = true;
  renderEvent(); refreshAll();
}
$("evLink").onclick = () => busy($("evLink"), "Looking it up", async () => {
  msg("mEv", "");
  if (!token) { msg("mEv", "Connect to Webex first (top right), so the app can look up the meeting."); showConnect(true); return; }
  try { const r = await api("/api/meeting/link", {query: $("evQuery").value}); state.event.meeting = r.meeting; $("evQuery").value = ""; renderEvent(); }
  catch (e) { msg("mEv", e.message); }
});
$("evQuery").addEventListener("keydown", e => { if (e.key === "Enter") $("evLink").click(); });

/* ================= connect ================= */
function showConnect(open) { $("connectCard").hidden = !open; if (open) $("token").focus(); }
function renderConn() {
  $("connChip").className = "chip " + (me ? "ok" : "off");
  $("connChip").innerHTML = me ? I("check-circle-filled") + '<span>' + esc(me.displayName) + '</span>' : I("sign-in-regular") + '<span>Connect to Webex</span>';
  $("disconnect").hidden = !me;
  renderPushNeeds(); renderRegWebexNeeds();
  ["c1"].forEach(id => setEnabled(id, !!me));
}
$("connChip").onclick = () => showConnect($("connectCard").hidden);
$("connect").onclick = () => busy($("connect"), "Connecting", async () => {
  msg("mConn", "");
  token = $("token").value.trim();
  if (!token) { msg("mConn", "Paste your access token first."); return; }
  try {
    me = await api("/api/me");
    try { sessionStorage.setItem("webexSnapToken", token); } catch (e) {}
    renderConn(); showConnect(false); fillHostDomain();
  } catch (e) { me = null; token = ""; try { sessionStorage.removeItem("webexSnapToken"); } catch (x) {} renderConn(); msg("mConn", e.message); }
});
$("disconnect").onclick = () => { token = ""; me = null; $("token").value = ""; try { sessionStorage.removeItem("webexSnapToken"); } catch (e) {} renderConn(); };
$("token").addEventListener("keydown", e => { if (e.key === "Enter") $("connect").click(); });

/* the internal domain defaults to the connected host's own email domain */
function fillHostDomain() {
  if (!me || !me.domain) return;
  if (!$("optDomain").value && !((state && state.event.settings) || {}).prepare) $("optDomain").value = me.domain;
  liveDefaultsSet = false; aDomainSet = false;
  refreshCsvSource(); refreshReportSources();
}

/* ================= updates ================= */
function renderFoot() {
  $("footVer").textContent = "Version " + state.version;
  const b = state.backup, u = state.update || {};
  $("footBack").hidden = !b || !!u.disabled || b.version === state.version;
  if (b) $("footBackLbl").textContent = "Go back to version " + b.version;
  $("footCheck").hidden = !!u.disabled;
  $("footMsg").textContent = u.disabled || (u.error || "");
}
$("footCheck").onclick = () => busy($("footCheck"), "Checking", async () => {
  try {
    const u = await api("/api/update/check", {force: true}); state.update = u;
    try { sessionStorage.removeItem("webexSnapUpdLater"); } catch (e) {}
    renderUpdate(u); renderFoot();
    if (!u.error) $("footMsg").textContent = u.available ? "Version " + u.latest + " is available (see the top of the page)." : "You have the latest version.";
  } catch (e) { $("footMsg").textContent = e.message; }
});
$("footBack").onclick = async () => {
  const b = state.backup;
  const ok = await ask("Go back to version " + b.version + "?", "<p>The app puts the previous version back and restarts by itself. Your events and files are kept.</p>" +
    msgHtml("Don't do this while a meeting is running.", "warn"), "Go back", {icon: "undo-regular"});
  if (!ok) return;
  try { const r = await api("/api/update/rollback"); $("footMsg").textContent = "Restarting with version " + r.version + "..."; await waitForRestart(r.version, "foot"); }
  catch (e) { $("footMsg").textContent = e.message; }
};
function renderUpdate(u) {
  let later = false; try { later = sessionStorage.getItem("webexSnapUpdLater") === u.latest; } catch (e) {}
  $("updateBanner").hidden = !(u && u.available) || later;
  if (u && u.available) { $("updTitle").textContent = "Version " + u.latest + " is available (you have " + u.current + ")"; $("updNotes").textContent = u.notes || "No notes."; }
}
$("updLater").onclick = () => { try { sessionStorage.setItem("webexSnapUpdLater", state.update.latest); } catch (e) {} $("updateBanner").hidden = true; };
$("updApply").onclick = async () => {
  const ok = await ask("Update the app now?", '<p>Version ' + esc(state.update.latest) + ' will be downloaded and checked, then the app restarts by itself in the same window. ' +
    'Your events and files are kept. If something goes wrong, the current version stays.</p>' + msgHtml("Don't update while a meeting is running.", "warn"), "Update now", {icon: "cloud-download-regular"});
  if (!ok) return;
  await busy($("updApply"), "Updating", async () => {
    msg("mUpd", "");
    try { const r = await api("/api/update/apply"); msg("mUpd", "Updated to " + r.version + ". Restarting...", "info"); await waitForRestart(r.version); }
    catch (e) { msg("mUpd", e.message); }
  });
};
function vnum(v) { return (String(v || "").match(/\d+/g) || []).slice(0, 3).map(Number).concat([0, 0, 0]).slice(0, 3).join("."); }
async function waitForRestart(version, where) {
  for (let i = 0; i < 90; i++) {
    await new Promise(r => setTimeout(r, 1000));
    try { const v = await (await fetch("/api/version", {cache: "no-store"})).json(); if (vnum(v.version) === vnum(version)) { location.reload(); return; } } catch (e) {}
  }
  const text = "The app didn't come back. Close its window and double-click the Start file again.";
  if (where === "foot") $("footMsg").textContent = text; else msg("mUpd", text, "warn");
}

/* ================= tabs ================= */
function showTab(name) {
  document.querySelectorAll(".tab").forEach(b => b.setAttribute("aria-selected", b.dataset.tab === name ? "true" : "false"));
  ["before", "during", "after"].forEach(t => $("p-" + t).hidden = t !== name);
  if (name === "after") refreshReportSources();
  if (name === "during") { refreshCsvSource(); refreshFallback(); }
  try { localStorage.setItem("webexSnapTab", name); } catch (e) {}
}
document.querySelectorAll(".tab").forEach(b => b.onclick = () => showTab(b.dataset.tab));

/* ================= BEFORE: A rooms and staff ================= */
let hasTracks = false;
function num(id, what) {
  const el = $(id);
  if (el.validity && el.validity.badInput) throw new Error(what + " must be a whole number (or left empty).");
  return el.value;
}
function trackName(t) { return t || "All sessions"; }
function renderStaff(s) {
  $("staffRemove").hidden = !s.loaded;
  $("nA").classList.toggle("done", !!s.loaded);
  if (!s.loaded) { $("staffInfo").innerHTML = ""; hasTracks = false; $("optScope").hidden = true; return; }
  hasTracks = s.tracks.length > 0;
  const trackLine = hasTracks ? s.byTrack.map(t => esc(t.track) + ' (' + (t.auto ? 'numbered sessions' : t.rooms) + ')').join(" &middot; ") : 'No tracks: all sessions are one group.';
  let rows = "";
  (hasTracks ? s.tracks : [""]).forEach(t => {
    const rs = s.rooms.filter(r => r.track === t);
    if (hasTracks) rows += '<tr><td colspan="2"><b>' + esc(t) + '</b> &middot; ' + (rs.length === 1 && rs[0].auto ? 'numbered sessions' : plural(rs.length, "session")) + '</td></tr>';
    rows += rs.map(r => '<tr><td>' + esc(r.auto ? r.label + ', ' + r.next + ', …' : r.label) +
      (r.auto ? '<div class="names">numbered automatically in step 3</div>' : '') + '</td><td>' + esc(r.staff.join(" & ")) + '</td></tr>').join("");
  });
  const autoOnly = s.rooms.length && s.rooms.every(r => r.auto);
  $("staffInfo").innerHTML = okLine((autoOnly ? 'Session name pattern' + (s.count === 1 ? '' : 's') : plural(s.count, "session")) + ' from <b>' + esc(s.source) + '</b>') +
    '<p class="hint">' + (hasTracks ? 'Tracks: ' : '') + trackLine + '</p>' +
    '<details><summary>Show sessions</summary><div class="tablewrap"><table><thead><tr><th>Webex session name</th><th>Lead &amp; support</th></tr></thead><tbody>' + rows + '</tbody></table></div></details>';
  msg("mA", s.warnings.length ? s.warnings.join(" ") : "", "warn");
  $("optScope").hidden = !hasTracks;
  $("optHelp").textContent = s.rooms.some(r => r.auto)
    ? "Leave these empty to use every listed session, filled evenly. Numbered sessions get about 10 people each unless you set a minimum."
    : "Leave these empty to use every session from step 1, filled evenly.";
  staffTracks = s.tracks;
}
let staffTracks = [];
async function refreshStaff(body) {
  msg("mA", "");
  try { renderStaff(await api("/api/staff", body || {})); } catch (e) { msg("mA", e.message); }
  await refreshRegs();
}
$("staffFile").onchange = async () => { const up = await readFile($("staffFile")).catch(e => (msg("mA", e.message), null)); $("staffFile").value = ""; if (up) await refreshStaff({upload: up}); loadState(); };
$("staffRemove").onclick = async () => { await refreshStaff({remove: true}); loadState(); };

/* ================= BEFORE: B registrations ================= */
function renderRegs(r) {
  $("regRemove").hidden = !r.loaded;
  $("nB").classList.toggle("done", !!r.loaded && !r.error);
  $("regHelp").innerHTML = 'The registration export (.csv or .xlsx), with at least a <b>name</b> and an <b>email</b> column' +
    (hasTracks ? ', plus each person\'s <b>preferred track</b>, matching one of: ' + staffTracks.map(t => '&ldquo;' + esc(t) + '&rdquo;').join(", ") + '.' : '.') +
    ' Or click <b>Load from Webex</b> to get them from the linked meeting or webinar, with the answers to its registration questions.' +
    ' The same registrations are used during the meeting (to place people who weren\'t preassigned) and after it (who didn\'t join).';
  const wx = r.webex, wxNote = wx ? '<p class="hint">From Webex (' + esc(wx.at) + '): ' + plural(wx.approved, "approved registration") +
    (wx.pending || wx.rejected ? '. Left out: ' + [wx.pending ? wx.pending + " pending approval" : "", wx.rejected ? wx.rejected + " rejected" : ""].filter(Boolean).join(", ") : '') +
    '. Click <b>Load from Webex</b> again for people who registered since.</p>' : '';
  let ready = false;
  if (!r.loaded) $("regInfo").innerHTML = "";
  else if (r.error) { $("regInfo").innerHTML = msgHtml(r.error) + wxNote; }
  else if (!r.staffLoaded) $("regInfo").innerHTML = okLine(plural(r.people, "person", "people") + ' in <b>' + esc(r.source) + '</b>') + wxNote + '<p class="hint">Add the sessions sheet (step 1) to create session assignments from it.</p>';
  else {
    ready = true;
    let html = okLine(plural(r.rows, "registration") + ' read from <b>' + esc(r.source) + '</b>') +
      '<p class="hint">Columns used: Name = &ldquo;' + esc(r.columns.name) + '&rdquo;, Email = &ldquo;' + esc(r.columns.email) + '&rdquo;' +
      (r.hasTracks ? ', Track = &ldquo;' + esc(r.columns.track) + '&rdquo;' : '') + '.' + (r.noEmail ? ' ' + r.noEmail + ' row(s) have no valid email and will be skipped.' : '') + '</p>' + wxNote;
    if (r.hasTracks) {
      html += '<div class="tablewrap"><table><thead><tr><th>Preferred track</th><th class="n">Registrations</th></tr></thead><tbody>' +
        r.byTrack.map(t => '<tr><td>' + esc(t.track) + '</td><td class="n">' + t.count + '</td></tr>').join("") + '</tbody></table></div>';
      if (r.unknownTracks.length) {
        const n = r.unknownTracks.reduce((a, kv) => a + kv[1], 0);
        html += msgHtml(n + ' registration(s) have a track that doesn\'t match step 1 and will be skipped: ' +
          r.unknownTracks.slice(0, 8).map(kv => '&ldquo;' + esc(kv[0]) + '&rdquo; (' + kv[1] + ')').join(", ") + (r.unknownTracks.length > 8 ? ', &hellip;' : ''), "warn", true);
      }
    }
    $("regInfo").innerHTML = html;
  }
  setEnabled("cC", ready);
}
async function refreshRegs(body) {
  msg("mB", "");
  try { renderRegs(await api("/api/registrations", body || {})); } catch (e) { msg("mB", e.message); }
}
$("regFile").onchange = async () => { const up = await readFile($("regFile")).catch(e => (msg("mB", e.message), null)); $("regFile").value = ""; if (up) await refreshRegs({upload: up}); loadState(); };
$("regRemove").onclick = async () => { await refreshRegs({remove: true}); loadState(); };
$("regWebex").onclick = () => busy($("regWebex"), "Loading", async () => {
  msg("mB", "");
  const stale = guard();
  try { const r = await api("/api/registrations/webex"); if (stale()) return; renderRegs(r); await loadState(); }
  catch (e) { if (!stale()) msg("mB", e.message); }
});
function renderRegWebexNeeds() {
  if (!state) return;
  const needs = [];
  if (!me) needs.push("connect to Webex (top right)");
  if (!state.event.meeting) needs.push("link the event to its Webex meeting (at the top)");
  $("regWebexNeeds").textContent = needs.length ? "To load registrations from Webex, first " + needs.join(" and ") + "." : "";
  $("regWebexNeeds").hidden = !needs.length;
  $("regWebex").disabled = needs.length > 0;
}

/* ================= BEFORE: C create the assignments ================= */
$("optExclude").onchange = () => { $("optDomain").disabled = !$("optExclude").checked; };
function applyPrepareSettings(p) {
  p = p || {excludeDomain: true, domain: (me && me.domain) || "", minSize: "", maxRooms: "", maxScope: "track"};
  $("optExclude").checked = !!p.excludeDomain; $("optDomain").value = p.domain || ""; $("optDomain").disabled = !p.excludeDomain;
  $("optMin").value = p.minSize || ""; $("optMax").value = p.maxRooms || ""; if (p.maxScope) $("optScope").value = p.maxScope;
}
$("prepare").onclick = () => busy($("prepare"), "Creating", async () => {
  msg("mC", ""); $("prepResult").innerHTML = "";
  try {
    const stale = guard();
    const r = await api("/api/prepare", {options: {excludeDomain: $("optExclude").checked, domain: $("optDomain").value,
      minSize: num("optMin", "Minimum session size"), maxRooms: num("optMax", "Maximum number of sessions"), maxScope: hasTracks ? $("optScope").value : "total"}});
    if (stale()) return;
    const rows = r.summary.map(t => '<tr><td>' + esc(trackName(t.track)) + (t.note ? '<div class="names">' + esc(t.note) + '</div>' : '') +
      '</td><td class="n">' + t.registrants + '</td><td class="n">' + t.roomsUsed + (t.auto ? '' : ' of ' + t.roomsAvailable) +
      '</td><td class="n">' + (t.roomsUsed ? (t.minSize === t.maxSize ? t.minSize : t.minSize + '&ndash;' + t.maxSize) : '&ndash;') + '</td></tr>').join("");
    const reasons = Object.keys(r.reasons).map(k => esc(k) + ': ' + r.reasons[k]).join(" &middot; ");
    $("prepResult").innerHTML = okLine(plural(r.rooms, "session") + ', ' + plural(r.rows, "person", "people") + ' assigned') +
      '<div class="tablewrap"><table><thead><tr><th>' + (r.hasTracks ? 'Track' : '') + '</th><th class="n">Attendees</th><th class="n">Sessions used</th><th class="n">People / session</th></tr></thead><tbody>' + rows +
      (r.hasTracks ? '<tr><td><b>Total</b></td><td class="n"><b>' + r.summary.reduce((a, t) => a + t.registrants, 0) + '</b></td><td class="n"><b>' +
        r.summary.reduce((a, t) => a + t.roomsUsed, 0) + '</b></td><td></td></tr>' : '') + '</tbody></table></div>' +
      '<p class="hint">Skipped ' + r.skipped + (reasons ? ' (' + reasons + ')' : '') + ': see the &ldquo;Skipped&rdquo; sheet.' +
      (r.unused.length ? '<br>Sessions not used: ' + esc(r.unused.join(", ")) + '.' : '') + '</p>' +
      '<div class="files">' + fileRow("CSV for Webex:", r.csv, r.csvName) + fileRow("Readable plan:", r.xlsx, r.xlsxName) + '</div>';
    lastPrepared = r;
    await loadState(); renderPushManual();
    liveDefaultsSet = false; groupKeyLoaded = "";
  } catch (e) { msg("mC", e.message); }
});
let lastPrepared = null;

/* ================= BEFORE: D put the rooms in Webex ================= */
function pushMode() { return $("pmApi").checked ? "api" : "manual"; }
document.querySelectorAll('input[name="pushMode"]').forEach(el => el.onchange = () => {
  $("pushManual").hidden = pushMode() !== "manual"; $("pushApi").hidden = pushMode() !== "api";
  try { localStorage.setItem("webexSnapPushMode", pushMode()); } catch (e) {}
  renderPushNeeds();
});
function renderPushManual() {
  const f = state && state.event.files.assignments;
  setEnabled("cD", !!f);
  $("nD").classList.toggle("done", !!(state && state.event.pushed));
  const m = state && state.event.meeting, webinar = !!(m && m.scheduledType === "webinar");
  $("pushManual").innerHTML = !f ? '<p class="hint top">Create the session assignments first (step 3).</p>' : webinar ?
    msgHtml('<b>Import the CSV into the webinar:</b><ol>' +
      '<li>On your Webex site, open <b>Webinars</b> and select the webinar.</li>' +
      '<li>In the <b>Breakout sessions</b> section, click <b>Preassign</b> &rarr; <b>Import from CSV</b>, and upload <b>' + esc(f.name) + '</b>.</li>' +
      '<li>Check the session counts and save.</li></ol>' +
      '<p style="margin:6px 0 0">Webex invites everyone in the CSV and may email them when you save. The CSV is in this event\'s files.</p>', "info", true) +
    msgHtml(WEBINAR_SESSIONS_NOTE, "info", true) :
    msgHtml('<b>Import the CSV into Webex:</b><ol>' +
      '<li>On your Webex site, open the meeting, click <b>Edit</b>, then <b>Advanced settings &rarr; Scheduling options</b>.</li>' +
      '<li>Check <b>Enable breakout sessions</b> &rarr; <b>Preassign breakout sessions</b> &rarr; <b>Import from CSV</b>, and upload <b>' + esc(f.name) + '</b>.</li>' +
      '<li>Check the session counts, click <b>Create</b>, then <b>Save</b> the meeting.</li></ol>' +
      '<p style="margin:6px 0 0">Webex invites everyone in the CSV to the meeting and may email them when you save. The CSV is in this event\'s files.</p>', "info", true) +
    (state.event.pushed ? '' : '<div style="margin-top:10px"><button class="btn primary" type="button" id="pushManualDone">' + I("check-regular") + 'Done: I imported the CSV in Webex</button></div>');
  if ($("pushManualDone")) $("pushManualDone").onclick = () => api("/api/push/imported", {done: true}).then(loadState).then(renderPushManual).catch(e => msg("mD", e.message));
  const p = state && state.event.pushed;
  $("pushLast").innerHTML = !p ? "" : p.manual
    ? msgHtml('You imported <b>' + esc(p.csvName || "the CSV") + '</b> in Webex (' + esc(p.at) + '). <button class="btn ghost small" type="button" id="pushUndo">Not yet</button>', "good", true)
    : msgHtml('Sent to Webex on ' + esc(p.at) + ': ' + plural(p.rooms, "session") + ', ' + plural(p.people, "person", "people") +
      (p.sendEmail ? ', with emails.' : ', without emails.') + (p.problems && p.problems.length ? '<br>' + p.problems.map(esc).join("<br>") : ''), p.problems && p.problems.length ? "warn" : "good", true);
  if ($("pushUndo")) $("pushUndo").onclick = () => api("/api/push/imported", {done: false}).then(loadState).then(renderPushManual).catch(e => msg("mD", e.message));
  $("pushNext").innerHTML = p ? msgHtml('<b>Before the meeting is done.</b> Once the meeting has started, go to the <b>During the meeting</b> tab to continue.' +
    '<div style="margin-top:8px"><button class="btn small" type="button" id="goDuring">' + I("arrow-right-regular") + 'Go to During the meeting</button></div>', "info", true) : "";
  if ($("goDuring")) $("goDuring").onclick = () => { showTab("during"); window.scrollTo(0, 0); };
}
function renderPushNeeds() {
  if (!state) return;
  const needs = [];
  if (!me) needs.push("connect to Webex (top right)");
  if (!state.event.meeting) needs.push("link the event to its Webex meeting (at the top)");
  $("pushNeeds").innerHTML = needs.length ? "First " + needs.join(" and ") + "." : "The app checks the meeting, then asks you to confirm before it changes anything in Webex.";
  $("pushCheck").disabled = needs.length > 0;
}
$("pushCheck").onclick = () => busy($("pushCheck"), "Checking", async () => {
  msg("mD", ""); $("pushPreview").innerHTML = "";
  try {
    const stale = guard();
    const p = await api("/api/push/preview");
    if (stale()) return;
    const what = p.webinar ? "webinar" : "meeting", people = plural(p.people, "person", "people");
    const cur = p.current.length ? '<p>The ' + what + ' already has ' + plural(p.current.length, "breakout session") + ' (' + esc(p.current.slice(0, 6).map(c => c.name).join(", ")) +
      (p.current.length > 6 ? ", &hellip;" : "") + '). They will be replaced by the sessions in ' + esc(p.csvName) + '.</p>' : '<p>The ' + what + ' has no breakout sessions yet.</p>';
    const webinarNote = p.webinar ? msgHtml(WEBINAR_SESSIONS_NOTE, "info", true) : '';
    $("pushPreview").innerHTML = '<div class="box"><h3>' + I("meetings-regular") + ' ' + esc(p.meeting.title) + '</h3><p class="hint top">' +
      (p.webinar ? 'Webinar ' : 'Meeting ') + (p.meeting.meetingNumber ? esc(p.meeting.meetingNumber) + ' &middot; ' : '') + esc(fmtTime(p.meeting.start)) + '</p>' +
      cur + webinarNote +
      '<label class="check"><input type="checkbox" id="pushEmail"> Let Webex email the host and everyone invited</label>' +
      '<button class="btn primary" type="button" id="pushSend">' + I("send-regular") + 'Send ' + plural(p.rooms, "session") + ' (' + people + ') to Webex</button></div>';
    $("pushSend").onclick = async () => {
      const email = $("pushEmail").checked;
      const ok = await ask("Change the " + what + " in Webex?", '<p>This sets the breakout sessions of <b>' + esc(p.meeting.title) + '</b> to ' + plural(p.rooms, "session") +
        ' with ' + people + '.</p>' + (p.current.length ? msgHtml("The " + p.current.length + " breakout sessions it has now are replaced.", "warn") : "") +
        '<p>' + (email ? "Webex will email the host and everyone invited." : "Webex won't send emails.") + ' Everyone in the CSV is invited to the ' + what + '.</p>', "Send to Webex", {icon: "send-regular"});
      if (!ok) return;
      await busy($("pushSend"), "Sending", async () => {
        try {
          const r = await api("/api/push/send", {meetingId: p.meeting.id, sendEmail: email});
          $("pushPreview").innerHTML = r.problems.length
            ? msgHtml("Sent, but Webex's copy doesn't fully match the plan:<br>" + r.problems.map(esc).join("<br>"), "warn", true)
            : msgHtml("Done. Webex now has " + plural(r.readBack, "breakout session") + " with " + plural(r.people, "person", "people") + " preassigned (checked by reading them back)." +
              "", "good");
          await loadState(); renderPushManual();
        } catch (e) { msg("mD", e.message); }
      });
    };
  } catch (e) { msg("mD", e.message); }
});

/* ================= DURING: 1 live meeting ================= */
function renderDuringWebinar() {
  const m = state && state.event.meeting, webinar = !!(m && m.scheduledType === "webinar");
  $("duringWebinar").innerHTML = webinar ? msgHtml(WEBINAR_LIVE_NOTE, "info", true) : "";
  $("duringWebinar").hidden = !webinar;
  ["c1", "c2", "c3", "c4"].forEach(id => { $(id).hidden = webinar; });
}
function selectLive(m) {
  $("liveMeetings").querySelectorAll(".meeting").forEach(el => el.setAttribute("aria-pressed", el.dataset.id === m.id ? "true" : "false"));
  if (m.scheduledType === "webinar") {           // picked from "Show my live meetings"
    liveMeeting = null;
    msg("m1", WEBINAR_LIVE_NOTE, "info", true);
    ["c2", "c3", "c4"].forEach(id => setEnabled(id, false));
    $("n1").classList.remove("done");
    return;
  }
  msg("m1", "");
  liveMeeting = m;
  ["c2", "c3", "c4"].forEach(id => setEnabled(id, true));
  $("n1").classList.add("done");
  updatePlanButton();
}
function renderLive(list) {
  $("liveMeetings").innerHTML = list.map(m =>
    '<button type="button" class="meeting" aria-pressed="false" data-id="' + esc(m.id) + '">' + I("meetings-regular") +
      '<span class="grow"><span class="t">' + esc(m.title) + '</span><br><span class="m">' + (m.meetingNumber ? (m.scheduledType === "webinar" ? "Webinar " : "Meeting ") + esc(m.meetingNumber) + " &middot; " : "") +
      (m.start ? "started " + esc(fmtTime(m.start)) : "") + '</span></span>' +
      '<span class="tag ' + (m.how === "latest" ? "warn" : "good") + '">' + (m.how === "latest" ? "Latest session" : "Live now") + '</span></button>').join("");
  $("liveMeetings").querySelectorAll(".meeting").forEach((el, i) => el.onclick = () => selectLive(list[i]));
  if (list.length === 1) selectLive(list[0]);
}
function clearLive() { msg("m1", ""); $("liveMeetings").innerHTML = ""; liveMeeting = null; ["c2", "c3", "c4"].forEach(id => setEnabled(id, false)); $("n1").classList.remove("done"); }
$("liveFind").onclick = () => busy($("liveFind"), "Finding", async () => {
  clearLive();
  if (!token) { msg("m1", "Connect to Webex first (top right)."); showConnect(true); return; }
  try {
    const stale = guard();
    const r = await api("/api/live/find");
    if (stale()) return;
    renderLive([r.meeting]);
    if (r.meeting.how === "latest") msg("m1", "Webex hasn't listed this meeting as live yet (that can take up to 15 minutes after it starts). " +
      "The app will use the meeting's most recent session, which should be the one running now.", "warn");
  } catch (e) { msg("m1", e.message); }
});
$("liveList").onclick = () => busy($("liveList"), "Looking", async () => {
  clearLive();
  if (!token) { msg("m1", "Connect to Webex first (top right)."); showConnect(true); return; }
  try {
    const stale = guard();
    const r = await api("/api/live/list");
    if (stale()) return;
    if (!r.meetings.length) { msg("m1", "No live meetings found for your account yet. Webex can take up to 15 minutes to list a meeting after it starts.", "warn"); return; }
    renderLive(r.meetings);
  } catch (e) { msg("m1", e.message); }
});

/* ================= DURING: 2 snapshot ================= */
$("snap").onclick = () => busy($("snap"), "Collecting attendees", async () => {
  msg("m2", ""); $("snapResult").innerHTML = "";
  if (!liveMeeting) { msg("m2", "Find the live meeting first (step 1)."); return; }
  try {
    const stale = guard();
    const r = await api("/api/snapshot", {meeting: liveMeeting, includeBreakout: $("breakout").checked});
    if (stale()) return;
    const rows = r.rows.map(p => '<tr><td>' + esc(p.name) + '</td><td class="e">' + esc(p.email) + '</td><td>' + esc(p.role) + '</td></tr>').join("");
    $("snapResult").innerHTML = '<div class="big-number">' + plural(r.count, "person", "people") + ' in the meeting</div>' +
      '<p class="hint top">Snapshot at ' + esc(r.takenAt) + '</p><div class="files">' + fileRow("Saved:", r.file, r.fileName) + '</div>' +
      (r.count ? '<div class="tablewrap"><table><thead><tr><th>Name</th><th>Email</th><th>Role</th></tr></thead><tbody>' + rows + '</tbody></table></div>' : "");
    if (r.count === 0) msg("m2", "Nobody is in 'joined' state for this meeting. Make sure the meeting is running and that you picked the live session. " +
      "Webex returned " + r.totalReturned + " participant record(s).", "warn");
  } catch (e) { msg("m2", e.message); }
});

/* ================= DURING: 3 action plan ================= */
let liveInfo = null, liveDefaultsSet = false, groupKeyLoaded = "", groupsConfirmed = false, planBuilt = false;
function setupGroups(r) {
  $("groupBox").hidden = false; msg("mG", "");
  const sheet = r.mode === "sheet";
  $("groupChoice").hidden = sheet; $("groupEdit").hidden = sheet; $("confirmRow").hidden = sheet;
  if (sheet) {
    $("groupIntro").innerHTML = 'Tracks come from the sessions sheet (Before the meeting, step 1). Moves, and staff of closed sessions, stay within a track.';
    $("groupRows").innerHTML = "";
    $("groupSummary").innerHTML = summarize(r.sheetTracks.map(x => x.group));
    setConfirmed(true); return;
  }
  const saved = r.settings && r.settings.groups;
  const savedKey = r.settings && r.settings.groupsKey;
  const key = groupKeyOf(r);
  $("groupIntro").innerHTML = r.detectedBy === "name"
    ? 'Recognized from the session names. Check them, edit if needed, then confirm. Moves, and staff of closed sessions, will stay within a group.'
    : r.detectedBy === "code" ? 'Recognized from the session codes (e.g. &ldquo;T1-02&rdquo; &rarr; T1). You can rename them under <b>Edit groups</b>, then confirm.'
    : 'The session names don\'t show any grouping, so all sessions are treated as one group. To plan groups separately, choose <b>Use these groups</b> and edit them.';
  const useSaved = savedKey === key && saved !== undefined;
  $("groupRows").innerHTML = r.roomGroups.map(x => {
    const v = useSaved && saved ? (saved[x.label] || "") : (r.detectedBy ? x.group : "");
    return '<tr><td>' + esc(x.label) + '</td><td><input class="gname" type="text" list="groupNames" data-label="' + esc(x.label) + '" value="' + esc(v) + '" aria-label="Group for ' + esc(x.label) + '"></td></tr>';
  }).join("");
  $(useSaved ? (saved ? "gUse" : "gOne") : (r.detectedBy ? "gUse" : "gOne")).checked = true;
  $("groupEdit").open = false;
  setConfirmed(useSaved); refreshGroups();
}
function groupKeyOf(r) { return r.name + "|" + r.labels.join("\u0001"); }
function summarize(names) {
  const order = [], n = {};
  names.forEach(g => { if (!(g in n)) { order.push(g); n[g] = 0; } n[g]++; });
  return order.map(g => '<span class="tag">' + esc(g || "(no group)") + ' &middot; ' + plural(n[g], "session") + '</span>').join("");
}
function groupInputs() { return [...document.querySelectorAll("#groupRows input.gname")]; }
function currentGroups() {
  if (!liveInfo || !liveInfo.loaded || liveInfo.mode === "sheet") return undefined;
  if ($("gOne").checked) return null;
  const m = {}; groupInputs().forEach(i => m[i.dataset.label] = i.value.trim()); return m;
}
function refreshGroups() {
  const one = $("gOne").checked;
  groupInputs().forEach(i => i.disabled = one);
  const names = groupInputs().map(i => i.value.trim());
  $("groupSummary").innerHTML = one ? '<span class="tag">All ' + plural(names.length, "session") + ' &middot; one group</span>' : summarize(names);
  $("groupNames").innerHTML = [...new Set(names.filter(Boolean))].map(g => '<option value="' + esc(g) + '">').join("");
}
function setConfirmed(v) {
  groupsConfirmed = v;
  $("groupStatus").innerHTML = v && liveInfo && liveInfo.mode !== "sheet" ? '<span class="ok" style="margin:0">' + I("check-circle-filled") + 'Groups confirmed</span>' : '';
  $("confirmGroups").hidden = v;
  updatePlanButton();
}
function updatePlanButton() {
  const loaded = liveInfo && liveInfo.loaded;
  $("plan").disabled = !(loaded && groupsConfirmed && liveMeeting);
  $("planHint").textContent = !liveMeeting ? "Find the live meeting first (step 1)." : !loaded ? "Add the session assignment CSV first." : groupsConfirmed ? "" : "Confirm the groups above to build the action plan.";
}
$("groupRows").addEventListener("input", () => { setConfirmed(false); refreshGroups(); });
$("gUse").onchange = $("gOne").onchange = () => {
  if ($("gUse").checked && groupInputs().every(i => !i.value.trim())) {
    groupInputs().forEach((i, k) => i.value = liveInfo.roomGroups[k].group);
    $("groupEdit").open = true;
  }
  setConfirmed(false); refreshGroups();
};
$("confirmGroups").onclick = () => {
  msg("mG", "");
  const g = currentGroups();
  if (g) {
    const empty = groupInputs().filter(i => !i.value.trim()).map(i => i.dataset.label);
    if (empty.length) { $("groupEdit").open = true; msg("mG", "Give every session a group (missing: " + empty.slice(0, 5).join("; ") + (empty.length > 5 ? "; ..." : "") + "), or treat all sessions as one group."); return; }
  }
  setConfirmed(true);
  api("/api/live/settings", {settings: {groups: g, groupsKey: groupKeyOf(liveInfo)}}).catch(() => {});
  refreshFallback();
};
function renderAssignments(r) {
  liveInfo = r;
  if (!liveDefaultsSet) { $("liveDomain").value = r.settings.domain; $("liveMin").value = r.settings.minSize; liveDefaultsSet = true; }
  $("csvSource").innerHTML = r.loaded
    ? 'Using <b>' + esc(r.name) + '</b>' + (r.fromSession ? ', created in Before the meeting' : '') + '. To use a different file, choose it here:'
    : 'Choose the session assignment CSV that was imported into Webex (columns: session name, email address):';
  const doms = $("liveDomain").value.trim();
  if (!r.loaded) { $("csvInfo").innerHTML = ""; $("groupBox").hidden = true; }
  else {
    $("csvInfo").innerHTML = okLine(plural(r.rooms, "session") + ', ' + plural(r.people, "person", "people")) +
      (r.dupes ? msgHtml(r.dupes + ' email(s) appear in more than one session; Webex keeps only one of them.', "warn") : '');
    const key = r.mode + "|" + groupKeyOf(r);
    if (key !== groupKeyLoaded) { groupKeyLoaded = key; setupGroups(r); }
  }
  $("liveDomainHelp").innerHTML = (r.loaded && r.mode === "sheet")
    ? 'Session staff and tracks come from the sessions sheet (Before the meeting, step 1). People at this domain who aren\'t in the CSV are left out of the plan.'
    : (doms ? 'People at <b>' + esc(doms) + '</b> are treated as <b>session staff</b> of the session they\'re assigned to in the CSV' +
              (r.loaded ? ' (' + r.domainPeople + ' found)' : '') + ': they aren\'t counted as attendees, and if their session closes the plan moves them to another open session (in the same group). ' +
              'People at this domain who aren\'t in the CSV are left out of the plan.'
            : 'No internal domain: everyone in the CSV counts as an attendee.');
  updatePlanButton();
}
function refreshCsvSource() {
  return api("/api/assignments", {domain: liveDefaultsSet ? $("liveDomain").value : undefined}).then(renderAssignments).catch(e => msg("m3", e.message));
}
$("csvFile").onchange = async () => {
  msg("m3", "");
  try {
    const up = await readFile($("csvFile")); $("csvFile").value = "";
    if (!up) return;
    renderAssignments(await api("/api/assignments", {upload: up, domain: liveDefaultsSet ? $("liveDomain").value : undefined}));
    loadState(); refreshFallback();
  } catch (e) { msg("m3", e.message); }
};
$("liveDomain").onchange = refreshCsvSource;

let fbData = null, fbOverride = {};
const FB_NONE = "\u0000none";
function planSettings() { const s = {domain: $("liveDomain").value, minSize: $("liveMin").validity.badInput ? "x" : $("liveMin").value}; const g = currentGroups(); if (g !== undefined) { s.groups = g; s.groupsKey = groupKeyOf(liveInfo); } return s; }
function renderFallback(r) {
  fbData = r; msg("mF", "");
  if (!r.loaded) {
    $("fbSource").innerHTML = r.available ? 'The registration report isn\'t used. <button class="btn small" type="button" id="fbOn">Use it</button>'
      : 'No registration report in this event. Add one in Before the meeting, step 2 (it can be any layout with name, email and track).';
    $("fbInfo").innerHTML = "";
    if (r.available) $("fbOn").onclick = () => refreshFallback({use: true});
    return;
  }
  $("fbSource").innerHTML = 'Using <b>' + esc(r.name) + '</b> (' + plural(r.people, "person", "people") + '). <button class="btn ghost small" type="button" id="fbOff">Don\'t use it</button>';
  $("fbOff").onclick = () => { fbOverride = {}; refreshFallback({use: false}); };
  const sel = a => {
    const o = fbOverride[a.value];
    if (o === FB_NONE) return null;
    if (o !== undefined && r.groups.some(g => g.name === o)) return o;
    if (a.chosen !== undefined) return a.chosen;
    return a.suggested;
  };
  const opts = cur => r.groups.map((g, i) => '<option value="' + i + '"' + (cur === g.name ? ' selected' : '') + '>' + esc(g.label) + '</option>').join("") +
    '<option value=""' + (cur == null ? ' selected' : '') + '>Don\'t place (main session)</option>';
  let html = '<p class="hint" style="margin:4px 0">Name: <b>' + esc(r.columns.name) + '</b> &middot; Email: <b>' + esc(r.columns.email) + '</b></p>' +
    '<div class="opts"><label>Column with the track they picked<select id="fbCol">' +
    r.choices.map(c => '<option value="' + c.index + '"' + (c.index === r.trackCol ? ' selected' : '') + '>' + esc(c.header.length > 90 ? c.header.slice(0, 90) + "..." : c.header) + '</option>').join("") +
    '</select></label></div>';
  if (!r.groups.length) html += '<p class="hint">Add the session CSV above to link each track to a group of sessions.</p>';
  else if (!r.answers.length) html += msgHtml('This column is empty, so nobody can be placed from this file.', "warn");
  else html += '<p class="hint" style="margin:8px 0 4px">Check where each answer goes:</p><div class="tablewrap"><table><thead><tr><th>Answer in the file</th><th class="n">People</th><th style="width:34%">Place in</th></tr></thead><tbody>' +
    r.answers.map((a, i) => '<tr><td>' + esc(a.value) + '</td><td class="n">' + a.count + '</td><td><select class="fbmap" data-i="' + i + '" aria-label="Group for answer ' + (i + 1) + '">' + opts(sel(a)) + '</select></td></tr>').join("") +
    '</tbody></table></div>' + (r.blank ? '<p class="hint">' + r.blank + ' people have no answer in this column; they stay in the main session.</p>' : '');
  $("fbInfo").innerHTML = html;
  $("fbCol").onchange = () => refreshFallback({trackCol: $("fbCol").value, reset: true});
  document.querySelectorAll("#fbInfo select.fbmap").forEach(el => el.onchange = () => {
    const a = fbData.answers[+el.dataset.i];
    fbOverride[a.value] = el.value === "" ? FB_NONE : fbData.groups[+el.value].name;
  });
}
function fallbackMap() {
  const m = {};
  document.querySelectorAll("#fbInfo select.fbmap").forEach(el => { m[fbData.answers[+el.dataset.i].value] = el.value === "" ? null : fbData.groups[+el.value].name; });
  return m;
}
function fallbackSettings() { return fbData && fbData.loaded ? {use: true, trackCol: fbData.trackCol, map: fallbackMap()} : null; }
function refreshFallback(extra) {
  extra = extra || {};
  if (extra.reset) fbOverride = {};
  const body = {settings: planSettings(), trackCol: extra.trackCol !== undefined ? extra.trackCol : (fbData && fbData.loaded ? fbData.trackCol : undefined)};
  if (extra.use !== undefined) body.use = extra.use;
  return api("/api/fallback", body).then(renderFallback).catch(e => msg("mF", e.message));
}

function groupMoves(moves, track) {
  const g = {};
  moves.filter(m => m.track === track).forEach(m => { const k = m.from + "\u0000" + m.to; (g[k] = g[k] || []).push(m.name || m.email); });
  return Object.keys(g).sort().map(k => { const [a, b] = k.split("\u0000"); return {from: a, to: b, names: g[k]}; });
}
function staffTags(staff) {
  return staff.map(s => '<span class="tag' + (s.present ? '' : ' bad') + '">' + esc(s.name || s.email) + (s.present ? '' : ' &middot; not here') + '</span>').join(" ");
}
function changesHtml(c) {
  if (!c) return "";
  if (!c.lines.length) return msgHtml("No changes since the plan of " + esc(c.previous) + ".", "good", true);
  let h = '<b>Changes since the plan of ' + esc(c.previous) + ':</b> ' + esc(c.lines.join("; ")) + '.';
  if (c.newMoves.length) h += '<div class="names"><b>New moves:</b> ' + esc(c.newMoves.map(m => m.name + " (" + m.from + " → " + m.to + ")").join("; ")) + '</div>';
  if (c.dropped.length) h += '<div class="names"><b>No longer needed:</b> ' + esc(c.dropped.map(m => m.name + " (" + m.from + " → " + m.to + ")").join("; ")) + '</div>';
  return msgHtml(h, "info", true);
}
$("plan").onclick = () => busy($("plan"), planBuilt ? "Rebuilding" : "Building plan", buildPlan)
  .then(() => { $("planLbl").textContent = planBuilt ? "Rebuild plan (fresh snapshot)" : "Build action plan"; });
async function buildPlan() {
  msg("m3", "");
  try {
    const stale = guard();
    const r = await api("/api/plan", {meeting: liveMeeting, settings: Object.assign(planSettings(), {fallback: fallbackSettings()})});
    if (stale()) return;
    planBuilt = true;
    let html = changesHtml(r.changes);
    html += '<p class="hint">Snapshot ' + esc(r.takenAt) + ' &middot; ' + plural(r.presentTotal, "person", "people") + ' in the meeting &middot; CSV: ' + esc(r.csvName) + '</p>';
    html += '<div class="tablewrap"><table><thead><tr><th>' + (r.mode === "csv" ? 'Group' : 'Track') + '</th><th class="n">Present</th><th class="n">Sessions</th><th>Close</th></tr></thead><tbody>' +
      r.tracks.map(t => '<tr><td>' + esc(t.trackLabel) + '</td><td class="n">' + t.present + '</td><td class="n">' + t.roomsBefore + ' &rarr; ' + t.roomsAfter +
        '</td><td>' + (t.close.map(c => esc(c.room)).join(", ") || '&ndash;') + '</td></tr>').join("") + '</tbody></table></div>';
    if (r.warnings.length) html += msgHtml(r.warnings.map(esc).join("<br>"), "warn", true);
    html += '<h3 style="font-size:17px;margin:18px 0 4px">What to do</h3><ol class="steps">';
    html += '<li>Before clicking <b>Start breakout sessions</b>, open the <b>Breakout sessions</b> dialog. Only one host or cohost can have it open at a time.</li>';
    r.tracks.forEach(t => {
      const groups = groupMoves(r.moves, t.track);
      html += '<li><b>' + esc(t.trackLabel) + '</b>: ' + plural(t.present, "attendee") + ', keep ' + t.roomsAfter + ' of ' + plural(t.roomsBefore, "session") + '.<ul>';
      if (!groups.length && !t.close.length) html += '<li>No changes needed.</li>';
      groups.forEach(g => html += '<li>Move <b>' + g.names.length + '</b> from <b>' + esc(g.from) + '</b> to <b>' + esc(g.to) + '</b><div class="names">' + esc(g.names.join("; ")) + '</div></li>');
      t.close.forEach(c => {
        const here = c.staff.filter(s => s.present), away = c.staff.filter(s => !s.present);
        if (c.staffTo) {
          if (here.length) html += '<li>Move the staff of <b>' + esc(c.label) + '</b> (' + staffTags(here) + ') to <b>' + esc(c.staffTo) + '</b>.</li>';
          if (away.length) html += '<li>Not in the meeting yet: ' + staffTags(away) + ' (staff of ' + esc(c.label) + '). When they join, move them to <b>' + esc(c.staffTo) + '</b>.</li>';
        } else if (c.staff.length) html += '<li>The staff of <b>' + esc(c.label) + '</b> (' + staffTags(c.staff) + ') stay in the main session: no session in this track is open.</li>';
        html += '<li>Delete <b>' + esc(c.label) + '</b> once it\'s empty.</li>';
      });
      t.keep.forEach(k => { const miss = k.staff.filter(s => !s.present); if (miss.length) html += '<li>Heads-up: in <b>' + esc(k.label) + '</b>, not in the meeting yet: ' + esc(miss.map(s => s.name || s.email).join(", ")) + '.</li>'; });
      html += '</ul></li>';
    });
    if (r.fallbackPlaced.length) html += '<li><b>' + r.fallbackPlaced.length + '</b> people weren\'t in the CSV but are placed above (the moves from <b>Main session</b>) using ' + esc(r.fallbackSource) +
      ': the track they picked, or the session they were preassigned to under another email. In the Breakout sessions dialog they\'re under <b>Not assigned</b>.' +
      '<details><summary>Who and why</summary><div class="names">' + r.fallbackPlaced.map(x => esc(x.name + " <" + x.email + "> → " + x.room) + '<br><span>' + esc(x.detail) + '</span>').join("<br>") + '</div></details></li>';
    if (r.notAssigned.length) {
      if (r.fallbackSource) {
        const why = {};
        r.notAssigned.forEach(x => { const k = r.notAssignedWhy[x[1]] || "Not in the CSV"; (why[k] = why[k] || []).push(x[0] + " <" + x[1] + ">"); });
        html += '<li><b>' + r.notAssigned.length + '</b> people are in the meeting but not in the CSV, and ' + esc(r.fallbackSource) + ' couldn\'t place them. They stay in the main session unless you assign them.' +
          Object.keys(why).sort((a, b) => why[b].length - why[a].length).map(k => '<div class="names"><b>' + esc(k) + ' (' + why[k].length + '):</b> ' + esc(why[k].join("; ")) + '</div>').join("") + '</li>';
      } else html += '<li><b>' + r.notAssigned.length + '</b> people are in the meeting but not in the CSV (not registered, or joined with another email). They stay in the main session unless you assign them.<div class="names">' + esc(r.notAssigned.map(x => x[0] + " <" + x[1] + ">").join("; ")) + '</div></li>';
    }
    if (r.skippedSummary) html += '<li>Not part of this plan (they stay in the main session): ' + esc(r.skippedSummary) + '.' +
      (r.noEmailList.length ? '<div class="names"><b>No email:</b> ' + esc(r.noEmailList.join("; ")) + '</div>' : '') +
      (r.deviceList.filter(x => x[2] === "room").length ? '<div class="names"><b>Room devices:</b> ' + esc(r.deviceList.filter(x => x[2] === "room").map(x => x[0]).join("; ")) + '</div>' : '') +
      (r.deviceList.filter(x => x[2] === "guest").length ? '<div class="names"><b>Guests who joined from a browser without signing in:</b> ' + esc(r.deviceList.filter(x => x[2] === "guest").map(x => x[0]).join("; ")) + '</div>' : '') +
      (r.ignoredList.length ? '<div class="names"><b>Excluded domain:</b> ' + esc(r.ignoredList.map(x => x[0] + " <" + x[1] + ">").join("; ")) + '</div>' : '') +
      '<div class="names">Also listed on the &ldquo;Skipped&rdquo; sheet of the plan.</div></li>';
    html += '<li>Click <b>Start breakout sessions</b>, then use step 4 to check the sessions.</li></ol>';
    html += '<details><summary>Sessions after the changes</summary><div class="tablewrap"><table><thead><tr><th>Session</th><th class="n">Before</th><th class="n">After</th><th>Staff</th></tr></thead><tbody>' +
      r.tracks.map(t => t.keep.map(k => '<tr><td>' + esc(k.label) + '</td><td class="n">' + k.before + '</td><td class="n">' + k.after + '</td><td>' + staffTags(k.staff) +
        (k.extraStaff.length ? '<div class="names" style="margin-top:4px">Joining from closed sessions:</div>' +
          k.extraStaff.map(s => staffTags([s]) + ' <span class="names">from ' + esc(s.fromRoom.split(" - ").pop()) + '</span>').join("<br>") : '') + '</td></tr>').join("")).join("") + '</tbody></table></div></details>';
    html += '<div class="files">' + fileRow("Full plan:", r.file, r.fileName) + '</div>';
    $("planResult").innerHTML = html;
  } catch (e) { msg("m3", e.message); }
}

/* ================= DURING: 4 check rooms ================= */
$("check").onclick = () => busy($("check"), "Checking", async () => {
  msg("m4", ""); $("checkResult").innerHTML = "";
  if (!liveMeeting) { msg("m4", "Find the live meeting first (step 1)."); return; }
  try {
    const stale = guard();
    const r = await api("/api/check-rooms", {meeting: liveMeeting});
    if (stale()) return;
    let html = '<p class="hint">Checked ' + esc(r.takenAt) + ' against ' + esc(r.basis) + ' &middot; ' + r.inRoomsTotal + ' in breakout sessions, ' + r.inMainTotal + ' in the main session.</p>';
    if (!r.openRooms.length) html += msgHtml("Webex shows no open breakout sessions. Have breakouts been started?", "warn");
    const fix = r.wrongRoom.length + r.inMain.length;
    html += fix ? '<div class="big-number">' + plural(fix, "person", "people") + ' to move</div>' : msgHtml("Everyone in the meeting is where the plan puts them.", "good");
    if (r.wrongRoom.length) html += '<h3 style="font-size:15px;margin:12px 0 4px">In another session</h3><div class="tablewrap"><table><thead><tr><th>Name</th><th>Is in</th><th>Should be in</th></tr></thead><tbody>' +
      r.wrongRoom.map(x => '<tr><td>' + esc(x.name) + '<div class="names">' + esc(x.email) + '</div></td><td>' + esc(x.isIn) + '</td><td><b>' + esc(x.shouldBe) + '</b></td></tr>').join("") + '</tbody></table></div>';
    if (r.inMain.length) html += '<h3 style="font-size:15px;margin:12px 0 4px">Still in the main session</h3><div class="tablewrap"><table><thead><tr><th>Name</th><th>Should be in</th></tr></thead><tbody>' +
      r.inMain.map(x => '<tr><td>' + esc(x.name) + '<div class="names">' + esc(x.email) + '</div></td><td><b>' + esc(x.shouldBe) + '</b></td></tr>').join("") + '</tbody></table></div>';
    if (r.unplanned.length) html += '<details><summary>In a session but not in the plan (' + r.unplanned.length + ')</summary><div class="names">' + esc(r.unplanned.map(x => x.name + " → " + x.isIn).join("; ")) + '</div></details>';
    if (r.unknownRooms.length) html += msgHtml("Open in Webex but not in the plan: " + esc(r.unknownRooms.join(", ")) + ".", "info", true);
    if (r.missingRooms.length) html += msgHtml("In the plan but not open in Webex: " + esc(r.missingRooms.join(", ")) + ".", "warn", true);
    html += '<details><summary>Sessions</summary><div class="tablewrap"><table><thead><tr><th>Session</th><th class="n">Planned</th><th class="n">In the session</th><th class="n">Elsewhere</th><th class="n">Not here</th></tr></thead><tbody>' +
      r.rooms.map(x => '<tr><td>' + esc(x.room) + '</td><td class="n">' + x.expected + '</td><td class="n">' + x.present + '</td><td class="n">' + x.elsewhere + '</td><td class="n">' + x.absent + '</td></tr>').join("") + '</tbody></table></div></details>';
    html += '<div class="files">' + fileRow("Saved:", r.file, r.fileName) + '</div>';
    $("checkResult").innerHTML = html;
  } catch (e) { msg("m4", e.message); }
});

/* ================= AFTER ================= */
function fmtLen(a, b) {
  const s = new Date(a), e = new Date(b);
  if (isNaN(s) || isNaN(e) || e <= s) return "";
  const m = Math.round((e - s) / 60000);
  return m >= 60 ? Math.floor(m / 60) + " h " + (m % 60) + " min" : m + " min";
}
function selectEnded(m) {
  endedMeeting = m;
  $("aMeetings").querySelectorAll(".meeting").forEach(el => el.setAttribute("aria-pressed", el.dataset.id === m.id ? "true" : "false"));
  setEnabled("a2", true); $("aResult").innerHTML = ""; msg("mA2", "");
}
function renderEnded(list) {
  $("aMeetings").innerHTML = list.map(m => {
    const len = fmtLen(m.start, m.end);
    return '<button type="button" class="meeting" aria-pressed="false" data-id="' + esc(m.id) + '">' + I("meetings-regular") +
      '<span class="grow"><span class="t">' + esc(m.title) + '</span><br><span class="m">' + (m.meetingNumber ? "Meeting " + esc(m.meetingNumber) + " &middot; " : "") +
      (m.start ? esc(fmtTime(m.start)) : "") + (len ? " &middot; " + esc(len) : "") + '</span></span><span class="tag">Ended</span></button>';
  }).join("");
  $("aMeetings").querySelectorAll(".meeting").forEach((el, i) => el.onclick = () => selectEnded(list[i]));
  if (list.length === 1) selectEnded(list[0]);
}
function clearEnded() { msg("mA1", ""); $("aMeetings").innerHTML = ""; endedMeeting = null; setEnabled("a2", false); }
$("aFind").onclick = () => busy($("aFind"), "Finding", async () => {
  clearEnded();
  if (!token) { msg("mA1", "Connect to Webex first (top right)."); showConnect(true); return; }
  const stale = guard();
  try { const r = await api("/api/ended/find"); if (stale()) return; renderEnded(r.meetings); } catch (e) { if (!stale()) msg("mA1", e.message); }
});
$("aRecent").onclick = () => busy($("aRecent"), "Looking", async () => {
  clearEnded();
  if (!token) { msg("mA1", "Connect to Webex first (top right)."); showConnect(true); return; }
  try {
    const stale = guard();
    const r = await api("/api/ended/list");
    if (stale()) return;
    if (!r.meetings.length) { msg("mA1", "No ended meetings found in the last 30 days for your account.", "warn"); return; }
    renderEnded(r.meetings);
  } catch (e) { msg("mA1", e.message); }
});
let aDomainSet = false;
function refreshReportSources() {
  return api("/api/report/sources").then(r => {
    if (!aDomainSet) { $("aDomain").value = r.defaultDomain || ""; aDomainSet = true; }
    $("aCsvInfo").innerHTML = r.csv ? 'Session CSV <b>' + esc(r.csv.name) + '</b> (' + plural(r.csv.rooms, "session") + ', ' + plural(r.csv.people, "person", "people") + '): who went to their preassigned session, and which staff came'
      : '<span class="names">No session CSV yet: choose one below</span>';
    if (r.csv && $("aUseCsv").disabled) $("aUseCsv").checked = true;
    $("aUseCsv").disabled = !r.csv; if (!r.csv) $("aUseCsv").checked = false;
    $("aRegInfo").innerHTML = r.regs ? 'Registrations <b>' + esc(r.regs.name) + '</b> (' + plural(r.regs.people, "person", "people") + '): who registered but didn\'t join' + (r.regs.column ? ', and each person\'s track pick' : '')
      : '<span class="names">' + (r.regsError ? esc(r.regsError) : 'No registration report yet: choose one below') + '</span>';
    if (r.regs && $("aUseRegs").disabled) $("aUseRegs").checked = true;
    $("aUseRegs").disabled = !r.regs; if (!r.regs) $("aUseRegs").checked = false;
    $("aCsvBack").hidden = !(r.csv && r.csv.own); $("aRegBack").hidden = !(r.regs && r.regs.own);
    if (r.csv && r.csv.own) $("aCsvInfo").innerHTML += ' <span class="tag">only for this report</span>';
    if (r.regs && r.regs.own) $("aRegInfo").innerHTML += ' <span class="tag">only for this report</span>';
  }).catch(e => msg("mA2", e.message));
}
async function reportFile(which, input, remove) {
  msg("mA2s", "");
  try {
    const up = remove ? null : await readFile(input);
    if (input) input.value = "";
    if (!up && !remove) return;
    await api("/api/report/file", {which, upload: up, remove: !!remove});
    if (which === "csv") $("aUseCsv").checked = true; else $("aUseRegs").checked = true;
    await refreshReportSources();
  } catch (e) { msg("mA2s", e.message); }
}
$("aCsvFile").onchange = () => reportFile("csv", $("aCsvFile"));
$("aRegFile").onchange = () => reportFile("regs", $("aRegFile"));
$("aCsvBack").onclick = () => reportFile("csv", null, true);
$("aRegBack").onclick = () => reportFile("regs", null, true);
$("aReport").onclick = () => busy($("aReport"), "Getting the report", async () => {
  msg("mA2", ""); $("aResult").innerHTML = "";
  if (!endedMeeting) { msg("mA2", "Choose a meeting first."); return; }
  try {
    const stale = guard();
    const r = await api("/api/report", {meeting: endedMeeting, compare: {domain: $("aDomain").value, useCsv: $("aUseCsv").checked, useRegs: $("aUseRegs").checked}});
    if (stale()) return;
    const facts = [r.people + " people with an email (not counting room devices and guests), " + r.connections + " connections"];
    if (r.went) facts.push("Preassigned people: " + r.went.yes + " went to their session, " + r.went.other + " went to another session, " + r.went.none + " joined no session");
    if (r.noShow !== null && r.noShow !== undefined) facts.push(r.noShow + " registered but didn't join");
    let html = '<div class="big-number">' + plural(r.entries, "entry", "entries") + ' &middot; ' + r.inRooms + ' joined a breakout session</div>' +
      '<ul>' + facts.map(f => '<li>' + esc(f) + '</li>').join("") + '</ul><p class="hint">Sheets: ' + esc(r.sheets.join(", ")) + '.</p>';
    if (r.roomStats.length) html += '<details><summary>Sessions (' + r.rooms + ' held)</summary><div class="tablewrap"><table><thead><tr><th>Session</th><th class="n">People</th><th class="n">Avg. minutes</th></tr></thead><tbody>' +
      r.roomStats.map(x => '<tr><td>' + esc(x.room) + '</td><td class="n">' + x.people + '</td><td class="n">' + x.avg + '</td></tr>').join("") + '</tbody></table></div></details>';
    html += '<div class="files">' + fileRow("Saved:", r.file, r.fileName) + '</div>';
    $("aResult").innerHTML = html;
    if (!r.entries) msg("mA2", "Webex returned nobody for this meeting. If it ended less than 15 minutes ago, wait and try again.", "warn");
    else if (r.noBreakoutData) msg("mA2", "Nobody has breakout session times. Either breakouts weren't used, or Webex hasn't filled them in yet (try again later).", "warn");
    else if (r.notes && r.notes.length) { const n = r.notes.filter(x => x.indexOf("Compared with") !== 0); if (n.length) msg("mA2", n.join(" "), "warn"); }
  } catch (e) { msg("mA2", e.message); }
});

/* ================= start ================= */
async function refreshAll() {
  await refreshStaff();
  applyPrepareSettings((state.event.settings || {}).prepare);
  renderPushManual();
  refreshCsvSource(); refreshFallback(); refreshReportSources();
}
(async function start() {
  try { const t = sessionStorage.getItem("webexSnapToken"); if (t) { token = t; $("token").value = t; } } catch (e) {}
  try { if (localStorage.getItem("webexSnapPushMode") === "api") { $("pmApi").checked = true; $("pushManual").hidden = true; $("pushApi").hidden = false; } } catch (e) {}
  try { await loadState(); } catch (e) { msg("mEv", e.message); return; }
  let tab = "before"; try { tab = localStorage.getItem("webexSnapTab") || "before"; } catch (e) {}
  showTab(tab);
  renderConn();
  await refreshAll();
  if (token) api("/api/me").then(m => { me = m; renderConn(); renderPushNeeds(); fillHostDomain(); }).catch(() => { me = null; renderConn(); showConnect(true); });
  else showConnect(true);
  setTimeout(() => api("/api/update/check").then(u => { state.update = u; renderUpdate(u); }).catch(() => {}), 4000);
})();
