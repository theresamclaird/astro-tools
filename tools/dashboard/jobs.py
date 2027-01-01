"""Run the astro-tools commands for the dashboard, one at a time, with saved logs.

Each job runs the repo's own script exactly as its installed wrapper would
(the astro-tools config is sourced first), in its own process group, with its
output written to ~/.local/state/astro-tools/dashboard/jobs/<id>.log. A job
keeps running if the dashboard stops; on the next start it is picked up again.

Only these jobs exist, and every parameter is checked before anything runs:
  fetch    astro-fetch [--dry-run]                (sources from ASTRO_FETCH)
  clean    astro-clean [SEESTAR] --dry-run | --yes (default: incoming/ and ASTRO_FETCH)
  ingest   astro-ingest [SOURCE] --dry-run | --yes
  backup   astro-backup [--full] [DESTINATION]
  stack    astro-stack TARGET [criteria from the Stack page] | --changed  [--dry-run]
  nightly  astro-nightly [SOURCE] --dry-run | --yes  [--no-backup]
"""
import collections
import datetime
import glob
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

TOOLS = {   # kind -> (interpreter, script relative to the repo, name shown to the user)
    "fetch": ("py", "tools/fetch.py", "astro-fetch"),
    "ingest": ("py", "tools/ingest.py", "astro-ingest"),
    "backup": ("bash", "tools/backup-to-nas.sh", "astro-backup"),
    "stack": ("bash", "tools/stack/astro-stack.sh", "astro-stack"),
    "nightly": ("bash", "tools/nightly.sh", "astro-nightly"),
    "clean": ("py", "tools/clean.py", "astro-clean"),
}
RECENT_CHANGE_S = 120      # incoming/ files changed this recently: a copy may still be running
KEEP_JOBS = 200


def scope_filter(session_id):
    """'2026-11-24_S30-TX_mosaic_LP' -> 'S30-TX_LP': the group astro-stack stacks together."""
    return re.sub(r"_mosaic", "", re.sub(r"^\d{4}-\d{2}-\d{2}_", "", session_id))


class JobError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _argv_of(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as fh:
            return [a.decode("utf-8", "replace") for a in fh.read().split(b"\0") if a]
    except OSError:
        return []


INTERPRETERS = re.compile(r"^(python[\d.]*|bash|sh|caffeinate|systemd-inhibit)$")


def _runs_script(argv, script):
    """True if argv is an interpreter running the script at path script (this checkout's copy)."""
    if len(argv) < 2 or not INTERPRETERS.match(os.path.basename(argv[0])):
        return False
    first = next((a for a in argv[1:] if not a.startswith("-")), "")
    return bool(first) and os.path.realpath(first) == os.path.realpath(script)


def seestar_mounts():
    """MyWorks folders of a connected Seestar (the places astro-ingest looks by default on Linux)."""
    user = os.environ.get("USER") or os.path.basename(os.path.expanduser("~"))
    found = []
    src = os.environ.get("ASTRO_SOURCE")
    if src and os.path.isdir(src):
        found.append(src)
    for pat in ("/run/media/%s/*/MyWorks" % user, "/media/%s/*/MyWorks" % user, "/Volumes/*/MyWorks",
                "/run/user/%d/gvfs/*/*/MyWorks" % os.getuid()):
        found += [p for p in sorted(glob.glob(pat)) if os.path.isdir(p)]
    return list(dict.fromkeys(found))


def newest_change(path):
    newest, n = 0.0, 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                st = os.lstat(os.path.join(root, f))
            except OSError:
                continue
            n += 1
            newest = max(newest, st.st_mtime, st.st_ctime)
    return newest, n


def summarize(kind, mode, text):
    """A few facts from a finished job's output, for the page to act on."""
    s = {}
    if kind == "fetch":
        m = re.findall(r"Would copy (\d+) new file\(s\), ([\d.]+) GB", text)
        if m:
            s["would_copy"], s["would_gb"] = sum(int(a) for a, _ in m), round(sum(float(b) for _, b in m), 1)
        m = re.findall(r"Fetched and verified (\d+) file\(s\), ([\d.]+) GB", text)
        if m:
            s["copied"], s["copied_gb"] = sum(int(a) for a, _ in m), round(sum(float(b) for _, b in m), 1)
        s["nothing_new"] = "Nothing new at" in text and "Would copy" not in text and not s.get("copied")
        s["failed_files"] = "FAILED (" in text
        s["unreachable"] = "Could not read" in text
    if kind == "clean":
        m = re.findall(r"Would delete (\d+) file\(s\), ([\d.]+) GB", text)
        if m:
            s["would_delete"], s["would_gb"] = sum(int(a) for a, _ in m), round(sum(float(b) for _, b in m), 1)
        m = re.findall(r"Deleted (\d+) file\(s\), ([\d.]+) GB", text)
        if m:
            s["deleted"], s["deleted_gb"] = sum(int(a) for a, _ in m), round(sum(float(b) for _, b in m), 1)
        kept = collections.Counter()
        for n, why in re.findall(r"^Keeping (\d+): (.+)$", text, re.M):
            kept[why] += int(n)
        s["kept"] = dict(kept)
        s["app_open"] = "the Seestar app is open" in text
        s["no_backup"] = "nothing can be deleted" in text
    if kind == "stack" and mode:
        m = re.findall(r"^(\d+) frames \(([\d.]+) h\), (\d+) GB raw", text, re.M)
        n = re.findall(r"^(\d+) stored master\(s\) reused, (\d+) new batch", text, re.M)
        if m and n:
            s["frames"], s["hours"] = sum(int(x[0]) for x in m), round(sum(float(x[1]) for x in m), 1)
            s["stacks"], s["reused"], s["batches"] = len(m), sum(int(x[0]) for x in n), sum(int(x[1]) for x in n)
            space = re.findall(r"~(\d+) GB needed at peak for the largest new batch, (\d+) GB free", text)
            s["need_gb"], s["free_gb"] = max([int(x[0]) for x in space] or [0]), min([int(x[1]) for x in space] or [0])
    if kind in ("ingest", "nightly"):
        m = re.search(r"New files to add: (\d+) \(([\d.]+) GiB\)\s+already in archive: (\d+)", text)
        if m:
            s["new_files"], s["new_gib"], s["already"] = int(m.group(1)), float(m.group(2)), int(m.group(3))
        m = re.search(r"Copied and verified (\d+) file\(s\), ([\d.]+) GiB", text)
        if m:
            s["copied"], s["copied_gib"] = int(m.group(1)), float(m.group(2))
        s["conflicts"] = "CONFLICTS (not copied)" in text
        s["unknown_site"] = "UNKNOWN SITE" in text
        s["failed_files"] = "FAILED (" in text
    if kind in ("backup", "nightly"):
        m = re.findall(r"^Verified: (.+)$", text, re.M)
        if m:
            s["verified"] = m[-1]
        s["backup_complete"] = "BACKUP COMPLETE" in text
    return s


class JobManager:
    def __init__(self, repo, archive, conf_path, state_dir, nas=None, on_finish=None, fetch_sources=()):
        self.repo, self.archive, self.conf_path, self.nas = repo, archive, conf_path, nas
        self.fetch_sources = list(fetch_sources or [])
        self.dir = state_dir
        self.on_finish = on_finish
        self.lock = threading.Lock()
        self.jobs = {}
        os.makedirs(self.dir, exist_ok=True)
        self._load()

    # ---- persistence ----
    def _meta_path(self, jid):
        return os.path.join(self.dir, jid + ".json")

    def _log_path(self, jid):
        return os.path.join(self.dir, jid + ".log")

    def _save(self, job):
        tmp = self._meta_path(job["id"]) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in job.items() if not k.startswith("_")}, fh)
        os.replace(tmp, self._meta_path(job["id"]))

    def _load(self):
        for path in sorted(glob.glob(os.path.join(self.dir, "*.json"))):
            try:
                with open(path, encoding="utf-8") as fh:
                    job = json.load(fh)
            except (OSError, ValueError):
                continue
            if job.get("status") == "running":
                # Started by an earlier dashboard. Still going? Watch it; otherwise mark it.
                if job.get("pid") and _pid_alive(job["pid"]) and \
                        any(_runs_script(_argv_of(p), os.path.join(self.repo, job.get("script", "")))
                            for p in self._group(job["pgid"])):
                    threading.Thread(target=self._watch_orphan, args=(job,), daemon=True).start()
                else:
                    job.update(status="interrupted", ended=job.get("ended") or os.path.getmtime(path))
                    self._save(job)
            self.jobs[job["id"]] = job
        old = sorted(self.jobs)[:-KEEP_JOBS]
        for jid in old:
            for p in (self._meta_path(jid), self._log_path(jid)):
                try:
                    os.remove(p)
                except OSError:
                    pass
            self.jobs.pop(jid, None)

    # ---- queries ----
    def list(self):
        with self.lock:
            return sorted((dict((k, v) for k, v in j.items() if not k.startswith("_")) for j in self.jobs.values()),
                          key=lambda j: j["started"], reverse=True)

    def get(self, jid):
        with self.lock:
            j = self.jobs.get(jid)
            return dict((k, v) for k, v in j.items() if not k.startswith("_")) if j else None

    def running(self):
        with self.lock:
            return next((j for j in self.jobs.values() if j["status"] in ("running", "cancelling")), None)

    @staticmethod
    def _group(pgid):
        out = []
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    if os.getpgid(int(d)) == pgid:
                        out.append(int(d))
                except OSError:
                    pass
        return out

    def external(self):
        """astro-tools commands running outside the dashboard (from a terminal, cron, ...), one per tool."""
        mine = {j.get("pgid") for j in self.jobs.values() if j["status"] in ("running", "cancelling")}
        out = {}
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            pid = int(d)
            argv = _argv_of(pid)
            for kind, (_, rel, name) in TOOLS.items():
                if name in out or not _runs_script(argv, os.path.join(self.repo, rel)):
                    continue
                try:
                    if os.getpgid(pid) in mine:
                        continue
                except OSError:
                    continue
                out[name] = {"pid": pid, "kind": kind, "name": name, "cmd": " ".join(argv)[:300]}
        # astro-nightly runs the others itself: report just the nightly run
        if "astro-nightly" in out:
            return [out["astro-nightly"]]
        return list(out.values())

    def backup_active(self):
        """Is any backup running now, from the dashboard or a terminal?"""
        r = self.running()
        if r and r["kind"] in ("backup", "nightly"):
            return True
        return any(e["kind"] in ("backup", "nightly") for e in self.external())

    def estimate(self, job, runs):
        """For a running whole-backup check: when it started and how long it should take, from past checks."""
        if job["kind"] != "backup" or not job.get("params", {}).get("full") or job["status"] != "running":
            return None
        try:
            with open(self._log_path(job["id"]), encoding="utf-8", errors="replace") as fh:
                head = fh.read(65536)
        except OSError:
            return None
        import archive_index
        facts = archive_index.parse_backup_log(head)
        dest = job["argv"][-1]
        rate, n = archive_index.verify_rate(runs, dest)
        out = {"phase": "copying", "archive_gib": facts["archive_gib"], "samples": n,
               "rate_gib_min": round(rate * 60, 1) if rate else None}
        if facts["verify_all_hms"]:
            out["phase"] = "verifying"
            out["verify_started"] = archive_index.clock_after(job["started"], facts["verify_all_hms"])
            if rate and facts["archive_gib"]:
                out["expected_s"] = facts["archive_gib"] / rate
        return out

    def log_chunk(self, jid, offset, limit=262144):
        path = self._log_path(jid)
        job = self.get(jid)
        if not job or not os.path.isfile(path):
            raise JobError("no such job", 404)
        size = os.path.getsize(path)
        offset = max(0, min(int(offset), size))
        with open(path, "rb") as fh:
            fh.seek(offset)
            data = fh.read(limit)
        finished = job["status"] not in ("running", "cancelling")
        if not finished or len(data) == limit:
            cut = data.rfind(b"\n")        # whole lines only, so a UTF-8 character is never split
            if cut >= 0:
                data = data[:cut + 1]
            elif len(data) < limit:
                data = b""
        return {"text": data.decode("utf-8", "replace"), "offset": offset + len(data), "size": size,
                "status": job["status"]}

    # ---- options shown in the page ----
    def options(self, data):
        inc = os.path.join(self.archive, "incoming")
        inc_newest, inc_files = newest_change(inc) if os.path.isdir(inc) else (0.0, 0)
        dests = []
        retired = {d["dest"] for d in data["backups"]["destinations"] if d.get("retired")}
        known = ([self.nas] if self.nas else []) + [d["dest"] for d in data["backups"]["destinations"]]
        for d in dict.fromkeys(x for x in known if x not in retired):
            local = not re.match(r"^[^/]+:", d)
            dests.append({"dest": d, "primary": d == self.nas, "local": local,
                          "available": (os.path.isdir(d) if local else True)})
        return {
            "incoming": {"path": inc, "files": inc_files, "newest_change": inc_newest,
                         "copying": inc_files > 0 and time.time() - inc_newest < RECENT_CHANGE_S},
            "seestar": seestar_mounts(),
            "fetch_sources": self.fetch_sources,
            "destinations": dests,
            "targets": [t["id"] for t in data["targets"]],
            "queued": len(data["stack_queue"]),
            "running": self.running() and self.get(self.running()["id"]),
            "external": self.external(),
            "recent_change_s": RECENT_CHANGE_S,
        }

    # ---- starting jobs ----
    def _argv(self, kind, p, data):
        interp, script, name = TOOLS[kind]
        args, label = [], name
        dry = bool(p.get("dry_run"))
        if kind == "clean":
            if p.get("source") == "seestar":
                mounts = seestar_mounts()
                if not mounts:
                    raise JobError("No Seestar is connected (no MyWorks folder found).")
                args.append(mounts[0])
                label += " " + mounts[0]
            args.append("--dry-run" if dry else "--yes")
        elif kind == "fetch":
            if not self.fetch_sources:
                raise JobError("No fetch sources: set ASTRO_FETCH in ~/.config/astro-tools/config.")
            if dry:
                args.append("--dry-run")
        elif kind in ("ingest", "nightly"):
            src = p.get("source", "incoming")
            if src == "incoming":
                inc = os.path.join(self.archive, "incoming")
                newest, n = newest_change(inc) if os.path.isdir(inc) else (0.0, 0)
                if n == 0:
                    raise JobError("The incoming folder is empty.")
                if time.time() - newest < RECENT_CHANGE_S and not p.get("allow_recent"):
                    raise JobError("Files in incoming/ changed %d seconds ago, so a copy may still be running. "
                                   "Wait until it has finished (or confirm that it has)." % (time.time() - newest), 409)
                args.append(inc)
                label += " incoming/"
            elif src == "seestar":
                if not seestar_mounts():
                    raise JobError("No Seestar is connected (no MyWorks folder found).")
                label += " (Seestar)"
            else:
                raise JobError("Unknown source.")
            if kind == "nightly" and p.get("no_backup"):
                args.append("--no-backup")
            args.append("--dry-run" if dry else "--yes")
        elif kind == "backup":
            dest = p.get("dest") or self.nas
            known = {d["dest"]: d for d in self.options(data)["destinations"]}
            if any(d["dest"] == dest and d.get("retired") for d in data["backups"]["destinations"]):
                raise JobError("%s is retired. Bring it back on the Backups page to use it again." % dest)
            if dest not in known:
                raise JobError("Unknown backup destination.")
            if not known[dest]["available"]:
                raise JobError("%s is not mounted. Connect the drive first." % dest)
            if p.get("full"):
                args.append("--full")
            args.append(dest)
            label += " %s%s" % ("--full " if p.get("full") else "", dest)
            dry = False
        elif kind == "stack":
            if p.get("changed"):
                args.append("--changed")
                label += " --changed"
            else:
                t = p.get("target")
                target = next((x for x in data["targets"] if x["id"] == t), None)
                if not target:
                    raise JobError("Unknown target.")
                args.append(t)
                label += " " + t
                group = p.get("group")
                if p.get("criteria"):                  # the Stack page: a rule, checked and turned into options there
                    import stacking
                    c = stacking.clean(dict(p["criteria"], target=t) if isinstance(p["criteria"], dict) else None)
                    if c["group"] not in {scope_filter(s["id"]) for s in target["sessions"]}:
                        raise JobError("%s has no %s nights." % (t, c["group"]))
                    db = stacking.Table(self.archive).open()
                    try:
                        found, have = stacking.count(db, c), stacking.exposures(db, c)
                    finally:
                        db.close()
                    if not found["frames"]:
                        raise JobError("No frames match this selection.")
                    args = stacking.arguments(c, p.get("name") or "", have)
                    label += ": %s" % (p.get("name") or "%s, %d frames" % (c["group"].replace("_", " "), found["frames"]))
                elif group:
                    # One scope/filter of a target that has several, as astro-stack --changed does it.
                    if group not in {scope_filter(s["id"]) for s in target["sessions"]}:
                        raise JobError("%s has no %s nights." % (t, group))
                    scope, _, filt = group.partition("_")
                    nights = "????-??-??_%s_*%s" % (scope, filt) if filt else "????-??-??_%s" % scope
                    args += ["--nights", nights, "--name", "%s_siril-all_%s" % (time.strftime("%Y-%m-%d"), group)]
                    label += " (%s)" % group
            if dry:
                args.append("--dry-run")
        else:
            raise JobError("Unknown job.")
        if dry and "--dry-run" not in label:
            label += " --dry-run"
        exe = [sys.executable] if interp == "py" else ["/bin/bash"]
        return exe + [os.path.join(self.repo, script)] + args, label, dry

    def start(self, kind, params, data):
        if kind not in TOOLS:
            raise JobError("Unknown job.")
        argv, label, dry = self._argv(kind, params or {}, data)     # bad input is reported first
        with self.lock:
            busy = next((j for j in self.jobs.values() if j["status"] in ("running", "cancelling")), None)
        if busy:
            raise JobError("%s is still running. One job at a time." % busy["label"], 409)
        ext = self.external()
        if ext:
            raise JobError("%s is already running outside the dashboard (pid %d). Wait for it to finish."
                           % (ext[0]["name"], ext[0]["pid"]), 409)
        with self.lock:
            if any(j["status"] in ("running", "cancelling") for j in self.jobs.values()):
                raise JobError("Another job just started. One job at a time.", 409)
            now = time.time()
            base = "%s-%s" % (datetime.datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S"), kind)
            jid, n = base, 2
            while jid in self.jobs:
                jid, n = "%s-%d" % (base, n), n + 1
            log = open(self._log_path(jid), "wb")
            # The same environment as the installed wrapper: source the config, then run the script.
            shell = ('set -a; [ -f "$1" ] && . "$1"; set +a; export ASTRO_ARCHIVE="$2"; shift 2; exec "$@"')
            env = dict(os.environ, PYTHONUNBUFFERED="1", ASTRO_DASHBOARD_JOB=jid)
            proc = subprocess.Popen(["/bin/bash", "-c", shell, "astro-job", self.conf_path, self.archive] + argv,
                                    stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    cwd=os.path.expanduser("~"), env=env, start_new_session=True)
            log.close()
            job = {"id": jid, "kind": kind, "label": label, "params": params or {}, "dry_run": dry,
                   "argv": argv, "script": TOOLS[kind][1], "pid": proc.pid, "pgid": proc.pid,
                   "status": "running", "started": now, "ended": None, "exit_code": None, "summary": {},
                   "_proc": proc}
            self.jobs[jid] = job
            self._save(job)
        threading.Thread(target=self._wait, args=(job,), daemon=True).start()
        return self.get(jid)

    def _finish(self, job, code):
        try:
            with open(self._log_path(job["id"]), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            text = ""
        with self.lock:
            if job["status"] == "cancelling":
                job["status"] = "cancelled"
            elif code is None:
                job["status"] = "finished"
            else:
                job["status"] = "succeeded" if code == 0 else "failed"
            job["exit_code"] = code
            job["ended"] = time.time()
            job["summary"] = summarize(job["kind"], job.get("dry_run"), text)
            job.pop("_proc", None)
            self._save(job)
        if self.on_finish:
            self.on_finish(job)

    def _wait(self, job):
        code = job["_proc"].wait()
        self._finish(job, code)

    def _watch_orphan(self, job):
        while _pid_alive(job["pid"]):
            time.sleep(2)
        self._finish(job, None)     # not our child: its exit code is unknown

    def cancel(self, jid):
        with self.lock:
            job = self.jobs.get(jid)
            if not job or job["status"] != "running":
                raise JobError("That job is not running.", 409)
            job["status"] = "cancelling"
            self._save(job)
        pgid = job["pgid"]

        def escalate():
            for sig, wait in ((signal.SIGINT, 15), (signal.SIGTERM, 15), (signal.SIGKILL, 0)):
                try:
                    os.killpg(pgid, sig)
                except ProcessLookupError:
                    return
                end = time.time() + wait
                while time.time() < end:
                    try:
                        os.killpg(pgid, 0)
                    except ProcessLookupError:
                        return
                    time.sleep(0.5)
        threading.Thread(target=escalate, daemon=True).start()
        return self.get(jid)
