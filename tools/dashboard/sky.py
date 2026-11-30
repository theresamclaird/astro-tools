"""Night planning for the dashboard: Sun, Moon and targets for each observing site.

Low-precision formulas (Astronomical Almanac / Meeus): the Sun to about 0.01
deg, the Moon to about 0.3 deg. Rise, set and twilight times come out within
a minute or two - enough to plan a night, not to point a telescope.

A night is named by its evening date and runs local noon to local noon. Each
night is sampled every few minutes; event times are interpolated between
samples. "Dark" means astronomical darkness (Sun below -18 deg) with the Moon
below the horizon.
"""
import datetime
import math
import os
import re
from zoneinfo import ZoneInfo

D2R = math.pi / 180
STEP_MIN = 5
DARK_SUN = -18.0                # astronomical twilight
SUN_HORIZON = -0.833            # refraction + semi-diameter
GOOD_ALT = 30.0                 # "usable" altitude for a target
SOLAR_SYSTEM = re.compile(r"^(moon|lunar|sun|solar|mercury|venus|mars|jupiter|saturn|uranus|neptune|pluto)\b", re.I)
J2000 = 2451545.0


def jd(dt_utc):
    return (dt_utc - datetime.datetime(2000, 1, 1, 12, tzinfo=datetime.timezone.utc)).total_seconds() / 86400 + J2000


def _norm(a):
    return a % 360.0


def sun_ecl(j):
    n = j - J2000
    L = _norm(280.460 + 0.9856474 * n)
    g = _norm(357.528 + 0.9856003 * n) * D2R
    lam = _norm(L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    return lam, 0.0


def moon_ecl(j):
    """Ecliptic longitude, latitude (deg) and horizontal parallax (deg) of the Moon."""
    T = (j - J2000) / 36525
    s = lambda a, b: math.sin((a + b * T) * D2R)
    c = lambda a, b: math.cos((a + b * T) * D2R)
    lam = (218.32 + 481267.881 * T + 6.29 * s(134.9, 477198.85) - 1.27 * s(259.2, -413335.38)
           + 0.66 * s(235.7, 890534.23) + 0.21 * s(269.9, 954397.70) - 0.19 * s(357.5, 35999.05)
           - 0.11 * s(186.6, 966404.05))
    beta = (5.13 * s(93.3, 483202.03) + 0.28 * s(228.2, 960400.87) - 0.28 * s(318.3, 6003.18)
            - 0.17 * s(217.6, -407332.20))
    par = (0.9508 + 0.0518 * c(134.9, 477198.85) + 0.0095 * c(259.2, -413335.38)
           + 0.0078 * c(235.7, 890534.23) + 0.0028 * c(269.9, 954397.70))
    return _norm(lam), beta, par


def ecl_to_eq(lam, beta, j):
    eps = (23.439 - 0.0000004 * (j - J2000)) * D2R
    l, b = lam * D2R, beta * D2R
    ra = math.atan2(math.sin(l) * math.cos(eps) - math.tan(b) * math.sin(eps), math.cos(l))
    dec = math.asin(math.sin(b) * math.cos(eps) + math.cos(b) * math.sin(eps) * math.sin(l))
    return _norm(ra / D2R), dec / D2R


def lst(j, lon):
    return _norm(280.46061837 + 360.98564736629 * (j - J2000) + lon)


def altitude(ra, dec, j, lat, lon):
    H = (lst(j, lon) - ra) * D2R
    d, p = dec * D2R, lat * D2R
    return math.asin(math.sin(p) * math.sin(d) + math.cos(p) * math.cos(d) * math.cos(H)) / D2R


def hour_angle(ra, j, lon):
    """Hour angle in degrees, -180..180 (0 = on the meridian)."""
    return (lst(j, lon) - ra + 180) % 360 - 180


def separation(ra1, dec1, ra2, dec2):
    a = (math.sin(dec1 * D2R) * math.sin(dec2 * D2R)
         + math.cos(dec1 * D2R) * math.cos(dec2 * D2R) * math.cos((ra1 - ra2) * D2R))
    return math.acos(max(-1.0, min(1.0, a))) / D2R


def moon_phase(j):
    """Illuminated fraction (0..1), waxing?, and age in days since new."""
    ls, _ = sun_ecl(j)
    lm, bm, _ = moon_ecl(j)
    elong = math.acos(math.cos(bm * D2R) * math.cos((lm - ls) * D2R)) / D2R
    frac = (1 - math.cos(elong * D2R)) / 2
    d = _norm(lm - ls)
    return frac, d < 180, d / 360 * 29.530589


def phase_name(frac, waxing):
    if frac < 0.03:
        return "New Moon"
    if frac > 0.97:
        return "Full Moon"
    if abs(frac - 0.5) < 0.04:
        return "First quarter" if waxing else "Last quarter"
    return ("Waxing " if waxing else "Waning ") + ("crescent" if frac < 0.5 else "gibbous")


def principal_phases(start, days):
    """Dates (UTC datetimes) of new, first quarter, full and last quarter Moon in a range (Meeus mean phases)."""
    out = []
    j0 = jd(start)
    k = math.floor((j0 - 2451550.09766) / 29.530588861) - 1
    while True:
        for f, name in ((0, "New Moon"), (0.25, "First quarter"), (0.5, "Full Moon"), (0.75, "Last quarter")):
            kk = k + f
            T = kk / 1236.85
            jde = 2451550.09766 + 29.530588861 * kk + 0.00015437 * T * T
            t = datetime.datetime(2000, 1, 1, 12, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=jde - J2000)
            if t > start + datetime.timedelta(days=days):
                return out
            if t >= start - datetime.timedelta(days=1):
                out.append((t, name))
        k += 1


def _crossings(times, values, level):
    """Times where values cross level, linearly interpolated; each with 'up' or 'down'."""
    out = []
    for i in range(1, len(values)):
        a, b = values[i - 1] - level, values[i] - level
        if (a < 0) != (b < 0):
            f = a / (a - b)
            out.append((times[i - 1] + (times[i] - times[i - 1]) * f, "up" if b >= 0 else "down"))
    return out


def _below(times, values, level):
    """Intervals where values < level, with ends interpolated between samples."""
    cross = _crossings(times, values, level)
    out, start = [], times[0] if values[0] < level else None
    for t, d in cross:
        if d == "down":
            start = t
        elif start is not None:
            out.append((start, t))
            start = None
    if start is not None:
        out.append((start, times[-1]))
    return out


def _intersect(a, b):
    out = []
    for s1, e1 in a:
        for s2, e2 in b:
            s, e = max(s1, s2), min(e1, e2)
            if e > s:
                out.append((s, e))
    return sorted(out)


# ---- moonlight and the planner ----
DEFAULT_SQM = 21.0          # natural dark-sky brightness (mag/arcsec^2) when a site gives none
LP_MOON = 0.15              # how much the LP (dual-band) filter cuts moonlight relative to the dark-sky background
SWITCH = 0.80               # a broadband target leads the night when it gets this share of its moonless value
EXTINCTION = 0.172          # V-band extinction (mag/airmass) at a good site
WORTH = 0.5                 # a moment counts towards a target's window when it is at least this efficient
MIN_EQ = 0.5                # equivalent hours a target needs to be suggested at all


def _airmass(z):
    return (1 - 0.96 * math.sin(z * D2R) ** 2) ** -0.5


def moon_sky(alpha, rho, zm, z, k=EXTINCTION):
    """Moonlit sky brightness (nanoLamberts) at zenith distance z, Krisciunas & Schaefer (1991).

    alpha: Moon phase angle (0 full, 180 new); rho: Moon-target separation; zm: Moon zenith distance (deg)."""
    if zm >= 90:
        return 0.0
    I = 10 ** (-0.4 * (3.84 + 0.026 * abs(alpha) + 4e-9 * alpha ** 4))
    f = 10 ** 5.36 * (1.06 + math.cos(rho * D2R) ** 2) + 10 ** (6.15 - rho / 40)
    return f * I * 10 ** (-0.4 * k * _airmass(zm)) * (1 - 10 ** (-0.4 * k * _airmass(z)))


def dark_sky(sqm, z, k=EXTINCTION):
    """Moonless sky brightness (nanoLamberts) at zenith distance z for a site of zenith brightness sqm."""
    b0 = 34.08 * math.exp(20.7233 - 0.92104 * sqm)
    x = _airmass(z)
    return b0 * 10 ** (-0.4 * k * (x - 1)) * x


def _runs(flags):
    """[(start, end)] index ranges where flags are true (end exclusive)."""
    out, s = [], None
    for i, f in enumerate(flags + [False]):
        if f and s is None:
            s = i
        elif not f and s is not None:
            out.append((s, i))
            s = None
    return out


def plan_night(times, effs, ids, types, threshold=SWITCH, labels=None):
    """Suggest a primary and a secondary target for one night.

    effs: id -> per-moment efficiency (0 when the target is below 30 deg or it is not dark), by the target's type.
    ids are in priority order. The primary is the first broadband target that reaches `threshold` of its moonless
    value, else the first LP target worth MIN_EQ hours; the secondary is the first of the rest with at least an hour
    (else the best) in the dark time the primary leaves."""
    step_h = STEP_MIN / 60
    name = lambda i: (labels or {}).get(i, i)
    cand = [i for i in ids if i in effs]
    if not cand:
        return None
    eq = {i: sum(effs[i]) * step_h for i in cand}
    potential = {i: sum(1 for e in effs[i] if e > 0) * step_h for i in cand}
    quality = {i: (eq[i] / potential[i]) if potential[i] else 0 for i in cand}
    bb = [i for i in cand if types.get(i) != "lp" and potential[i] >= 1 and quality[i] >= threshold and eq[i] >= MIN_EQ]
    lp = [i for i in cand if types.get(i) == "lp" and eq[i] >= MIN_EQ]
    if bb:
        primary = bb[0]
        why = "broadband: %d%% of its moonless value" % round(quality[primary] * 100)
    elif lp:
        primary = lp[0]
        best_bb = max((i for i in cand if types.get(i) != "lp" and potential[i] >= 1), key=lambda i: quality[i], default=None)
        why = ("Moon too bright for broadband (%s: %d%%)" % (name(best_bb), round(quality[best_bb] * 100))) if best_bb else "LP target"
    else:
        rest = [i for i in cand if eq[i] >= MIN_EQ]
        if not rest:
            return {"primary": None, "secondary": None, "why": "no target gets %.1f equivalent hours" % MIN_EQ}
        primary = max(rest, key=lambda i: eq[i])
        why = "best available"
    # The primary's window: its longest stretch worth imaging
    runs = _runs([e >= WORTH for e in effs[primary]]) or _runs([e > 0 for e in effs[primary]])
    a, b = max(runs, key=lambda r: sum(effs[primary][r[0]:r[1]]))
    taken = set(range(a, b))
    pick = lambda i, s, e: {"id": i, "type": types.get(i, "broadband"), "start": times[s].isoformat(),
                            "end": times[min(e, len(times) - 1)].isoformat(),
                            "eq_hours": round(sum(effs[i][s:e]) * step_h, 2), "quality": round(quality[i], 2)}
    out = {"primary": pick(primary, a, b), "secondary": None, "why": why}
    options = []                       # (target's priority, hours, id, start, end): its best stretch outside the primary
    for rank, i in enumerate(cand):
        if i == primary:
            continue
        free = [e if k not in taken else 0 for k, e in enumerate(effs[i])]
        stretches = [(sum(free[s:e]) * step_h, s, e) for s, e in _runs([x >= WORTH for x in free])]
        if stretches:
            v, s, e = max(stretches)
            if v >= MIN_EQ:
                options.append((rank, v, i, s, e))
    first = next((o for o in options if o[1] >= 1.0), None) or max(options, key=lambda o: o[1], default=None)
    if first:
        out["secondary"] = pick(first[2], first[3], first[4])
    return out


def night(site, date, targets, sqm=None, lp_moon=LP_MOON, plan_ids=(), types=None, threshold=SWITCH):
    """One night (evening date) at a site: Sun, Moon, dark windows, each target's visibility, and a plan.

    Each target gets equivalent dark hours: time above GOOD_ALT in astronomical dark, each moment weighted by
    dark-sky / (dark-sky + moonlight) brightness behind it - broadband (eq_bb) and through the LP filter (eq_lp,
    moonlight scaled by lp_moon). types: id -> "broadband" | "lp"."""
    tz = ZoneInfo(site["tz"])
    lat, lon = site["lat"], site["lon"]
    sqm = sqm or site.get("sqm") or DEFAULT_SQM
    types = types or {}
    t0 = datetime.datetime(date.year, date.month, date.day, 12, tzinfo=tz)
    times, sun, moon, moon_pos, alpha = [], [], [], [], []
    for i in range(0, 24 * 60 // STEP_MIN + 1):
        t = t0 + datetime.timedelta(minutes=i * STEP_MIN)
        j = jd(t.astimezone(datetime.timezone.utc))
        ls, _ = sun_ecl(j)
        sra, sdec = ecl_to_eq(ls, 0.0, j)
        lm, bm, par = moon_ecl(j)
        mra, mdec = ecl_to_eq(lm, bm, j)
        times.append(t)
        sun.append(altitude(sra, sdec, j, lat, lon))
        h = altitude(mra, mdec, j, lat, lon)
        moon.append(h - par * math.cos(h * D2R))          # topocentric (parallax is ~1 deg)
        moon_pos.append((mra, mdec))
        alpha.append(180 - math.acos(math.cos(bm * D2R) * math.cos((lm - ls) * D2R)) / D2R)
    sunset = next((t for t, d in _crossings(times, sun, SUN_HORIZON) if d == "down"), None)
    sunrise = next((t for t, d in reversed(_crossings(times, sun, SUN_HORIZON)) if d == "up"), None)
    dusk = next((t for t, d in _crossings(times, sun, DARK_SUN) if d == "down"), None)
    dawn = next((t for t, d in reversed(_crossings(times, sun, DARK_SUN)) if d == "up"), None)
    moon_events = [{"time": t.isoformat(), "event": "rise" if d == "up" else "set"}
                   for t, d in _crossings(times, moon, -0.583)]
    dark_flags = [s < DARK_SUN for s in sun]
    moonless = [s < DARK_SUN and m < -0.583 for s, m in zip(sun, moon)]
    dark = _below(times, sun, DARK_SUN)
    windows = _intersect(dark, _below(times, moon, -0.583))
    hours = lambda iv: sum((b - a).total_seconds() for a, b in iv) / 3600
    mid = (dusk + (dawn - dusk) / 2) if dusk and dawn else t0 + datetime.timedelta(hours=12)
    jm = jd(mid.astimezone(datetime.timezone.utc))
    frac, waxing, age = moon_phase(jm)
    mra, mdec = ecl_to_eq(*moon_ecl(jm)[:2], jm)

    tgt, effs = [], {}
    js = [jd(t.astimezone(datetime.timezone.utc)) for t in times]
    lsts = [lst(j, lon) for j in js]
    sp, cp = math.sin(lat * D2R), math.cos(lat * D2R)
    step_h = STEP_MIN / 60
    for tg in targets:
        sd, cd = math.sin(tg["dec"] * D2R), math.cos(tg["dec"] * D2R)
        has = [(L - tg["ra"] + 180) % 360 - 180 for L in lsts]          # hour angle, -180..180
        alts = [math.asin(sp * sd + cp * cd * math.cos(h * D2R)) / D2R for h in has]
        good_dark = sum(1 for a, s in zip(alts, dark_flags) if s and a >= GOOD_ALT) * step_h
        good_moonless = sum(1 for a, s in zip(alts, moonless) if s and a >= GOOD_ALT) * step_h
        e_bb, e_lp = [], []
        for k, (a, d) in enumerate(zip(alts, dark_flags)):
            if not d or a < GOOD_ALT:
                e_bb.append(0.0)
                e_lp.append(0.0)
                continue
            z = 90 - a
            bd = dark_sky(sqm, z)
            bm_ = moon_sky(alpha[k], separation(tg["ra"], tg["dec"], *moon_pos[k]), 90 - moon[k], z) if moon[k] > -0.583 else 0.0
            e_bb.append(bd / (bd + bm_))
            e_lp.append(bd / (bd + lp_moon * bm_))
        typ = types.get(tg["id"], "broadband")
        effs[tg["id"]] = e_lp if typ == "lp" else e_bb
        transit = None                                                  # hour angle passing 0 during the night
        for i in range(1, len(has)):
            if has[i - 1] < 0 <= has[i] and has[i] - has[i - 1] < 90:
                f = -has[i - 1] / (has[i] - has[i - 1])
                transit = times[i - 1] + (times[i] - times[i - 1]) * f
                break
        eq_bb, eq_lp = sum(e_bb) * step_h, sum(e_lp) * step_h
        eq = eq_lp if typ == "lp" else eq_bb
        tgt.append({
            "id": tg["id"], "type": typ, "transit": transit.isoformat() if transit else None,
            "transit_alt": round(90 - abs(lat - tg["dec"]), 1),
            "max_alt_dark": round(max((a for a, s in zip(alts, dark_flags) if s), default=-90), 1),
            "hours_dark": round(good_dark, 2), "hours_moonless": round(good_moonless, 2),
            "eq_bb": round(eq_bb, 2), "eq_lp": round(eq_lp, 2), "eq": round(eq, 2),
            "quality": round(eq / good_dark, 2) if good_dark else 0,
            "moon_sep": round(separation(tg["ra"], tg["dec"], mra, mdec), 1),
        })
    iso = lambda t: t.isoformat() if t else None
    return {
        "date": date.isoformat(), "sunset": iso(sunset), "sunrise": iso(sunrise), "dusk": iso(dusk), "dawn": iso(dawn),
        "dark": [[iso(a), iso(b)] for a, b in dark], "windows": [[iso(a), iso(b)] for a, b in windows],
        "dark_hours": round(hours(dark), 2), "moonless_hours": round(hours(windows), 2),
        "moon": {"illumination": round(frac, 3), "waxing": waxing, "age": round(age, 1), "phase": phase_name(frac, waxing),
                 "events": moon_events},
        "sqm": sqm, "targets": tgt,
        "plan": plan_night(times, effs, list(plan_ids), types, threshold,
                           {t["id"]: t.get("label", t["id"]) for t in targets}) if plan_ids else None,
    }


def curves(site, date, targets, step=10):
    """Altitude of the Sun, Moon and each target through one night, for the chart."""
    tz = ZoneInfo(site["tz"])
    t0 = datetime.datetime(date.year, date.month, date.day, 12, tzinfo=tz)
    out = {"times": [], "sun": [], "moon": [], "targets": {t["id"]: [] for t in targets}}
    for i in range(0, 24 * 60 // step + 1):
        t = t0 + datetime.timedelta(minutes=i * step)
        j = jd(t.astimezone(datetime.timezone.utc))
        sra, sdec = ecl_to_eq(*sun_ecl(j), j)
        lm, bm, par = moon_ecl(j)
        mra, mdec = ecl_to_eq(lm, bm, j)
        h = altitude(mra, mdec, j, site["lat"], site["lon"])
        out["times"].append(t.isoformat())
        out["sun"].append(round(altitude(sra, sdec, j, site["lat"], site["lon"]), 2))
        out["moon"].append(round(h - par * math.cos(h * D2R), 2))
        for tg in targets:
            out["targets"][tg["id"]].append(round(altitude(tg["ra"], tg["dec"], j, site["lat"], site["lon"]), 2))
    return out


def fits_radec(path):
    """RA, Dec (deg) from a FITS header, or None."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(2880 * 4).decode("latin1", "replace")
    except OSError:
        return None
    vals = {}
    for i in range(0, len(head), 80):
        card = head[i:i + 80]
        key = card[:8].strip()
        if key == "END":
            break
        if key in ("RA", "DEC") and card[8:10] == "= ":
            try:
                vals[key] = float(card[10:].split("/")[0].strip().strip("'"))
            except ValueError:
                pass
    return (vals["RA"], vals["DEC"]) if "RA" in vals and "DEC" in vals else None


def target_coords(archive, targets):
    """[{id, label, ra, dec}] for fixed targets, from a frame of each target's longest session."""
    out = []
    for t in targets:
        if SOLAR_SYSTEM.match(t["id"]) or SOLAR_SYSTEM.match(t.get("common") or ""):
            continue
        sess = sorted(t["sessions"], key=lambda s: -s["frames"])
        for s in sess:
            folder = os.path.join(archive, s["path"])
            try:
                names = sorted(n for n in os.listdir(folder) if n.startswith("Light_") and n.endswith(".fit"))
            except OSError:
                continue
            if not names:
                continue
            rd = fits_radec(os.path.join(folder, names[len(names) // 2]))
            if rd:
                out.append({"id": t["id"], "label": t["label"], "common": t.get("common", ""),
                            "ra": round(rd[0], 4), "dec": round(rd[1], 4)})
                break
    return out
