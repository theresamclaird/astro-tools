/* The Explore page: the sky and the Earth from one of your sites at any moment, with your nights and pictures in it.

   One canvas. The camera is a stereographic view from the observer, who can rise from the ground to orbit;
   the Earth under them is a WebGL layer lit by the real Sun. Everything personal comes from /api/explore.
   The element is built once and kept while you look at other pages, so the view is where you left it. */
"use strict";
const Explore = (() => {
let root = null, view = null;
const MARKUP = `<p class="empty" id="x-empty" hidden></p><div id="x-body">
  <div class="row"><span class="row" id="x-places"></span><span class="gap"></span><label for="x-date" class="sr">Night of</label><input type="date" id="x-date"><button id="x-play" aria-pressed="false">Play the night</button></div>
  <canvas id="x-archive" role="img" aria-label="Your archive, night by night"></canvas>
  <div class="row" ><button id="x-prev">Previous night</button><button id="x-next">Next night</button><label for="x-goto" class="sr">Target</label><select id="x-goto"><option value="">All targets</option></select><span id="x-keys"><i style="background:#d9dde3"></i>LP off <i style="background:#f2654f"></i>LP on</span></div>
  <canvas id="x-view" tabindex="0" role="img" aria-label="Sky view"></canvas>
  <div class="row" id="x-versions" hidden><span id="x-vlist" class="row"></span><span id="x-compare" class="row"><button id="x-blink" aria-pressed="false">Blink</button><label for="x-split">Split</label><input id="x-split" type="range" min="0" max="100" value="100"></span><span id="x-unplaced" class="dim"></span></div>
  <div class="sliders">
  <span></span><canvas id="x-band" aria-hidden="true"></canvas><span></span>
  <label for="x-time">Time</label><input id="x-time" type="range" min="12" max="36" step="0.05" value="28"><output id="x-timeOut"></output>
  <label for="x-height">Height</label><input id="x-height" type="range" min="0" max="100" step="0.5" value="92"><output id="x-heightOut"></output>
  <label for="x-zoom">Zoom</label><input id="x-zoom" type="range" min="0" max="100" step="0.5" value="0"><output id="x-zoomOut"></output>
  </div>
  <p id="x-facts" aria-live="polite"></p>
  <div class="row"><label class="check"><input type="checkbox" id="x-full">Light the whole Earth</label><span class="gap"></span><span id="x-placing" class="dim" aria-live="polite"></span></div>
  <canvas id="x-chart" role="img" aria-label=""></canvas>
  <p id="x-say" aria-live="polite"></p>
  <p class="note" id="x-noearth" hidden>This browser has no WebGL 2, so the ground and the globe are not drawn.</p>
  <p class="note">Every dot is one of your exposures, placed by the capture time in its file name. A target fills in as its hours build up: filled frames were photographed from the chosen place, outlined ones from another. Pictures are your finished images, otherwise a stack with an automatic stretch. The Sun and Moon are drawn larger than life. Earth: NASA Blue Marble and Black Marble. Stars: Hipparcos, from d3-celestial.</p>
  </div>`;

function build() {
const RAD = Math.PI / 180, $ = id => root.querySelector('#x-' + id), clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const smooth = (a, b, v) => { const x = clamp((v - a) / (b - a), 0, 1); return x * x * (3 - 2 * x); };
/* Observing sites with coordinates: {tag, name, lat, lon, zone, face: the way to look, toward the equator} */
let PLACES = [];
/* [name, right ascension, declination, hours, folder name] for every target with frames, most hours first */
let TARGETS = [];
/* One entry per night, place, target, filter and exposure, with the time of every frame */
let archive = [], tonight = [], nights = [], focus = '';
/* By target name: its versions, best first, of which those with corners have been placed on the sky */
let PHOTOS = {};
const placed = name => PHOTOS[name] ? PHOTOS[name].versions.filter(v => v.corners) : [];
const photoOf = name => PHOTOS[name] && (PHOTOS[name].front || placed(name)[0]);
const picture = (v, w) => fetch(`/api/explore/picture?target=${encodeURIComponent(v.target)}&path=${encodeURIComponent(v.path)}&w=${w}`).then(r => { if (!r.ok) throw new Error(r.status); return r.blob(); }).then(createImageBitmap);
function sharpen(v) { if (!v.asked) { v.asked = true; picture(v, 1500).then(im => { v.image = im; redraw(); }, () => {}); } }
let stars = [], lines = [];

/* The whole state. day = whole days since 2000-01-01 12:00 UT, as a number, at the viewer's moment. */
const s = { place: 0, target: 0, lat: 0, lon: 0, day: 0, height: 92, zoom: 0, az: 0, alt: -70 };

/* ---- vectors, time, Sun and Moon ---- */
const vec = (ra, dec) => [Math.cos(dec * RAD) * Math.cos(ra * RAD), Math.cos(dec * RAD) * Math.sin(ra * RAD), Math.sin(dec * RAD)];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const add = (a, x, b, y) => [a[0] * x + b[0] * y, a[1] * x + b[1] * y, a[2] * x + b[2] * y];
const unit = a => { const l = Math.sqrt(dot(a, a)); return [a[0] / l, a[1] / l, a[2] / l]; };
const sidereal = day => 280.46061837 + 360.98564736629 * day;
function ecliptic(lon, lat) {
  const e = 23.439 * RAD, v = vec(lon, lat);
  return [v[0], v[1] * Math.cos(e) - v[2] * Math.sin(e), v[1] * Math.sin(e) + v[2] * Math.cos(e)];
}
function sunAt(day) {
  const g = (357.529 + 0.98560028 * day) * RAD;
  return ecliptic(280.459 + 0.98564736 * day + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g), 0);
}
function moonAt(day) {
  const m = (134.963 + 13.064993 * day) * RAD, d = (297.85 + 12.190749 * day) * RAD, f = (93.272 + 13.22935 * day) * RAD, g = (357.529 + 0.98560028 * day) * RAD;
  return ecliptic(218.316 + 13.176396 * day + 6.289 * Math.sin(m) + 1.274 * Math.sin(2 * d - m) + 0.658 * Math.sin(2 * d) - 0.186 * Math.sin(g), 5.128 * Math.sin(f));
}
const altitude = (v, place, day) => Math.asin(clamp(dot(v, vec(sidereal(day) + place.lon, place.lat)), -1, 1)) / RAD;
function zoneOffset(zone, ms) {
  const p = {}; new Intl.DateTimeFormat('en-US', { timeZone: zone, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric' }).formatToParts(ms).forEach(x => p[x.type] = +x.value);
  return Math.round((Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute) - ms) / 60000) / 60;
}
const offsets = {};
/* Local clock time (12 = noon, 36 = next noon) on the chosen date, at a place, as a day number. */
const today = () => new Date().toLocaleDateString('en-CA');
function dayFor(clock, place) {
  return dayOn($('date').value || today(), clock, place);
}
function dayOn(date, clock, place) {
  const [y, m, d] = date.split('-').map(Number), noon = Date.UTC(y, m - 1, d, 12), key = date + place.zone;
  const off = key in offsets ? offsets[key] : (offsets[key] = zoneOffset(place.zone, noon + 12 * 3600e3 - zoneOffset(place.zone, noon) * 3600e3));
  return (Date.UTC(y, m - 1, d) + (clock - off) * 3600e3 - Date.UTC(2000, 0, 1, 12)) / 86400e3;
}
const hhmm = h => { const m = Math.round(h * 60) % 1440; return String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0'); };
/* 0 = fully dark, 1 = daylight, from the Sun's altitude */
const skylight = a => a <= -18 ? 0 : a < -12 ? (a + 18) / 6 * 0.05 : a < -6 ? 0.05 + (a + 12) / 6 * 0.2 : a < 0 ? 0.25 + (a + 6) / 6 * 0.45 : Math.min(1, 0.7 + a / 8 * 0.3);
function skyColour(k) {
  const stops = [[0, 12, 13, 15], [0.05, 17, 22, 36], [0.25, 33, 50, 88], [0.7, 84, 122, 168], [1, 112, 164, 212]];
  let i = 0; while (i < stops.length - 2 && k > stops[i + 1][0]) i++;
  const a = stops[i], b = stops[i + 1], t = clamp((k - a[0]) / (b[0] - a[0]), 0, 1);
  return 'rgb(' + [1, 2, 3].map(n => Math.round(a[n] + (b[n] - a[n]) * t)).join() + ')';
}

/* ---- the camera: a stereographic view from the observer ---- */
const canvas = $('view'), g = canvas.getContext('2d');
let W = 1, H = 1, cam = null;
const radii = () => s.height <= 0 ? 0 : Math.pow(10, -4 + s.height / 100 * 4.7);      /* height in Earth radii */
const pitchFor = h => Math.max(-86, 27 - Math.acos(1 / (1 + h)) / RAD * 1.42);
const faceFor = () => PLACES[s.place].face * (1 - smooth(68, 92, s.height));
function size(c, x) { const r = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight; if (c.width !== Math.round(w * r) || c.height !== Math.round(h * r)) { c.width = Math.round(w * r); c.height = Math.round(h * r); } x.setTransform(r, 0, 0, r, 0, 0); return [w, h]; }
function aim() {
  const lst = sidereal(s.day) + s.lon, up = vec(lst, s.lat), east = [-Math.sin(lst * RAD), Math.cos(lst * RAD), 0], north = cross(up, east);
  const dir = (az, alt) => add(add(north, Math.cos(alt * RAD) * Math.cos(az * RAD), east, Math.cos(alt * RAD) * Math.sin(az * RAD)), 1, up, Math.sin(alt * RAD));
  const f = dir(s.az, s.alt), u = dir(s.az, s.alt + 90), shrink = Math.pow(0.045, s.zoom / 100);
  const scale = Math.min(Math.max(W, H) / (4 * Math.tan(105 * shrink * RAD / 4)), H / (4 * Math.tan(70 * shrink * RAD / 4)));
  cam = { up, f, u, r: cross(f, u), scale, dir };
}
function project(v, far) { const z = dot(v, cam.f); if (z < (far ? -0.9995 : -0.7)) return null; const k = 2 / (1 + z) * cam.scale; return [W / 2 + dot(v, cam.r) * k, H / 2 - dot(v, cam.u) * k]; }
const near = (p, m) => p && p[0] > -m && p[0] < W + m && p[1] > -m && p[1] < H + m;
const degrees = () => 4 * Math.atan(H / (4 * cam.scale)) / RAD;
function stroke(points) {
  let last = null; g.beginPath();
  for (const v of points) { const p = v && project(v); if (p && last && Math.abs(p[0] - last[0]) + Math.abs(p[1] - last[1]) < W) g.lineTo(p[0], p[1]); else if (p) g.moveTo(p[0], p[1]); last = p; }
  g.stroke();
}
function label(t, x, y, c) { g.lineJoin = 'round'; g.lineWidth = 3; g.strokeStyle = 'rgba(0,0,0,.6)'; g.strokeText(t, x, y); g.fillStyle = c || '#fff'; g.fillText(t, x, y); }

/* ---- Earth: every pixel is a ray from the viewer to the globe, coloured from NASA imagery ---- */
function makeEarth() {
  const c = document.createElement('canvas'); c.addEventListener('webglcontextlost', () => { me.ready = false; });
  const x = c.getContext('webgl2', { premultipliedAlpha: true, antialias: false }); if (!x) return null;
  const VS = '#version 300 es\nin vec2 a;void main(){gl_Position=vec4(a,0.,1.);}';
  const FS = `#version 300 es
precision highp float;precision highp sampler2D;
uniform vec2 size;uniform float s,h,gst,full,sky;uniform vec3 R,U,F,Z,sun;uniform sampler2D day,night;out vec4 o;
const float PI=3.14159265;
void main(){
  vec2 q=(gl_FragCoord.xy-size*.5)/(2.*s);float qq=dot(q,q);
  vec3 d=(R*2.*q.x+U*2.*q.y+F*(1.-qq))/(1.+qq);
  float D=1.+h,b=D*dot(Z,d),disc=b*b-h*(2.+h);
  if(b>0.||disc<0.){
    float miss=sqrt(max(D*D-b*b,0.))-1.;vec3 n=normalize(Z*D-d*b);
    float lit=mix(smoothstep(-.15,.35,dot(n,sun)),1.,full),g=b<0.?exp(-miss*70.)*.55*lit*smoothstep(.005,.05,h):0.;
    o=vec4(vec3(.35,.6,1.)*g,g*.6);return;}
  float t=-b-sqrt(disc);vec3 p=normalize(Z*D+d*t);
  vec2 uv=vec2(fract((atan(p.y,p.x)-gst)/(2.*PI)+.5),.5-asin(clamp(p.z,-1.,1.))/PI);
  float lod=log2(max(t*(1.+qq)/s/(2.*PI/4096.),1e-6));
  vec3 a=textureLod(day,uv,max(lod-.2,0.)).rgb,c=textureLod(night,uv,max(lod-.4,0.)).rgb;
  float l=dot(p,sun),dl=mix(smoothstep(-.12,.2,l),1.,full);
  vec3 lights=vec3(1.,.83,.58)*max(c.r-.07,0.)*2.8;float grey=dot(a,vec3(.3,.55,.15));
  vec3 col=mix(mix(vec3(grey),a,.45)*vec3(.24,.27,.33)+lights,a*1.12,dl);
  float rim=1.-clamp(dot(p,-d),0.,1.);col+=vec3(.25,.45,.8)*pow(rim,4.)*.35*mix(.12,1.,dl);
  o=vec4(mix(mix(vec3(.09,.115,.108),vec3(.27,.30,.24),sky),col,smoothstep(-5.5,-3.,lod)),1.);}`;
  const compile = (t, src) => { const o = x.createShader(t); x.shaderSource(o, src); x.compileShader(o); if (!x.getShaderParameter(o, x.COMPILE_STATUS)) throw new Error(x.getShaderInfoLog(o)); return o; };
  const p = x.createProgram(); x.attachShader(p, compile(x.VERTEX_SHADER, VS)); x.attachShader(p, compile(x.FRAGMENT_SHADER, FS)); x.linkProgram(p); x.useProgram(p);
  x.bindBuffer(x.ARRAY_BUFFER, x.createBuffer()); x.bufferData(x.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), x.STATIC_DRAW);
  const a = x.getAttribLocation(p, 'a'); x.enableVertexAttribArray(a); x.vertexAttribPointer(a, 2, x.FLOAT, false, 0, 0);
  const at = {}; const U = n => at[n] || (at[n] = x.getUniformLocation(p, n));
  const me = { ready: false, draw(h, sun, light) {
    if (c.width !== canvas.width || c.height !== canvas.height) { c.width = canvas.width; c.height = canvas.height; }
    x.viewport(0, 0, c.width, c.height); x.uniform2f(U('size'), c.width, c.height); x.uniform1f(U('s'), cam.scale * c.width / W); x.uniform1f(U('h'), h);
    x.uniform1f(U('gst'), (sidereal(s.day) % 360) * RAD); x.uniform1f(U('full'), $('full').checked ? 1 : 0); x.uniform1f(U('sky'), $('full').checked ? 1 : light);
    x.uniform3fv(U('R'), cam.r); x.uniform3fv(U('U'), cam.u); x.uniform3fv(U('F'), cam.f); x.uniform3fv(U('Z'), cam.up); x.uniform3fv(U('sun'), sun); x.drawArrays(x.TRIANGLES, 0, 3); return c;
  } };
  Promise.all(['earth-day.jpg', 'earth-night.jpg'].map((f, i) => fetch('/static/explore/' + f).then(r => { if (!r.ok) throw new Error(f); return r.blob(); }).then(createImageBitmap).then(im => {
    x.activeTexture(x.TEXTURE0 + i); x.bindTexture(x.TEXTURE_2D, x.createTexture()); x.texImage2D(x.TEXTURE_2D, 0, x.RGB, x.RGB, x.UNSIGNED_BYTE, im); x.generateMipmap(x.TEXTURE_2D);
    x.texParameteri(x.TEXTURE_2D, x.TEXTURE_MIN_FILTER, x.LINEAR_MIPMAP_LINEAR); x.texParameteri(x.TEXTURE_2D, x.TEXTURE_WRAP_T, x.CLAMP_TO_EDGE); x.uniform1i(U(i ? 'night' : 'day'), i);
  }))).then(() => { me.ready = true; redraw(); }, () => { $('say').textContent = 'The Earth images did not load.'; });
  return me;
}
let earth = null;

/* ---- drawing ---- */
let queued = false;
function redraw() { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; draw(); }); } }
function drawMoon(p, moon, sun) {
  const phase = Math.acos(clamp(dot(moon, sun), -1, 1)), toSun = project(unit(add(moon, 1, sun, 0.02))), r = Math.max(9, 0.26 * RAD * 2 * cam.scale / 2 * 2);
  g.save(); g.translate(p[0], p[1]); if (toSun) g.rotate(Math.atan2(toSun[1] - p[1], toSun[0] - p[0]));
  g.fillStyle = '#3a3d42'; g.beginPath(); g.arc(0, 0, r, 0, 7); g.fill(); g.fillStyle = '#f3efe2'; g.beginPath(); g.arc(0, 0, r, -Math.PI / 2, Math.PI / 2);
  g.ellipse(0, 0, Math.abs(Math.cos(phase)) * r, r, 0, Math.PI / 2, -Math.PI / 2, Math.cos(phase) > 0); g.fill(); g.restore(); return r;
}
function drawPhoto(photo, alpha) {
  const p = photo.corners.map(c => project(vec(c[0], c[1]))); if (p.some(q => !q)) return false;
  const im = photo.image, r = window.devicePixelRatio || 1;
  g.save(); g.globalAlpha = alpha; g.setTransform(r * (p[1][0] - p[0][0]) / im.width, r * (p[1][1] - p[0][1]) / im.width, r * (p[3][0] - p[0][0]) / im.height, r * (p[3][1] - p[0][1]) / im.height, r * p[0][0], r * p[0][1]); g.drawImage(im, 0, 0); g.restore(); return true;
}
/* How many frames of an entry were taken by a given moment */
function taken(e, day) { const x = (day - e.start) * 86400; let lo = 0, hi = e.at.length; while (lo < hi) { const mid = (lo + hi) >> 1; if (e.at[mid] <= x) lo = mid + 1; else hi = mid; } return lo; }
function progress(name, day) {
  let hours = 0, total = 0, here = false;
  for (const e of archive) if (e.target === name) { const n = taken(e, day); hours += n * e.exp / 3600; total += e.at.length * e.exp / 3600; if (n && e.place === s.place) here = true; }
  return total ? { hours, total, here, part: hours / total } : { hours: 1, total: 1, here, part: 1, borrowed: true };      /* a picture made from another target's frames */
}
const lightColour = e => e.lp ? '#f2654f' : '#e4e7ec';
/* Tonight's exposures: each dot stays where the target stood above the ground when it was taken */
function drawTrails() {
  const lst = sidereal(s.day) + s.lon, east = [-Math.sin(lst * RAD), Math.cos(lst * RAD), 0], north = cross(cam.up, east), place = (h, k) => [0, 1, 2].map(i => east[i] * h[0] + north[i] * h[1] + cam.up[i] * h[2]);
  for (const e of tonight) {
    g.strokeStyle = 'rgba(255,255,255,.28)'; g.lineWidth = 1; g.setLineDash([2, 6]); stroke(e.path.map(h => place(h))); g.setLineDash([]);
    const n = taken(e, s.day); g.fillStyle = lightColour(e); const fade = 1 - 0.85 * smooth(45, 75, s.zoom);
    for (let i = 0; i < n; i++) { const p = project(place(e.sky[i])); if (!near(p, 3)) continue; const fresh = i > n - 12; g.globalAlpha = (fresh ? 1 : 0.55) * fade; g.beginPath(); g.arc(p[0], p[1], fresh ? 3 : 2, 0, 7); g.fill(); }
    g.globalAlpha = 1;
  }
}
const current = () => tonight.filter(e => taken(e, s.day)).pop();
function drawCounter() {
  const near = s.zoom > 45 && TARGETS[s.target], pic = near && photoOf(near[0]);
  if (pic) { const got = progress(near[0], s.day); if (got.hours) { g.font = '600 17px system-ui, sans-serif'; label(near[0], 16, 28); g.font = '13px system-ui, sans-serif'; label(got.borrowed ? 'Made from another target\'s frames' : `${got.hours.toFixed(1)} of ${got.total.toFixed(1)} h by this night`, 16, 48); label(`${pic.kind}, ${pic.label.replace(/ \((Siril|Seestar)\)/, '')}`, 16, 67, '#d5d8dc'); return; } }
  const e = current(); if (!e) return; const n = taken(e, s.day), done = progress(e.target, s.day);
  g.font = '600 17px system-ui, sans-serif'; label(e.target, 16, 28); const w = g.measureText(e.target).width; g.font = '13px system-ui, sans-serif';
  label(`${e.lp ? 'LP on' : 'LP off'}, ${e.exp} s`, 24 + w, 28, '#d5d8dc'); label(`Frame ${n.toLocaleString('en-US')} of ${e.at.length.toLocaleString('en-US')}`, 16, 48); label(`${done.hours.toFixed(1)} h so far, all nights`, 16, 67, '#d5d8dc');
}
/* The front version, or the front and the one before it on either side of a dividing line */
function drawVersions(name, n, photo, alpha) {
  const split = +$('split').value, back = n === s.target && PHOTOS[name].back; if (!back || !back.image || split >= 100 || s.zoom < 45) return drawPhoto(photo, alpha);
  sharpen(back); const x = W * split / 100, half = (im, a, b) => { g.save(); g.beginPath(); g.rect(a, 0, b - a, H); g.clip(); drawPhoto(im, alpha); g.restore(); };
  half(photo, 0, x); half(back, x, W); g.fillStyle = 'rgba(255,255,255,.8)'; g.fillRect(x - 0.75, 0, 1.5, H);
  g.textAlign = 'right'; label(photo.label, x - 10, H - 14); g.textAlign = 'left'; label(back.label, x + 10, H - 14); return true;
}
function draw() {
  if (!canvas.clientWidth || !PLACES.length) return;
  [W, H] = size(canvas, g); aim();
  const h = radii(), sun = sunAt(s.day), moon = moonAt(s.day), sunAlt = Math.asin(clamp(dot(sun, cam.up), -1, 1)) / RAD, light = skylight(sunAlt), k = light * (1 - smooth(0.002, 0.02, h));
  g.fillStyle = skyColour(k); g.fillRect(0, 0, W, H);
  const sp = project(sun);
  if (sp && k > 0.02 && sunAlt < 14) { const R = Math.max(W, H) * 0.6, w = g.createRadialGradient(sp[0], sp[1], 0, sp[0], sp[1], R), a = 0.75 * Math.min(1, k * 4) * (1 - smooth(4, 14, sunAlt)); w.addColorStop(0, `rgba(255,176,96,${a})`); w.addColorStop(0.4, `rgba(226,120,92,${a * 0.35})`); w.addColorStop(1, 'rgba(200,100,110,0)'); g.fillStyle = w; g.fillRect(0, 0, W, H); }
  const night = clamp(1 - k * 2.6, 0, 1), zoomed = s.zoom / 100;
  g.strokeStyle = `rgba(140,165,190,${0.14 * (0.3 + 0.7 * night) * (1 - zoomed * 0.8)})`; g.lineWidth = 1;
  for (let ra = 0; ra < 360; ra += 30) stroke(Array.from({ length: 35 }, (_, i) => vec(ra, -85 + i * 5)));
  for (let dec = -60; dec <= 60; dec += 30) stroke(Array.from({ length: 73 }, (_, i) => vec(i * 5, dec)));
  if (night > 0) {
    g.strokeStyle = `rgba(120,160,205,${0.32 * night * (1 - zoomed * 0.6)})`; for (const l of lines) stroke(l);
    const limit = 5.2 + zoomed * 1.5 - (1 - night) * 4, grow = 0.48 + zoomed * 0.35;
    for (const [v, mag, colour] of stars) { if (mag > limit + 0.4) break; const p = project(v); if (!near(p, 4)) continue; g.globalAlpha = night * clamp((limit + 0.4 - mag) * 0.6 + 0.45, 0, 1); g.fillStyle = colour; g.beginPath(); g.arc(p[0], p[1], Math.max(0.8, (limit + 1 - mag) * grow), 0, 7); g.fill(); }
    g.globalAlpha = 1;
  }
  g.font = '13px system-ui, sans-serif';
  const show = 0.35 + 0.65 * night;
  TARGETS.map((t, n) => n).sort((a, b) => (a === s.target) - (b === s.target)).forEach(n => {
    const t = TARGETS[n], known = photoOf(t[0]), wide = cam.scale * RAD * (known && known.tall ? Math.max(known.tall, known.wide) : 4);   /* its size on screen */
    const m = project(vec(t[1], t[2])), photo = known; if (!near(m, 900)) return;
    const box = photo && photo.corners ? photo.corners.map(c => vec(c[0], c[1])) : [[1, 1], [-1, 1], [-1, -1], [1, -1]].map(c => vec(t[1] + c[0] * 1.02 / Math.cos(t[2] * RAD), t[2] + c[1] * 1.85));
    const q = box.map(v => project(v)); if (q.some(a => !a)) return;
    if (photo && wide > 260 && near(m, wide / 2)) sharpen(photo);
    const got = progress(t[0], s.day), drawn = photo && photo.image && got.hours && drawVersions(t[0], n, photo, show * (0.12 + 0.88 * Math.sqrt(got.part))), here = got.here;
    g.globalAlpha = show; g.beginPath(); q.forEach((a, i) => i ? g.lineTo(a[0], a[1]) : g.moveTo(a[0], a[1])); g.closePath();
    if (here && !drawn) { g.fillStyle = `rgba(92,201,189,${0.15 + 0.5 * Math.min(1, got.hours / 25)})`; g.fill(); }
    if (!(drawn && wide > 160)) { g.setLineDash(got.hours ? [] : [3, 3]); g.strokeStyle = got.hours ? '#5cc9bd' : '#c3c7cc'; g.lineWidth = 1.3; g.stroke(); g.setLineDash([]); }
    g.globalAlpha = 1;
    if (n === s.target && wide < 160) { const r = Math.max(19, wide * 0.65); g.strokeStyle = '#fff'; g.lineWidth = 1.5; g.beginPath(); g.arc(m[0], m[1], r, 0, 7); g.stroke(); label(t[0], m[0] + r + 6, m[1] + 4); }
    else if (zoomed > 0.35 && wide < 400) label(t[0], q[1][0] + 6, q[1][1] + 12, '#d5d8dc');
  });
  if (h < 0.02) drawTrails();
  if (sp) { const r = Math.max(9, 0.27 * RAD * 2 * cam.scale); g.fillStyle = sunAlt < 3 ? '#ffb35c' : '#fff3cf'; g.beginPath(); g.arc(sp[0], sp[1], r, 0, 7); g.fill(); label('Sun', sp[0] + r + 5, sp[1] + 4); }
  const mp = project(moon); if (mp) { const r = drawMoon(mp, moon, sun); label('Moon', mp[0] + r + 5, mp[1] + 4); }
  if (earth && earth.ready) g.drawImage(earth.draw(h, sun, light), 0, 0, W, H);
  if (h > 0.1) for (const p of PLACES) {
    const v = vec(p.lon + sidereal(s.day), p.lat); if (dot(v, cam.up) < 1 / (1 + h)) continue; const q = project(unit(add(v, 1, cam.up, -1 - h))); if (!near(q, 60)) continue;
    g.fillStyle = '#ffd166'; g.beginPath(); g.arc(q[0], q[1], 4, 0, 7); g.fill(); label(p.short, q[0] + 8, q[1] + 4);
  } else if (h < 0.001) ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'].forEach((n, i) => { const p = project(cam.dir(i * 45, -3 * Math.pow(0.2, zoomed))); if (near(p, 0)) label(n, p[0] - 5, p[1] + 4, '#d5d8dc'); });
  drawCounter();
  const km = h * 6371; $('heightOut').textContent = km < 1 ? 'Ground' : Math.round(km).toLocaleString('en-US') + ' km';
  $('zoomOut').textContent = degrees() >= 10 ? Math.round(degrees()) + '° tall' : degrees().toFixed(1) + '° tall';
  $('timeOut').textContent = hhmm(+$('time').value);
  canvas.setAttribute('aria-label', `View from ${PLACES[s.place].name}, ${$('heightOut').textContent}, at ${$('timeOut').textContent}. The Sun is ${Math.round(Math.abs(sunAlt))} degrees ${sunAlt < 0 ? 'below' : 'above'} the horizon.`);
}

/* ---- the day: light band, rise and set times, and when the target is up ---- */
function drawBand() {
  const c = $('band'), x = c.getContext('2d'), [w, h] = size(c, x), place = PLACES[s.place], d0 = dayFor(12, place), pad = 8;
  let up = []; x.clearRect(0, 0, w, h);
  for (let i = 0; i <= w - 2 * pad; i++) { const day = d0 + i / (w - 2 * pad); x.fillStyle = skyColour(skylight(altitude(sunAt(day), place, day))); x.fillRect(pad + i, 0, 1.5, h); if (altitude(moonAt(day), place, day) > 0) up.push(i); }
  x.fillStyle = '#ffd166'; for (const i of up) x.fillRect(pad + i, h - 4, 1.5, 4);
  for (const e of tonight) { x.fillStyle = lightColour(e); for (const t of e.at) x.fillRect(pad + (t / 86400) * (w - 2 * pad), 7, 0.8, 14); }
}
function crossings(body, level) {
  const place = PLACES[s.place], d0 = dayFor(12, place), out = {}; let was = altitude(body(d0), place, d0) > level;
  for (let m = 1; m <= 1440; m++) { const d = d0 + m / 1440, now = altitude(body(d), place, d) > level; if (now !== was) { out[now ? 'rise' : 'set'] = hhmm(12 + m / 60); was = now; } }
  return out;
}
function facts() {
  const sun = crossings(sunAt, -0.83), dark = crossings(sunAt, -18), moon = crossings(moonAt, 0.13), d = dayFor(24, PLACES[s.place]), lit = Math.round((1 - dot(sunAt(d), moonAt(d))) / 2 * 100);
  $('facts').textContent = [sun.set && 'Sunset ' + sun.set, dark.set && dark.rise ? `Dark ${dark.set} to ${dark.rise}` : 'Never fully dark', sun.rise && 'Sunrise ' + sun.rise, [moon.rise && 'Moon rises ' + moon.rise, moon.set && (moon.rise ? 'sets ' : 'Moon sets ') + moon.set].filter(Boolean).join(', ') + `, ${lit}% lit`].filter(Boolean).join('  ·  ');
}
/* Room at the left of the charts for the longest place name */
let gutter = 78;
function drawChart() {
  if (!TARGETS.length || !$('chart').clientWidth) return '';
  const c = $('chart'), x = c.getContext('2d'), [w, h] = size(c, x), t = TARGETS[s.target], v = vec(t[1], t[2]), x0 = gutter, bw = w - x0 - 4, start = Math.floor(dayFor(24, PLACES[s.place]) + 0.5) - 0.5, sums = [], base = 52 + PLACES.length * 50;
  x.clearRect(0, 0, w, h); x.font = '13px system-ui, sans-serif';
  PLACES.forEach((p, n) => {
    const y = 52 + n * 50; let hours = 0; x.textAlign = 'left'; x.fillStyle = '#b7bbc0'; x.fillText(p.short, 0, y - 4); x.fillStyle = '#4a4f54'; x.fillRect(x0, y, bw, 1);
    for (let i = 0; i < 96; i++) { const d = start + (i + 0.5) / 96, a = altitude(v, p, d); if (a <= 0 || altitude(sunAt(d), p, d) > -12) continue; if (a >= 30) hours += 0.25; x.globalAlpha = a >= 30 ? 1 : 0.4; x.fillStyle = n === s.place ? '#2fae93' : '#8a8f95'; const bar = a / 90 * 38; x.fillRect(x0 + i / 96 * bw, y - bar, bw / 96 - 0.6, bar); x.globalAlpha = 1; }
    sums.push(`${p.name} ${hours ? Math.round(hours) + ' h' : 'none'}`);
  });
  x.fillStyle = '#b7bbc0'; [0, 6, 12, 18, 24].forEach((u, i) => { if (i % 2 && bw < 400) return; x.textAlign = i === 0 ? 'left' : i === 4 ? 'right' : 'center'; x.fillText(String(u).padStart(2, '0') + ':00' + (i ? '' : ' UTC'), x0 + u / 24 * bw, base - 24); });
  const now = (s.day - start); if (now >= 0 && now <= 1) { x.fillStyle = '#fff'; x.fillRect(x0 + now * bw, 10, 1.5, base - 58); }
  const text = `${t[0]}, dark and above 30°: ${sums.join(', ')}.`; c.setAttribute('aria-label', text); return text;
}

/* ---- the archive ---- */
const DAY = 86400e3, dateMs = d => Date.parse(d + 'T00:00:00Z'), strip = {};
let rows = [];                                          /* the places that have frames */
function drawArchive() {
  const c = $('archive'), x = c.getContext('2d'), [w, h] = size(c, x); if (!nights.length) return;
  const x0 = gutter, t0 = dateMs(nights[0].date) - 2 * DAY, t1 = dateMs(nights[nights.length - 1].date) + 3 * DAY, at = ms => x0 + (ms - t0) / (t1 - t0) * (w - x0 - 6), bw = Math.max(2, at(t0 + DAY) - at(t0) - 1.5), most = Math.max(...nights.map(n => n.hours));
  Object.assign(strip, { x0, t0, t1, w }); x.clearRect(0, 0, w, h); x.font = '13px system-ui, sans-serif';
  const chosen = $('date').value; x.fillStyle = 'rgba(92,201,189,.22)'; x.fillRect(at(dateMs(chosen)) - 1, 2, bw + 2, 56 * rows.length - 4);
  rows.forEach((p, i) => {
    const y = 52 + i * 56; x.fillStyle = p === s.place ? '#ecedee' : '#b7bbc0'; x.textAlign = 'left'; x.fillText(PLACES[p].short, 0, y - 4); x.fillStyle = '#4a4f54'; x.fillRect(x0, y, w - x0 - 6, 1);
    for (const n of nights) if (n.place === p) { let top = y; for (const e of n.entries) { const bar = Math.max(1.5, e.at.length * e.exp / 3600 / most * 46); x.globalAlpha = !focus || e.target === focus ? 1 : 0.18; x.fillStyle = lightColour(e); x.fillRect(at(dateMs(n.date)), top - bar, bw, bar - 0.5); top -= bar; } x.globalAlpha = 1; }
  });
  x.fillStyle = '#b7bbc0'; for (let m = new Date(t0); m <= t1; m = new Date(Date.UTC(m.getUTCFullYear(), m.getUTCMonth() + 1, 1))) { const px = at(Math.max(+m, t0)); if (m.getUTCDate() === 1 || +m === t0) if (w - px > 40) x.fillText(m.toLocaleDateString('en-US', { month: 'short', timeZone: 'UTC' }), px, 56 * rows.length + 16); }
}
/* Entries for the chosen date and place, with where the target stood above the ground for every frame */
function openNight() {
  const p = PLACES[s.place], n = nights.find(n => n.date === $('date').value && n.place === s.place); tonight = n ? n.entries : [];
  for (const e of tonight) if (!e.sky) {
    const v = vec(e.ra, e.dec), stand = d => { const l = sidereal(d) + p.lon, up = vec(l, p.lat), east = [-Math.sin(l * RAD), Math.cos(l * RAD), 0]; return [dot(v, east), dot(v, cross(up, east)), dot(v, up)]; };
    e.sky = e.at.map(t => stand(e.start + t / 86400)); const a = e.at[0], b = e.at[e.at.length - 1]; e.path = Array.from({ length: 80 }, (_, i) => stand(e.start + (a + (b - a) * i / 79) / 86400));
  }
  stop();
}
const clockOf = t => hhmm(12 + t / 3600);
function nightText() {
  const date = new Date(dateMs($('date').value)).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' }); if (!tonight.length) return `${date}: no frames from ${PLACES[s.place].name}.`;
  const parts = tonight.map(e => `${e.target}, ${e.at.length.toLocaleString('en-US')} ${e.at.length === 1 ? 'frame' : 'frames'}, ${clockOf(e.at[0])} to ${clockOf(e.at[e.at.length - 1])}, ${e.lp ? 'LP on' : 'LP off'}`);
  let gap = [0, 0]; const all = tonight.flatMap(e => e.at).sort((a, b) => a - b); for (let i = 1; i < all.length; i++) if (all[i] - all[i - 1] > gap[0]) gap = [all[i] - all[i - 1], all[i - 1]];
  return `${date}, ${PLACES[s.place].name}: ${parts.join('. ')}.` + (gap[0] > 900 ? ` Longest pause ${Math.round(gap[0] / 60)} min, from ${clockOf(gap[1])}.` : '');
}
function direction(e, clock) { const v = vec(e.ra, e.dec), p = PLACES[s.place], d = e.start + (clock - 12) / 24, l = sidereal(d) + p.lon, up = vec(l, p.lat), east = [-Math.sin(l * RAD), Math.cos(l * RAD), 0]; return { az: Math.atan2(dot(v, east), dot(v, cross(up, east))) / RAD, alt: clamp(Math.asin(dot(v, up)) / RAD - 8, 24, 64) }; }
function pickNight(n) {
  $('versions').hidden = true; noBlink();
  s.place = n.place; $('date').value = n.date; press('places', n.place); const lead = [...n.entries].sort((a, b) => b.at.length - a.at.length)[0]; s.target = Math.max(0, TARGETS.findIndex(t => t[0] === (focus && n.entries.some(e => e.target === focus) ? focus : lead.target)));
  openNight(); const from = 12 + n.entries[0].at[0] / 3600 - 0.2, p = PLACES[n.place], look = direction(n.entries[0], from); $('time').value = from; refresh(); $('say').textContent = nightText();
  fly({ lat: p.lat, lon: p.lon, day: dayFor(from, p), height: 0, zoom: 0, az: look.az, alt: look.alt }, 1800, play);
}
function stepNight(way) {
  const list = nights.filter(n => !focus || n.entries.some(e => e.target === focus)), key = n => n.date + n.place, here = $('date').value + s.place, after = list.filter(n => way > 0 ? key(n) > here : key(n) < here); if (after.length) pickNight(way > 0 ? after[0] : after[after.length - 1]);
}

/* ---- moving around ---- */
let flight = 0, playing = false, follow = true;
const still = () => document.documentElement.hasAttribute('data-reduce-motion') || matchMedia('(prefers-reduced-motion: reduce)').matches;
function sync() { $('height').value = s.height; $('zoom').value = s.zoom; }
function fly(to, ms, then) {
  cancelAnimationFrame(flight); stop(); const from = Object.assign({}, s), t0 = performance.now(), turn = (a, b) => ((b - a + 540) % 360) - 180;
  const step = now => {
    const x = still() ? 1 : clamp((now - t0) / ms, 0, 1), e = x * x * (3 - 2 * x);
    for (const key in to) s[key] = key === 'az' || key === 'lon' ? from[key] + turn(from[key], to[key]) * e : from[key] + (to[key] - from[key]) * (key === 'zoom' ? smooth(0.45, 1, x) : e);
    sync(); draw(); if (x < 1) flight = requestAnimationFrame(step); else { drawChart(); if (then) then(); }
  }; step(t0);
}
function stop() { playing = false; $('play').textContent = tonight.length ? 'Replay the night' : 'Play the night'; $('play').setAttribute('aria-pressed', 'false'); }
const press = (id, n) => [...$(id).querySelectorAll('button')].forEach((b, i) => { b.setAttribute('aria-pressed', i === n); });
function refresh() { drawArchive(); drawBand(); facts(); const up = drawChart(); $('say').textContent = archive.length ? nightText() : up; }
function goTo(i) { s.place = i; press('places', i); const p = PLACES[i]; openNight(); refresh(); fly({ lat: p.lat, lon: p.lon, day: dayFor(+$('time').value, p), az: faceFor(), alt: pitchFor(radii()), zoom: 0 }, 1600); }
/* The zoom at which a target's picture just fits the view */
function closeUp(name) { const p = photoOf(name); if (!p || !p.tall) return 45; const span = 1.12 * Math.max(p.tall, p.wide * H / W, p.wide * 0.5); return clamp(Math.log(span / 70) / Math.log(0.045) * 100, 40, 100); }
let blinking = 0;
function noBlink() { clearInterval(blinking); blinking = 0; $('blink').setAttribute('aria-pressed', 'false'); }
function showVersions() {
  noBlink(); const p = focus && PHOTOS[focus], list = p ? placed(focus) : [], bad = p ? p.versions.filter(v => v.error) : [], waiting = p ? p.versions.length - list.length - bad.length : 0;
  $('versions').hidden = !p || p.versions.length < 2 && !bad.length; if (!p) return;
  if (!list.includes(p.front)) p.front = list[0]; if (!list.includes(p.back) || p.back === p.front) p.back = list.find(v => v !== p.front);
  $('split').value = 100; $('vlist').replaceChildren(...list.map(v => { const b = document.createElement('button'); b.textContent = v.label; b.setAttribute('aria-pressed', v === p.front); b.onclick = () => { noBlink(); turnTo(v); }; return b; }));
  $('compare').hidden = list.length < 2;
  $('unplaced').textContent = [waiting && `Placing ${waiting} more…`, ...bad.map(v => `${v.label}: ${v.error}`)].filter(Boolean).join(' ');
}
function turnTo(v) { const p = PHOTOS[focus]; if (v !== p.front) { p.back = p.front; p.front = v; } [...$('vlist').children].forEach((b, n) => b.setAttribute('aria-pressed', placed(focus)[n] === v)); sharpen(v); if (p.back) sharpen(p.back); redraw(); }
$('split').oninput = () => { noBlink(); redraw(); };
$('blink').onclick = () => { if (blinking) return noBlink(); $('split').value = 100; $('blink').setAttribute('aria-pressed', 'true'); const flip = () => turnTo(PHOTOS[focus].back); flip(); blinking = setInterval(flip, 900); };
$('goto').onchange = () => {
  focus = $('goto').value; drawArchive(); if (!focus) { showVersions(); return; } placeAll(focus); arriving = photoOf(focus) ? '' : focus;
  const last = nights.filter(n => n.entries.some(e => e.target === focus)).pop();
  if (last) { s.place = last.place; press('places', s.place); $('date').value = last.date; const p = PLACES[s.place]; const mine = last.entries.filter(e => e.target === focus), end = 12 + mine[mine.length - 1].at.slice(-1)[0] / 3600 + 0.05, begin = 12 + mine[0].at[0] / 3600; let c = end; while (c > begin && altitude(sunAt(dayFor(c, p)), p, dayFor(c, p)) > -16) c -= 0.05; if (c <= begin) c = end; $('time').value = c; openNight(); refresh(); s.lat = p.lat; s.lon = p.lon; }
  s.target = TARGETS.findIndex(t => t[0] === focus); showVersions(); const t = TARGETS[s.target], v = vec(t[1], t[2]), p = PLACES[s.place], text = drawChart(); $('say').textContent = last ? nightText() : text;
  const usable = d => last || altitude(v, p, d) >= 15 && altitude(sunAt(d), p, d) < -12; let clock = +$('time').value;
  if (!usable(dayFor(clock, p))) { let best = -1; for (let c = 12; c <= 36; c += 0.1) { const d = dayFor(c, p), a = altitude(v, p, d); if (altitude(sunAt(d), p, d) < -12 && a > best) { best = a; clock = c; } } if (best < 3) { $('say').textContent = `${t[0]} isn't up from ${p.name} on this night. ` + text; redraw(); return; } $('time').value = clock; clock = +$('time').value; $('say').textContent = `Moved to ${hhmm(clock)}, when ${t[0]} is highest in the dark. ` + text; }
  const day = dayFor(clock, p), lst = sidereal(day) + p.lon, H1 = (lst - t[1]) * RAD, la = p.lat * RAD, de = t[2] * RAD;
  const az = Math.atan2(-Math.cos(de) * Math.sin(H1), Math.sin(de) * Math.cos(la) - Math.cos(de) * Math.cos(H1) * Math.sin(la)) / RAD;
  fly({ day, height: 0, az, alt: altitude(v, p, day), zoom: closeUp(t[0]) }, s.height > 5 ? 4200 : 2200);
};
$('prev').onclick = () => stepNight(-1); $('next').onclick = () => stepNight(1);
$('archive').onclick = e => {
  const box = $('archive').getBoundingClientRect(), day = strip.t0 + (e.clientX - box.left - strip.x0) / (strip.w - strip.x0 - 6) * (strip.t1 - strip.t0) - DAY / 2, row = rows[clamp(Math.floor((e.clientY - box.top) / 56), 0, rows.length - 1)];
  const best = nights.map(n => [Math.abs(dateMs(n.date) - day) / DAY + (n.place === row ? 0 : 2), n]).sort((a, b) => a[0] - b[0])[0]; if (best) pickNight(best[1]);
};
$('time').oninput = () => { cancelAnimationFrame(flight); stop(); s.day = dayFor(+$('time').value, PLACES[s.place]); redraw(); drawChart(); };
$('date').onchange = () => { openNight(); s.day = dayFor(+$('time').value, PLACES[s.place]); refresh(); redraw(); };
$('height').oninput = () => { cancelAnimationFrame(flight); s.height = +$('height').value; s.alt = pitchFor(radii()); s.az = faceFor(); s.zoom = 0; sync(); redraw(); };
$('zoom').oninput = () => { cancelAnimationFrame(flight); s.zoom = +$('zoom').value; redraw(); };
$('full').onchange = redraw;
/* Plays the frames of the chosen night, or the whole day where there are none */
function play() {
  cancelAnimationFrame(flight); let from = 12, to = 36, clock = +$('time').value;
  if (tonight.length) { from = 12 + Math.min(...tonight.map(e => e.at[0])) / 3600 - 0.2; to = 12 + Math.max(...tonight.map(e => e.at[e.at.length - 1])) / 3600 + 0.15; }
  if (clock < from || clock > to - 0.1) clock = from;
  const show = c => { $('time').value = c; s.day = dayFor(c, PLACES[s.place]); }, rate = tonight.length ? clamp((to - from) / 24, 0.06, 0.5) : 0.8;
  if (still()) { show(to); draw(); drawChart(); return; }
  playing = follow = true; $('play').textContent = 'Pause'; $('play').setAttribute('aria-pressed', 'true'); let last = performance.now();
  const step = now => {
    if (!playing) return; const dt = Math.min(0.1, (now - last) / 1000); last = now; clock += dt * rate; if (clock >= to) { clock = to; stop(); } show(clock);
    const e = tonight.filter(e => 12 + e.at[0] / 3600 <= clock + 0.05).pop() || tonight[0];
    if (e && follow && s.height === 0) { const look = direction(e, clock), ease = 1 - Math.exp(-dt * 1.6); s.az += (((look.az - s.az + 540) % 360) - 180) * ease; s.alt += (look.alt - s.alt) * ease; }
    draw(); drawChart(); if (playing) requestAnimationFrame(step);
  }; requestAnimationFrame(step);
}
$('play').onclick = () => playing ? stop() : play();
const fingers = new Map();
function pan(dx, dy) { follow = false; const k = 1 / (cam.scale * RAD) / 1; s.az -= dx * k / Math.max(0.25, Math.cos(s.alt * RAD)); s.alt = clamp(s.alt + dy * k, -88, 88); redraw(); }
function zoomBy(d) { s.zoom = clamp(s.zoom + d, 0, 100); sync(); redraw(); }
canvas.onpointerdown = e => { cancelAnimationFrame(flight); fingers.set(e.pointerId, [e.clientX, e.clientY]); canvas.setPointerCapture(e.pointerId); };
canvas.onpointermove = e => {
  const was = fingers.get(e.pointerId); if (!was) return; const spread = () => { const [a, b] = [...fingers.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]); }, before = fingers.size === 2 ? spread() : 0;
  fingers.set(e.pointerId, [e.clientX, e.clientY]); if (fingers.size === 2) zoomBy(Math.log(spread() / Math.max(1, before)) * 32); else pan(e.clientX - was[0], e.clientY - was[1]);
};
canvas.onpointerup = canvas.onpointercancel = e => fingers.delete(e.pointerId);
canvas.addEventListener('wheel', e => { e.preventDefault(); cancelAnimationFrame(flight); zoomBy(-e.deltaY * 0.06); }, { passive: false });
canvas.onkeydown = e => { const m = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key]; if (m) { e.preventDefault(); pan(...m); } else if (e.key === '+' || e.key === '=') zoomBy(6); else if (e.key === '-') zoomBy(-6); };

/* ---- start ---- */
const starColour = bv => bv < 0 ? '#b9ceff' : bv < 0.3 ? '#dfe8ff' : bv < 0.7 ? '#fffaf0' : bv < 1.2 ? '#ffe6c2' : '#ffc79a';
/* Pictures are found their places one or two at a time (the first time can mean reading a large stack): the best
   version of every target, then the others of a target when it is chosen. A version that fails gives way to the next. */
const queue = []; let working = 0;
function later(job, first) { queue[first ? 'unshift' : 'push'](job); pump(); }
function pump() { while (working < 2 && queue.length && root.isConnected) { working++; queue.shift()().catch(() => {}).finally(() => { working--; pump(); progressNote(); }); } progressNote(); }
function progressNote() { const n = queue.length + working; $('placing').textContent = n ? `Placing pictures, ${n} to go` : ''; }
async function findPlace(v) {
  if (v.corners || v.error || v.busy) return !!v.corners; v.busy = true; let why = '';
  try {
    for (const path of v.paths) {
      const r = await fetch(`/api/explore/place?target=${encodeURIComponent(v.target)}&path=${encodeURIComponent(path)}`), d = r.ok ? await r.json() : { error: 'The picture could not be read.' };
      if (d.corners) { const c = d.corners.map(a => vec(a[0], a[1])), side = (a, b) => Math.acos(clamp(dot(a, b), -1, 1)) / RAD; Object.assign(v, { path, corners: d.corners, wide: side(c[0], c[1]), tall: side(c[1], c[2]) }); break; }
      why = why || d.error;
    }
    if (!v.corners) v.error = why; else picture(v, 360).then(im => { if (!v.image) v.image = im; redraw(); }, () => {});
  } finally { v.busy = false; }
  if (focus && PHOTOS[focus] && PHOTOS[focus].versions.includes(v)) { showVersions(); if (v.corners && arriving === focus && root.isConnected) { arriving = ''; fly({ zoom: closeUp(focus) }, 1500); } } redraw(); return !!v.corners;
}
const placeBest = (name, id) => later(async () => { for (const v of PHOTOS[name].versions) if (await findPlace(v)) { borrowed(name, id); break; } });
const option = (v, t) => { const o = document.createElement('option'); o.value = v; o.textContent = t; return o; };
/* A target with pictures but no frames of its own joins the list once its picture has shown where it is */
function borrowed(name, id) {
  const p = photoOf(name); if (!p || TARGETS.some(t => t[0] === name)) return; const m = unit(p.corners.map(c => vec(c[0], c[1])).reduce((a, b) => add(a, 1, b, 1)));
  TARGETS.push([name, (Math.atan2(m[1], m[0]) / RAD + 360) % 360, Math.asin(m[2]) / RAD, 0, id]); $('goto').append(option(name, name)); redraw();
}
function placeAll(name) { if (PHOTOS[name]) for (const v of [...PHOTOS[name].versions].reverse()) if (!v.corners && !v.error) later(() => findPlace(v), true); }

/* The archive as the server describes it; what was already placed is kept when it is read again. */
function take(d) {
  const good = zone => { try { new Intl.DateTimeFormat('en-US', { timeZone: zone }); return zone; } catch { return 'UTC'; } }, had = {}, was = PLACES[s.place], old = TARGETS[s.target];
  for (const n in PHOTOS) for (const v of PHOTOS[n].versions) had[v.target + v.paths] = v;
  PLACES = d.places.map(p => ({ tag: p.tag, name: p.name, short: p.name.split(',')[0], lat: p.lat, lon: p.lon, zone: good(p.tz), face: p.lat < 0 ? 0 : 180 }));
  const count = {}, name = {}, byTag = Object.fromEntries(PLACES.map(p => [p.tag, p.short])); d.targets.forEach(t => { count[t.label] = (count[t.label] || 0) + 1; }); d.targets.forEach(t => { name[t.id] = count[t.label] > 1 ? t.id : t.label; });
  archive = d.entries.map(e => { let t = 0; const at = e.t.map(x => t += x); return Object.assign(e, { target: name[e.target], id: e.target, at, start: dayOn(e.night, 12, PLACES[e.place]) }); });
  const by = {}, sky = {}; for (const e of archive) { const k = e.night + e.place, h = e.at.length * e.exp / 3600; (by[k] = by[k] || { date: e.night, place: e.place, hours: 0, entries: [] }).entries.push(e); by[k].hours += h; (sky[e.target] = sky[e.target] || [e.target, e.ra, e.dec, 0, e.id])[3] += h; }
  nights = Object.values(by).sort((a, b) => a.date + a.place < b.date + b.place ? -1 : 1); TARGETS = Object.values(sky).sort((a, b) => b[3] - a[3]); rows = PLACES.map((p, i) => i).filter(i => nights.some(n => n.place === i));
  const fronts = {}; for (const n in PHOTOS) fronts[n] = PHOTOS[n]; PHOTOS = {};
  for (const t of d.targets) {
    const seen = {}; const list = t.versions.map(v => {
      const when = v.date ? new Date(v.date + 'T00:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }) : '';
      let l = [v.sites.map(x => byTag[x] || x).join(' and '), when].filter(Boolean).join(', ') || v.paths[0].split('/').pop(); if (v.kind !== 'Finished image') l += v.kind === 'Siril stack' ? ' (Siril)' : ' (Seestar)';
      seen[l] = (seen[l] || 0) + 1; if (seen[l] > 1) l += ` no. ${seen[l]}`; return Object.assign(had[t.id + v.paths] || {}, { error: '' }, v, { target: t.id, label: l });
    });
    if (list.length) { const o = fronts[name[t.id]] || {}; PHOTOS[name[t.id]] = { versions: list, front: list.includes(o.front) ? o.front : undefined, back: list.includes(o.back) ? o.back : undefined }; }
  }
  s.place = Math.max(0, PLACES.findIndex(p => was && p.tag === was.tag));
  $('places').replaceChildren(...PLACES.map((p, i) => { const b = document.createElement('button'); b.textContent = p.short; b.onclick = () => goTo(i); return b; }));
  $('goto').replaceChildren(option('', 'All targets'), ...TARGETS.map(t => option(t[0], `${t[0]}, ${t[3] < 10 ? t[3].toFixed(1) : Math.round(t[3])} h`))); 
  const c = document.createElement('canvas').getContext('2d'); c.font = '13px system-ui, sans-serif'; gutter = Math.min(130, Math.ceil(Math.max(40, ...PLACES.map(p => c.measureText(p.short).width))) + 12);
  PLACES.forEach(p => { while (p.short.length > 3 && c.measureText(p.short).width > gutter - 10) p.short = p.short.slice(0, -2) + '…'; });
  $('archive').style.height = 56 * rows.length + 20 + 'px'; $('chart').style.height = 50 * PLACES.length + 40 + 'px';
  queue.length = 0; const ids = Object.fromEntries(d.targets.map(t => [name[t.id], t.id]));
  for (const n of [...new Set([...TARGETS.map(t => t[0]), ...Object.keys(PHOTOS)])]) if (PHOTOS[n]) { if (placed(n).length) borrowed(n, ids[n]); else placeBest(n, ids[n]); }
  s.target = Math.max(0, TARGETS.findIndex(t => old && t[0] === old[0])); if (!TARGETS.some(t => t[0] === focus)) focus = ''; $('goto').value = focus;
}

/* A target chosen before its picture was placed: zoom to fit once it is, unless you have moved since */
let arriving = '';
root.addEventListener('pointerdown', () => { arriving = ''; }); root.addEventListener('wheel', () => { arriving = ''; }, { passive: true }); root.addEventListener('keydown', () => { arriving = ''; });
let started = false, asked = 0, site = null;
/* Reads the archive and shows it. Runs each time the page is opened or the archive changed. */
async function load(want, tag) {
  const mine = ++asked; let d;
  try { const r = await fetch('/api/explore', { cache: 'no-store' }); if (!r.ok) throw new Error(await r.text()); d = await r.json(); } catch (e) { if (mine === asked) $('say').textContent = `Could not read the archive: ${e.message}`; return; }
  if (mine !== asked) return;
  if (!d.places.length || !d.entries.length) { $('body').hidden = true; $('empty').hidden = false; $('empty').textContent = d.places.length ? 'No light frames from a site with coordinates yet.' : 'This page needs to know where your telescopes are: add the coordinates to _tools/sites.tsv (see the README).'; return; }
  $('body').hidden = false; $('empty').hidden = true; take(d);
  const chosen = PLACES.findIndex(p => p.tag === tag);
  if (!started) {
    started = true; const last = nights.filter(n => chosen < 0 || n.place === chosen).pop() || nights[nights.length - 1]; s.place = chosen >= 0 ? chosen : last.place; $('date').value = last.date;
    s.target = Math.max(0, TARGETS.findIndex(t => t[0] === last.entries[0].target)); const p = PLACES[s.place]; Object.assign(s, { lat: p.lat, lon: p.lon, day: dayFor(28, p), alt: pitchFor(radii()), az: faceFor() });
    try { earth = makeEarth(); } catch (e) { earth = null; } if (!earth) $('noearth').hidden = false;
    fetch('/static/explore/stars.json').then(r => r.json()).then(d => { stars = d.stars.map(a => [vec(a[0], a[1]), a[2], starColour(a[3])]); lines = d.lines.map(l => l.map(p => vec(p[0], p[1]))); redraw(); }).catch(() => { $('say').textContent = 'The star catalogue did not load.'; });
  } else if (chosen >= 0 && tag !== site) s.place = chosen;
  const moved = tag !== site; site = tag; press('places', s.place); openNight(); showVersions(); refresh(); redraw();
  const t = want && TARGETS.find(t => t[4] === want); if (t) { $('goto').value = t[0]; $('goto').onchange(); } else if (moved && chosen >= 0) goTo(s.place);
}
new ResizeObserver(() => { if (canvas.clientWidth && PLACES.length) { drawArchive(); drawBand(); drawChart(); redraw(); } }).observe(canvas);
return { load, pause() { stop(); noBlink(); cancelAnimationFrame(flight); }, resume: pump };
}

return {
  /* Puts the page in `slot`; `target` is a folder name to fly to, `tag` the site chosen at the top ('' is home, null all). */
  show(slot, target, tag) {
    if (!root) { root = document.createElement('section'); root.className = 'explore'; root.setAttribute('aria-label', 'The sky and the Earth from one place, at any time'); root.innerHTML = MARKUP; slot.append(root); view = build(); } else { slot.append(root); view.resume(); }
    view.load(target, tag);
  },
  leave() { if (view) view.pause(); },
};
})();
