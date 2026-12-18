"use strict";
/* Sky page weather: hourly forecast heatmap, per-night cloud summaries, satellite loop, radar, Clear Sky Chart.
   Loaded after sky.js and before app.js; uses their helpers at call time. Names start with wx/WX. */

const WX = { data: null, loading: false, error: null, at: 0,
  layer: localStorage.getItem("astro.wxLayer") || "geocolor", frame: {}, paused: {}, ready: {} };
const WX_REFRESH = 15 * 60e3;
const WX_HOURS = 96;                               // forecast heatmap span
const WX_VIEW = { w: 768, h: 512 };                // satellite view, in map pixels at the loop's zoom
// Sequential blue, best (dark) to worst (light): the palette's 700 -> 100 steps.
const WX_RAMP = ["#0d366b", "#104281", "#184f95", "#1c5cab", "#256abf", "#2a78d6", "#3987e5", "#5598e7", "#6da7ec",
  "#86b6ef", "#9ec5f4", "#b7d3f6", "#cde2fb"];
const wxColor = (bad) => bad == null || isNaN(bad) ? null : WX_RAMP[Math.round(Math.min(1, Math.max(0, bad)) * (WX_RAMP.length - 1))];
const WX_ROWS = [
  { label: "Clouds", key: "cloud_cover", bad: (v) => v / 100, fmt: (v) => `${Math.round(v)}%` },
  { label: "High", key: "cloud_cover_high", bad: (v) => v / 100, fmt: (v) => `${Math.round(v)}%` },
  { label: "Mid", key: "cloud_cover_mid", bad: (v) => v / 100, fmt: (v) => `${Math.round(v)}%` },
  { label: "Low", key: "cloud_cover_low", bad: (v) => v / 100, fmt: (v) => `${Math.round(v)}%` },
  { label: "Rain chance", key: "precipitation_probability", bad: (v) => v / 100, fmt: (v) => `${Math.round(v)}%` },
  { label: "Humidity", key: "relative_humidity_2m", bad: (v) => (v - 50) / 45, fmt: (v) => `${Math.round(v)}%` },
  { label: "Wind", key: "wind_speed_10m", bad: (v) => v / 25, fmt: (v) => `${Math.round(v)} mph` },
];

async function loadWeather(force) {
  if (WX.loading || (!force && WX.at && Date.now() - WX.at < WX_REFRESH)) return;
  WX.loading = true;
  try {
    const r = await fetch("/api/weather", { cache: "no-store" });
    if (!r.ok) throw new Error(`${r.status}`);
    WX.data = await r.json();
    WX.error = null;
  } catch (e) {
    WX.error = `Could not get the weather: ${e.message}`;
  } finally {
    WX.loading = false;
    WX.at = Date.now();
  }
  const page = route().name;
  if ((page === "sky" || page === "overview") && typeof render === "function") render();
}
setInterval(() => { if (document.visibilityState === "visible" && ["sky", "overview"].includes(route().name)) loadWeather(); }, 60e3);

const wxSite = (tag) => WX.data && WX.data.sites[tag];
const wxHourly = (tag) => { const w = wxSite(tag); return w && w.forecast && w.forecast.hourly; };
const wxMs = (iso) => new Date(iso).getTime();

/* A night's weather over astronomical dark (or sunset to sunrise where it never gets fully dark).
   Each hourly value stands for the half hour either side of it. Null beyond the forecast. */
function wxNight(tag, n) {
  const h = wxHourly(tag); if (!h || !n) return null;
  const a = wxMs(n.dusk || n.sunset), b = wxMs(n.dawn || n.sunrise); if (!(b > a)) return null;
  const acc = {}, keys = WX_ROWS.map((r) => r.key).concat(["temperature_2m", "dew_point_2m", "wind_gusts_10m"]);
  let wsum = 0, clear = 0, maxRain = 0, maxWind = 0, maxGust = 0, minTemp = Infinity, minSpread = Infinity, dewAt = null;
  h.time.forEach((t, i) => {
    const t0 = t * 1000 - 18e5, t1 = t * 1000 + 18e5;
    const w = Math.max(0, Math.min(b, t1) - Math.max(a, t0)) / 36e5; if (!w || h.cloud_cover[i] == null) return;
    wsum += w;
    for (const k of keys) if (h[k][i] != null) acc[k] = (acc[k] || 0) + h[k][i] * w;
    if (h.cloud_cover[i] < 30) clear += w;
    maxRain = Math.max(maxRain, h.precipitation_probability[i] || 0);
    maxWind = Math.max(maxWind, h.wind_speed_10m[i] || 0);
    maxGust = Math.max(maxGust, h.wind_gusts_10m[i] || 0);
    if (h.temperature_2m[i] != null && h.temperature_2m[i] < minTemp) { minTemp = h.temperature_2m[i]; dewAt = h.dew_point_2m[i]; }
    if (h.temperature_2m[i] != null && h.dew_point_2m[i] != null) minSpread = Math.min(minSpread, h.temperature_2m[i] - h.dew_point_2m[i]);
  });
  const hours = (b - a) / 36e5;
  if (wsum < hours * 0.8) return null;                     // the forecast does not cover this night
  const mean = (k) => acc[k] != null ? acc[k] / wsum : null;
  return { hours, cloud: mean("cloud_cover"), low: mean("cloud_cover_low"), mid: mean("cloud_cover_mid"), high: mean("cloud_cover_high"),
    humidity: mean("relative_humidity_2m"), clear: clear * hours / wsum, rain: maxRain, wind: maxWind, gust: maxGust,
    temp: minTemp === Infinity ? null : minTemp, dew: dewAt, spread: minSpread === Infinity ? null : minSpread };
}
const wxCloudWord = (c) => c < 15 ? "Clear" : c < 40 ? "Mostly clear" : c < 70 ? "Partly cloudy" : c < 90 ? "Mostly cloudy" : "Overcast";
const wxSwatch = (c) => `<span class="wx-sw" style="background:${wxColor(c / 100)}"></span>`;

/* ---------- small pieces used by sky.js ---------- */
function wxTonightHTML(s) {
  const w = wxSite(s.tag);
  if (!w) return WX.error ? `<span class="muted">${esc(WX.error)}</span>` : `<span class="muted">Loading the forecast…</span>`;
  const x = wxNight(s.tag, s.nights[0]);
  if (!x) return `<span class="muted">${w.forecast.error ? `No forecast: ${esc(w.forecast.error)}` : "Not in the forecast"}</span>`;
  const dew = x.spread != null && x.spread < 5 ? ` · <b>dew likely</b>` : "";
  return `${wxSwatch(x.cloud)}<b>${wxCloudWord(x.cloud)}</b> · ${Math.round(x.cloud)}% cloud, ${x.clear.toFixed(1)} of ${x.hours.toFixed(1)} dark h clear
    <div class="muted" style="font-size:12px">${x.temp != null ? `low ${Math.round(x.temp)}°F, dew point ${Math.round(x.dew)}°F` : ""} · wind to ${Math.round(x.wind)} mph${x.rain >= 20 ? ` · ${Math.round(x.rain)}% chance of rain` : ""}${dew}
    · <a href="#/sky" data-wxjump="${esc(siteKey(s.tag))}">weather</a></div>`;
}
function wxPlanCell(s, n) {
  const x = wxNight(s.tag, n);
  if (!x) return `<span class="muted">–</span>`;
  return `<span class="nowrap" title="${wxCloudWord(x.cloud)}: ${x.clear.toFixed(1)} of ${x.hours.toFixed(1)} dark hours under 30% cloud (low ${Math.round(x.low)}%, mid ${Math.round(x.mid)}%, high ${Math.round(x.high)}%)">${wxSwatch(x.cloud)}${Math.round(x.cloud)}%</span>`;
}
function wxTipRow(s, n) {
  const x = wxNight(s.tag, n);
  return x ? `<div class="t-row">${wxSwatch(x.cloud)}${wxCloudWord(x.cloud)}<span class="v">${Math.round(x.cloud)}% cloud</span></div>` : "";
}

/* ---------- the weather card ---------- */
function wxCardHTML(s) {
  const w = wxSite(s.tag), key = esc(siteKey(s.tag));
  if (!w) return `<div class="card" style="margin-bottom:16px" id="wx-${key}"><div class="card-head"><h2>Weather · ${esc(s.name)}</h2></div>
    <div class="card-body">${WX.error ? `<div class="error-banner">${esc(WX.error)}</div>` : `<div class="empty">Getting the forecast…</div>`}</div></div>`;
  const f = w.forecast;
  const nights = f.hourly ? s.nights.map((n) => ({ n, x: wxNight(s.tag, n) })).filter((r) => r.x) : [];
  return `<div class="card" style="margin-bottom:16px" id="wx-${key}"><div class="card-head"><h2>Weather · ${esc(s.name)}</h2>
      <span class="muted" style="font-size:12.5px">${f.at ? `forecast from ${ago(f.at)}` : ""}${f.stale ? ` · <span title="${esc(f.error)}">could not update</span>` : ""}</span>
      <span class="spacer"></span>${f.hourly ? `<div class="legend"><span class="key"><span class="wx-ramp"></span>darker is better: clear, dry, calm</span></div>
      <button class="link-btn" data-toggle-table="wx-tbl-${key}">Show table</button>` : ""}</div>
    <div class="card-body">
      ${f.hourly ? `<div class="chart" id="wxfc-${key}" data-site="${esc(s.tag)}"></div>
        <div id="wx-tbl-${key}" hidden>${wxTableHTML(nights)}</div>` : `<div class="error-banner">No forecast${f.error ? `: ${esc(f.error)}` : ""}</div>`}
      <div class="wx-panels">
        ${w.satellite ? `<div class="wx-sat" id="wxsat-${key}" data-site="${esc(s.tag)}"></div>` : `<div class="muted">No geostationary satellite view of this site in NASA GIBS.</div>`}
        ${w.radar ? `<figure class="wx-fig wx-radar"><div class="wx-sat-head"><b>Radar ${esc(w.radar.station)}</b><span class="wx-time">last hour</span></div>
          <a href="${esc(w.radar.page)}" target="_blank" rel="noopener noreferrer"><img src="${esc(w.radar.loop)}" loading="lazy" alt="Radar loop from ${esc(w.radar.station)}"></a>
          <figcaption>NOAA NWS loop · <a href="${esc(w.radar.page)}" target="_blank" rel="noopener noreferrer">radar.weather.gov</a></figcaption></figure>` : ""}
      </div>
      ${w.chart ? `<figure class="wx-fig wx-csc"><a href="${esc(w.chart.page)}" target="_blank" rel="noopener noreferrer"><img src="${esc(w.chart.image)}?c=${Math.floor(Date.now() / 36e5)}" loading="lazy" alt="Clear Sky Chart for ${esc(s.name)}"></a>
        <figcaption>Clear Sky Chart (cloud, transparency, seeing, darkness) by A. Danko · <a href="${esc(w.chart.page)}" target="_blank" rel="noopener noreferrer">cleardarksky.com</a></figcaption></figure>` : ""}
      <p class="muted small-print" style="margin-bottom:0">Forecast: <a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">Open-Meteo.com</a> (CC BY 4.0), hourly, for a point within about 10 km.
        Satellite: NASA GIBS, NOAA GOES / JMA Himawari. ${w.radar ? "Radar: NOAA National Weather Service." : ""}
        Clear Sky Chart: add its key as a fifth column in <span class="mono">_tools/site-names.tsv</span>${w.chart ? "" : " to show one here"}.</p>
    </div></div>`;
}

function wxTableHTML(rows) {
  if (!rows.length) return `<p class="muted">No nights in the forecast.</p>`;
  return `<div class="table-wrap"><table><thead><tr><th>Night</th><th>Sky</th><th class="r">Cloud</th><th class="r">Clear dark h</th><th class="r">Low</th><th class="r">Mid</th><th class="r">High</th>
    <th class="r">Rain chance</th><th class="r">Humidity</th><th class="r">Wind (gust)</th><th class="r">Low temp</th><th class="r">Dew point</th></tr></thead><tbody>${
    rows.map(({ n, x }) => `<tr><td class="nowrap">${fmtDay(n.date)}</td><td class="nowrap">${wxSwatch(x.cloud)}${wxCloudWord(x.cloud)}</td>
      <td class="r">${Math.round(x.cloud)}%</td><td class="r">${x.clear.toFixed(1)} / ${x.hours.toFixed(1)}</td>
      <td class="r">${Math.round(x.low)}%</td><td class="r">${Math.round(x.mid)}%</td><td class="r">${Math.round(x.high)}%</td>
      <td class="r">${Math.round(x.rain)}%</td><td class="r">${Math.round(x.humidity)}%</td><td class="r nowrap">${Math.round(x.wind)} (${Math.round(x.gust)}) mph</td>
      <td class="r">${x.temp != null ? Math.round(x.temp) + "°F" : "–"}</td><td class="r">${x.dew != null ? Math.round(x.dew) + "°F" : "–"}</td></tr>`).join("")}</tbody></table></div>
    <p class="muted" style="font-size:12.5px">Over astronomical dark. Clear dark h: hours under 30% cloud. Rain chance and wind: the night's highest; humidity: its average.</p>`;
}

/* Light at an instant, from the Sky nights: "moonless", "moon", "twilight" or null (day). */
function wxLight(s, t) {
  for (const n of s.nights) {
    if (!n.sunset || !n.sunrise || t < wxMs(n.sunset) || t >= wxMs(n.sunrise)) continue;
    if (n.windows.some(([a, b]) => t >= wxMs(a) && t < wxMs(b))) return "moonless";
    if (n.dark.some(([a, b]) => t >= wxMs(a) && t < wxMs(b))) return "moon";
    return "twilight";
  }
  return null;
}

function drawWxForecast(el) {
  const s = SKY.data.sites.find((x) => x.tag === el.dataset.site), h = s && wxHourly(s.tag); if (!h) return;
  const now = Date.now();
  let i0 = h.time.findIndex((t) => t * 1000 > now - 36e5); if (i0 < 0) return;
  const narrow = el.clientWidth < 640, span = narrow ? 48 : WX_HOURS;    // phones: two days
  const idx = []; for (let i = i0; i < h.time.length && idx.length < span; i++) idx.push(i);
  const W = Math.max(280, el.clientWidth), m = { l: narrow ? 70 : 82, r: 4, t: 18, b: 22 }, rh = 14, gap = 2;
  const top = m.t + 12;                                     // the light strip sits above the rows
  const H = top + WX_ROWS.length * (rh + gap) + m.b;
  const cw = (W - m.l - m.r) / idx.length, x = (k) => m.l + k * cw;
  const fill = { moonless: siteColor(s.tag), moon: "var(--night-moon)", twilight: "var(--night-twilight)" };
  let svg = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Hourly forecast for the next ${idx.length} hours at ${esc(s.name)}">`;
  svg += `<text x="${m.l - 8}" y="${m.t + 7}" text-anchor="end">Sky</text>`;
  idx.forEach((i, k) => { const l = wxLight(s, h.time[i] * 1000); if (l) svg += `<rect x="${x(k)}" y="${m.t}" width="${cw + 0.5}" height="8" fill="${fill[l]}"/>`; });
  WX_ROWS.forEach((r, ri) => {
    const y = top + ri * (rh + gap);
    svg += `<text x="${m.l - 8}" y="${y + rh - 3}" text-anchor="end">${r.label}</text>`;
    idx.forEach((i, k) => { const v = h[r.key][i]; const c = v == null ? null : wxColor(r.bad(v));
      if (c) svg += `<rect x="${x(k) + 0.5}" y="${y}" width="${Math.max(1, cw - 1)}" height="${rh}" fill="${c}"/>`; });
  });
  // midnights and day labels; hour ticks every 6 h
  idx.forEach((i, k) => {
    const hr = +h.local[i].slice(11, 13);
    if (hr === 0) {
      svg += `<line class="grid-line" x1="${x(k)}" x2="${x(k)}" y1="${m.t - 2}" y2="${H - m.b + 2}" style="stroke:var(--text-muted)"/>`;
      svg += `<text x="${x(k) + 3}" y="${m.t - 6}" style="fill:var(--text-secondary)">${fmtDate(h.local[i].slice(0, 10), { weekday: "short", month: "short", day: "numeric" })}</text>`;
    }
    if (hr % 6 === 0 && cw * 6 > 26) svg += `<text x="${x(k)}" y="${H - 6}" text-anchor="middle">${hr === 0 ? "12a" : hr === 12 ? "12p" : hr < 12 ? hr + "a" : (hr - 12) + "p"}</text>`;
  });
  svg += `<rect class="wx-col" x="0" y="${m.t - 2}" width="${cw}" height="${H - m.b - m.t + 4}" visibility="hidden"/>`;
  svg += `<rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" style="fill:transparent"/></svg>`;
  el.innerHTML = svg;
  const svgEl = $("svg", el), hit = $(".hit", el), col = $(".wx-col", el);
  hit.addEventListener("mousemove", (e) => {
    const r = svgEl.getBoundingClientRect(); const px = (e.clientX - r.left) * (W / r.width);
    const k = Math.max(0, Math.min(idx.length - 1, Math.floor((px - m.l) / cw))), i = idx[k];
    col.setAttribute("x", x(k)); col.setAttribute("visibility", "visible");
    const l = wxLight(s, h.time[i] * 1000);
    const v = (key, f) => h[key][i] == null ? "–" : f(h[key][i]);
    showTip(e, `<div class="t-title">${fmtDate(h.local[i].slice(0, 10), { weekday: "short", month: "short", day: "numeric" })} ${hm(h.local[i])}${l ? ` · ${{ moonless: "dark, no Moon", moon: "dark, Moon up", twilight: "twilight" }[l]}` : ""}</div>
      ${WX_ROWS.map((r) => `<div class="t-row">${h[r.key][i] != null ? `<span class="wx-sw" style="background:${wxColor(r.bad(h[r.key][i]))}"></span>` : ""}${r.label}<span class="v">${v(r.key, r.fmt)}</span></div>`).join("")}
      <div class="t-foot">${v("temperature_2m", (t) => Math.round(t) + "°F")}, dew point ${v("dew_point_2m", (t) => Math.round(t) + "°F")} · gusts ${v("wind_gusts_10m", (t) => Math.round(t) + " mph")}</div>`);
  });
  hit.addEventListener("mouseleave", () => { col.setAttribute("visibility", "hidden"); hideTip(); });
}

/* ---------- satellite loop: GIBS tiles (through /api/wxtile) around the site, with a marker ---------- */
function wxWorldPx(lat, lon, z) {
  const n = 256 * 2 ** z, r = (Math.max(-85, Math.min(85, lat)) * Math.PI) / 180;
  return [((lon + 180) / 360) * n, ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n];
}
function wxTiles(s, z) {
  const [px, py] = wxWorldPx(s.lat, s.lon, z), x0 = px - WX_VIEW.w / 2, y0 = py - WX_VIEW.h / 2, n = 2 ** z, out = [];
  for (let row = Math.floor(y0 / 256); row <= Math.floor((y0 + WX_VIEW.h - 1) / 256); row++) {
    if (row < 0 || row >= n) continue;
    for (let col = Math.floor(x0 / 256); col <= Math.floor((x0 + WX_VIEW.w - 1) / 256); col++)
      out.push({ z, y: row, x: ((col % n) + n) % n, left: col * 256 - x0, top: row * 256 - y0 });
  }
  return out;
}
const wxTileUrl = (layer, time, t) => `/api/wxtile?${new URLSearchParams(Object.assign({ layer, z: t.z, y: t.y, x: t.x }, time ? { time } : {}))}`;
function wxSatLayer(w) { const L = w.satellite.layers; return L[WX.layer] ? WX.layer : Object.keys(L)[0]; }

// A tile that failed (GIBS busy): ask once more a few seconds later, then hide it.
function wxRetry(im, done) {
  if (im.dataset.retried) { im.setAttribute("visibility", "hidden"); return done(); }
  im.dataset.retried = "1";
  setTimeout(() => im.setAttribute("href", im.getAttribute("href") + "&retry=1"), 3000);
}
function mountWxSat(el) {
  const s = SKY.data.sites.find((x) => x.tag === el.dataset.site), w = s && wxSite(s.tag); if (!w || !w.satellite) return;
  const sat = w.satellite, lk = wxSatLayer(w), L = sat.layers[lk], tag = s.tag, key = `${tag}|${lk}`;
  const frames = L.frames;
  if (!frames.length) { el.innerHTML = `<div class="muted">No satellite frames${L.error ? `: ${esc(L.error)}` : ""}.</div>`; return; }
  const tiles = wxTiles(s, sat.zoom);
  if (WX.frame[key] == null || WX.frame[key] >= frames.length) WX.frame[key] = frames.length - 1;
  const img = (layer, time, t) => `<image href="${esc(wxTileUrl(layer, time, t))}" x="${t.left.toFixed(1)}" y="${t.top.toFixed(1)}" width="256" height="256"/>`;
  const group = (fi, withTiles) => `<g data-f="${fi}" visibility="${fi === WX.frame[key] ? "visible" : "hidden"}">${withTiles ? tiles.map((t) => img(L.id, frames[fi], t)).join("") : ""}</g>`;
  const cx = WX_VIEW.w / 2, cy = WX_VIEW.h / 2;
  el.innerHTML = `<div class="wx-sat-head">
      <div class="seg" role="group" aria-label="Satellite image">${Object.keys(sat.layers).map((k) =>
        `<button data-wxlayer="${k}" aria-pressed="${k === lk}">${k === "geocolor" ? "GeoColor" : "Infrared"}</button>`).join("")}</div>
      <button class="icon-btn" data-wxplay aria-label="Play or pause">${WX.paused[tag] ? "▶" : "❚❚"}</button>
      <span class="wx-time mono"></span></div>
    <svg viewBox="0 0 ${WX_VIEW.w} ${WX_VIEW.h}" class="wx-sat-svg" role="img" aria-label="${esc(sat.name)} satellite loop around ${esc(s.name)}">
      <rect width="${WX_VIEW.w}" height="${WX_VIEW.h}" fill="#000"/>
      <g class="wx-frames">${frames.map((_, fi) => group(fi, fi === WX.frame[key])).join("")}</g>
      <g opacity="0.75">${tiles.map((t) => img("Reference_Features", null, t)).join("")}</g>
      <g opacity="0.9">${tiles.map((t) => img("Reference_Labels", null, t)).join("")}</g>
      <circle cx="${cx}" cy="${cy}" r="7" fill="none" stroke="#000" stroke-width="4"/>
      <circle cx="${cx}" cy="${cy}" r="7" fill="none" stroke="#ffd23f" stroke-width="2"/>
      <text x="${cx + 11}" y="${cy + 4}" style="fill:#ffd23f;font-weight:600;paint-order:stroke;stroke:#000;stroke-width:3px">${esc(s.name.split(/[,(]/)[0].trim())}</text>
    </svg>
    <input type="range" class="wx-slider" min="0" max="${frames.length - 1}" value="${WX.frame[key]}" aria-label="Frame">
    <div class="muted" style="font-size:12px">${esc(sat.name)} ${lk === "geocolor" ? "GeoColor (true colour by day; infrared clouds over city lights at night)" : "infrared, band 13 (clouds by temperature, day and night)"}, every ${Math.round((wxMs(frames[1] || frames[0]) - wxMs(frames[0])) / 6e4) || 20} min over ${Math.round((wxMs(frames[frames.length - 1]) - wxMs(frames[0])) / 36e5)} h.
      NASA GIBS posts frames 20–60 min after they are taken.</div>`;
  const show = () => {
    const f = WX.frame[key];
    // Frames stack up to the current one, so a tile missing from a frame shows the one before it.
    $$(".wx-frames > g", el).forEach((g) => g.setAttribute("visibility", +g.dataset.f <= f ? "visible" : "hidden"));
    const t = new Date(frames[f]);
    $(".wx-time", el).textContent = `${t.toLocaleString(undefined, { timeZone: s.tz, weekday: "short", hour: "numeric", minute: "2-digit" })} (${ago(t.getTime() / 1000)})`;
    $(".wx-slider", el).value = f;
  };
  el._wxShow = show; el._wxKey = key; el._wxFrames = frames.length;
  $$("image", el).forEach((im) => im.addEventListener("error", () => wxRetry(im, () => {})));
  show();
  $$("[data-wxlayer]", el).forEach((b) => b.addEventListener("click", () => { WX.layer = b.dataset.wxlayer; localStorage.setItem("astro.wxLayer", WX.layer); mountWxSat(el); }));
  $("[data-wxplay]", el).addEventListener("click", (e) => { WX.paused[tag] = !WX.paused[tag]; e.currentTarget.textContent = WX.paused[tag] ? "▶" : "❚❚"; });
  $(".wx-slider", el).addEventListener("input", (e) => { WX.paused[tag] = true; $("[data-wxplay]", el).textContent = "▶"; WX.frame[key] = +e.target.value; show(); });
  // Load the rest of the loop once the panel is on screen; play when every frame has arrived.
  WX.ready[key] = false;
  const io = new IntersectionObserver((ents) => {
    if (!ents.some((x) => x.isIntersecting)) return;
    io.disconnect();
    let pending = 0;
    const done = () => { if (--pending <= 0) WX.ready[key] = true; };
    $$(".wx-frames > g", el).forEach((g) => {
      if (g.childElementCount) return;
      const fi = +g.dataset.f;
      g.innerHTML = tiles.map((t) => img(L.id, frames[fi], t)).join("");
      $$("image", g).forEach((im) => { pending++; im.addEventListener("load", done); im.addEventListener("error", () => wxRetry(im, done)); });
    });
    if (!pending) WX.ready[key] = true;
  });
  io.observe(el);
}
// One timer for every loop on the page: half a second a frame, holding the newest for two seconds.
setInterval(() => {
  for (const el of $$(".wx-sat")) {
    const key = el._wxKey; if (!key || !WX.ready[key] || WX.paused[key.split("|")[0]]) continue;
    el._hold = (el._hold || 0) + 1;
    if (WX.frame[key] === el._wxFrames - 1 && el._hold < 4) continue;
    el._hold = 0;
    WX.frame[key] = (WX.frame[key] + 1) % el._wxFrames;
    el._wxShow();
  }
}, 500);

function bindWeather() {
  $$(".chart[id^='wxfc-']").forEach((el) => S.charts.push(() => drawWxForecast(el)));
  $$(".wx-sat").forEach(mountWxSat);
  $$("[data-wxjump]").forEach((a) => a.addEventListener("click", (e) => {
    const t = document.getElementById(`wx-${a.dataset.wxjump}`); if (t) { e.preventDefault(); t.scrollIntoView({ behavior: "smooth", block: "start" }); }
  }));
}
