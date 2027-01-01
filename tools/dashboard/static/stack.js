/* Stack page: choose a target's frames by criteria, see what that leaves, and stack them (stacking.py).
   Counting happens here on every move of a slider; the astro-stack command comes from the server, made from the
   same criteria. A selection is a rule: saved, it also takes in the nights that come later. */
const Stack = (() => {
  const BINS = 72;                                                // ten minutes each, 18:00 to 06:00 local time
  const K = { target: null, data: null, error: "", c: null, name: "", timer: 0, poll: 0, seq: 0, server: null, raf: 0 };
  const hm = (s) => s / 3600;
  const h1 = (sec) => `${hm(sec).toFixed(hm(sec) >= 100 ? 0 : 1)} h`;
  const fresh = (target, group) => ({ target, group, exposures: [], alt_min: null, moon: "any", fwhm_max: null,
    from: null, to: null, skip: [], min_frames: 50 });
  const remember = () => { try { localStorage.setItem("astro.stack", JSON.stringify({ c: K.c, name: K.name })); } catch (e) { /* private window */ } };
  const recall = () => { try { return JSON.parse(localStorage.getItem("astro.stack")) || {}; } catch (e) { return {}; } };
  const canWrite = () => JOBS.enabled;
  const targets = () => S.data.targets.filter((t) => t.sessions.some((s) => s.frames));
  const folders = () => K.data.frames.filter((f) => f.group === K.c.group);
  const sum = (a) => a.reduce((x, y) => x + y, 0);

  /* ---------- counting ---------- */
  function groups() {
    const g = {};
    for (const f of K.data.frames) {
      const e = g[f.group] = g[f.group] || { id: f.group, site: f.site, scope: f.scope, filter: f.filter, seconds: 0 };
      for (const x of f.exp) e.seconds += x || 0;
    }
    return Object.values(g).sort((a, b) => b.seconds - a.seconds);
  }
  /* What the criteria keep, and what each one costs: the hours that would come back without it. */
  function tally() {
    const c = K.c, skip = new Set(c.skip), want = new Set(c.exposures);
    const out = { frames: 0, seconds: 0, total: 0, nights: new Set(), exposures: {}, unmeasured: 0, rows: [],
      cost: { alt: 0, moon: 0, fwhm: 0, dates: 0, few: 0 } };
    for (const f of folders()) {
      const n = f.exp.length, skipped = skip.has(f.night), dated = (c.from && f.night < c.from) || (c.to && f.night > c.to);
      const pass = new Uint8Array(n), by = {};
      let total = 0;
      for (let i = 0; i < n; i++) {
        const e = f.exp[i];
        if (!e || (want.size && !want.has(e))) { pass[i] = 2; continue; }        // 2: another exposure, not shown as lost
        total += e;
        const alt = c.alt_min != null && !(f.alt[i] != null && f.alt[i] >= c.alt_min);
        const moon = c.moon === "down" && !(f.moon[i] != null && f.moon[i] < 0);
        const soft = c.fwhm_max != null && f.fwhm[i] != null && f.fwhm[i] > c.fwhm_max;
        const fails = alt + moon + soft;
        if (!skipped) {
          if (!fails && dated) out.cost.dates += e;
          if (!dated && fails === 1) { if (alt) out.cost.alt += e; else if (moon) out.cost.moon += e; else out.cost.fwhm += e; }
        }
        if (!fails) { pass[i] = 1; by[e] = (by[e] || 0) + 1; }
      }
      let kept = 0, few = false;
      const counted = !skipped && !dated, small = new Set();
      for (const [e, k] of Object.entries(by)) {
        if (k < c.min_frames) { small.add(+e); if (counted) { few = true; out.cost.few += e * k; } continue; }
        kept += e * k;
        if (counted) { out.frames += k; out.seconds += e * k; out.exposures[e] = (out.exposures[e] || 0) + k; out.nights.add(f.night); }
      }
      for (let i = 0; i < n; i++) if (pass[i] === 1 && small.has(f.exp[i])) pass[i] = 0;
      if (c.fwhm_max != null && counted) for (let i = 0; i < n; i++) if (pass[i] === 1 && f.fwhm[i] == null) out.unmeasured++;
      out.total += total;
      if (total) out.rows.push({ f, pass, total, kept: counted ? kept : 0, skipped, dated, few: few && !kept });
    }
    return out;
  }

  /* ---------- loading ---------- */
  async function load() {
    const target = K.target, seq = ++K.seq;
    clearTimeout(K.poll);
    try {
      const r = await fetch(`/api/stack?target=${encodeURIComponent(target)}`, { cache: "no-store" });
      const j = await r.json().catch(() => ({}));
      if (seq !== K.seq) return;
      if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
      K.data = j; K.error = "";
      if (j.reading) K.poll = setTimeout(load, 4000);
      if (j.frames.length) settle();
    } catch (e) { if (seq === K.seq) K.error = e.message; else return; }
    draw();
  }
  /* Criteria that fit the frames: what was last used for this target, or its largest group with everything kept. */
  function settle() {
    const g = groups(), was = recall();
    if (!K.c || K.c.target !== K.target) {
      const mine = was.c && was.c.target === K.target;
      K.c = mine ? { ...fresh(K.target), ...was.c } : fresh(K.target, g[0].id); K.name = mine ? was.name || "" : "";
      const here = g.find((x) => S.site !== "all" && siteKey(x.site) === S.site);
      if (!mine && here) K.c.group = here.id;
    }
    if (!g.some((x) => x.id === K.c.group)) { K.c = fresh(K.target, g[0].id); K.name = ""; }
  }
  const selections = () => (K.data.selections || []).filter((s) => s.criteria.target === K.target);
  const same = (a, b) => JSON.stringify(Object.keys(a).sort().map((k) => [k, a[k]])) === JSON.stringify(Object.keys(b).sort().map((k) => [k, b[k]]));
  const chosen = () => selections().find((s) => s.name === K.name);
  const runName = () => { const s = chosen(); return s && same({ ...s.criteria }, { ...K.c }) ? s.name : ""; };

  /* ---------- page ---------- */
  function show(slot, arg) {
    K.slot = slot;
    const list = targets();
    if (!list.length) { slot.innerHTML = `<div class="empty">No light frames in the archive yet.</div>`; return; }
    const last = recall().c;
    const want = [arg, K.target, last && last.target].find((id) => list.some((t) => t.id === id)) ||
      list.slice().sort((a, b) => sum(b.sessions.map((s) => s.seconds)) - sum(a.sessions.map((s) => s.seconds)))[0].id;
    const again = K.target === want && K.data && !K.data.reading;
    if (K.target !== want) { K.target = want; K.data = null; K.error = ""; K.c = null; K.server = null; }
    draw();
    if (!again || Date.now() - (K.at || 0) > 60000) { K.at = Date.now(); load(); }
  }
  function leave() { clearTimeout(K.poll); clearTimeout(K.timer); K.slot = null; }

  const chip = (attr, value, on, html) => `<button class="chip" ${attr}="${esc(value)}" aria-pressed="${on}">${html}</button>`;
  function draw() {
    if (!K.slot || !K.slot.isConnected) return;
    const pick = `<select id="st-target" aria-label="Target">${targets().map((t) =>
      `<option value="${esc(t.id)}" ${t.id === K.target ? "selected" : ""}>${esc(t.label)}${t.common ? ` · ${esc(t.common)}` : ""}</option>`).join("")}</select>`;
    const body = K.error ? `<div class="card"><div class="card-body">${status("warning", "Can't choose frames here")}<p>${esc(BACKUP_COPY
        ? "The table of frames isn't part of the backup. Open the dashboard on the archive computer to choose and stack." : K.error)}</p></div></div>`
      : !K.data ? `<div class="empty">Reading the frames…</div>`
      : !K.data.frames.length ? `<div class="empty">${K.data.reading ? "Reading every frame's header for the first time. This takes a few minutes, and only happens once; the page fills in when it is done." : "No light frames for this target."}</div>`
      : controls();
    K.slot.innerHTML = `<div class="form-row">${pick}</div>${body}`;
    $("#st-target").addEventListener("change", (e) => { location.hash = `#/stack/${encodeURIComponent(e.target.value)}`; });
    if (K.data && K.data.frames.length && !K.error) { bind(); update(); S.charts.push(paint); }
  }

  function fwhmRange() {
    const v = folders().flatMap((f) => f.fwhm.filter((x) => x != null)).sort((a, b) => a - b);
    const all = sum(folders().map((f) => f.exp.length));
    if (v.length < 2) return { have: v.length, all };
    return { lo: Math.floor(v[0] * 10) / 10, hi: Math.ceil(v[Math.floor((v.length - 1) * 0.99)] * 10) / 10, have: v.length, all };
  }
  function controls() {
    const c = K.c, exps = [...new Set(folders().flatMap((f) => f.exp.filter(Boolean)))].sort((a, b) => a - b), w = fwhmRange();
    const sel = selections();
    K.w = w;
    const top = Math.max(w.hi || 0, c.fwhm_max || 0);
    return `<div class="st">
      <div class="card st-rules"><div class="card-head"><h2>Keep frames that are</h2></div><div class="card-body">
        ${sel.length ? `<div class="st-rule"><h3>Saved selections</h3><div class="st-saved">${sel.map((s) =>
          `<span>${chip("data-sel", s.id, s.name === K.name, esc(s.name))}${canWrite() ? `<button class="st-x" data-del="${esc(s.id)}" aria-label="Delete the selection ${esc(s.name)}" title="Delete this selection">×</button>` : ""}</span>`).join("")}</div></div>` : ""}
        <div class="st-rule"><h3>Scope, site and filter</h3><div class="chips">${groups().map((g) =>
          chip("data-group", g.id, g.id === c.group, `${siteDot(g.site)} ${esc(siteName(g.site))} · ${esc(g.scope)} · ${esc(g.filter === "IRCUT" ? "IR-cut" : g.filter)} <span class="num">${h1(g.seconds)}</span>`)).join("")}</div>
          <p class="muted">One stack holds one of these; home and remote nights are never mixed.</p></div>
        ${exps.length > 1 ? `<div class="st-rule"><h3>Exposure</h3><div class="chips">${exps.map((e) =>
          chip("data-exp", e, !c.exposures.length || c.exposures.includes(e), `${e} s`)).join("")}</div><p class="muted">Each exposure makes a stack of its own.</p></div>` : ""}
        <div class="st-rule"><h3><label for="st-alt">Elevation</label><output id="st-alt-v"></output></h3>
          <input type="range" id="st-alt" min="0" max="85" step="1" value="${c.alt_min || 0}"><p class="muted" id="st-alt-c"></p></div>
        <div class="st-rule"><h3>Moon</h3><div class="seg" role="group" aria-label="Moon">
          <button data-moon="any" aria-pressed="${c.moon === "any"}">Up or down</button><button data-moon="down" aria-pressed="${c.moon === "down"}">Down only</button></div><p class="muted" id="st-moon-c"></p></div>
        <div class="st-rule"><h3><label for="st-fwhm">Star size</label><output id="st-fwhm-v"></output></h3>
          ${w.hi ? `<input type="range" id="st-fwhm" min="${w.lo}" max="${(top + 0.1).toFixed(1)}" step="0.1" value="${c.fwhm_max || (top + 0.1).toFixed(1)}">` : ""}
          <p class="muted"><span id="st-fwhm-c"></span> ${!w.have ? "Siril hasn't measured these frames yet. Stacking them once does that."
            : w.have < w.all ? `${fmtInt(w.all - w.have)} of ${fmtInt(w.all)} frames aren't measured yet, and are kept.` : "Smaller is sharper."}</p></div>
        <div class="st-rule"><h3>Nights</h3><div class="form-row"><label>From <input type="date" id="st-from" value="${c.from || ""}"></label><label>to <input type="date" id="st-to" value="${c.to || ""}"></label></div>
          <label class="st-min">Leave out nights with fewer than <input type="number" id="st-min" min="1" max="9000" value="${c.min_frames}"> frames</label>
          <p class="muted" id="st-dates-c"></p></div>
        <button class="btn small" id="st-reset">Keep everything</button>
      </div></div>
      <div class="card st-nights"><div class="card-head"><h2>Nights</h2><span class="spacer"></span>
          <span class="legend st-legend"><span><i class="st-k"></i>kept</span><span><i class="st-d"></i>left out</span><span><i class="st-m"></i>Moon up</span></span></div>
        <div class="card-body"><p class="muted">How high the target stood, from 18:00 to 06:00 at the site. Untick a night to leave it out.</p><div id="st-rows"></div></div></div>
      <div class="card st-sum"><div class="card-head"><h2>This selection</h2></div><div class="card-body">
        <div class="st-big" id="st-big"></div><p id="st-noise"></p><p id="st-makes" class="secondary"></p>
        ${canWrite() ? `<div class="form-row"><button class="btn primary" id="st-run"></button></div><p class="muted" id="st-why">Shows what will run and the disk space it needs. Nothing is stacked until you confirm there.</p>
        <form class="form-row" id="st-save"><input id="st-name" maxlength="80" aria-label="Name for this selection" placeholder="Name this selection" value="${esc(K.name)}"><button class="btn small">Save</button></form>
        <p class="muted" id="st-saved">A saved selection is a rule: nights you add later are picked up too.</p>` : ""}
        <h3>In a terminal</h3><pre class="st-cmd" id="st-cmd" tabindex="0"></pre><button class="btn small" id="st-copy">Copy</button>
      </div></div></div>`;
  }

  function change(patch, redraw) {
    Object.assign(K.c, patch);
    if (redraw) draw(); else if (!K.raf) K.raf = requestAnimationFrame(() => { K.raf = 0; if (K.slot && $("#st-rows")) update(); });
  }
  function bind() {
    const on = (sel, ev, f) => $$(sel, K.slot).forEach((el) => el.addEventListener(ev, () => f(el)));
    const c = K.c;
    on("[data-group]", "click", (b) => change({ group: b.dataset.group, exposures: [], fwhm_max: null, skip: [] }, true));
    on("[data-exp]", "click", (b) => {
      const all = $$("[data-exp]", K.slot).map((x) => +x.dataset.exp), e = +b.dataset.exp;
      const now = new Set(c.exposures.length ? c.exposures : all);
      if (now.has(e)) now.delete(e); else now.add(e);
      if (!now.size) return;                                      // the last one stays on
      c.exposures = now.size === all.length ? [] : [...now].sort((x, y) => x - y);
      $$("[data-exp]", K.slot).forEach((x) => x.setAttribute("aria-pressed", now.has(+x.dataset.exp)));
      change({});
    });
    on("#st-alt", "input", (i) => change({ alt_min: +i.value || null }));
    on("#st-fwhm", "input", (i) => change({ fwhm_max: +i.value >= +i.max - 1e-6 ? null : +i.value }));
    on("[data-moon]", "click", (b) => { $$("[data-moon]", K.slot).forEach((x) => x.setAttribute("aria-pressed", x === b)); change({ moon: b.dataset.moon }); });
    on("#st-from", "change", (i) => change({ from: i.value || null }));
    on("#st-to", "change", (i) => change({ to: i.value || null }));
    on("#st-min", "input", (i) => { const v = Math.round(+i.value); if (v >= 1 && v <= 9000) change({ min_frames: v }); });
    on("#st-reset", "click", () => { K.name = ""; K.c = fresh(c.target, c.group); draw(); });
    on("[data-sel]", "click", (b) => { const s = selections().find((x) => x.id === b.dataset.sel); K.c = JSON.parse(JSON.stringify(s.criteria)); K.name = s.name; draw(); });
    on("[data-del]", "click", async (b) => {
      const s = selections().find((x) => x.id === b.dataset.del);
      if (!(await dialog({ title: `Delete “${s.name}”?`, ok: "Delete", danger: true, html: "<p>Only the saved rule is deleted. Frames and stacks stay as they are.</p>" }))) return;
      try { await apiPost("/api/selections/delete", { id: s.id }); K.data.selections = K.data.selections.filter((x) => x.id !== s.id); if (K.name === s.name) K.name = ""; draw(); }
      catch (e) { alertDialog("Could not delete", e.message); }
    });
    on("#st-run", "click", () => startJob("stack", { target: K.target, criteria: K.c, name: runName(), dry_run: true }));
    on("#st-copy", "click", async (b) => {
      try { await navigator.clipboard.writeText($("#st-cmd").textContent); b.textContent = "Copied"; }
      catch (e) { const r = document.createRange(); r.selectNodeContents($("#st-cmd")); getSelection().removeAllRanges(); getSelection().addRange(r); b.textContent = "Selected: press Ctrl+C"; }
      setTimeout(() => { b.textContent = "Copy"; }, 2500);
    });
    const form = $("#st-save");
    if (form) form.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const s = await apiPost("/api/selections", { name: $("#st-name").value, criteria: K.c });
        K.data.selections = (K.data.selections || []).filter((x) => x.id !== s.id).concat(s);
        K.name = s.name; draw(); $("#st-saved").textContent = `Saved. Stacks made with it carry its name.`;
      } catch (err) { $("#st-saved").innerHTML = status("warning", err.message); }
    });
    $("#st-rows").addEventListener("change", (e) => {
      const n = e.target.dataset.night; if (!n) return;
      change({ skip: e.target.checked ? c.skip.filter((x) => x !== n) : [...c.skip, n].sort() });
    });
  }

  function update() {
    const c = K.c, t = K.t = tally(), set = (id, text) => { const el = $(id); if (el) el.textContent = text; };
    const cost = (on, v, what) => !on ? "" : v ? `Leaves out ${h1(v)}${what || ""}.` : `Leaves out nothing${what || ""}.`;
    set("#st-alt-v", c.alt_min ? `${c.alt_min}° or higher` : "any");
    set("#st-alt-c", cost(c.alt_min, t.cost.alt, " more"));
    set("#st-moon-c", cost(c.moon === "down", t.cost.moon, " more"));
    set("#st-fwhm-v", c.fwhm_max ? `up to ${c.fwhm_max.toFixed(1)} px` : K.w.hi ? "any" : "");
    set("#st-fwhm-c", cost(c.fwhm_max, t.cost.fwhm, " more"));
    set("#st-dates-c", [c.from || c.to ? cost(true, t.cost.dates, " by date") : "", t.cost.few ? `Nights that are too small: ${h1(t.cost.few)}.` : ""].filter(Boolean).join(" "));
    $("#st-big").innerHTML = `<b>${hm(t.seconds).toFixed(1)}</b> of ${hm(t.total).toFixed(1)} hours<span>${fmtInt(t.frames)} frames · ${t.nights.size} night${t.nights.size === 1 ? "" : "s"}</span>
      <span class="meter" aria-hidden="true"><i style="width:${(100 * t.seconds / (t.total || 1)).toFixed(1)}%"></i></span>`;
    const more = t.seconds ? Math.round(100 * (Math.sqrt(t.total / t.seconds) - 1)) : 0;
    set("#st-noise", !t.frames ? "No frames left." : more < 1 ? "As little noise as these nights can give."
      : `About ${more}% more noise than stacking all of it, in exchange for better frames.`);
    const e = Object.entries(t.exposures).sort((a, b) => a[0] - b[0]);
    set("#st-makes", !e.length ? "" : (e.length > 1 ? `Makes ${e.length} stacks: ` : "Makes one stack: ") + e.map(([x, n]) => `${fmtInt(n)} × ${x} s`).join(" and ") +
      (t.unmeasured ? `. ${fmtInt(t.unmeasured)} of them have no measured star size.` : "."));
    const run = $("#st-run");
    if (run) { const busy = busyReason(); run.textContent = "Check the plan and disk space"; run.disabled = !t.frames || !!busy; run.title = busy; }
    rows(t); paint(); remember();
    $$("[data-sel]", K.slot).forEach((b) => b.setAttribute("aria-pressed", b.textContent === runName()));
    clearTimeout(K.timer); K.timer = setTimeout(ask, 250);
  }
  /* The command, and the server's own count of the same criteria. */
  async function ask() {
    const c = JSON.stringify(K.c), cmd = $("#st-cmd"); if (!cmd) return;
    try {
      const r = await fetch(`/api/stack/check?c=${encodeURIComponent(c)}&name=${encodeURIComponent(runName())}`);
      const j = await r.json();
      if (c !== JSON.stringify(K.c) || !$("#st-cmd")) return;
      $("#st-cmd").textContent = r.ok ? j.command || "No frames match." : j.error;
      K.server = r.ok ? j : null;
      if (r.ok && j.frames !== K.t.frames && Date.now() - K.at > 5000) { K.at = Date.now(); load(); }   // new frames came in
    } catch (e) { if ($("#st-cmd")) $("#st-cmd").textContent = "The dashboard isn't answering."; }
  }

  function rows(t) {
    const el = $("#st-rows"), key = t.rows.map((r) => r.f.id).join();
    if (el.dataset.key !== key) {
      el.dataset.key = key;
      el.innerHTML = t.rows.map((r, i) => `<div class="st-row" data-i="${i}"><label><input type="checkbox" data-night="${r.f.night}"> <b>${fmtDate(r.f.night, { month: "short", day: "numeric" })}</b>${r.f.mosaic ? ` <span class="muted">mosaic</span>` : ""}</label>
        <span class="st-kept"></span><canvas aria-hidden="true"></canvas></div>`).join("");
    }
    $$(".st-row", el).forEach((d, i) => {
      const r = t.rows[i];
      d.classList.toggle("out", !r.kept);
      $("input", d).checked = !r.skipped;
      $(".st-kept", d).textContent = r.skipped ? `left out, ${h1(r.total)}` : r.dated ? `outside the dates, ${h1(r.total)}` : r.few ? `fewer than ${K.c.min_frames} frames` : `${hm(r.kept).toFixed(1)} of ${h1(r.total)}`;
    });
  }
  function paint() {
    if (!K.t || !$("#st-rows")) return;
    const css = getComputedStyle(document.documentElement), col = (n) => css.getPropertyValue(n).trim();
    const on = col("--accent"), off = col("--baseline"), moon = col("--series-4"), line = col("--text-secondary");
    $$(".st-row", K.slot).forEach((d, i) => {
      const r = K.t.rows[i], cv = $("canvas", d), W = cv.clientWidth, H = cv.clientHeight, px = devicePixelRatio || 1;
      if (!W) return;
      if (cv.width !== Math.round(W * px)) { cv.width = Math.round(W * px); cv.height = Math.round(H * px); }
      const g = cv.getContext("2d"), bins = Array.from({ length: BINS }, () => [0, 0, 0, 0]);
      for (let k = 0; k < r.pass.length; k++) {
        if (r.pass[k] === 2 || r.f.t[k] == null || r.f.alt[k] == null) continue;
        const b = bins[Math.floor((r.f.t[k] - 21600) / 600)]; if (!b) continue;   // seconds after noon: 18:00 is 21600
        b[0]++; b[1] += r.f.alt[k]; if (r.pass[k] === 1 && r.kept) b[2]++; if (r.f.moon[k] > 0) b[3]++;
      }
      g.setTransform(px, 0, 0, px, 0, 0); g.clearRect(0, 0, W, H);
      const w = W / BINS, y = (a) => (H - 4) * Math.max(0, a) / 90;
      bins.forEach(([n, alt, kept, up], b) => {
        if (!n) return;
        const h = Math.max(1, y(alt / n));
        g.fillStyle = off; g.fillRect(b * w, H - h, w - 0.8, h);
        if (kept) { g.globalAlpha = kept / n; g.fillStyle = on; g.fillRect(b * w, H - h, w - 0.8, h); g.globalAlpha = 1; }
        if (up * 2 > n) { g.fillStyle = moon; g.fillRect(b * w, 0, w, 3); }
      });
      if (K.c.alt_min) { g.strokeStyle = line; g.setLineDash([4, 3]); g.beginPath(); const v = H - y(K.c.alt_min); g.moveTo(0, v); g.lineTo(W, v); g.stroke(); g.setLineDash([]); }
    });
  }
  addEventListener("resize", () => { if (K.slot) paint(); });
  return { show, leave };
})();
