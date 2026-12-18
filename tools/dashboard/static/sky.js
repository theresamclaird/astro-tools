"use strict";
/* Sky page: Moon, dark windows and target visibility per site. Loaded before app.js; uses its helpers at call time. */

const SKY = { data: null, date: null, loading: false, error: null,
  picked: JSON.parse(localStorage.getItem("astro.skyTargets") || "null") };
const TARGET_SLOTS = [3, 4, 5, 6, 7];      // categorical slots after the two site colours, in validated order

/* Planner settings live in this browser: plan (priority order), type overrides, LP factor, threshold, site SQM. */
const PLANNER = Object.assign({ plan: null, types: {}, lp: null, threshold: null, sqm: {} },
  JSON.parse(localStorage.getItem("astro.planner") || "{}"));
const savePlanner = () => localStorage.setItem("astro.planner", JSON.stringify(PLANNER));
function recentTargets(n) {
  if (!S.data) return [];
  const since = isoDay(addDays(new Date(), -60)), recent = {};
  for (const t of S.data.targets) for (const x of t.sessions) if (x.night >= since) recent[t.id] = (recent[t.id] || 0) + x.seconds;
  return Object.keys(recent).sort((a, b) => recent[b] - recent[a]).slice(0, n);
}
const planIds = () => PLANNER.plan || recentTargets(6);
function skyQuery(date) {
  const q = new URLSearchParams();
  if (date) q.set("date", date);
  q.set("plan", planIds().join(","));
  const types = Object.entries(PLANNER.types).map(([k, v]) => `${k}:${v}`).join(",");
  if (types) q.set("types", types);
  if (PLANNER.lp != null) q.set("lp", PLANNER.lp);
  if (PLANNER.threshold != null) q.set("threshold", PLANNER.threshold);
  for (const [k, v] of Object.entries(PLANNER.sqm)) if (v) q.set(`sqm.${k}`, v);
  return q.toString();
}

async function loadSky(date) {
  if (SKY.loading) return;
  SKY.loading = true;
  try {
    const r = await fetch("/api/sky?" + skyQuery(date), { cache: "no-store" });
    if (!r.ok) throw new Error(`${r.status}`);
    SKY.data = await r.json();
    SKY.date = date || null;
    SKY.error = null;
  } catch (e) {
    SKY.error = `Could not compute the sky: ${e.message}`;
  } finally {
    SKY.loading = false;
  }
  if (typeof render === "function") render();
}

/* ---------- time helpers (ISO strings are already in each site's local time) ---------- */
const hm = (iso) => {
  if (!iso) return "–";
  let h = +iso.slice(11, 13); const m = iso.slice(14, 16);
  const ap = h >= 12 ? "PM" : "AM"; h = h % 12 || 12;
  return `${h}:${m} ${ap}`;
};
const minsFromNoon = (iso, nightDate) => {     // position within the night: 0 = local noon of the evening date
  const day = iso.slice(0, 10);
  return (+iso.slice(11, 13)) * 60 + (+iso.slice(14, 16)) + (day > nightDate ? 1440 : 0) - 720;
};
const hourLabel = (m) => { let h = Math.floor(((m + 720) % 1440) / 60); const ap = h >= 12 ? "PM" : "AM"; h = h % 12 || 12; return `${h} ${ap}`; };
const tzShort = (tz) => ({ "America/Los_Angeles": "Pacific", "America/Chicago": "Central", "America/Denver": "Mountain",
  "America/New_York": "Eastern", "America/Phoenix": "Arizona" }[tz] || tz);
const visibleSkySites = () => SKY.data.sites.filter((s) => inSite(s.tag));
const skyTarget = (id) => SKY.data.targets.find((t) => t.id === id) || { id, label: id, common: "" };
function pickedTargets() {
  const ids = SKY.data.targets.map((t) => t.id);
  if (SKY.picked) return SKY.picked.filter((id) => ids.includes(id)).slice(0, TARGET_SLOTS.length);
  // Default: the targets with the most hours in the last 60 days, most first
  const since = isoDay(addDays(new Date(), -60));
  const recent = {};
  for (const t of S.data.targets) for (const s of t.sessions) if (s.night >= since) recent[t.id] = (recent[t.id] || 0) + s.seconds;
  return ids.filter((id) => recent[id]).sort((a, b) => recent[b] - recent[a]).slice(0, 3);
}
const targetColor = (id) => { const i = pickedTargets().indexOf(id); return i >= 0 ? `var(--series-${TARGET_SLOTS[i]})` : "var(--axis-muted)"; };

/* A small Moon drawing: lit fraction and side. */
function moonIcon(frac, waxing, size = 34) {
  const r = size / 2 - 1, c = size / 2;
  const k = 2 * frac - 1;                          // -1 new .. 1 full: the terminator ellipse's x-radius
  const rx = Math.abs(k) * r;
  const lit = waxing ? 1 : 0;                      // waxing: the right side is lit
  const d = `M ${c} ${c - r} A ${r} ${r} 0 0 ${lit} ${c} ${c + r} A ${rx} ${r} 0 0 ${k > 0 ? lit : 1 - lit} ${c} ${c - r} Z`;
  return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" role="img" aria-label="Moon ${Math.round(frac * 100)}% lit">
    <circle cx="${c}" cy="${c}" r="${r}" fill="var(--surface-2)" stroke="var(--baseline)"/>
    ${frac > 0.01 ? `<path d="${d}" fill="#e9e6d8"/>` : ""}</svg>`;
}

/* ---------- page ---------- */
function renderSky() {
  if (!SKY.data) {
    if (!SKY.loading) loadSky();
    return `<div class="page-head"><div><h1>Sky</h1></div></div>${SKY.error ? `<div class="error-banner">${esc(SKY.error)}</div>` : `<div class="empty">Working out the next nights…</div>`}`;
  }
  const sites = visibleSkySites();
  if (!sites.length) return `<div class="empty">No site coordinates in _tools/sites.tsv.</div>`;
  loadWeather();
  const sel = SKY.date || sites[0].tonight;
  const phases = SKY.data.phases.slice(0, 4).map((p) => `<span class="nowrap">${esc(p.name)} ${new Date(p.time).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</span>`).join(" · ");
  return `
  <div class="page-head"><div><h1>Sky</h1>
    <div class="sub">Dark means the Sun below ${Math.abs(SKY.data.dark_sun)}° and the Moon below the horizon. Times are local to each site. ${phases}</div></div></div>
  <div class="tiles sky-tonight">${sites.map(tonightCard).join("")}</div>
  ${sites.map(wxCardHTML).join("")}
  ${sites.map(planCardHTML).join("")}
  ${sites.map((s) => `<div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Next ${s.nights.length} nights · ${esc(s.name)}</h2>
      <span class="spacer"></span><div class="legend">
        <span class="key"><span class="swatch" style="background:${siteColor(s.tag)}"></span>Dark, no Moon</span>
        <span class="key"><span class="swatch" style="background:var(--night-moon)"></span>Dark, Moon up</span>
        <span class="key"><span class="swatch" style="background:var(--night-twilight)"></span>Twilight</span></div>
      <button class="link-btn" data-toggle-table="nights-tbl-${esc(siteKey(s.tag))}">Show table</button></div>
    <div class="card-body"><div class="chart" id="nights-${esc(siteKey(s.tag))}" data-site="${esc(s.tag)}"></div>
      <div id="nights-tbl-${esc(siteKey(s.tag))}" hidden>${skyNightsTableHTML(s)}</div></div></div>`).join("")}
  <div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Targets · night of ${fmtDay(sel)}</h2>
      <span class="muted" style="font-size:12.5px">best first, by equivalent dark hours above ${SKY.data.good_alt}° · tick up to ${TARGET_SLOTS.length} to chart · click a type to switch it</span>
      <span class="spacer"></span>${sel !== sites[0].tonight ? `<button class="btn small" id="sky-tonight">Back to tonight</button>` : ""}</div>
    <div class="card-body">${targetsTableHTML(sites, sel)}</div></div>
  <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(520px,1fr))">${sites.map((s) => `
    <div class="card"><div class="card-head"><h2>Altitude · ${esc(s.name)} · ${fmtDay(s.curves_date)}</h2><span class="spacer"></span>
      ${legendKeys(pickedTargets().map((id) => ({ label: skyTarget(id).label, color: targetColor(id) })).concat([{ label: "Moon", color: "var(--axis-muted)", line: true }]))}</div>
      <div class="card-body"><div class="chart" id="alt-${esc(siteKey(s.tag))}" data-site="${esc(s.tag)}"></div></div></div>`).join("")}</div>
  ${plannerSettingsHTML(sites)}`;
}

/* ---------- planner ---------- */
const typeBadge = (t) => `<span class="type-badge ${t === "lp" ? "lp" : "bb"}">${t === "lp" ? "LP" : "Broadband"}</span>`;
const planPart = (x) => x ? `<b>${esc(skyTarget(x.id).label)}</b> ${typeBadge(x.type)}<div class="muted nowrap" style="font-size:12px">${hm(x.start)} – ${hm(x.end)} · ${x.eq_hours.toFixed(1)} eq h</div>` : `<span class="muted">–</span>`;

const planSteps = (p) => (p && p.steps) || [];
const planStepsHTML = (p) => { const st = planSteps(p);
  return st.length ? `<div class="plan-steps">${st.map((x, k) => `${k ? `<span class="plan-arrow" aria-hidden="true">→</span>` : ""}<div class="plan-step">${planPart(x)}</div>`).join("")}</div>` : `<span class="muted">–</span>`; };

function planCardHTML(s) {
  const nights = s.nights.filter((n) => n.plan);
  if (!nights.length) return "";
  const sel = SKY.date || s.tonight;
  return `<div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Suggested plan · ${esc(s.name)}</h2>
      <span class="muted" style="font-size:12.5px">up to three targets a night, in time order: broadband in dark sky (${Math.round(SKY.data.planner.threshold * 100)}%+ of its moonless value), LP while the Moon is up, your ranking breaking ties</span>
      <span class="spacer"></span>${nights.length > 10 ? `<button class="link-btn" data-planmore="${esc(siteKey(s.tag))}">Show all nights</button>` : ""}</div>
    <div class="card-body"><div class="table-wrap"><table class="plan-table"><thead><tr><th>Night</th><th>Moon</th><th title="Forecast cloud cover over astronomical dark (next week or so)">Clouds</th><th>Plan</th><th>Why</th></tr></thead><tbody>${
      nights.map((n, i) => `<tr class="${i >= 10 ? `plan-more-${esc(siteKey(s.tag))}` : ""} ${n.date === sel ? "sel" : ""}" ${i >= 10 ? "hidden" : ""}>
          <td class="nowrap"><button class="link-btn" data-skynight="${n.date}">${fmtDay(n.date)}</button></td>
          <td class="nowrap">${moonIcon(n.moon.illumination, n.moon.waxing, 16)} ${Math.round(n.moon.illumination * 100)}%</td>
          <td>${wxPlanCell(s, n)}</td>
          <td>${planStepsHTML(n.plan)}</td>
          <td class="secondary" style="font-size:12.5px">${esc(n.plan.why)}</td></tr>`).join("")}</tbody></table></div></div></div>`;
}

function plannerSettingsHTML(sites) {
  const P = SKY.data.planner, plan = planIds();
  const others = SKY.data.targets.filter((t) => !plan.includes(t.id));
  return `<div class="card" style="margin-top:16px"><div class="card-head"><h2>Planner settings</h2>
      <span class="muted" style="font-size:12.5px">kept in this browser</span><span class="spacer"></span>
      <button class="btn small" id="pl-reset">Reset to defaults</button></div>
    <div class="card-body planner-settings">
      <div><h3>Your targets, in priority order</h3>
        <ol class="plan-list">${plan.map((id, i) => { const t = skyTarget(id); return `<li>
          <span class="rank">${i + 1}</span><b>${esc(t.label)}</b> <span class="muted">${esc(t.common)}</span>
          <button class="type-badge ${t.type === "lp" ? "lp" : "bb"}" data-pltype="${esc(id)}" title="Click to switch. From your sessions: ${t.inferred === "lp" ? "LP" : "broadband"}">${t.type === "lp" ? "LP" : "Broadband"}${PLANNER.types[id] ? " *" : ""}</button>
          <span class="spacer"></span>
          <button class="icon-btn" data-plmove="${esc(id)}:-1" ${i === 0 ? "disabled" : ""} aria-label="Move ${esc(t.label)} up">↑</button>
          <button class="icon-btn" data-plmove="${esc(id)}:1" ${i === plan.length - 1 ? "disabled" : ""} aria-label="Move ${esc(t.label)} down">↓</button>
          <button class="icon-btn" data-plremove="${esc(id)}" aria-label="Remove ${esc(t.label)}">✕</button></li>`; }).join("")}</ol>
        <div class="form-row"><select id="pl-add" aria-label="Add a target"><option value="">Add a target…</option>${others.map((t) =>
          `<option value="${esc(t.id)}">${esc(t.label)} ${esc(t.common)}</option>`).join("")}</select></div>
        <p class="muted small-print">Type: Broadband (galaxies, star clusters; IR-cut) is hurt by moonlight; LP (emission nebulae through the dual-band filter) much less. Taken from the filters you used, * where you changed it.</p></div>
      <div><h3>Model</h3>
        <label class="field">Broadband leads at <input type="number" id="pl-thr" min="50" max="100" step="5" value="${Math.round(P.threshold * 100)}"> % of its moonless value</label>
        <label class="field">LP filter lets through <input type="number" id="pl-lp" min="0" max="100" step="1" value="${Math.round(P.lp * 100)}"> % of the moonlight (relative to the dark sky)</label>
        <h3 style="margin-top:14px">Site darkness (SQM, mag/arcsec²)</h3>
        ${sites.map((s) => `<label class="field">${siteDot(s.tag)} ${esc(s.name)} <input type="number" data-plsqm="${esc(s.tag || "home")}" min="15" max="22.5" step="0.1" value="${s.sqm}">
          <span class="muted">${s.sqm_file ? `site file: ${s.sqm_file}` : "not in site-names.tsv"}</span></label>`).join("")}
        <p class="muted small-print">22 is a pristine dark site, 21 rural, 19–20 suburban, 18 or less city. A darker site makes the Moon matter more.</p>
        <h3 style="margin-top:14px">How it works</h3>
        <p class="muted small-print">Moonlit sky brightness follows Krisciunas &amp; Schaefer (1991): Moon phase, its altitude, its distance from the target and the target's altitude. Each 5 minutes a target spends above ${SKY.data.good_alt}° in astronomical dark counts as dark-sky / (dark-sky + moonlight) of 5 dark minutes: equivalent dark hours, where an hour under a sky twice as bright is worth half an hour.</p></div>
    </div></div>`;
}

function legendKeys(items) {
  return `<div class="legend">${items.map((i) => `<span class="key"><span class="${i.line ? "line-key" : "swatch"}" style="background:${i.color}"></span>${esc(i.label)}</span>`).join("")}</div>`;
}

function tonightCard(s) {
  const n = s.nights[0], m = n.moon;
  const win = n.windows.map(([a, b]) => `${hm(a)} – ${hm(b)}`).join(", ") || "none";
  const ev = m.events.map((e) => `${e.event === "rise" ? "rises" : "sets"} ${hm(e.time)}`).join(", ");
  return `<div class="card tile" style="grid-column:span 2">
    <div style="display:flex;gap:12px;align-items:center">${moonIcon(m.illumination, m.waxing, 40)}
      <div><div class="label">Tonight · ${esc(s.name)} <span class="muted">(${tzShort(s.tz)})</span></div>
        <div style="font-size:15px;font-weight:600">${esc(m.phase)}, ${Math.round(m.illumination * 100)}% lit</div></div>
      <div style="margin-left:auto;text-align:right"><div class="label">Dark, no Moon</div>
        <div class="value" style="font-size:24px">${n.moonless_hours.toFixed(1)}<small>h</small></div></div></div>
    <dl class="kv" style="margin-top:10px">
      <dt>Dark, no Moon</dt><dd>${win}</dd>
      <dt>Astronomical dark</dt><dd>${hm(n.dusk)} – ${hm(n.dawn)} <span class="muted">(${n.dark_hours.toFixed(1)} h)</span></dd>
      <dt>Sun</dt><dd>sets ${hm(n.sunset)}, rises ${hm(n.sunrise)}</dd>
      <dt>Moon</dt><dd>${ev || "–"}</dd>
      <dt>Weather</dt><dd>${wxTonightHTML(s)}</dd>
      ${planSteps(n.plan).length ? `<dt>Suggested</dt><dd>${planSteps(n.plan).map((x, k) => `<div${k ? ' style="margin-top:4px"' : ""}>${k ? "then " : ""}${planPart(x)}</div>`).join("")}</dd>` : ""}</dl></div>`;
}

function skyNightsTableHTML(s) {
  return `<div class="table-wrap"><table><thead><tr><th>Night</th><th>Moon</th><th>Dark, no Moon</th><th class="r">Hours</th><th>Dark</th></tr></thead><tbody>${
    s.nights.map((n) => `<tr><td class="nowrap">${fmtDay(n.date)}</td><td class="nowrap">${Math.round(n.moon.illumination * 100)}% ${esc(n.moon.phase.toLowerCase())}</td>
      <td>${n.windows.map(([a, b]) => `${hm(a)} – ${hm(b)}`).join(", ") || "–"}</td><td class="r">${n.moonless_hours.toFixed(1)}</td>
      <td class="nowrap">${hm(n.dusk)} – ${hm(n.dawn)}</td></tr>`).join("")}</tbody></table></div>`;
}

function targetsTableHTML(sites, sel) {
  const per = sites.map((s) => {
    const n = s.nights.find((x) => x.date === sel) || s.nights[0];
    return { s, n, by: Object.fromEntries(n.targets.map((t) => [t.id, t])) };
  });
  const picked = pickedTargets();
  const rows = SKY.data.targets.slice().sort((a, b) =>
    Math.max(...per.map((p) => p.by[b.id].eq)) - Math.max(...per.map((p) => p.by[a.id].eq)));
  const maxH = Math.max(0.1, ...per.map((p) => p.n.dark_hours));
  return `<div class="table-wrap"><table class="sky-targets"><thead><tr><th>Chart</th><th>Target</th><th>Type</th>${per.map((p) =>
    `<th class="r" colspan="1">${siteDot(p.s.tag)} Meridian</th><th class="r">Peak</th><th title="Equivalent dark hours: moonlit time counted at its worth">Equiv. dark h</th><th class="r">Moon</th>`).join("")}</tr></thead><tbody>${
    rows.map((t) => `<tr><td><input type="checkbox" data-skypick="${esc(t.id)}" ${picked.includes(t.id) ? "checked" : ""}
        ${!picked.includes(t.id) && picked.length >= TARGET_SLOTS.length ? "disabled" : ""} aria-label="Chart ${esc(t.label)}">
        ${picked.includes(t.id) ? `<span class="swatch" style="display:inline-block;width:10px;height:10px;border-radius:3px;background:${targetColor(t.id)};vertical-align:middle;margin-left:4px"></span>` : ""}</td>
      <td class="nowrap"><a href="#/target/${encodeURIComponent(t.id)}"><b>${esc(t.label)}</b></a> <span class="muted">${esc(t.common)}</span></td>
      <td><button class="type-badge ${t.type === "lp" ? "lp" : "bb"}" data-pltype="${esc(t.id)}" title="Click to switch">${t.type === "lp" ? "LP" : "Broadband"}</button></td>
      ${per.map((p) => { const x = p.by[t.id]; const h = x.eq;
        return `<td class="r nowrap">${x.transit ? hm(x.transit) : "<span class='muted'>day</span>"}</td>
        <td class="r">${x.transit_alt.toFixed(0)}°</td>
        <td style="min-width:130px" title="${x.hours_dark.toFixed(1)} h above ${SKY.data.good_alt}° in the dark, ${x.hours_moonless.toFixed(1)} h of it with no Moon; ${Math.round(x.quality * 100)}% of its moonless value"><div style="display:flex;align-items:center;gap:6px"><span class="num" style="width:30px;text-align:right">${h.toFixed(1)}</span>
          <div class="segbar" style="flex:1"><span style="width:${(h / maxH * 100).toFixed(1)}%;background:${siteColor(p.s.tag)}"></span></div></div></td>
        <td class="r nowrap ${x.moon_sep < 30 && p.n.moon.illumination > 0.5 ? "" : "muted"}">${x.moon_sep.toFixed(0)}°</td>`; }).join("")}</tr>`).join("")}</tbody></table></div>
    <p class="muted" style="font-size:12.5px;margin-bottom:0">Equiv. dark h: time above ${SKY.data.good_alt}° in astronomical dark, each moment weighted by how much the Moon brightens the sky behind the target (through the LP filter for LP targets): an hour under a sky twice as bright counts as half. Meridian: when the target is highest (local time); Peak: its altitude then. Moon: distance from the Moon at midnight${per.some((p) => p.n.moon.illumination > 0.5) ? "; under 30° from a bright Moon is shown darker" : ""}.</p>`;
}

/* ---------- charts ---------- */
function drawSkyNights(el) {
  const s = SKY.data.sites.find((x) => x.tag === el.dataset.site); if (!s) return;
  const W = Math.max(320, el.clientWidth), H = 230, m = { l: 46, r: 8, t: 22, b: 24 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const ns = s.nights;
  const lo = Math.min(...ns.map((n) => minsFromNoon(n.sunset, n.date))) - 30;
  const hi = Math.max(...ns.map((n) => minsFromNoon(n.sunrise, n.date))) + 30;
  const y = (min) => m.t + ((min - lo) / (hi - lo)) * ih;
  const band = iw / ns.length, bw = Math.max(3, Math.min(24, band - 2));
  const sel = SKY.date || s.tonight;
  let svg = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Dark hours, next ${ns.length} nights at ${esc(s.name)}">`;
  for (let t = Math.ceil(lo / 120) * 120; t <= hi; t += 120) {
    svg += `<line class="grid-line" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/><text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${hourLabel(t)}</text>`;
  }
  // New and full Moon: label the night the moment falls in (noon to noon, local), once each.
  const phaseNight = {};
  for (const p of SKY.data.phases) {
    if (p.name !== "New Moon" && p.name !== "Full Moon") continue;
    const local = new Date(new Date(p.time).toLocaleString("en-US", { timeZone: s.tz }));
    phaseNight[isoDay(local.getHours() < 12 ? addDays(local, -1) : local)] = p.name;
  }
  const every = Math.max(1, Math.ceil(ns.length / Math.floor(iw / 64)));
  ns.forEach((n, i) => {
    const x = m.l + band * i + (band - bw) / 2;
    const seg = (a, b, fill, r) => { const y0 = y(minsFromNoon(a, n.date)), y1 = y(minsFromNoon(b, n.date)); const h = Math.max(0, y1 - y0);
      return h ? `<rect x="${x}" y="${y0}" width="${bw}" height="${h}" rx="${r ? 3 : 0}" fill="${fill}"/>` : ""; };
    if (n.sunset && n.sunrise) svg += seg(n.sunset, n.sunrise, "var(--night-twilight)", true);
    for (const [a, b] of n.dark) svg += seg(a, b, "var(--night-moon)");
    for (const [a, b] of n.windows) svg += seg(a, b, siteColor(s.tag));
    if (n.date === sel) svg += `<rect x="${m.l + band * i}" y="${m.t - 4}" width="${band}" height="${ih + 8}" fill="none" stroke="var(--text-primary)" stroke-width="1.5" rx="4"/>`;
    const ph = phaseNight[n.date];
    if (ph) svg += `<text x="${m.l + band * i + band / 2}" y="${m.t - 8}" text-anchor="middle" style="fill:var(--text-secondary)">${ph === "New Moon" ? "● new" : "○ full"}</text>`;
    if (i % every === 0) svg += `<text x="${m.l + band * i + band / 2}" y="${H - 6}" text-anchor="middle">${fmtDate(n.date, { month: "short", day: "numeric" })}</text>`;
    svg += `<rect class="hit" data-i="${i}" x="${m.l + band * i}" y="${m.t}" width="${band}" height="${ih}" style="cursor:pointer"/>`;
  });
  el.innerHTML = svg + "</svg>";
  $$(".hit", el).forEach((r) => {
    const n = ns[+r.dataset.i];
    r.addEventListener("mousemove", (e) => showTip(e, `<div class="t-title">${fmtDay(n.date)}</div>
      <div class="t-row">${moonIcon(n.moon.illumination, n.moon.waxing, 16)} ${esc(n.moon.phase)}, ${Math.round(n.moon.illumination * 100)}%</div>
      <div class="t-row"><span class="swatch" style="width:9px;height:9px;border-radius:2px;background:${siteColor(s.tag)}"></span>Dark, no Moon<span class="v">${n.moonless_hours.toFixed(1)} h</span></div>
      ${wxTipRow(s, n)}
      <div class="t-foot">${n.windows.map(([a, b]) => `${hm(a)} – ${hm(b)}`).join(", ") || "Moon up all night"}<br>Click to plan this night</div>`));
    r.addEventListener("mouseleave", hideTip);
    r.addEventListener("click", () => { hideTip(); loadSky(n.date); });
  });
}

function drawAltChart(el) {
  const s = SKY.data.sites.find((x) => x.tag === el.dataset.site); if (!s) return;
  const c = s.curves, nd = s.curves_date;
  const n = s.nights.find((x) => x.date === nd) || s.nights[0];
  const W = Math.max(320, el.clientWidth), H = 240, m = { l: 34, r: 56, t: 10, b: 24 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const xs = c.times.map((t) => minsFromNoon(t, nd));
  const lo = minsFromNoon(n.sunset, nd) - 45, hi = minsFromNoon(n.sunrise, nd) + 45;
  const x = (min) => m.l + ((min - lo) / (hi - lo)) * iw;
  const y = (alt) => m.t + ih - (Math.max(0, alt) / 90) * ih;
  let svg = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Altitude through the night at ${esc(s.name)}">`;
  // Background: twilight, dark with Moon, dark without Moon
  const band = (a, b, fill) => { const x0 = Math.max(m.l, x(minsFromNoon(a, nd))), x1 = Math.min(W - m.r, x(minsFromNoon(b, nd)));
    return x1 > x0 ? `<rect x="${x0}" y="${m.t}" width="${x1 - x0}" height="${ih}" fill="${fill}"/>` : ""; };
  svg += band(n.sunset, n.sunrise, "var(--night-twilight)");
  for (const [a, b] of n.dark) svg += band(a, b, "var(--night-moon)");
  for (const [a, b] of n.windows) svg += band(a, b, siteColor(s.tag)).replace("<rect ", '<rect fill-opacity="0.16" ');
  for (let a = 0; a <= 90; a += 30) svg += `<line class="${a === 0 ? "axis-line" : "grid-line"}" x1="${m.l}" x2="${W - m.r}" y1="${y(a)}" y2="${y(a)}" ${a === SKY.data.good_alt ? 'style="stroke:var(--baseline)"' : ""}/><text x="${m.l - 6}" y="${y(a) + 4}" text-anchor="end">${a}°</text>`;
  for (let t = Math.ceil(lo / 120) * 120; t <= hi; t += 120) svg += `<text x="${x(t)}" y="${H - 6}" text-anchor="middle">${hourLabel(t)}</text>`;
  const path = (vals) => { let d = "", on = false;
    vals.forEach((v, i) => { const X = xs[i]; if (X < lo || X > hi) { on = false; return; } if (v < 0) { on = false; return; }
      d += `${on ? "L" : "M"}${x(X).toFixed(1)},${y(v).toFixed(1)}`; on = true; }); return d; };
  svg += `<path d="${path(c.moon)}" fill="none" stroke="var(--axis-muted)" stroke-width="1.5" stroke-linejoin="round"/>`;
  const picked = pickedTargets();
  for (const id of picked) {
    const vals = c.targets[id]; if (!vals) continue;
    svg += `<path d="${path(vals)}" fill="none" stroke="${targetColor(id)}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    // end label at the highest point
    let bi = 0; vals.forEach((v, i) => { if (xs[i] >= lo && xs[i] <= hi && v > vals[bi]) bi = i; });
    if (vals[bi] > 0) svg += `<circle cx="${x(xs[bi])}" cy="${y(vals[bi])}" r="4" fill="${targetColor(id)}" stroke="var(--surface-1)" stroke-width="2"/>`;
  }
  svg += `<line class="crosshair" id="alt-xh-${esc(siteKey(s.tag))}" x1="0" x2="0" y1="${m.t}" y2="${m.t + ih}" visibility="hidden"/>`;
  svg += `<rect class="hit" x="${m.l}" y="${m.t}" width="${iw}" height="${ih}" style="fill:transparent"/></svg>`;
  el.innerHTML = svg;
  const hit = $(".hit", el), xh = $("line.crosshair", el), svgEl = $("svg", el);
  hit.addEventListener("mousemove", (e) => {
    const r = svgEl.getBoundingClientRect(); const px = (e.clientX - r.left) * (W / r.width);
    const mins = lo + ((px - m.l) / iw) * (hi - lo);
    let i = 0; xs.forEach((v, k) => { if (Math.abs(v - mins) < Math.abs(xs[i] - mins)) i = k; });
    xh.setAttribute("x1", x(xs[i])); xh.setAttribute("x2", x(xs[i])); xh.setAttribute("visibility", "visible");
    const rows = picked.map((id) => `<div class="t-row"><span class="swatch" style="width:9px;height:9px;border-radius:2px;background:${targetColor(id)}"></span>${esc(skyTarget(id).label)}<span class="v">${c.targets[id][i] > 0 ? c.targets[id][i].toFixed(0) + "°" : "below"}</span></div>`).join("");
    const sun = c.sun[i];
    const sky_ = sun > -0.833 ? "Daylight" : sun > -18 ? "Twilight" : c.moon[i] > -0.583 ? "Dark, Moon up" : "Dark, no Moon";
    showTip(e, `<div class="t-title">${hm(c.times[i])} · ${sky_}</div>${rows}<div class="t-row"><span class="line-key" style="width:12px;height:2px;background:var(--axis-muted)"></span>Moon<span class="v">${c.moon[i] > 0 ? c.moon[i].toFixed(0) + "°" : "below"}</span></div>`);
  });
  hit.addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); hideTip(); });
}

function bindSky() {
  $$(".chart[id^='nights-']").forEach((el) => S.charts.push(() => drawSkyNights(el)));
  $$(".chart[id^='alt-']").forEach((el) => S.charts.push(() => drawAltChart(el)));
  bindWeather();
  $$("[data-skypick]").forEach((cb) => cb.addEventListener("change", () => {
    let cur = pickedTargets();
    cur = cb.checked ? [...cur, cb.dataset.skypick].slice(0, TARGET_SLOTS.length) : cur.filter((x) => x !== cb.dataset.skypick);
    SKY.picked = cur; localStorage.setItem("astro.skyTargets", JSON.stringify(cur));
    render();
  }));
  const back = $("#sky-tonight"); if (back) back.addEventListener("click", () => loadSky(null));
  const reload = () => { savePlanner(); loadSky(SKY.date); };
  $$("[data-skynight]").forEach((b) => b.addEventListener("click", () => loadSky(b.dataset.skynight)));
  $$("[data-pltype]").forEach((b) => b.addEventListener("click", () => {
    const id = b.dataset.pltype, t = skyTarget(id), next = t.type === "lp" ? "broadband" : "lp";
    if (next === t.inferred) delete PLANNER.types[id]; else PLANNER.types[id] = next;
    reload();
  }));
  $$("[data-plmove]").forEach((b) => b.addEventListener("click", () => {
    const [id, d] = b.dataset.plmove.split(":"); const p = planIds().slice(); const i = p.indexOf(id), j = i + +d;
    if (j < 0 || j >= p.length) return; [p[i], p[j]] = [p[j], p[i]]; PLANNER.plan = p; reload();
  }));
  $$("[data-plremove]").forEach((b) => b.addEventListener("click", () => { PLANNER.plan = planIds().filter((x) => x !== b.dataset.plremove); reload(); }));
  const add = $("#pl-add"); if (add) add.addEventListener("change", () => { if (add.value) { PLANNER.plan = [...planIds(), add.value]; reload(); } });
  const thr = $("#pl-thr"); if (thr) thr.addEventListener("change", () => { PLANNER.threshold = Math.min(1, Math.max(0.5, +thr.value / 100)); reload(); });
  const lp = $("#pl-lp"); if (lp) lp.addEventListener("change", () => { PLANNER.lp = Math.min(1, Math.max(0, +lp.value / 100)); reload(); });
  $$("[data-plsqm]").forEach((inp) => inp.addEventListener("change", () => { PLANNER.sqm[inp.dataset.plsqm] = +inp.value || null; reload(); }));
  const reset = $("#pl-reset"); if (reset) reset.addEventListener("click", () => {
    PLANNER.plan = null; PLANNER.types = {}; PLANNER.lp = null; PLANNER.threshold = null; PLANNER.sqm = {}; reload(); });
  $$("[data-planmore]").forEach((b) => b.addEventListener("click", () => {
    const rows = $$(`.plan-more-${CSS.escape(b.dataset.planmore)}`); const show = rows.length && rows[0].hidden;
    rows.forEach((r) => { r.hidden = !show; }); b.textContent = show ? "Show fewer" : "Show all nights"; }));
}

/* For the Overview: a compact tonight summary. */
function skyTileHTML() {
  if (!SKY.data) { if (!SKY.loading) loadSky(); return ""; }
  loadWeather();
  const sites = visibleSkySites(); if (!sites.length) return "";
  const m = sites[0].nights[0].moon;
  return `<a class="card tile" href="#/sky" style="color:inherit;text-decoration:none"><div class="label">Tonight</div>
    <div style="display:flex;align-items:center;gap:10px;margin-top:4px">${moonIcon(m.illumination, m.waxing, 30)}
      <div style="font-size:13px"><b>${Math.round(m.illumination * 100)}% ${esc(m.phase.toLowerCase())}</b></div></div>
    <div class="detail">${sites.map((s) => { const n = s.nights[0], x = wxNight(s.tag, n);
      return `${esc(s.name.split(/[ ,(]/)[0])}: ${n.moonless_hours.toFixed(1)} h dark, no Moon${n.windows[0] ? ` from ${hm(n.windows[0][0])}` : ""}${x ? `, ${wxCloudWord(x.cloud).toLowerCase()} (${Math.round(x.cloud)}% cloud)` : ""}`; }).join("<br>")}</div></a>`;
}
