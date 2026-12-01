"""Weather for the Sky page: hourly forecast, satellite loop frames, radar and Clear Sky Chart per site.

Free sources, no keys:
  forecast   Open-Meteo (https://open-meteo.com, CC BY 4.0): cloud cover (total, low, mid, high),
             chance of precipitation, humidity, temperature, dew point, wind - hourly, worldwide.
  satellite  NASA GIBS (https://gibs.earthdata.nasa.gov): GOES-East, GOES-West and Himawari imagery
             every 10 minutes as map tiles, so a loop can be centred on any site with an exact marker.
  radar      NOAA NWS (https://radar.weather.gov): the nearest radar's loop, for US sites.
  chart      Clear Sky Chart (https://www.cleardarksky.com), when site-names.tsv gives the chart's key.

Coordinates sent out are rounded to 0.1 degree (about 10 km): plenty for weather.
Everything is cached in memory and on disk; when a source fails the last good answer is kept, marked stale.
"""
import datetime
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

UA = "astro-tools-dashboard"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
GIBS = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best"
NWS_POINTS = "https://api.weather.gov/points/%.1f,%.1f"
HOURLY = ["cloud_cover", "cloud_cover_low", "cloud_cover_mid", "cloud_cover_high", "precipitation_probability",
          "relative_humidity_2m", "temperature_2m", "dew_point_2m", "wind_speed_10m", "wind_gusts_10m"]
FORECAST_DAYS = 8
FORECAST_TTL = 30 * 60        # Open-Meteo updates its models hourly at most
FRAMES_TTL = 5 * 60           # GIBS adds a frame every 10 minutes, 20-60 minutes behind real time
RADAR_TTL = 30 * 86400        # a site's nearest radar does not change
LOOP_HOURS = 3                # satellite loop length
LOOP_STEP = 20                # minutes between loop frames (GIBS has every 10)
ZOOM = 6                      # map zoom of the loop: about 2 km per pixel, a 1,300-1,600 km wide view
TILE_TTL = 2 * 86400          # cached satellite tiles are pruned after this
UPSTREAM = threading.BoundedSemaphore(6)   # a loop is ~150 tiles: don't open them all at once to GIBS

# Geostationary satellites in GIBS: name, longitude below it, layers (id, tile matrix set, max zoom).
SATELLITES = [
    ("GOES-East", -75.2, {"geocolor": ("GOES-East_ABI_GeoColor", 7), "ir": ("GOES-East_ABI_Band13_Clean_Infrared", 6)}),
    ("GOES-West", -137.0, {"geocolor": ("GOES-West_ABI_GeoColor", 7), "ir": ("GOES-West_ABI_Band13_Clean_Infrared", 6)}),
    ("Himawari", 140.7, {"ir": ("Himawari_AHI_Band13_Clean_Infrared", 6)}),
]
OVERLAYS = {"features": ("Reference_Features", 9), "labels": ("Reference_Labels", 9)}   # borders, coasts, places
MAX_VIEW = 65.0               # degrees from the point below the satellite; beyond, the view is too oblique


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, application/xml"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    return body


def satellite_for(lat, lon):
    """The geostationary satellite with the most direct view of a site, or None (e.g. Europe: not in GIBS)."""
    best = None
    for name, sublon, layers in SATELLITES:
        d = (lon - sublon + 540) % 360 - 180
        # great-circle angle from the sub-satellite point (on the equator) to the site
        ang = math.degrees(math.acos(max(-1.0, min(1.0, math.cos(math.radians(lat)) * math.cos(math.radians(d))))))
        if ang <= MAX_VIEW and (best is None or ang < best[0]):
            best = (ang, name, layers)
    return (best[1], best[2]) if best else (None, {})


def parse_domain(xml):
    """Times from a GIBS DescribeDomains answer: '<Domain>start/end/PT10M,start/end/PT10M,...</Domain>'."""
    m = re.search(r"<Domain>([^<]*)</Domain>", xml)
    out = []
    if not m:
        return out
    for part in m.group(1).split(","):
        bits = part.strip().split("/")
        try:
            a = datetime.datetime.strptime(bits[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
            b = datetime.datetime.strptime(bits[1], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) \
                if len(bits) > 1 else a
            step = int(re.fullmatch(r"PT(\d+)M", bits[2]).group(1)) if len(bits) > 2 else 10
        except (ValueError, AttributeError):
            continue
        t = a
        while t <= b and step > 0:
            out.append(t)
            t += datetime.timedelta(minutes=step)
    return sorted(set(out))


def loop_frames(times, hours=LOOP_HOURS, step=LOOP_STEP):
    """Every `step` minutes back from the newest frame, over `hours`, oldest first."""
    if not times:
        return []
    have = set(times)
    newest = times[-1]
    out = []
    for k in range(0, hours * 60 // step + 1):
        t = newest - datetime.timedelta(minutes=k * step)
        # a missing frame: take the nearest one within 10 minutes
        cands = [t, t - datetime.timedelta(minutes=10), t + datetime.timedelta(minutes=10)]
        pick = next((c for c in cands if c in have), None)
        if pick and pick not in out:
            out.append(pick)
    return [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in sorted(out)]


class Weather:
    def __init__(self, cache_dir, fetch=http_get, now=time.time):
        self.dir = cache_dir
        self.fetch, self.now = fetch, now
        self.mem = {}
        self.locks = {}
        self.guard = threading.Lock()

    def _lock(self, key):
        with self.guard:
            return self.locks.setdefault(key, threading.Lock())

    def _cached(self, key, ttl, make):
        """make() -> JSON-able value. Fresh within ttl; on failure the last good value with stale + error."""
        path = os.path.join(self.dir, re.sub(r"[^\w.-]", "_", key) + ".json")
        with self._lock(key):
            hit = self.mem.get(key)
            if hit is None and os.path.isfile(path):
                try:
                    with open(path, encoding="utf-8") as fh:
                        hit = json.load(fh)
                except (OSError, ValueError):
                    hit = None
            if hit and self.now() - hit["at"] < ttl:
                self.mem[key] = hit
                return hit["value"], hit["at"], None
            try:
                value = make()
            except Exception as e:                       # network, HTTP or parse error: keep what we had
                err = "%s: %s" % (type(e).__name__, e)
                if hit:
                    return hit["value"], hit["at"], err
                return None, None, err
            hit = {"at": self.now(), "value": value}
            self.mem[key] = hit
            try:
                os.makedirs(self.dir, exist_ok=True)
                tmp = path + ".tmp%d" % threading.get_ident()
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(hit, fh)
                os.replace(tmp, path)
            except OSError:
                pass
            return value, hit["at"], None

    # ---------- sources ----------
    def forecast(self, site):
        lat, lon = round(site["lat"], 1), round(site["lon"], 1)
        tz = site.get("tz") or "UTC"

        def make():
            q = urllib.parse.urlencode({
                "latitude": lat, "longitude": lon, "hourly": ",".join(HOURLY), "timeformat": "unixtime",
                "timezone": tz, "past_days": 1, "forecast_days": FORECAST_DAYS,
                "temperature_unit": "fahrenheit", "wind_speed_unit": "mph"})
            d = json.loads(self.fetch(OPEN_METEO + "?" + q))
            h = d["hourly"]
            zone = ZoneInfo(tz)
            out = {"time": h["time"],
                   "local": [datetime.datetime.fromtimestamp(t, zone).isoformat() for t in h["time"]]}
            for k in HOURLY:
                out[k] = h.get(k) or [None] * len(h["time"])
            out["units"] = {k: (d.get("hourly_units") or {}).get(k, "") for k in HOURLY}
            out["elevation"] = d.get("elevation")
            return out
        value, at, err = self._cached("forecast_%s_%s_%s" % (lat, lon, tz), FORECAST_TTL, make)
        return {"hourly": value, "at": at, "error": err, "stale": bool(err and value)}

    def frames(self, layer, matrix):
        def make():
            end = datetime.datetime.fromtimestamp(self.now(), datetime.timezone.utc)
            start = end - datetime.timedelta(hours=LOOP_HOURS + 3)
            url = "%s/1.0.0/%s/default/%s/all/%s--%s.xml" % (
                GIBS, layer, matrix, start.strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ"))
            times = parse_domain(self.fetch(url).decode("utf-8", "replace"))
            if not times:
                raise ValueError("no frames in the last %d hours" % (LOOP_HOURS + 3))
            return loop_frames(times)
        value, at, err = self._cached("frames_" + layer, FRAMES_TTL, make)
        return value or [], err

    def satellite(self, site):
        name, layers = satellite_for(site["lat"], site["lon"])
        if not name:
            return None
        out = {"name": name, "zoom": ZOOM, "layers": {}}
        n = 2 ** ZOOM
        x = int((site["lon"] + 180) / 360 * n) % n
        r = math.radians(max(-85.0, min(85.0, site["lat"])))
        y = int((1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * n)
        for key, (layer, maxz) in layers.items():
            matrix = "GoogleMapsCompatible_Level%d" % maxz
            frames, err = self.frames(layer, matrix)
            # GIBS lists a frame before all its tiles are up: drop the newest ones until the site's own tile is there.
            for _ in range(3):
                if not frames:
                    break
                try:
                    self.tile(layer, frames[-1], ZOOM, y, x)
                    break
                except urllib.error.HTTPError as e:
                    if e.code != 404:
                        break
                    frames = frames[:-1]
                except Exception:                             # GIBS unreachable: leave the list alone
                    break
            out["layers"][key] = {"id": layer, "frames": frames, "error": err}
        return out

    def radar(self, site):
        lat, lon = round(site["lat"], 1), round(site["lon"], 1)

        def make():
            try:
                d = json.loads(self.fetch(NWS_POINTS % (lat, lon)))
            except urllib.error.HTTPError as e:
                if e.code == 404:                        # outside the US: no NWS radar
                    return {"station": None}
                raise
            return {"station": (d.get("properties") or {}).get("radarStation")}
        value, _, err = self._cached("radar_%s_%s" % (lat, lon), RADAR_TTL, make)
        st = (value or {}).get("station")
        if not st or not re.fullmatch(r"[A-Z0-9]{3,5}", st):
            return None
        return {"station": st, "loop": "https://radar.weather.gov/ridge/standard/%s_loop.gif" % st,
                "page": "https://radar.weather.gov/station/%s/standard" % st.lower()}

    def site(self, s):
        out = {"tag": s["tag"], "forecast": self.forecast(s), "satellite": self.satellite(s), "radar": self.radar(s)}
        if s.get("csc"):
            out["chart"] = {"image": "https://www.cleardarksky.com/c/%scsk.gif" % s["csc"],
                            "page": "https://www.cleardarksky.com/c/%skey.html" % s["csc"]}
        return out

    # ---------- satellite tiles, through this server so they can be cached ----------
    def tile_layers(self):
        """layer id -> (max zoom, has time)."""
        out = {}
        for _, _, layers in SATELLITES:
            for layer, maxz in layers.values():
                out[layer] = (maxz, True)
        for layer, maxz in OVERLAYS.values():
            out[layer] = (maxz, False)
        return out

    def tile(self, layer, when, z, y, x):
        """PNG bytes of one GIBS tile, or None for a bad request. Checked against the known layers and bounds."""
        known = self.tile_layers()
        if layer not in known:
            return None
        maxz, timed = known[layer]
        if not (0 <= z <= maxz and 0 <= y < 2 ** z and 0 <= x < 2 ** z):
            return None
        if timed and not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:00Z", when or ""):
            return None
        matrix = "GoogleMapsCompatible_Level%d" % maxz
        url = ("%s/%s/default/%s/%s/%d/%d/%d.png" % (GIBS, layer, when, matrix, z, y, x) if timed
               else "%s/%s/default/%s/%d/%d/%d.png" % (GIBS, layer, matrix, z, y, x))
        name = "%s_%s_%d_%d_%d.png" % (layer, (when or "static").replace(":", ""), z, y, x)
        path = os.path.join(self.dir, "tiles", name)
        if os.path.isfile(path):
            with open(path, "rb") as fh:
                return fh.read()
        with self._lock(name):
            if os.path.isfile(path):
                with open(path, "rb") as fh:
                    return fh.read()
            for attempt in (1, 2):
                try:
                    with UPSTREAM:
                        data = self.fetch(url, timeout=30)
                    if not data.startswith(b"\x89PNG"):
                        raise ValueError("not a PNG")
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 404 or attempt == 2:             # 404: no such frame (yet)
                        raise
                except (OSError, ValueError):
                    if attempt == 2:
                        raise
                time.sleep(1)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp%d" % threading.get_ident()
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        self.prune()
        return data

    def prune(self):
        """Drop timed tiles older than TILE_TTL (at most once an hour)."""
        if self.now() - getattr(self, "_pruned", 0) < 3600:
            return
        self._pruned = self.now()
        d = os.path.join(self.dir, "tiles")
        try:
            for f in os.listdir(d):
                p = os.path.join(d, f)
                if "_static_" not in f and self.now() - os.path.getmtime(p) > TILE_TTL:
                    os.remove(p)
        except OSError:
            pass
