"use strict";
/* Running the astro-tools commands from the dashboard. Loaded before app.js; uses its helpers at call time. */

/* A read-only dashboard (--read-only, or shared with --allow-host) says so in the page: no commands, no Jobs tab.
   "copy" (--backup-copy) is read-only over the backup copy of the archive: no backup or pipeline status either. */
const VIEW_MODE = (document.querySelector('meta[name="astro-mode"]') || {}).content || "full";
const READ_ONLY = VIEW_MODE === "read-only" || VIEW_MODE === "copy";
const BACKUP_COPY = VIEW_MODE === "copy";
if (READ_ONLY) document.documentElement.classList.add("read-only");
if (BACKUP_COPY) {
  document.documentElement.classList.add("backup-copy");
  const b = document.getElementById("ro-badge");
  if (b) { b.textContent = "Backup copy"; b.title = "Read-only, from the backup of the archive: new nights and images appear after the next astro-backup"; }
}
const JOBS = { list: [], enabled: !READ_ONLY, options: null, optSig: "", runningId: null, timer: null, viewer: null };
const TOKEN = (document.querySelector('meta[name="astro-token"]') || {}).content || "";
const JOB_NAMES = { clean: "astro-clean", fetch: "astro-fetch", ingest: "astro-ingest", backup: "astro-backup", stack: "astro-stack", nightly: "astro-nightly" };
const MAX_LOG_LINES = 4000;

async function apiPost(path, body) {
  const r = await fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Astro-Token": TOKEN }, body: JSON.stringify(body || {}),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || `HTTP ${r.status}`); e.status = r.status; throw e; }
  return j;
}

const runningJob = () => JOBS.list.find((j) => j.status === "running" || j.status === "cancelling") || null;
const busyReason = () => {
  const r = runningJob(); if (r) return `${r.label} is running`;
  const ext = JOBS.options && JOBS.options.external && JOBS.options.external[0];
  return ext ? `${ext.name} is running outside the dashboard` : "";
};
const canRun = () => JOBS.enabled && !busyReason();

/* ---------- polling ---------- */
async function loadJobs() {
  if (READ_ONLY) return;
  try {
    const r = await fetch("/api/jobs", { cache: "no-store" });
    if (!r.ok) return;
    const d = await r.json();
    const was = JOBS.runningId;
    JOBS.enabled = d.enabled; JOBS.list = d.jobs;
    const now = runningJob();
    JOBS.runningId = now ? now.id : null;
    renderJobPill();
    if (was !== JOBS.runningId) {
      if (was && !now) {                                // a job just ended: the archive changed, re-read it
        const done = JOBS.list.find((j) => j.id === was);
        if (done) flashTitle(done);
        await loadOptions(true);
        load(true);                                     // app.js: re-reads the archive and re-renders
      } else if (typeof render === "function" && !$(".overlay")) {
        render();
      }
    }
  } finally {
    clearTimeout(JOBS.timer);
    JOBS.timer = setTimeout(loadJobs, runningJob() ? 2000 : 15000);
  }
}
async function loadOptions(quiet) {
  if (!JOBS.enabled) return;
  try {
    const r = await fetch("/api/jobs/options", { cache: "no-store" });
    if (!r.ok) return;
    const o = await r.json();
    const sig = JSON.stringify([o.incoming.files, o.incoming.copying, o.seestar, o.destinations, o.external.map((x) => x.name), o.queued]);
    JOBS.options = o;
    if (sig !== JOBS.optSig) { JOBS.optSig = sig; if (!quiet && S.data && !$(".overlay") && !$("dialog[open]")) render(); }
  } catch (e) { /* keep the last options */ }
}
function flashTitle(job) {
  const ok = job.status === "succeeded" || job.status === "finished";
  document.title = `${ok ? "✓" : "✗"} ${JOB_NAMES[job.kind]} ${job.status} · Astro archive`;
  const reset = () => { document.title = "Astro archive"; window.removeEventListener("focus", reset); };
  if (document.hasFocus()) setTimeout(reset, 8000); else window.addEventListener("focus", reset);
}

/* ---------- header pill ---------- */
function elapsed(j) {
  const s = Math.max(0, Math.round((j.ended || Date.now() / 1000) - j.started));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}m`;
}
/* A whole-backup check prints nothing until it ends; estimate its progress from how long earlier checks took. */
function progressOf(j) {
  const e = j.estimate;
  if (!e || e.phase !== "verifying" || !e.expected_s) return null;
  const done = Date.now() / 1000 - e.verify_started;
  return { done, expected: e.expected_s, pct: Math.min(99, Math.max(0, Math.round(done / e.expected_s * 100))),
    left: e.expected_s - done, over: done > e.expected_s * 1.15 };
}
const mins = (s) => s < 90 ? "about a minute" : `about ${Math.round(s / 60)} min`;
function progressHTML(j) {
  const e = j.estimate; if (!e) return "";
  const dest = destName(j.argv[j.argv.length - 1]);
  if (e.phase === "copying") return `<div class="secondary">Copying anything new to ${esc(dest)}; the check of every file starts next${e.archive_gib ? ` (${fmtInt(e.archive_gib)} GiB)` : ""}.</div>`;
  const p = progressOf(j);
  if (!p) return `<div class="secondary">${esc(dest)} is checksumming every file (${fmtInt(e.archive_gib)} GiB). It reports only at the end; there are no earlier full checks to estimate from.</div>`;
  return `<div style="display:flex;gap:12px;align-items:baseline;flex-wrap:wrap">
      <b>Checking every file on ${esc(dest)}</b><span class="outcome-big" style="font-size:18px">~${p.pct}%</span>
      <span class="secondary">${p.over ? `taking longer than the usual ${mins(p.expected)}` : `${mins(p.left)} left of ${mins(p.expected)}`}</span></div>
    <div class="meter ${p.over ? "warn" : ""}" style="margin:8px 0" role="progressbar" aria-valuenow="${p.pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Estimated progress"><span style="width:${p.pct}%"></span></div>
    <div class="muted" style="font-size:12.5px">An estimate: ${fmtInt(e.archive_gib)} GiB at ${e.rate_gib_min} GiB/min, the median of the last ${e.samples} full check${e.samples === 1 ? "" : "s"} of ${esc(dest)}. ${esc(dest)} does the checksumming and sends nothing back until it finishes${p.over ? "; a slower run usually means it is busy with something else (a scrub, indexing)" : ""}.</div>`;
}
function renderJobPill() {
  const el = $("#job-pill"); if (!el) return;
  const j = runningJob();
  if (!j) { el.hidden = true; return; }
  el.hidden = false; el.href = `#/jobs/${encodeURIComponent(j.id)}`;
  const p = progressOf(j);
  el.innerHTML = `<span class="spinner" aria-hidden="true"></span>${esc(JOB_NAMES[j.kind])} · ${p ? `~${p.pct}% · ` : ""}${elapsed(j)}`;
  el.title = j.label;
  const box = $("#job-progress");                       // the job's own page, if open
  if (box && box.dataset.id === j.id) box.innerHTML = progressHTML(j);
}
setInterval(renderJobPill, 1000);

/* ---------- dialogs ---------- */
function dialog({ title, html, ok, cancel = "Cancel", danger }) {
  return new Promise((resolve) => {
    const d = document.createElement("dialog");
    d.className = "dlg";
    d.innerHTML = `<form method="dialog"><h2>${esc(title)}</h2><div class="dlg-body">${html || ""}</div>
      <div class="dlg-actions">${cancel ? `<button value="no" class="btn">${esc(cancel)}</button>` : ""}
      ${ok ? `<button value="yes" class="btn ${danger ? "danger" : "primary"}" autofocus>${esc(ok)}</button>` : ""}</div></form>`;
    document.body.appendChild(d);
    d.addEventListener("close", () => { resolve(d.returnValue === "yes"); d.remove(); });
    d.showModal();
  });
}
const alertDialog = (title, msg) => dialog({ title, html: `<p>${esc(msg)}</p>`, ok: "OK", cancel: null });

/* ---------- starting jobs ---------- */
async function startJob(kind, params, confirmOpts) {
  if (confirmOpts && !(await dialog(confirmOpts))) return;
  try {
    const job = await apiPost("/api/jobs", { kind, params });
    JOBS.list.unshift(job); JOBS.runningId = job.id; renderJobPill();
    clearTimeout(JOBS.timer); JOBS.timer = setTimeout(loadJobs, 1500);
    location.hash = `#/jobs/${encodeURIComponent(job.id)}`;
  } catch (e) {
    if (e.status === 409 && /copy may still be running/.test(e.message)) {
      const again = await dialog({ title: "Files are still arriving?", ok: "The copy has finished, go ahead",
        html: `<p>${esc(e.message)}</p><p>Ingesting while a copy is still running can archive a half-copied file.</p>` });
      if (again) return startJob(kind, { ...params, allow_recent: true });
      return;
    }
    alertDialog("Could not start", e.message);
  }
}
async function cancelJob(j) {
  const ok = await dialog({ title: `Stop ${JOB_NAMES[j.kind]}?`, ok: "Stop it", danger: true,
    html: `<p class="mono">${esc(j.label)}</p><p>It gets an interrupt first, as with Ctrl-C, then is stopped harder if it does not exit.
      ${j.kind === "ingest" || j.kind === "nightly" ? "Files already copied stay archived and verified; a re-run copies the rest." : ""}
      ${j.kind === "backup" ? "Nothing is deleted at the destination; the next backup continues where this one stopped." : ""}
      ${j.kind === "stack" ? "Nights not yet stacked stay queued." : ""}</p>` });
  if (!ok) return;
  try { await apiPost(`/api/jobs/${encodeURIComponent(j.id)}/cancel`); loadJobs(); } catch (e) { alertDialog("Could not stop", e.message); }
}

/* Each action: what it runs, in words, for the confirmation. */
const ACTIONS = {
  cleanCheck: (source) => startJob("clean", { source, dry_run: true }),
  cleanRun: (source, n, gb) => startJob("clean", { source }, {
    title: `Delete ${fmtInt(n)} file${n === 1 ? "" : "s"}?`, ok: "Delete", danger: true,
    html: `<p>Deletes ${fmtInt(n)} file${n === 1 ? "" : "s"} (${gb} GB) from ${source === "seestar" ? "the connected Seestar" : "<span class=\"mono\">incoming/</span> and the fetch sources"}.</p>
      <p>Each one has the same SHA-256 as a file in the archive, and that file is in the last verified backup to ${esc(destName(S.data.backup_primary))}. Files that are not, are kept.</p>
      <p class="muted">The archive is never touched. The check runs again right before deleting, so nothing new is deleted by surprise.</p>` }),
  fetchCheck: () => startJob("fetch", { dry_run: true }),
  fetchRun: (n, gb) => startJob("fetch", {}, {
    title: `Fetch ${fmtInt(n)} new file${n === 1 ? "" : "s"}?`, ok: "Fetch",
    html: `<p>Copies ${fmtInt(n)} file${n === 1 ? "" : "s"} (${gb} GB) that are not archived yet into <span class="mono">incoming/</span>, checking each one against a checksum made at the source.</p>
      <p class="muted">Nothing at the source is changed or deleted. Ingesting is the next, separate step.</p>` }),
  ingestCheck: (source) => startJob("ingest", { source, dry_run: true }),
  ingestRun: (source, n, gib) => startJob("ingest", { source }, {
    title: `Ingest ${fmtInt(n)} new file${n === 1 ? "" : "s"}?`, ok: "Ingest",
    html: `<p>Copies ${fmtInt(n)} file${n === 1 ? "" : "s"} (${gib} GiB) into the archive, reads each one back to verify it, and adds them to <span class="mono">MANIFEST.sha256</span>, the target notes and the stacking queue.</p>
      <p class="muted">The source is only read; nothing there is changed or deleted.</p>` }),
  backup: (dest, full) => startJob("backup", { dest, full }, {
    title: full ? `Full check of ${destName(dest)}?` : `Back up to ${destName(dest)}?`, ok: full ? "Back up and check everything" : "Back up",
    html: `<p class="mono">${esc(dest)}</p><p>Copies what is new or changed, never deleting anything there, then verifies ${full ? "<b>every file</b> against the manifest. A full check reads the whole backup and can take hours." : "the files it copied."}</p>` }),
  stack: (target, dry, group) => startJob("stack", target ? { target, dry_run: dry, ...(group ? { group } : {}) } : { changed: true, dry_run: dry }, dry ? null : {
    title: target ? `Stack ${target}${group ? ` (${group.replace("_", " ")})` : ""}?` : "Stack all queued nights?", ok: "Start stacking",
    html: `<p>Runs Siril on ${target ? `every ${group ? `<b>${esc(group.replace("_", " "))}</b> ` : ""}night of <b>${esc(target)}</b>` : "every target with queued nights"}: plate-solve, register, stack. This can take hours and uses up to hundreds of GB of scratch space in <span class="mono">${esc(S.data.work || "ASTRO_WORK")}</span>.</p>
      <p class="muted">Results go to each target's <span class="mono">processing/</span> folder. Use “Preview” first to see what would be stacked.</p>` }),
  stackChosen: ({ target, criteria, name }, s) => startJob("stack", { target, criteria, name }, {
    title: `Stack ${s.frames ? `${fmtInt(s.frames)} frames` : "this selection"}${name ? ` as “${name}”` : ""}?`, ok: "Start stacking",
    html: `<p>Runs Siril on the frames of <b>${esc(target)}</b> you chose: plate-solve, register, stack. This can take hours. Frames that arrived since the check are taken in if they fit.</p>
      <p class="muted">The result goes to the target's <span class="mono">processing/</span> folder, and its README records the rule.</p>` }),
  nightly: (source, dry, noBackup) => startJob("nightly", { source, dry_run: dry, no_backup: noBackup }, dry ? null : {
    title: "Run the nightly routine?", ok: "Run",
    html: `<p>Ingest from ${source === "seestar" ? "the Seestar" : "<span class=\"mono\">incoming/</span>"} without asking, then ${noBackup ? "" : `back up to ${esc(destName(S.data.backup_primary))}, then `}stack every queued night. Each step runs only if the one before it succeeded.</p>` }),
};

/* Small buttons other pages drop in. */
function actionBtn(label, onclick, opts = {}) {
  if (!JOBS.enabled) return "";                        // read-only: no command buttons at all
  const dis = !JOBS.enabled ? "Commands are switched off" : opts.disabled || busyReason();
  const id = `act-${Math.random().toString(36).slice(2, 9)}`;
  ACTION_HANDLERS[id] = onclick;
  return `<button class="btn ${opts.primary ? "primary" : ""} small" data-act="${id}" ${dis ? `disabled title="${esc(dis)}"` : ""}>${esc(label)}</button>`;
}
const ACTION_HANDLERS = {};
document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-act]"); if (!b || b.disabled) return;
  const f = ACTION_HANDLERS[b.dataset.act]; if (f) f();
});

/* ---------- status ---------- */
function jobStatus(j) {
  const m = { running: ["neutral", "Running"], cancelling: ["neutral", "Stopping"], succeeded: ["good", "Succeeded"],
    failed: ["critical", `Failed (exit ${j.exit_code})`], cancelled: ["warning", "Stopped"], interrupted: ["warning", "Interrupted"],
    finished: ["good", "Finished"] }[j.status] || ["neutral", j.status];
  if (j.status === "running" || j.status === "cancelling") return `<span class="status neutral"><span class="spinner" aria-hidden="true"></span>${m[1]}</span>`;
  return status(m[0], m[1]);
}
function jobSummaryText(j) {
  const s = j.summary || {};
  if (j.kind === "ingest" && j.dry_run && s.new_files != null) return `${fmtInt(s.new_files)} new (${s.new_gib} GiB) · ${fmtInt(s.already)} already archived${s.conflicts ? " · conflicts" : ""}`;
  if (s.copied != null) return `Copied and verified ${fmtInt(s.copied)} files (${s.copied_gib} GiB)`;
  if (s.verified) return s.verified;
  return "";
}

/* ---------- jobs page ---------- */
function sourceSelect(id) {
  const o = JOBS.options;
  const inc = o.incoming;
  const first = inc.files ? "incoming" : o.seestar.length ? "seestar" : "";
  const opt = (value, ok, label) => `<option value="${value}" ${ok ? "" : "disabled"} ${value === first ? "selected" : ""}>${label}</option>`;
  return `<select id="${id}" aria-label="Source">${first ? "" : `<option value="" selected disabled>Nothing to ingest</option>`}
    ${opt("incoming", inc.files, `incoming/ (${inc.files ? `${fmtInt(inc.files)} files` : "empty"})`)}
    ${opt("seestar", o.seestar.length, `Seestar ${o.seestar.length ? `(${esc(o.seestar[0])})` : "(not connected)"}`)}</select>`;
}

function renderJobs() {
  const o = JOBS.options;
  let html = `<div class="page-head"><div><h1>Jobs</h1><div class="sub">Runs the astro-tools commands on this computer, one at a time. Closing the page does not stop a job.</div></div></div>`;
  if (!JOBS.enabled) return html + `<div class="card"><div class="card-body">${status("neutral", "Commands are switched off")} <span class="muted">The dashboard was started with --read-only (or on a non-local address).</span></div></div>` + jobHistoryHTML();
  if (!o) { loadOptions(); return html + `<div class="empty">Loading…</div>`; }
  const busy = busyReason();
  if (busy) html += `<div class="card notice"><div class="card-body">${status("neutral", busy)}${runningJob() ? ` · <a href="#/jobs/${encodeURIComponent(runningJob().id)}">watch it</a>` : ""}${!runningJob() && o.external[0] ? `<div class="mono muted" style="margin-top:6px">${esc(o.external[0].cmd)}</div>` : ""}</div></div>`;
  const anySource = o.incoming.files || o.seestar.length;
  const dests = o.destinations;
  const queued = o.queued;
  const fs = o.fetch_sources || [];
  html += `<div class="run-grid">
    ${fs.length ? `<div class="card"><div class="card-head"><h2>Fetch</h2></div><div class="card-body">
      <p class="muted">Copy new Seestar files that are not archived yet into incoming/ from:</p>
      ${fs.map((s) => `<div class="mono" style="word-break:break-all;margin-bottom:4px">${esc(s)}</div>`).join("")}
      <div class="form-row">${actionBtn("Check for new files", () => ACTIONS.fetchCheck(), { primary: true })}</div>
      <p class="muted small-print">The check copies nothing; its result page has the button that fetches.</p>
    </div></div>` : ""}
    <div class="card"><div class="card-head"><h2>Ingest</h2></div><div class="card-body">
      <p class="muted">Check a Seestar export for new files, then archive them. Files already in the archive are skipped.</p>
      <div class="form-row">${sourceSelect("ing-src")}</div>
      ${o.incoming.copying ? `<p>${status("warning", "incoming/ changed in the last two minutes")} <span class="muted">a copy may still be running</span></p>` : ""}
      <div class="form-row">${actionBtn("Check what's new", () => ACTIONS.ingestCheck($("#ing-src").value), { primary: true, disabled: anySource ? "" : "Nothing to ingest: incoming/ is empty and no Seestar is connected" })}</div>
      <p class="muted small-print">The check is a dry run. Its result page has the button that copies the new files.</p>
    </div></div>
    <div class="card"><div class="card-head"><h2>Clean up</h2></div><div class="card-body">
      <p class="muted">Delete copies that are safely archived and backed up: from incoming/${fs.length ? " and the fetch source" : ""}, or from a connected Seestar.</p>
      <div class="form-row"><select id="cl-src" aria-label="Where to clean"><option value="default">incoming/${fs.length ? " + " + esc(fs.map((x) => x.split(":")[0]).join(", ")) : ""}</option>
        <option value="seestar" ${o.seestar.length ? "" : "disabled"}>Seestar on USB ${o.seestar.length ? "" : "(not connected)"}</option></select></div>
      <div class="form-row">${actionBtn("Check what can go", () => ACTIONS.cleanCheck($("#cl-src").value), { primary: true })}</div>
      <p class="muted small-print">The check deletes nothing; its result page has the button that does.</p>
    </div></div>
    <div class="card"><div class="card-head"><h2>Back up</h2></div><div class="card-body">
      <p class="muted">Copy new and changed files to a backup and verify them. Nothing is ever deleted there.</p>
      <div class="form-row"><select id="bk-dest" aria-label="Destination">${dests.map((d) => `<option value="${esc(d.dest)}" ${d.available ? "" : "disabled"}>${esc(destName(d.dest))}${d.primary ? " (primary)" : ""}${d.available ? "" : " (not connected)"}</option>`).join("")}</select>
        <label class="check"><input type="checkbox" id="bk-full"> Full check</label></div>
      <div class="form-row">${actionBtn("Back up", () => ACTIONS.backup($("#bk-dest").value, $("#bk-full").checked), { primary: true, disabled: dests.some((d) => d.available) ? "" : "No destination available" })}</div>
    </div></div>
    <div class="card"><div class="card-head"><h2>Stack</h2></div><div class="card-body">
      <p class="muted">Stack nights with Siril into each target's processing/ folder. Takes hours.</p>
      <div class="form-row"><select id="st-tgt" aria-label="What to stack"><option value="">Queued nights (${queued})</option>${o.targets.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("")}</select></div>
      <div class="form-row">${actionBtn("Preview", () => ACTIONS.stack($("#st-tgt").value, true))}${actionBtn("Stack", () => ACTIONS.stack($("#st-tgt").value, false), { primary: true })}</div>
    </div></div>
    <div class="card"><div class="card-head"><h2>Nightly routine</h2></div><div class="card-body">
      <p class="muted">Ingest, then back up, then stack what was queued: the whole routine after a night out.</p>
      <div class="form-row">${sourceSelect("nt-src")}<label class="check"><input type="checkbox" id="nt-nobk"> Skip backup</label></div>
      <div class="form-row">${actionBtn("Dry run", () => ACTIONS.nightly($("#nt-src").value, true, $("#nt-nobk").checked), { disabled: anySource ? "" : "Nothing to ingest" })}${actionBtn("Run", () => ACTIONS.nightly($("#nt-src").value, false, $("#nt-nobk").checked), { primary: true, disabled: anySource ? "" : "Nothing to ingest" })}</div>
    </div></div>
  </div>`;
  return html + jobHistoryHTML();
}

function jobHistoryHTML() {
  if (!JOBS.list.length) return `<div class="card"><div class="card-head"><h2>History</h2></div><div class="card-body"><div class="muted">No jobs yet.</div></div></div>`;
  return `<div class="card"><div class="card-head"><h2>History</h2><span class="muted" style="font-size:12.5px">jobs started from the dashboard; logs in ~/.local/state/astro-tools/dashboard/jobs</span></div>
    <div class="card-body"><div class="table-wrap"><table><thead><tr><th>Started</th><th>Command</th><th>Result</th><th class="r">Took</th><th>Summary</th></tr></thead><tbody>${
    JOBS.list.slice(0, 60).map((j) => `<tr class="clickable" data-href="#/jobs/${encodeURIComponent(j.id)}"><td class="nowrap">${fmtTs(j.started)}</td>
      <td class="mono">${esc(j.label)}</td><td>${jobStatus(j)}</td><td class="r nowrap">${elapsed(j)}</td><td class="secondary">${esc(jobSummaryText(j))}</td></tr>`).join("")}</tbody></table></div></div></div>`;
}

/* ---------- one job ---------- */
function renderJob(id) {
  const j = JOBS.list.find((x) => x.id === id);
  if (!j) return `<div class="empty">No job ${esc(id)}. <a href="#/jobs">All jobs</a></div>`;
  const live = j.status === "running" || j.status === "cancelling";
  return `<div class="crumbs"><a href="#/jobs">Jobs</a> / ${esc(j.id)}</div>
    <div class="page-head"><div><h1 class="mono" style="font-size:18px">${esc(j.label)}</h1>
      <div class="sub">${jobStatus(j)} · started ${fmtTs(j.started)} · <span id="job-elapsed">${elapsed(j)}</span>${j.dry_run ? " · dry run: changes nothing" : ""}</div></div>
      <span class="spacer" style="flex:1"></span>
      ${live && j.status === "running" ? `<button class="btn danger" id="job-cancel">Stop</button>` : ""}</div>
    ${!live ? jobOutcomeHTML(j) : ""}
    ${live && j.estimate ? `<div class="card" style="margin-bottom:16px"><div class="card-body" id="job-progress" data-id="${esc(j.id)}">${progressHTML(j)}</div></div>` : ""}
    <div class="card"><div class="card-head"><h2>Output</h2><span class="spacer"></span>
      <label class="check"><input type="checkbox" id="log-follow" checked> Follow</label>
      <a class="btn small" href="/api/jobs/${encodeURIComponent(j.id)}/log.txt" target="_blank">Full log</a></div>
      <div class="card-body"><pre class="joblog" id="joblog" tabindex="0" aria-live="off"></pre></div></div>`;
}

function jobOutcomeHTML(j) {
  const s = j.summary || {};
  const ok = j.status === "succeeded" || j.status === "finished";
  const rows = [];
  const src = (j.params && j.params.source) || "incoming";
  const keptHTML = (k) => Object.keys(k || {}).length ? `<div class="secondary" style="margin-top:6px">Kept: ${Object.entries(k).map(([why, n]) => `${fmtInt(n)} ${esc(why)}`).join(" · ")}</div>` : "";
  const csrc = (j.params && j.params.source) || "default";
  if (j.kind === "clean" && s.app_open) rows.push(`<p>${status("warning", "The Seestar app is open on the Mac, so its download cache was skipped")} Quit the app and check again.</p>`);
  if (j.kind === "clean" && s.no_backup) rows.push(`<p>${status("warning", "No verified backup yet, so nothing can be deleted")} Run a backup first.</p>`);
  if (j.kind === "clean" && ok && s.would_delete) {
    rows.push(`<div class="outcome-big">${fmtInt(s.would_delete)} file${s.would_delete === 1 ? "" : "s"} can go <small>(${s.would_gb} GB)</small></div>
      <div class="secondary">same SHA-256 as the archive, and backed up</div>${keptHTML(s.kept)}
      <div class="form-row">${actionBtn(`Delete ${fmtInt(s.would_delete)} files`, () => ACTIONS.cleanRun(csrc, s.would_delete, s.would_gb), { primary: true })}</div>`);
  } else if (j.kind === "clean" && ok && s.deleted != null) {
    rows.push(`<div class="outcome-big">Deleted ${fmtInt(s.deleted)} files <small>(${s.deleted_gb} GB freed)</small></div>${keptHTML(s.kept)}`);
  } else if (j.kind === "clean" && ok && !s.app_open && !s.no_backup) {
    rows.push(`<p>${status("good", "Nothing to delete")}</p>${keptHTML(s.kept)}`);
  } else if (j.kind === "fetch" && ok && s.would_copy != null) {
    rows.push(`<div class="outcome-big">${fmtInt(s.would_copy)} new file${s.would_copy === 1 ? "" : "s"} <small>(${s.would_gb} GB)</small></div>
      <div class="secondary">not archived yet; the output lists them by target and night</div>
      <div class="form-row">${actionBtn(`Fetch ${fmtInt(s.would_copy)} files`, () => ACTIONS.fetchRun(s.would_copy, s.would_gb), { primary: true })}</div>`);
  } else if (j.kind === "fetch" && s.nothing_new) {
    rows.push(`<p>${status("good", "Nothing new: every file at the source is archived or already fetched")}</p>
      <p class="muted">No data last night, or it has not been downloaded in the Seestar app yet.</p>`);
  } else if (j.kind === "fetch" && s.copied != null) {
    rows.push(`<div class="outcome-big">Fetched and verified ${fmtInt(s.copied)} files <small>(${s.copied_gb} GB)</small></div>
      ${s.failed_files ? `<p>${status("critical", "Some files failed")} Run the fetch again to retry them.</p>` : ""}
      <div class="form-row">${actionBtn("Check what's new to ingest", () => ACTIONS.ingestCheck("incoming"), { primary: true })}</div>`);
  } else if (j.kind === "ingest" && j.dry_run && ok && s.new_files != null) {
    rows.push(`<div class="outcome-big">${fmtInt(s.new_files)} new file${s.new_files === 1 ? "" : "s"} <small>(${s.new_gib} GiB)</small></div>
      <div class="secondary">${fmtInt(s.already)} already in the archive and skipped</div>`);
    if (s.conflicts) rows.push(`<p>${status("warning", "Some files conflict with different files of the same name in the archive")} They will not be copied; see CONFLICTS in the output.</p>`);
    if (s.unknown_site) rows.push(`<p>${status("warning", "Frames from a site not in _tools/sites.tsv")} They will not be copied; see UNKNOWN SITE in the output.</p>`);
    if (s.new_files > 0) rows.push(`<div class="form-row">${actionBtn(`Ingest ${fmtInt(s.new_files)} new files`, () => ACTIONS.ingestRun(src, s.new_files, s.new_gib), { primary: true })}</div>`);
    else rows.push(`<p>${status("good", "Nothing new: everything in this source is already archived")}</p>`);
  } else if (j.kind === "ingest" && ok && s.copied != null) {
    rows.push(`<div class="outcome-big">Copied and verified ${fmtInt(s.copied)} files <small>(${s.copied_gib} GiB)</small></div>`);
    if (s.failed_files) rows.push(`<p>${status("critical", "Some files failed")} Re-run the ingest to retry them.</p>`);
    const prim = S.data.backup_primary;
    rows.push(`<div class="form-row">${prim ? actionBtn(`Back up to ${destName(prim)}`, () => ACTIONS.backup(prim, false), { primary: true }) : ""}
      ${actionBtn("Preview stacking", () => ACTIONS.stack("", true))}</div>`);
  } else if (j.kind === "backup" && s.verified) {
    rows.push(`<p>${ok ? status("good", s.verified) : status("critical", s.verified)}</p>
      ${ok ? `<div class="form-row">${actionBtn("Check what can be cleaned up", () => ACTIONS.cleanCheck("default"))}</div>` : ""}`);
  } else if (j.kind === "stack" && j.dry_run && ok) {
    const g = j.params.group;
    if (s.frames) rows.push(`<div class="outcome-big">${fmtInt(s.frames)} frames${s.stacks === 1 ? ` <small>(${s.hours} h)</small>` : ""}</div>
      <div class="secondary">${s.stacks > 1 ? `in ${s.stacks} stacks · ` : ""}${fmtInt(s.batches)} new batch${s.batches === 1 ? "" : "es"} to run${s.reused ? `, ${fmtInt(s.reused)} reused from earlier stacks` : ""}${s.need_gb ? ` · needs about ${fmtInt(s.need_gb)} GB, ${fmtInt(s.free_gb)} GB free` : ""}</div>
      ${s.need_gb > s.free_gb ? `<p>${status("warning", "Not enough free disk space for the largest batch")}</p>` : ""}`);
    if (j.params.criteria) rows.push(`<div class="form-row">${actionBtn(s.frames ? `Stack these ${fmtInt(s.frames)} frames` : "Stack this selection", () => ACTIONS.stackChosen(j.params, s), { primary: true })}<a class="btn small" href="#/stack/${encodeURIComponent(j.params.target)}">Change the selection</a></div>`);
    else rows.push(`<div class="form-row">${actionBtn(j.params.target ? `Stack ${j.params.target}${g ? ` (${g.replace("_", " ")})` : ""}` : "Stack all queued nights", () => ACTIONS.stack(j.params.target || "", false, g), { primary: true })}</div>`);
  } else if (j.kind === "nightly" && j.dry_run && ok) {
    rows.push(`<div class="form-row">${actionBtn("Run the nightly routine", () => ACTIONS.nightly(src, false, !!j.params.no_backup), { primary: true })}</div>`);
  }
  if (j.kind === "fetch" && s.unreachable) rows.unshift(`<p>${status("critical", "Could not read the source")} Is the Mac awake and on the network, with Remote Login on? The output says what went wrong.</p>`);
  if (j.status === "failed") rows.unshift(`<p>${status("critical", `Exited with code ${j.exit_code}`)} The end of the output below says why.</p>`);
  if (j.status === "interrupted") rows.unshift(`<p>${status("warning", "The dashboard stopped while this was running, and the job ended before it came back.")} Its output below may be incomplete.</p>`);
  if (j.status === "finished") rows.push(`<p class="muted">This job outlived a dashboard restart, so its exit code is unknown; check the end of the output.</p>`);
  return rows.length ? `<div class="card" style="margin-bottom:16px"><div class="card-body">${rows.join("")}</div></div>` : "";
}

/* Log viewer: fetches new whole lines from an offset; \r rewrites the current line (progress output). */
function attachJobViewer(id) {
  const pre = $("#joblog"); if (!pre) return;
  let v = JOBS.viewer;
  if (!v || v.id !== id) v = JOBS.viewer = { id, lines: [], offset: 0, trimmed: 0, timer: null };
  const paint = () => {
    const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
    pre.textContent = (v.trimmed ? `… ${fmtInt(v.trimmed)} earlier lines not shown (Full log has them)\n` : "") + v.lines.join("\n");
    if ($("#log-follow") && $("#log-follow").checked && (atBottom || v.first)) pre.scrollTop = pre.scrollHeight;
    v.first = false;
  };
  const add = (text) => {           // the server sends whole lines while a job runs
    const parts = text.split("\n");
    if (parts[parts.length - 1] === "") parts.pop();
    for (const raw of parts) v.lines.push(raw.split("\r").filter((x) => x !== "").pop() || "");
    if (v.lines.length > MAX_LOG_LINES) { const cut = v.lines.length - MAX_LOG_LINES; v.lines.splice(0, cut); v.trimmed += cut; }
  };
  v.first = true;
  const tick = async () => {
    if (!document.body.contains(pre)) return;          // navigated away
    try {
      const r = await fetch(`/api/jobs/${encodeURIComponent(id)}/log?offset=${v.offset}`, { cache: "no-store" });
      const d = await r.json();
      if (d.text) { add(d.text); v.offset = d.offset; paint(); }
      const el = $("#job-elapsed"); const j = JOBS.list.find((x) => x.id === id); if (el && j) el.textContent = elapsed(j);
      const live = d.status === "running" || d.status === "cancelling";
      if (live || d.offset < d.size) { v.timer = setTimeout(tick, d.offset < d.size ? 50 : 1000); return; }
      const j2 = JOBS.list.find((x) => x.id === id);
      if (j2 && (j2.status === "running" || j2.status === "cancelling")) loadJobs();   // pick up the final status
    } catch (e) { v.timer = setTimeout(tick, 3000); }
  };
  paint();
  clearTimeout(v.timer); tick();
}

function bindJobPage(r) {
  if (r.name === "jobs" && r.arg) {
    const j = JOBS.list.find((x) => x.id === r.arg);
    attachJobViewer(r.arg);
    const c = $("#job-cancel"); if (c && j) c.addEventListener("click", () => cancelJob(j));
  }
}
