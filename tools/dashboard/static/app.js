"use strict";
/* astro-dashboard front end. Plain JS, no build step: everything comes from GET /api/archive. */

const S = {
  data: null,
  site: localStorage.getItem("astro.site") || "all",
  targetSort: localStorage.getItem("astro.targetSort") || "hours",
  search: "",
  productFilter: "processed",
  productSort: "date",
  compare: [],                 // product ids for the current target
  compareTarget: null,
  sort: {},                    // table id -> {key, dir}
  charts: [],                  // redraw functions for the current page
  error: null,
};

/* ---------- helpers ---------- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hours = (sec) => (sec / 3600);
const fmtH = (sec, digits) => {
  const h = hours(sec || 0);
  const d = digits ?? (h >= 100 ? 0 : 1);
  return h.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
};
const fmtInt = (n) => (n ?? 0).toLocaleString();
function fmtBytes(b) {
  if (b == null) return "–";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; let v = b;
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++; }
  return `${v.toLocaleString(undefined, { maximumFractionDigits: v >= 100 ? 0 : 1 })} ${u[i]}`;
}
const parseNight = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const fmtDate = (s, opts) => s ? parseNight(s).toLocaleDateString(undefined, opts || { month: "short", day: "numeric", year: "numeric" }) : "–";
const fmtDay = (s) => fmtDate(s, { weekday: "short", month: "short", day: "numeric" });
const fmtTs = (t) => t ? new Date(t * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "–";
function ago(t) {
  if (!t) return "never";
  const s = Date.now() / 1000 - t;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400 * 1.5) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}
const DAY = 86400000;
const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const imgURL = (path, w) => `/api/image?path=${encodeURIComponent(path)}&w=${w}`;
const fileURL = (path) => `/api/file?path=${encodeURIComponent(path)}`;

/* ---------- sites ---------- */
const siteKey = (tag) => tag || "home";
function siteList() { return S.data ? S.data.sites : []; }
function siteInfo(tag) { return siteList().find((s) => s.tag === tag) || { tag, name: tag || "Home" }; }
function siteColor(tag) {
  const i = siteList().findIndex((s) => s.tag === tag);
  return i >= 0 && i < 5 ? `var(--series-${i + 1})` : "var(--axis-muted)";
}
const siteName = (tag) => siteInfo(tag).name;
const inSite = (tag) => S.site === "all" || siteKey(tag) === S.site;
const siteDot = (tag) => `<span class="dot" style="background:${siteColor(tag)}" aria-hidden="true"></span>`;
const siteLabel = (tag) => `<span class="site">${siteDot(tag)}${esc(siteName(tag))}</span>`;
function sitesWithData() {
  const used = new Set();
  for (const t of S.data.targets) for (const s of t.sessions) used.add(s.site);
  return siteList().filter((s) => used.has(s.tag));
}

/* ---------- status ---------- */
const ICONS = {
  good: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8 12.5 2.6 2.6L16 9.5"/></svg>',
  warning: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 2.5 20h19z"/><path d="M12 10v4.5M12 17.5v.01"/></svg>',
  serious: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.5v.01"/></svg>',
  critical: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/></svg>',
  neutral: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
};
const status = (level, text) => `<span class="status ${level}">${ICONS[level]}<span>${esc(text)}</span></span>`;

/* ---------- derived data ---------- */
function sessionsOf(t) { return t.sessions.filter((s) => inSite(s.site)); }
function allSessions() { return S.data.targets.flatMap((t) => t.sessions.map((s) => ({ ...s, t }))); }

function statsFor(sessions) {
  const st = { seconds: 0, frames: 0, bytes: 0, bySite: {}, byFilter: {}, byScope: {}, nights: new Set(), first: null, last: null, notBacked: 0 };
  for (const s of sessions) {
    st.seconds += s.seconds; st.frames += s.frames; st.bytes += s.bytes;
    st.bySite[s.site] = (st.bySite[s.site] || 0) + s.seconds;
    const f = s.filter || "–"; st.byFilter[f] = (st.byFilter[f] || 0) + s.seconds;
    const sc = s.scope + (s.mosaic ? " mosaic" : ""); st.byScope[sc] = (st.byScope[sc] || 0) + s.seconds;
    st.nights.add(s.night);
    if (!st.first || s.night < st.first) st.first = s.night;
    if (!st.last || s.night > st.last) st.last = s.night;
    if (!s.backed_up) st.notBacked++;
  }
  return st;
}

function productHasSite(p) {
  if (S.site === "all") return true;
  if (!p.sites || !p.sites.length) return true;           // unknown nights: keep visible
  return p.sites.some((x) => siteKey(x) === S.site);
}
function bestProduct(t) {
  const rank = { final: 0, processing: 1, seestar: 2 };
  const ps = t.products.filter((p) => p.image && productHasSite(p));
  ps.sort((a, b) => (rank[a.kind] - rank[b.kind]) || (b.date || "").localeCompare(a.date || "") ||
    ((b.seconds || 0) - (a.seconds || 0)));
  // Prefer a browser image or TIFF over an auto-stretched linear FITS for the cover.
  return ps.find((p) => !/\.fits?$/i.test(p.image)) || ps[0] || null;
}
const productTitle = (p) => p.kind === "seestar" ? `Seestar stack · ${fmtInt(p.frames)} frames` : (p.desc || p.name).replace(/[-_]/g, " ");
const kindLabel = { final: "Final", processing: "Processing run", seestar: "Seestar stack" };

/* ---------- loading ---------- */
const signature = (d) => JSON.stringify([d.targets, d.backups, d.incoming, d.stack_queue, d.sites]);
async function load(force, quiet) {
  const btn = $("#refresh");
  btn.disabled = true;
  const before = S.data ? signature(S.data) : null;
  const hadError = S.error;
  try {
    const r = await fetch("/api/archive" + (force ? "?refresh=1" : ""), { cache: "no-store" });
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
    S.data = await r.json();
    S.error = null;
  } catch (e) {
    S.error = `Could not read the archive: ${e.message}`;
  } finally {
    btn.disabled = false;
  }
  tickScanned();
  // Background refreshes re-draw only when something in the archive changed (keeps scroll, focus, overlays).
  if (quiet && S.data && before === signature(S.data) && !S.error && !hadError) return;
  renderSiteFilter();
  render();
}
function tickScanned() {
  if (S.data) $("#scanned").textContent = `Read ${ago(S.data.scanned_at)}`;
}

/* ---------- chrome ---------- */
function renderSiteFilter() {
  if (!S.data) return;
  const sites = sitesWithData();
  if (S.site !== "all" && !sites.some((s) => siteKey(s.tag) === S.site)) S.site = "all";
  $("#site-filter").innerHTML = `<button data-site="all" aria-pressed="${S.site === "all"}">All sites</button>` +
    sites.map((s) => `<button data-site="${esc(siteKey(s.tag))}" aria-pressed="${S.site === siteKey(s.tag)}">${siteDot(s.tag)}${esc(s.name)}</button>`).join("");
}
$("#site-filter").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-site]"); if (!b) return;
  S.site = b.dataset.site; localStorage.setItem("astro.site", S.site);
  renderSiteFilter(); render();
});
$("#refresh").addEventListener("click", () => load(true));
$("#theme").addEventListener("click", () => {
  const cur = document.documentElement.dataset.theme ||
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next; localStorage.setItem("astro.theme", next);
  S.charts.forEach((f) => f());
});

/* ---------- router ---------- */
function route() {
  const h = location.hash.replace(/^#/, "") || "/";
  const parts = h.split("/").filter(Boolean).map(decodeURIComponent);
  return { name: parts[0] || "overview", arg: parts[1], sub: parts[2], subArg: parts[3] };
}
let lastPage = null;
window.addEventListener("hashchange", () => {
  closeOverlay(true);
  const r = route(), page = `${r.name}/${r.arg || ""}`;
  if (page === lastPage && S.data) { openSub(r); return; }     // only the overlay part changed
  render(); window.scrollTo(0, 0);
  loadOptions();                                                 // jobs.js: what can run right now
});
const targetHash = (id) => `#/target/${encodeURIComponent(id)}`;
const compareHash = (id, pids) => `${targetHash(id)}/compare/${pids.map(encodeURIComponent).join("|")}`;
function openSub(r) {
  if (r.name !== "target" || r.sub !== "compare" || !r.subArg) return;
  const t = S.data.targets.find((x) => x.id === r.arg); if (!t) return;
  S.compareTarget = t.id;
  S.compare = r.subArg.split("|").filter((id) => t.products.some((p) => p.id === id));
  openCompare(t);
}

function render() {
  const app = $("#app");
  S.charts = [];
  for (const k of Object.keys(ACTION_HANDLERS)) delete ACTION_HANDLERS[k];   // jobs.js: handlers of the old page
  hideTip();
  if (!S.data) { app.innerHTML = S.error ? `<div class="error-banner">${esc(S.error)}</div>` : `<div class="empty">Reading the archive…</div>`; return; }
  const r = route();
  $$("nav.main a").forEach((a) => a.toggleAttribute("aria-current", a.dataset.nav === (r.name === "target" ? "overview" : r.name)));
  $$("nav.main a").forEach((a) => { if (a.hasAttribute("aria-current")) a.setAttribute("aria-current", "page"); });
  let html = S.error ? `<div class="error-banner">${esc(S.error)}</div>` : "";
  if (r.name === "target") html += renderTarget(r.arg);
  else if (r.name === "jobs" && !READ_ONLY) html += r.arg ? renderJob(r.arg) : renderJobs();
  else if (r.name === "sky") html += renderSky();
  else if (r.name === "explore") html += `<div class="page-head"><h1>Explore</h1></div><div id="explore-slot"></div>`;
  else if (r.name === "stack") html += `<div class="page-head"><div><h1>Stack</h1><div class="sub">Choose which frames go in, see what that costs, and stack them</div></div></div><div id="stack-slot"></div>`;
  else if (r.name === "sessions") html += renderSessions();
  else if (r.name === "backups" && !BACKUP_COPY) html += renderBackups();
  else html += renderOverview();
  app.innerHTML = html;
  lastPage = `${r.name}/${r.arg || ""}`;
  bindPage(r);
  S.charts.forEach((f) => f());
  tickScanned();
  openSub(r);
}

/* ---------- overview ---------- */
function overallBackup() {
  const d = S.data.backups.destinations.filter((x) => !x.retired);
  const prim = d.find((x) => x.dest === S.data.backup_primary) || d[0];
  const waiting = allSessions().filter((s) => !s.backed_up).length;
  if (!prim) return { level: "critical", text: "No backups found", detail: "No logs in _tools/logs" };
  const last = prim.last_run;
  if (last.status === "running") return { level: "neutral", text: "Backup running", detail: `started ${ago(last.start)}` };
  if (last.status === "failed") return { level: "critical", text: "Last backup failed", detail: `${fmtTs(last.start)} · see Backups` };
  if (waiting) return { level: "warning", text: `${waiting} session${waiting > 1 ? "s" : ""} not backed up`, detail: `last backup ${ago(prim.last_ok && prim.last_ok.start)}` };
  return { level: "good", text: "All backed up", detail: `${destName(prim.dest)} · ${ago(prim.last_ok && prim.last_ok.start)}` };
}
const destName = (d) => d ? (d.includes(":") ? d.split(":")[0] : d.split("/").filter(Boolean).pop()) : "–";

function renderOverview() {
  const sess = allSessions().filter((s) => inSite(s.site));
  const st = statsFor(sess);
  const tcount = S.data.targets.filter((t) => sessionsOf(t).length).length;
  const lastSess = sess.slice().sort((a, b) => b.night.localeCompare(a.night))[0];
  const bk = overallBackup();
  const arch = S.data.disks[0];
  const scope = S.site === "all" ? "all sites" : siteName(S.site === "home" ? "" : S.site);
  return `
  <div class="page-head"><div><h1>Overview</h1><div class="sub">${BACKUP_COPY ? "Everything in the last backup of the archive" : `Everything in <span class="mono">${esc(S.data.archive)}</span>`} · ${esc(scope)}</div></div></div>
  <div class="tiles">
    <div class="card tile hero"><div class="label">Integration time</div>
      <div class="value">${fmtH(st.seconds)}<small>hours</small></div>
      <div class="detail">${fmtInt(st.frames)} light frames · ${fmtBytes(st.bytes)} of raw data</div></div>
    <div class="card tile"><div class="label">Targets</div><div class="value">${tcount}</div><div class="detail">with light frames</div></div>
    <div class="card tile"><div class="label">Nights</div><div class="value">${st.nights.size}</div>
      <div class="detail">${st.first ? `${fmtDate(st.first, { month: "short", day: "numeric" })} – ${fmtDate(st.last)}` : "–"}</div></div>
    <div class="card tile"><div class="label">Latest session</div>
      <div class="value" style="font-size:20px">${lastSess ? fmtDate(lastSess.night, { month: "short", day: "numeric" }) : "–"}</div>
      <div class="detail">${lastSess ? `<a href="#/target/${encodeURIComponent(lastSess.t.id)}">${esc(lastSess.t.label)}</a> · ${fmtH(lastSess.seconds)} h · ${esc(siteName(lastSess.site))}` : ""}</div></div>
    ${BACKUP_COPY ? "" : `<div class="card tile"><div class="label">Backup</div><div class="value" style="font-size:16px;margin-top:8px">${status(bk.level, bk.text)}</div>
      <div class="detail"><a href="#/backups">${esc(bk.detail)}</a></div></div>`}
    ${skyTileHTML()}
    ${arch && !BACKUP_COPY ? `<div class="card tile"><div class="label">Archive drive</div><div class="value" style="font-size:20px">${fmtBytes(arch.free)} <small>free</small></div>
      <div class="meter ${arch.used / arch.total > 0.85 ? "warn" : ""}" style="margin-top:8px" role="img" aria-label="${Math.round(arch.used / arch.total * 100)}% used"><span style="width:${(arch.used / arch.total * 100).toFixed(1)}%"></span></div>
      <div class="detail">${fmtBytes(arch.used)} of ${fmtBytes(arch.total)} used</div></div>` : ""}
  </div>
  <div class="split">
    <div class="card"><div class="card-head"><h2>Hours per night</h2><span class="spacer"></span>${legendHTML(sitesWithData().filter((s) => inSite(s.tag)))}
      <button class="link-btn" data-toggle-table="nights-table">Show table</button></div>
      <div class="card-body"><div class="chart" id="nights-chart"></div><div id="nights-table" hidden></div></div></div>
    <div class="card"><div class="card-head"><h2>By site</h2></div><div class="card-body">${siteSummaryHTML()}</div></div>
  </div>
  <div class="card"><div class="card-head"><h2>Targets</h2><span class="spacer"></span>
      <input type="search" id="tsearch" placeholder="Filter targets" value="${esc(S.search)}" aria-label="Filter targets">
      <select id="tsort" aria-label="Sort targets">
        <option value="hours" ${S.targetSort === "hours" ? "selected" : ""}>Most hours</option>
        <option value="recent" ${S.targetSort === "recent" ? "selected" : ""}>Latest session</option>
        <option value="name" ${S.targetSort === "name" ? "selected" : ""}>Name</option>
      </select></div>
    <div class="card-body"><div class="targets" id="targets">${targetCardsHTML()}</div></div></div>`;
}

function legendHTML(sites) {
  if (sites.length < 2) return "";
  return `<div class="legend">${sites.map((s) => `<span class="key"><span class="swatch" style="background:${siteColor(s.tag)}"></span>${esc(s.name)}</span>`).join("")}</div>`;
}

function siteSummaryHTML() {
  const all = allSessions();
  const total = all.reduce((a, s) => a + s.seconds, 0) || 1;
  return sitesWithData().map((site) => {
    const ss = all.filter((s) => s.site === site.tag);
    const st = statsFor(ss);
    const targets = new Set(ss.map((s) => s.t.id)).size;
    const coords = site.lat != null ? `${Math.abs(site.lat).toFixed(2)}°${site.lat >= 0 ? "N" : "S"}, ${Math.abs(site.lon).toFixed(2)}°${site.lon >= 0 ? "E" : "W"}` : "";
    const dim = !inSite(site.tag) ? ' style="opacity:.45"' : "";
    return `<div${dim} style="padding:10px 0;border-bottom:1px solid var(--grid)">
      <div style="display:flex;align-items:baseline;gap:8px">${siteLabel(site.tag)}<span class="muted" style="font-size:12px">${coords}</span>
        <span style="margin-left:auto;font-size:18px;font-weight:620">${fmtH(st.seconds)} h</span></div>
      <div class="segbar" style="margin:8px 0 6px" role="img" aria-label="${Math.round(st.seconds / total * 100)}% of all hours">
        <span style="width:${(st.seconds / total * 100).toFixed(1)}%;background:${siteColor(site.tag)}"></span></div>
      <div class="muted" style="font-size:12.5px">${st.nights.size} nights · ${targets} targets · ${fmtInt(st.frames)} frames · ${Math.round(st.seconds / total * 100)}% of all hours</div>
    </div>`;
  }).join("") || `<div class="empty">No sessions yet</div>`;
}

function targetCardsHTML() {
  const q = S.search.trim().toLowerCase();
  let ts = S.data.targets.map((t) => ({ t, st: statsFor(sessionsOf(t)), all: statsFor(t.sessions) }))
    .filter(({ t }) => !q || `${t.id} ${t.label} ${t.common}`.toLowerCase().includes(q));
  // Targets with light frames first, then ones with only images (raw filed under another target), then empty.
  const has = (x) => (x.st.seconds > 0 ? 2 : (S.site === "all" && x.t.products.length ? 1 : 0));
  ts.sort((a, b) => (has(b) - has(a)) ||
    (S.targetSort === "name" ? a.t.id.localeCompare(b.t.id) :
      S.targetSort === "recent" ? (b.st.last || "").localeCompare(a.st.last || "") :
        (b.st.seconds - a.st.seconds)));
  if (!ts.length) return `<div class="empty">No targets match</div>`;
  return ts.map(({ t, st }) => {
    const p = bestProduct(t);
    const sites = Object.keys(st.bySite);
    const seg = sites.length ? `<div class="segbar" role="img" aria-label="${sites.map((s) => `${siteName(s)} ${fmtH(st.bySite[s])} h`).join(", ")}">${sites.map((s) =>
      `<span style="flex:${st.bySite[s]};background:${siteColor(s)}"></span>`).join("")}</div>` : "";
    const bk = st.notBacked ? status("warning", "Not backed up") : "";
    const usedElsewhere = !t.sessions.length && t.products.some((p) => p.nights.some((n) => n.target && n.target !== t.id));
    return `<a class="card tcard ${has({ t, st }) === 2 ? "" : "dim"}" href="#/target/${encodeURIComponent(t.id)}">
      <div class="img">${p ? `<img loading="lazy" src="${imgURL(p.image, 480)}" alt="">` : `<div class="noimg">No processed image yet</div>`}</div>
      <div class="body">
        <div class="name">${esc(t.label)} <span class="common">${esc(t.common)}</span></div>
        <div class="row"><span class="hours">${fmtH(st.seconds)}</span> h <span class="spacer"></span>
          <span>${st.nights.size} night${st.nights.size === 1 ? "" : "s"}</span></div>
        ${seg}
        <div class="row">${st.last ? `Last: ${fmtDate(st.last, { month: "short", day: "numeric" })}` : usedElsewhere ? "Light frames filed under another target" : "No light frames"}
          <span class="spacer"></span>${sites.map((s) => siteDot(s)).join("")}${bk}</div>
      </div></a>`;
  }).join("");
}

/* ---------- nights chart ---------- */
function nightsData(sessions) {
  const by = new Map();
  for (const s of sessions) {
    const n = by.get(s.night) || { night: s.night, bySite: {}, targets: new Map() };
    n.bySite[s.site] = (n.bySite[s.site] || 0) + s.seconds;
    n.targets.set(s.t.label, (n.targets.get(s.t.label) || 0) + s.seconds);
    by.set(s.night, n);
  }
  return by;
}

function drawNightsChart() {
  const el = $("#nights-chart"); if (!el) return;
  const sess = allSessions().filter((s) => inSite(s.site) && s.seconds > 0);
  const by = nightsData(sess);
  if (!by.size) { el.innerHTML = `<div class="empty">No light frames for this site</div>`; return; }
  const nights = [...by.keys()].sort();
  let start = parseNight(nights[0]); const end = parseNight(nights[nights.length - 1]);
  const days = []; for (let d = start; d <= end; d = addDays(d, 1)) days.push(isoDay(d));
  const sites = sitesWithData().filter((s) => inSite(s.tag)).map((s) => s.tag);
  const cols = days.map((d) => {
    const n = by.get(d);
    return { key: d, parts: sites.map((tag) => ({ tag, value: n ? hours(n.bySite[tag] || 0) : 0 })), n };
  });
  stackedColumns(el, cols, {
    xLabel: (d) => fmtDate(d, { month: "short", day: "numeric" }),
    tip: (c) => {
      const total = c.parts.reduce((a, p) => a + p.value, 0);
      if (!c.n) return `<div class="t-title">${fmtDay(c.key)}</div><div class="muted">No sessions</div>`;
      return `<div class="t-title">${fmtDay(c.key)}</div>` +
        c.parts.filter((p) => p.value > 0).map((p) => `<div class="t-row">${siteDot(p.tag)}${esc(siteName(p.tag))}<span class="v">${p.value.toFixed(1)} h</span></div>`).join("") +
        (c.parts.filter((p) => p.value > 0).length > 1 ? `<div class="t-row"><b>Total</b><span class="v"><b>${total.toFixed(1)} h</b></span></div>` : "") +
        `<div class="t-foot">${[...c.n.targets.entries()].map(([k, v]) => `${esc(k)} ${hours(v).toFixed(1)} h`).join(" · ")}</div>`;
    },
  });
  const tbl = $("#nights-table");
  if (tbl) tbl.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Night</th>${sites.map((s) => `<th class="r">${esc(siteName(s))} (h)</th>`).join("")}<th>Targets</th></tr></thead><tbody>${
    nights.slice().reverse().map((d) => { const n = by.get(d); return `<tr><td class="nowrap">${fmtDay(d)}</td>${sites.map((s) => `<td class="r">${n.bySite[s] ? hours(n.bySite[s]).toFixed(1) : ""}</td>`).join("")}<td>${[...n.targets.keys()].map(esc).join(", ")}</td></tr>`; }).join("")}</tbody></table></div>`;
}

function niceStep(max, ticks = 4) {
  const raw = max / ticks; const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}

/* Stacked columns: cols [{key, parts:[{tag, value}]}]. 2px surface gaps, 4px rounded tops, hover tooltip. */
function stackedColumns(el, cols, opt) {
  const W = Math.max(320, el.clientWidth), H = 220, m = { l: 34, r: 8, t: 10, b: 26 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const max = Math.max(0.1, ...cols.map((c) => c.parts.reduce((a, p) => a + p.value, 0)));
  const step = niceStep(max); const top = Math.ceil(max / step) * step;
  const y = (v) => m.t + ih - (v / top) * ih;
  const band = iw / cols.length, bw = Math.max(2, Math.min(24, band - 2));
  let svg = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Hours per night">`;
  for (let v = 0; v <= top + 1e-9; v += step) {
    svg += `<line class="${v === 0 ? "axis-line" : "grid-line"}" x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`;
    svg += `<text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${+v.toFixed(1)}</text>`;
  }
  const labelEvery = Math.max(1, Math.ceil(cols.length / Math.floor(iw / 70)));
  cols.forEach((c, i) => {
    const x = m.l + band * i + (band - bw) / 2;
    let acc = 0;
    const parts = c.parts.filter((p) => p.value > 0);
    parts.forEach((p, j) => {
      const y0 = y(acc), y1 = y(acc + p.value); acc += p.value;
      const gap = j > 0 ? 2 : 0;
      const h = Math.max(0, y0 - y1 - gap); if (h <= 0) return;
      const yt = y0 - gap - h;
      const r = j === parts.length - 1 ? Math.min(4, h, bw / 2) : 0;
      svg += r ? `<path d="M${x},${yt + h}V${yt + r}Q${x},${yt} ${x + r},${yt}H${x + bw - r}Q${x + bw},${yt} ${x + bw},${yt + r}V${yt + h}Z" fill="${siteColor(p.tag)}"/>`
        : `<rect x="${x}" y="${yt}" width="${bw}" height="${h}" fill="${siteColor(p.tag)}"/>`;
    });
    if (i % labelEvery === 0) svg += `<text x="${m.l + band * i + band / 2}" y="${H - 8}" text-anchor="middle">${esc(opt.xLabel(c.key))}</text>`;
    svg += `<rect class="hit" data-i="${i}" x="${m.l + band * i}" y="${m.t}" width="${band}" height="${ih}"/>`;
  });
  svg += "</svg>";
  el.innerHTML = svg;
  $$(".hit", el).forEach((r) => {
    const c = cols[+r.dataset.i];
    r.addEventListener("mousemove", (e) => showTip(e, opt.tip(c)));
    r.addEventListener("mouseleave", hideTip);
  });
}

/* Cumulative step lines by site with a crosshair. series [{tag, points:[[iso, cumHours]]}] */
function cumulativeChart(el, series, domain) {
  const W = Math.max(320, el.clientWidth), H = 220, m = { l: 34, r: 56, t: 12, b: 26 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const t0 = parseNight(domain[0]).getTime(), t1 = Math.max(parseNight(domain[1]).getTime(), t0 + DAY);
  const x = (iso) => m.l + ((parseNight(iso).getTime() - t0) / (t1 - t0)) * iw;
  const max = Math.max(0.1, ...series.map((s) => s.points.length ? s.points[s.points.length - 1][1] : 0));
  const step = niceStep(max); const top = Math.ceil(max / step) * step;
  const y = (v) => m.t + ih - (v / top) * ih;
  let svg = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Cumulative hours">`;
  for (let v = 0; v <= top + 1e-9; v += step) {
    svg += `<line class="${v === 0 ? "axis-line" : "grid-line"}" x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`;
    svg += `<text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${+v.toFixed(1)}</text>`;
  }
  const nT = Math.max(2, Math.floor(iw / 90));
  for (let i = 0; i <= nT; i++) {
    const t = new Date(t0 + (t1 - t0) * i / nT);
    svg += `<text x="${m.l + iw * i / nT}" y="${H - 8}" text-anchor="${i === 0 ? "start" : i === nT ? "end" : "middle"}">${t.toLocaleDateString(undefined, { month: "short", day: "numeric" })}</text>`;
  }
  for (const s of series) {
    if (!s.points.length) continue;
    let d = `M${x(s.points[0][0])},${y(0)}`;
    let prev = 0;
    for (const [iso, v] of s.points) { d += `H${x(iso)}V${y(v)}`; prev = v; }
    d += `H${x(domain[1])}`;
    svg += `<path d="${d}" fill="none" stroke="${siteColor(s.tag)}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    const last = s.points[s.points.length - 1];
    svg += `<circle cx="${x(domain[1])}" cy="${y(prev)}" r="4" fill="${siteColor(s.tag)}" stroke="var(--surface-1)" stroke-width="2"/>`;
    svg += `<text x="${x(domain[1]) + 8}" y="${y(prev) + 4}" style="fill:var(--text-secondary)">${last[1].toFixed(1)} h</text>`;
  }
  svg += `<line class="crosshair" id="xh" x1="0" x2="0" y1="${m.t}" y2="${m.t + ih}" visibility="hidden"/>`;
  svg += `<rect class="hit" id="cumhit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" style="fill:transparent"/></svg>`;
  el.innerHTML = svg;
  const hit = $("#cumhit", el), xh = $("#xh", el), svgEl = $("svg", el);
  const allDays = [...new Set(series.flatMap((s) => s.points.map((p) => p[0])))].sort();
  hit.addEventListener("mousemove", (e) => {
    const pt = svgEl.getBoundingClientRect(); const px = (e.clientX - pt.left) * (W / pt.width);
    let best = allDays[0];
    for (const d of allDays) if (Math.abs(x(d) - px) < Math.abs(x(best) - px)) best = d;
    xh.setAttribute("x1", x(best)); xh.setAttribute("x2", x(best)); xh.setAttribute("visibility", "visible");
    const rows = series.map((s) => {
      let v = 0, add = 0, prev = 0;
      for (const [iso, c] of s.points) {
        if (iso > best) break;
        if (iso === best) add = c - prev;
        prev = c; v = c;
      }
      return { s, v, add };
    });
    showTip(e, `<div class="t-title">${fmtDay(best)}</div>` + rows.map((r) =>
      `<div class="t-row">${siteDot(r.s.tag)}${esc(siteName(r.s.tag))}<span class="v">${r.v.toFixed(1)} h${r.add ? ` <span class="muted">(+${r.add.toFixed(1)})</span>` : ""}</span></div>`).join(""));
  });
  hit.addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); hideTip(); });
}

/* ---------- tooltip ---------- */
function showTip(e, html) {
  const t = $("#tooltip"); t.innerHTML = html; t.style.display = "block";
  const r = t.getBoundingClientRect();
  let x = e.clientX + 14, y = e.clientY + 14;
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = e.clientY - r.height - 14;
  t.style.left = `${x}px`; t.style.top = `${y}px`;
}
function hideTip() { const t = $("#tooltip"); if (t) t.style.display = "none"; }

/* ---------- target page ---------- */
function renderTarget(id) {
  const t = S.data.targets.find((x) => x.id === id);
  if (!t) return `<div class="empty">No target named ${esc(id)}. <a href="#/">Back to overview</a></div>`;
  if (S.compareTarget !== id) { S.compare = []; S.compareTarget = id; }
  const sess = sessionsOf(t);
  const st = statsFor(sess);
  const allSt = statsFor(t.sessions);
  const sites = Object.keys(allSt.bySite);
  const backedAll = t.sessions.every((s) => s.backed_up) && t.products.every((p) => p.backed_up);
  const filterRows = (obj) => Object.entries(obj).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).map(([k, v]) =>
    `<tr><td>${esc(k)}</td><td class="r">${fmtH(v)} h</td><td style="width:45%"><div class="segbar"><span style="width:${(v / (st.seconds || 1) * 100).toFixed(1)}%;background:var(--text-secondary)"></span></div></td></tr>`).join("");
  return `
  <div class="crumbs"><a href="#/">Overview</a> / ${esc(t.label)}</div>
  <div class="page-head"><div><h1>${esc(t.label)} <span class="secondary" style="font-weight:450">${esc(t.common)}</span></h1>
    <div class="sub">${sites.map(siteLabel).join(" &nbsp; ") || "No light frames"}${t.notes ? ` · <a href="${fileURL(t.notes)}" target="_blank">notes.md</a>` : ""}${t.sessions.length ? ` · <a href="#/explore/${encodeURIComponent(t.id)}">See it in the sky</a>${BACKUP_COPY ? "" : ` · <a href="#/stack/${encodeURIComponent(t.id)}">Choose frames to stack</a>`}` : ""}</div></div>
    <span style="flex:1"></span>${t.sessions.length && JOBS.enabled ? stackControls(t) : ""}</div>
  <div class="tiles">
    <div class="card tile hero"><div class="label">Integration time${S.site !== "all" ? ` · ${esc(siteName(S.site === "home" ? "" : S.site))}` : ""}</div>
      <div class="value">${fmtH(st.seconds)}<small>hours</small></div>
      <div class="detail">${sites.length > 1 ? sites.map((s) => `${esc(siteName(s))} ${fmtH(allSt.bySite[s])} h`).join(" · ") : `${fmtInt(st.frames)} light frames`}</div></div>
    <div class="card tile"><div class="label">Nights</div><div class="value">${st.nights.size}</div>
      <div class="detail">${st.first ? `${fmtDate(st.first, { month: "short", day: "numeric" })} – ${fmtDate(st.last)}` : "–"}</div></div>
    <div class="card tile"><div class="label">Light frames</div><div class="value">${fmtInt(st.frames)}</div><div class="detail">${fmtBytes(st.bytes)}</div></div>
    <div class="card tile"><div class="label">Images</div><div class="value">${t.products.filter((p) => p.kind !== "seestar").length}</div>
      <div class="detail">${t.products.filter((p) => p.kind === "seestar").length} Seestar stacks</div></div>
    ${BACKUP_COPY ? "" : `<div class="card tile"><div class="label">Backup</div><div class="value" style="font-size:16px;margin-top:8px">
      ${backedAll ? status("good", "Backed up") : status("warning", "Not all backed up")}</div>
      <div class="detail">to ${esc(destName(S.data.backup_primary))}</div></div>`}
  </div>
  ${t.sessions.length ? `<div class="split">
    <div class="card"><div class="card-head"><h2>Integration over time</h2><span class="spacer"></span>${legendHTML(sitesWithData().filter((s) => sites.includes(s.tag) && inSite(s.tag)))}</div>
      <div class="card-body"><div class="chart" id="cum-chart"></div></div></div>
    <div class="card"><div class="card-head"><h2>By filter and scope</h2></div><div class="card-body">
      <table><tbody>${filterRows(st.byFilter)}</tbody></table>
      <table style="margin-top:10px"><tbody>${filterRows(st.byScope)}</tbody></table></div></div>
  </div>` : ""}
  <div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Images</h2><span class="spacer"></span>
      <div class="chips" role="group" aria-label="Image kinds">
        ${[["processed", "Processed"], ["seestar", "Seestar stacks"], ["all", "All"]].map(([k, l]) => `<button class="chip" data-pf="${k}" aria-pressed="${S.productFilter === k}">${l}</button>`).join("")}
      </div>
      <select id="psort" aria-label="Sort images"><option value="date" ${S.productSort === "date" ? "selected" : ""}>Newest first</option>
        <option value="hours" ${S.productSort === "hours" ? "selected" : ""}>Most integration first</option></select></div>
    <div class="card-body"><div class="products" id="products">${productCardsHTML(t)}</div>
      <div id="compare-bar"></div></div></div>
  <div class="card"><div class="card-head"><h2>Sessions</h2><span class="muted" style="font-size:12.5px">one row per night and setup in raw/</span></div>
    <div class="card-body">${sessionsTableHTML(sess, "tsess", false)}</div></div>`;
}

/* astro-stack stacks one scope/filter at a time; a target with several gets a choice. */
const scopeFilter = (id) => id.replace(/^\d{4}-\d{2}-\d{2}_/, "").replace("_mosaic", "");
function stackControls(t) {
  const groups = {};
  for (const s of t.sessions) if (s.frames) groups[scopeFilter(s.id)] = (groups[scopeFilter(s.id)] || 0) + s.seconds;
  // Groups with nights waiting in the stacking queue first: those are the ones with something new to stack.
  const queued = new Set(S.data.stack_queue.filter((q) => q.target === t.id).map((q) => scopeFilter(q.session)));
  const keys = Object.keys(groups).sort((a, b) => (queued.has(b) - queued.has(a)) || groups[b] - groups[a]);
  if (keys.length <= 1) return `<div class="form-row">${actionBtn("Preview stack", () => ACTIONS.stack(t.id, true))}${actionBtn("Stack this target", () => ACTIONS.stack(t.id, false))}</div>`;
  const pick = () => $("#stk-grp").value;
  return `<div class="form-row"><select id="stk-grp" aria-label="Scope and filter to stack">${keys.map((k) =>
      `<option value="${esc(k)}">${esc(k.replace("_", " "))} (${fmtH(groups[k])} h${queued.has(k) ? ", queued" : ""})</option>`).join("")}</select>
    ${actionBtn("Preview stack", () => ACTIONS.stack(t.id, true, pick()))}${actionBtn("Stack", () => ACTIONS.stack(t.id, false, pick()))}</div>`;
}

function visibleProducts(t) {
  let ps = t.products.filter((p) => productHasSite(p));
  if (S.productFilter === "processed") ps = ps.filter((p) => p.kind !== "seestar");
  else if (S.productFilter === "seestar") ps = ps.filter((p) => p.kind === "seestar");
  ps.sort((a, b) => S.productSort === "hours" ? ((b.seconds || 0) - (a.seconds || 0)) || (b.date || "").localeCompare(a.date || "")
    : (b.date || "").localeCompare(a.date || "") || ((b.seconds || 0) - (a.seconds || 0)));
  return ps;
}

function productCardsHTML(t) {
  const ps = visibleProducts(t);
  if (!ps.length) return `<div class="empty" style="grid-column:1/-1">${S.productFilter === "processed" ? "No processed images yet for this target. Try “Seestar stacks”." : "Nothing here yet."}</div>`;
  return ps.map((p) => {
    const sel = S.compare.includes(p.id);
    const nights = p.nights.length;
    const isFits = p.image && /\.fits?$/i.test(p.image);
    return `<div class="card pcard ${sel ? "selected" : ""}" data-pid="${esc(p.id)}">
      <div class="img" data-open="${esc(p.id)}" role="button" tabindex="0" aria-label="Open ${esc(productTitle(p))}">
        ${p.image ? `<img loading="lazy" src="${imgURL(p.image, 460)}" alt="">` : `<div class="noimg">No JPG, PNG or TIFF here${p.bytes ? "<br>(other files only, such as PSD or XISF)" : "<br>(empty folder)"}</div>`}
        ${p.image ? `<label class="cmp" title="Select to compare"><input type="checkbox" data-cmp="${esc(p.id)}" ${sel ? "checked" : ""}> Compare</label>` : ""}
      </div>
      <div class="body">
        <div class="kind">${kindLabel[p.kind]}${isFits ? " · auto-stretched" : ""}</div>
        <div class="title">${esc(productTitle(p))}</div>
        <div class="meta"><span>${fmtDate(p.date)}</span>
          ${p.seconds ? `<span><b class="num">${fmtH(p.seconds)} h</b></span>` : `<span class="muted">integration unknown</span>`}
          ${nights ? `<span>${nights} night${nights > 1 ? "s" : ""}</span>` : ""}
          ${(p.sites || []).map(siteDot).join("")}</div>
      </div></div>`;
  }).join("");
}

function renderCompareBar() {
  const el = $("#compare-bar"); if (!el) return;
  if (!S.compare.length) { el.innerHTML = ""; return; }
  el.innerHTML = `<div class="compare-bar"><span>${S.compare.length} selected for comparison${S.compare.length < 2 ? " · pick at least 2" : S.compare.length > 4 ? " · up to 4 are shown" : ""}</span>
    <span style="flex:1"></span><button class="clear" id="cmp-clear">Clear</button>
    <button class="go" id="cmp-go" ${S.compare.length < 2 ? "disabled" : ""}>Compare</button></div>`;
}

/* ---------- sessions ---------- */
function sessionsTableHTML(sessions, id, withTarget) {
  const so = S.sort[id] || { key: "night", dir: -1 };
  const cols = [
    ["night", "Night"], ...(withTarget ? [["target", "Target"]] : []), ["site", "Site"], ["setup", "Scope · filter"],
    ["frames", "Frames", "r"], ["exposure", "Exposures", "r"], ["seconds", "Hours", "r"], ["bytes", "Size", "r"], ...(BACKUP_COPY ? [] : [["backed_up", "Backup"]]),
  ];
  const val = (s, k) => k === "target" ? s.t.label : k === "site" ? siteName(s.site) : k === "setup" ? `${s.scope} ${s.filter}` :
    k === "exposure" ? Object.keys(s.exposures).join(",") : s[k];
  const rows = sessions.slice().sort((a, b) => {
    const va = val(a, so.key), vb = val(b, so.key);
    return (typeof va === "number" ? va - vb : String(va).localeCompare(String(vb))) * so.dir || b.night.localeCompare(a.night);
  });
  if (!rows.length) return `<div class="empty">No sessions${S.site !== "all" ? " at this site" : ""}</div>`;
  return `<div class="table-wrap"><table data-table="${id}"><thead><tr><th></th>${cols.map(([k, l, c]) =>
    `<th class="sortable ${c || ""}" data-sort="${k}" aria-sort="${so.key === k ? (so.dir > 0 ? "ascending" : "descending") : "none"}">${l}${so.key === k ? `<span class="arrow">${so.dir > 0 ? "▲" : "▼"}</span>` : ""}</th>`).join("")}</tr></thead><tbody>${
    rows.map((s) => `<tr ${withTarget ? `class="clickable" data-href="#/target/${encodeURIComponent(s.t.id)}"` : ""}>
      <td>${s.preview ? `<img class="thumb" loading="lazy" src="${imgURL(s.preview, 120)}" alt="">` : ""}</td>
      <td class="nowrap">${fmtDay(s.night)}</td>
      ${withTarget ? `<td class="nowrap"><b>${esc(s.t.label)}</b> <span class="muted">${esc(s.t.common)}</span></td>` : ""}
      <td>${siteLabel(s.site)}</td>
      <td class="nowrap">${esc(s.scope)}${s.mosaic ? " mosaic" : ""} · ${esc(s.filter || "–")}</td>
      <td class="r">${fmtInt(s.frames)}${s.videos ? ` <span class="muted">+${s.videos} video</span>` : ""}</td>
      <td class="r nowrap">${Object.entries(s.exposures).map(([e, n]) => `${fmtInt(n)}×${e}s`).join(" ")}</td>
      <td class="r"><b>${fmtH(s.seconds, 2)}</b></td>
      <td class="r nowrap">${fmtBytes(s.bytes)}</td>
      ${BACKUP_COPY ? "" : `<td>${s.backed_up ? status("good", "Yes") : status("warning", "Not yet")}</td>`}</tr>`).join("")}</tbody></table></div>`;
}

function renderSessions() {
  const sess = allSessions().filter((s) => inSite(s.site));
  const st = statsFor(sess);
  return `<div class="page-head"><div><h1>Sessions</h1><div class="sub">${sess.length} sessions · ${st.nights.size} nights · ${fmtH(st.seconds)} h · ${fmtInt(st.frames)} frames</div></div></div>
    <div class="card"><div class="card-body">${sessionsTableHTML(sess, "allsess", true)}</div></div>`;
}

/* ---------- backups & pipeline ---------- */
function destButtons(dest) {
  if (!JOBS.enabled) return "";
  const o = JOBS.options && JOBS.options.destinations.find((x) => x.dest === dest);
  const off = o && !o.available ? "Not connected" : "";
  const primary = dest === S.data.backup_primary;
  return `<div class="form-row" style="margin-top:12px">${actionBtn("Back up now", () => ACTIONS.backup(dest, false), { primary: true, disabled: off })}
    ${actionBtn("Full check", () => ACTIONS.backup(dest, true), { disabled: off })}${off ? `<span class="muted">${status("neutral", "Drive not connected")}</span>` : ""}
    ${primary ? "" : `<span style="flex:1"></span>${settingBtn("Retire…", () => retireDest(dest, true))}`}</div>`;
}
/* Settings changes are not jobs: they never touch the archive, only ~/.config/astro-tools/dashboard.json. */
function settingBtn(label, onclick) {
  const id = `act-${Math.random().toString(36).slice(2, 9)}`;
  ACTION_HANDLERS[id] = onclick;
  return JOBS.enabled ? `<button class="btn small" data-act="${id}">${esc(label)}</button>` : "";
}
async function retireDest(dest, retire) {
  const d = S.data.backups.destinations.find((x) => x.dest === dest);
  if (retire && !(await dialog({ title: `Retire ${destName(dest)}?`, ok: "Retire",
    html: `<p class="mono">${esc(dest)}</p>
      <p>The dashboard stops tracking it: no card, no “sessions behind”, no backup buttons. Its ${d ? d.runs : ""} logged run${d && d.runs === 1 ? "" : "s"} stay in the history, and nothing on the drive or in the archive changes.</p>
      <p class="muted">You can bring it back from the Retired list at any time. <span class="mono">astro-backup</span> from a terminal still works with it.</p>` }))) return;
  try {
    await apiPost("/api/settings/retired", { dest, retired: retire });
    await loadOptions(true);
    load(true);
  } catch (e) { alertDialog("Could not change that", e.message); }
}
function renderBackups() {
  const b = S.data.backups;
  const waiting = allSessions().filter((s) => !s.backed_up);
  const waitingProducts = S.data.targets.flatMap((t) => t.products.filter((p) => !p.backed_up).map((p) => ({ ...p, t })));
  const retired = b.destinations.filter((d) => d.retired);
  const destCards = b.destinations.filter((d) => !d.retired).map((d) => {
    const ok = d.last_ok, last = d.last_run;
    const behind = allSessions().filter((s) => !ok || s.newest_change > ok.start);
    const behindH = behind.reduce((a, s) => a + s.seconds, 0);
    const level = last.status === "failed" ? "critical" : last.status === "running" ? "neutral" : !ok ? "warning" : behind.length ? "warning" : "good";
    const label = last.status === "failed" ? "Last run failed" : last.status === "running" ? "Running now" : !ok ? "No complete run" :
      behind.length ? `${behind.length} session${behind.length > 1 ? "s" : ""} behind` : "Up to date";
    const fullAge = d.last_full_verify ? (Date.now() / 1000 - d.last_full_verify) / 86400 : null;
    return `<div class="card tile">
      <div style="display:flex;gap:8px;align-items:center"><b>${esc(destName(d.dest))}</b>${d.primary ? '<span class="muted" style="font-size:12px">primary</span>' : ""}<span style="margin-left:auto">${status(level, label)}</span></div>
      <div class="mono muted" style="margin:4px 0 10px;word-break:break-all">${esc(d.dest)}</div>
      <dl class="kv"><dt>Last good backup</dt><dd>${ok ? `${fmtTs(ok.start)} <span class="muted">(${ago(ok.start)})</span>` : "–"}</dd>
        <dt>Verified</dt><dd>${ok && ok.verified ? esc(ok.verified.replace(/^Verified: /, "")) : "–"}</dd>
        <dt>Last full check</dt><dd>${d.last_full_verify ? `${fmtTs(d.last_full_verify)} ${fullAge > 30 ? status("warning", `${Math.round(fullAge)} days ago`) : `<span class="muted">(${Math.round(fullAge)} days ago)</span>`}` : status("warning", "never")}</dd>
        <dt>Missing here</dt><dd>${behind.length ? `${behind.length} sessions (${fmtH(behindH)} h) added since this backup` : "nothing"}</dd>
        <dt>Runs logged</dt><dd>${d.runs}</dd></dl>
      ${fullAge > 30 && d.primary ? `<div class="muted" style="font-size:12.5px;margin-top:8px">Run a full check now and then to read back every file on ${esc(destName(d.dest))}.</div>` : ""}
      ${destButtons(d.dest)}
    </div>`;
  }).join("");
  const inc = S.data.incoming;
  const disks = S.data.disks.map((d) => `<div style="margin-bottom:12px"><div style="display:flex;gap:8px"><span class="mono">${esc(d.path)}</span>
      <span style="margin-left:auto">${fmtBytes(d.free)} free of ${fmtBytes(d.total)}</span></div>
      <div class="meter ${d.used / d.total > 0.85 ? "warn" : ""}" style="margin-top:6px"><span style="width:${(d.used / d.total * 100).toFixed(1)}%"></span></div></div>`).join("");
  return `<div class="page-head"><div><h1>Backups &amp; pipeline</h1><div class="sub">From <span class="mono">_tools/logs</span>, <span class="mono">incoming/</span> and <span class="mono">_tools/stack-queue.tsv</span></div></div></div>
  <div class="tiles">${destCards || `<div class="card tile">${status("critical", "No backup logs found")}</div>`}</div>
  ${retired.length ? `<div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Retired</h2><span class="muted" style="font-size:12.5px">not tracked; history kept</span></div>
    <div class="card-body"><table><tbody>${retired.map((d) => `<tr><td><b>${esc(destName(d.dest))}</b></td><td class="mono muted">${esc(d.dest)}</td>
      <td>last good backup ${d.last_ok ? `${fmtTs(d.last_ok.start)} <span class="muted">(${ago(d.last_ok.start)})</span>` : "never"}</td>
      <td class="r">${settingBtn("Bring back", () => retireDest(d.dest, false))}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
  <div class="split">
    <div class="card"><div class="card-head"><h2>Waiting for a backup</h2></div><div class="card-body">
      ${waiting.length || waitingProducts.length ? `<p class="muted" style="margin-top:0">Changed since the last good backup to ${esc(destName(S.data.backup_primary))}. Run <span class="mono">astro-backup</span>.</p>
        <table><tbody>${waiting.map((s) => `<tr><td>${esc(s.t.label)}</td><td class="mono">raw/${esc(s.id)}</td><td class="r">${fmtBytes(s.bytes)}</td></tr>`).join("")}
        ${waitingProducts.map((p) => `<tr><td>${esc(p.t.label)}</td><td class="mono">${esc(p.id)}</td><td class="r">${fmtBytes(p.bytes)}</td></tr>`).join("")}</tbody></table>`
        : status("good", "Nothing waiting: every session and image is in the last backup")}
    </div></div>
    <div class="card"><div class="card-head"><h2>Disks</h2></div><div class="card-body">${disks}</div></div>
  </div>
  <div class="split">
    <div class="card"><div class="card-head"><h2>Incoming</h2><span class="muted" style="font-size:12.5px">waiting for astro-ingest</span></div><div class="card-body">
      ${inc.length ? `<table><thead><tr><th>Folder</th><th class="r">Files</th><th class="r">Size</th><th>Last change</th></tr></thead><tbody>${inc.map((f) =>
        `<tr><td class="mono">${esc(f.name)}</td><td class="r">${fmtInt(f.files)}</td><td class="r">${fmtBytes(f.bytes)}</td><td>${ago(f.newest_change)}</td></tr>`).join("")}</tbody></table>
        ${JOBS.options && JOBS.options.incoming.copying ? `<p>${status("warning", "Files changed in the last two minutes")} <span class="muted">a copy may still be running</span></p>` : ""}
        <div class="form-row">${actionBtn("Check what's new", () => ACTIONS.ingestCheck("incoming"), { primary: true })}</div>
        <p class="muted" style="font-size:12.5px">A dry run first; files already in the archive are skipped.</p>`
        : `<div class="muted">The incoming folder is empty.</div>`}
    </div></div>
    <div class="card"><div class="card-head"><h2>Stack queue</h2><span class="muted" style="font-size:12.5px">${S.data.stack_queue.length} nights queued for astro-stack</span></div><div class="card-body">
      ${S.data.stack_queue.length ? `<div class="form-row">${actionBtn("Preview", () => ACTIONS.stack("", true))}${actionBtn("Stack queued nights", () => ACTIONS.stack("", false), { primary: true })}</div>
        <table><tbody>${S.data.stack_queue.map((q) => `<tr><td><a href="#/target/${encodeURIComponent(q.target)}">${esc(q.target)}</a></td><td class="mono">${esc(q.session)}</td></tr>`).join("")}</tbody></table>` : `<div class="muted">Nothing queued.</div>`}
    </div></div>
  </div>
  <div class="card"><div class="card-head"><h2>Recent backup runs</h2></div><div class="card-body"><div class="table-wrap"><table>
    <thead><tr><th>Started</th><th>Destination</th><th>Mode</th><th>Result</th><th>Log</th></tr></thead><tbody>${
    b.runs.slice(0, 25).map((r) => `<tr><td class="nowrap">${fmtTs(r.start)}</td><td>${esc(destName(r.dest))}</td><td>${esc(r.mode || "")}</td>
      <td>${r.status === "ok" ? status("good", r.verified ? r.verified.replace(/^Verified: /, "") : "Complete") : r.status === "running" ? status("neutral", "Running") :
        r.status === "warning" ? status("warning", "Complete, not verified") : status("critical", "Did not finish")}</td>
      <td><a href="${fileURL(r.log)}" target="_blank" class="mono">${esc(r.log.split("/").pop())}</a></td></tr>`).join("")}</tbody></table></div></div></div>`;
}

/* ---------- overlays ---------- */
function closeOverlay(fromRoute) {
  const o = $(".overlay"); if (!o) return;
  o.remove(); document.body.style.overflow = "";
  const r = route();
  if (!fromRoute && r.sub) location.hash = targetHash(r.arg);     // leave the compare URL
}
function overlay(html) {
  closeOverlay();
  const o = document.createElement("div");
  o.className = "overlay"; o.setAttribute("role", "dialog"); o.setAttribute("aria-modal", "true");
  o.innerHTML = html;
  document.body.appendChild(o); document.body.style.overflow = "hidden";
  return o;
}
function loadInto(stage, src) {
  const img = $("img", stage);
  let ld = $(".loading", stage);
  if (!ld) { ld = document.createElement("div"); ld.className = "loading"; stage.appendChild(ld); }
  ld.textContent = "Loading… (large TIFF/FITS files take a few seconds the first time)";
  ld.hidden = false;
  img.onload = () => { ld.hidden = true; };
  img.onerror = () => { ld.textContent = "Could not make a preview of this file"; };
  img.src = src;
}
function nightsTableHTML(p) {
  if (!p.nights.length) return `<div>Nights not recorded${p.kind === "final" ? " (no matching processing run)" : ""}.</div>`;
  return `<table><tbody>${p.nights.map((n) => `<tr><td>${n.site != null ? siteDot(n.site) : ""}</td><td class="mono">${esc(n.session)}</td>
    <td class="r">${fmtInt(n.frames)}</td><td class="r">${n.seconds ? `${fmtH(n.seconds)} h` : ""}</td></tr>`).join("")}</tbody></table>`;
}

function openProduct(t, pid) {
  const p = t.products.find((x) => x.id === pid); if (!p || !p.images.length) return;
  let idx = Math.max(0, p.images.findIndex((i) => i.path === p.image));
  const o = overlay(`
    <div class="o-head"><h2>${esc(t.label)} · ${esc(productTitle(p))}</h2><span class="muted">${kindLabel[p.kind]} · ${fmtDate(p.date)}</span>
      <span class="spacer"></span><a class="o-btn" id="o-orig" target="_blank">Open original</a><button class="o-btn" id="o-close">Close (Esc)</button></div>
    <div class="o-body">
      <div class="o-main"><div class="stage"><img alt=""></div>
        ${p.images.length > 1 ? `<div class="strip">${p.images.map((im, i) => `<button data-i="${i}" title="${esc(im.name)}"><img loading="lazy" src="${imgURL(im.path, 160)}" alt=""><div class="fname">${esc(im.name)}</div></button>`).join("")}</div>` : ""}
      </div>
      <aside class="o-side">
        <h3>Integration</h3><div style="font-size:22px;color:#f0efec">${p.seconds ? `${fmtH(p.seconds)} h` : "unknown"}</div>
        <div>${p.frames ? `${fmtInt(p.frames)} frames stacked` : ""}${p.selected && p.frames && p.selected !== p.frames ? ` of ${fmtInt(p.selected)} selected` : ""}</div>
        <h3>Nights</h3>${nightsTableHTML(p)}
        ${p.settings ? `<h3>Settings</h3><div class="mono">${esc(p.settings)}</div>` : ""}
        <h3>File</h3><div class="mono" id="o-file" style="word-break:break-all"></div>
        <h3>Folder</h3><div class="mono" style="word-break:break-all">${esc(S.data.archive)}/${esc(p.images[0].path.split("/").slice(0, -1).join("/"))}</div>
        ${p.readme ? `<h3>README</h3><a href="${fileURL(p.readme)}" target="_blank">README.txt</a>` : ""}
        ${BACKUP_COPY ? "" : `<h3>Backup</h3>${p.backed_up ? status("good", "In the last backup") : status("warning", "Not yet backed up")}`}
      </aside></div>`);
  const show = (i) => {
    idx = (i + p.images.length) % p.images.length;
    const im = p.images[idx];
    loadInto($(".stage", o), imgURL(im.path, 2200));
    $("#o-file", o).textContent = `${im.name} · ${fmtBytes(im.bytes)}${im.kind === "fits" ? " · linear, auto-stretched for display" : ""}`;
    const orig = $("#o-orig", o);
    if (im.kind === "web") { orig.href = fileURL(im.path); orig.hidden = false; } else { orig.href = imgURL(im.path, 4096); }
    $$(".strip button", o).forEach((b) => b.setAttribute("aria-current", String(+b.dataset.i === idx)));
  };
  $("#o-close", o).onclick = closeOverlay;
  $$(".strip button", o).forEach((b) => b.addEventListener("click", () => show(+b.dataset.i)));
  o.keyHandler = (e) => { if (e.key === "ArrowRight") show(idx + 1); if (e.key === "ArrowLeft") show(idx - 1); };
  show(idx);
}

function openCompare(t) {
  const ps = S.compare.map((id) => t.products.find((p) => p.id === id)).filter(Boolean).slice(0, 4);
  if (ps.length < 2) return;
  ps.sort((a, b) => (a.seconds || 0) - (b.seconds || 0) || (a.date || "").localeCompare(b.date || ""));
  const chosen = ps.map((p) => p.image);
  let mode = "side";
  const o = overlay(`<div class="o-head"><h2>Compare · ${esc(t.label)}</h2><span class="muted">sorted by integration time</span><span class="spacer"></span>
      <button class="o-btn" data-mode="side" aria-pressed="true">Side by side</button>
      ${ps.length === 2 ? `<button class="o-btn" data-mode="swipe" aria-pressed="false">Swipe</button>` : ""}
      <button class="o-btn" id="o-close">Close (Esc)</button></div><div id="cmp-area" style="flex:1;min-height:0;display:flex;flex-direction:column"></div>`);
  const cap = (p) => `<b>${esc(productTitle(p))}</b><span>${fmtDate(p.date)}</span><span>${p.seconds ? `${fmtH(p.seconds)} h` : "integration unknown"}</span>
    ${p.nights.length ? `<span>${p.nights.length} night${p.nights.length > 1 ? "s" : ""}</span>` : ""}${(p.sites || []).map(siteDot).join("")}`;
  const draw = () => {
    const area = $("#cmp-area", o);
    $$("[data-mode]", o).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
    if (mode === "side") {
      const cols = ps.length === 2 ? 2 : 2; const rows = ps.length > 2 ? 2 : 1;
      area.innerHTML = `<div class="cmp-grid" style="grid-template-columns:repeat(${cols},1fr);grid-template-rows:repeat(${rows},1fr)">${ps.map((p, i) => `
        <div class="cmp-pane"><div class="stage"><img alt=""></div><div class="cap">${cap(p)}
          ${p.images.length > 1 ? `<select data-pane="${i}" aria-label="Image">${p.images.map((im) => `<option value="${esc(im.path)}" ${im.path === chosen[i] ? "selected" : ""}>${esc(im.name)}</option>`).join("")}</select>` : ""}</div></div>`).join("")}</div>`;
      $$(".cmp-pane", area).forEach((pane, i) => loadInto($(".stage", pane), imgURL(chosen[i], 1600)));
      $$("select[data-pane]", area).forEach((s) => s.addEventListener("change", () => { chosen[+s.dataset.pane] = s.value; loadInto($$(".cmp-pane .stage", area)[+s.dataset.pane], imgURL(s.value, 1600)); }));
    } else {
      area.innerHTML = `<div class="swipe"><img class="under" src="${imgURL(chosen[0], 2000)}" alt=""><img class="over" src="${imgURL(chosen[1], 2000)}" alt="">
        <div class="handle" role="slider" aria-label="Divider" aria-valuemin="0" aria-valuemax="100" aria-valuenow="50" tabindex="0"></div>
        <div class="lbl l">${esc(productTitle(ps[0]))} · ${ps[0].seconds ? fmtH(ps[0].seconds) + " h" : "?"}</div>
        <div class="lbl r">${esc(productTitle(ps[1]))} · ${ps[1].seconds ? fmtH(ps[1].seconds) + " h" : "?"}</div></div>
        <div class="muted" style="padding:0 18px 12px;font-size:12.5px">Drag the divider. The two images line up only if they share the same framing and crop.</div>`;
      const sw = $(".swipe", area), over = $(".over", sw), h = $(".handle", sw);
      const set = (pct) => { pct = Math.max(0, Math.min(100, pct)); over.style.clipPath = `inset(0 0 0 ${pct}%)`; h.style.left = `${pct}%`; h.setAttribute("aria-valuenow", Math.round(pct)); };
      let drag = false;
      const move = (e) => { if (!drag) return; const r = sw.getBoundingClientRect(); set((e.clientX - r.left) / r.width * 100); };
      sw.addEventListener("pointerdown", (e) => { drag = true; sw.setPointerCapture(e.pointerId); move(e); });
      sw.addEventListener("pointermove", move);
      sw.addEventListener("pointerup", () => { drag = false; });
      h.addEventListener("keydown", (e) => { const v = +h.getAttribute("aria-valuenow"); if (e.key === "ArrowLeft") set(v - 5); if (e.key === "ArrowRight") set(v + 5); });
    }
  };
  $$("[data-mode]", o).forEach((b) => b.addEventListener("click", () => { mode = b.dataset.mode; draw(); }));
  $("#o-close", o).onclick = closeOverlay;
  draw();
}

document.addEventListener("keydown", (e) => {
  const o = $(".overlay"); if (!o) return;
  if (e.key === "Escape") closeOverlay(); else if (o.keyHandler) o.keyHandler(e);
});

/* ---------- page bindings ---------- */
function bindPage(r) {
  bindJobPage(r);
  if (r.name === "sky") bindSky();
  if (r.name === "explore") {                                    // explore.js: a target in the address is flown to once
    Explore.show($("#explore-slot"), r.arg, S.site === "all" ? null : S.site === "home" ? "" : S.site);
    if (r.arg) { history.replaceState(null, "", "#/explore"); lastPage = "explore/"; }
  } else Explore.leave();
  if (r.name === "stack") Stack.show($("#stack-slot"), r.arg); else Stack.leave();
  $$("[data-toggle-table]").forEach((b) => b.addEventListener("click", () => {
    const el = document.getElementById(b.dataset.toggleTable); el.hidden = !el.hidden;
    b.textContent = el.hidden ? "Show table" : "Hide table";
  }));
  $$("th.sortable").forEach((th) => th.addEventListener("click", () => {
    const id = th.closest("table").dataset.table, k = th.dataset.sort;
    const cur = S.sort[id] || { key: "night", dir: -1 };
    S.sort[id] = { key: k, dir: cur.key === k ? -cur.dir : (["night", "seconds", "frames", "bytes"].includes(k) ? -1 : 1) };
    render();
  }));
  $$("tr.clickable").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));

  if (r.name === "overview") {
    S.charts.push(drawNightsChart);
    const ts = $("#tsearch");
    if (ts) ts.addEventListener("input", () => { S.search = ts.value; $("#targets").innerHTML = targetCardsHTML(); });
    const so = $("#tsort");
    if (so) so.addEventListener("change", () => { S.targetSort = so.value; localStorage.setItem("astro.targetSort", so.value); $("#targets").innerHTML = targetCardsHTML(); });
  }
  if (r.name === "target") {
    const t = S.data.targets.find((x) => x.id === r.arg); if (!t) return;
    if (t.sessions.length) S.charts.push(() => {
      const el = $("#cum-chart"); if (!el) return;
      const sites = [...new Set(t.sessions.map((s) => s.site))].filter(inSite);
      const series = sites.map((tag) => {
        const by = {}; t.sessions.filter((s) => s.site === tag).forEach((s) => { by[s.night] = (by[s.night] || 0) + hours(s.seconds); });
        let c = 0; return { tag, points: Object.keys(by).sort().map((d) => [d, (c += by[d])]) };
      });
      const nights = t.sessions.filter((s) => inSite(s.site)).map((s) => s.night).sort();
      if (!nights.length) { el.innerHTML = `<div class="empty">No sessions at this site</div>`; return; }
      cumulativeChart(el, series, [nights[0], nights[nights.length - 1]]);
    });
    const rebindProducts = () => { $("#products").innerHTML = productCardsHTML(t); bindProducts(t); };
    $$("[data-pf]").forEach((b) => b.addEventListener("click", () => {
      S.productFilter = b.dataset.pf; $$("[data-pf]").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); rebindProducts();
    }));
    $("#psort").addEventListener("change", (e) => { S.productSort = e.target.value; rebindProducts(); });
    bindProducts(t);
  }
}

function bindProducts(t) {
  $$("[data-open]").forEach((el) => {
    el.addEventListener("click", (e) => { if (e.target.closest("label.cmp")) return; openProduct(t, el.dataset.open); });
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") openProduct(t, el.dataset.open); });
  });
  $$("[data-cmp]").forEach((cb) => cb.addEventListener("change", () => {
    const id = cb.dataset.cmp;
    S.compare = cb.checked ? [...new Set([...S.compare, id])] : S.compare.filter((x) => x !== id);
    cb.closest(".pcard").classList.toggle("selected", cb.checked);
    renderCompareBar(); bindCompareBar(t);
  }));
  renderCompareBar(); bindCompareBar(t);
}
function bindCompareBar(t) {
  const go = $("#cmp-go"), cl = $("#cmp-clear");
  if (go) go.onclick = () => { location.hash = compareHash(t.id, S.compare.slice(0, 4)); };
  if (cl) cl.onclick = () => { S.compare = []; $("#products").innerHTML = productCardsHTML(t); bindProducts(t); };
}

/* ---------- start ---------- */
let resizeTimer;
window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => S.charts.forEach((f) => f()), 120); });
setInterval(tickScanned, 15000);
// Re-read the archive every 2 minutes while the tab is visible, so a finished ingest or backup shows up on its own.
setInterval(() => { if (document.visibilityState === "visible" && !$(".overlay")) load(false, true); }, 120000);
load(false);
loadJobs().then(() => loadOptions());
