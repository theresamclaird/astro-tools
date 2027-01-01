# astro-tools

Command-line utilities for a Seestar (S50 Pro / S30) astrophotography workflow
on macOS and Linux: getting each night's data off the telescope into a well-organized
archive, backing that archive up, and turning mosaics into finished stacks with
[Siril](https://siril.org).

> **About this repo.** I took up astrophotography recently with a Seestar S50
> smart telescope, and quickly found that the hard part wasn't capturing data,
> it was keeping track of it: a few weeks of clear nights produced tens of
> thousands of frames across a handful of targets. These are the tools I put
> together to turn that into a simple pipeline: get each night off the telescope
> into an organized archive, back it up and verify it, stack every night of a
> target into one image with Siril, and process the result. If you've recently
> fallen into this hobby too, I hope they save you some time, or at least give you
> ideas for your own setup. They're built around my gear (a Seestar, Linux and
> macOS, a Synology NAS), so expect to adjust paths and settings.
> [PIPELINE.md](PIPELINE.md) walks through the whole process step by step.

The basic idea is that **raw data is collected over many nights and never
changes**, while processing can be repeated whenever you like. The tools keep
those two things separate.

**New here, or coming back after a while?** [PIPELINE.md](PIPELINE.md) is the
step-by-step manual: ingest → back up → check frame quality → stack → process
in Siril → finish in Photoshop, with the exact commands and settings for each
step. This README is the reference for each command.

## Install

```bash
git clone git@github.com:theresamclaird/astro-tools.git ~/src/astro-tools
cd ~/src/astro-tools
./install.sh
```

`install.sh`:

- creates a private Python environment in `.venv/` and installs numpy,
  matplotlib and OpenCV into it (for the mosaic tools, the plots and `astro-moon`);
- writes a small wrapper for each command into `~/.local/bin` (use
  `--bin DIR` to put them elsewhere). The wrappers point back at this
  checkout, so a `git pull` updates the tools without reinstalling;
- creates `~/.config/astro-tools/config` from `config.example` if it doesn't
  exist;
- reports whether Siril was found and whether `~/.local/bin` is on your `PATH`.

`./install.sh --uninstall` removes the wrappers.

**Requirements:** macOS or Linux (developed on Ubuntu 26.04), `python3`
(macOS: `xcode-select --install`; Ubuntu: `sudo apt install python3 python3-venv`),
and for the stacking and mosaic tools Siril 1.4+. Siril is found as `siril-cli`
on the PATH, `/Applications/Siril.app` on macOS, or the Flatpak
(`org.siril.Siril`) on Linux. Ubuntu's own Siril package may be too old; use the
Flatpak.

## Configuration

`~/.config/astro-tools/config`:

```bash
ASTRO_ARCHIVE=/Volumes/Astro                            # the archive drive
ASTRO_NAS=nas:/volume1/homes/youruser/Astrophotography # where astro-backup copies it (host:/path over SSH, or a mounted folder)
ASTRO_SOURCE=/Volumes/Seestar/MyWorks                   # where astro-ingest looks when no SOURCE is given
```

Environment variables of the same names override the file. If `ASTRO_ARCHIVE` /
`ASTRO_SOURCE` aren't set, the tools look for a drive named `Astro` and a
`MyWorks` folder under `/Volumes` (macOS), `/run/media/$USER` or `/media/$USER`
(Linux), and GNOME network mounts (`/run/user/<uid>/gvfs`).

## The nightly routine

```bash
astro-ingest --dry-run   # see what's new on the Seestar and where it will go
astro-ingest             # copy, verify, update notes.md, queue the new nights
astro-backup             # mirror the archive to the NAS and verify
astro-stack --changed    # stack every target that got a new night
```

or all of it in one go, stopping at the first step that fails:

```bash
astro-nightly            # ingest -> backup -> stack --changed
```

## Commands

| Command | What it does |
|---|---|
| `astro-ingest` | Files new Seestar output into the archive by target and night, verifies every copy, updates `MANIFEST.sha256` and each target's `notes.md`, and queues the new nights for stacking |
| `astro-fetch` | Copies Seestar files that are not archived yet (e.g. from the Seestar app's download cache on a Mac, over SSH) into `incoming/`, checking each against a checksum made at the source |
| `astro-clean` | Deletes copies (in `incoming/`, the Seestar app's cache on a Mac, a telescope) of files that are archived with the same SHA-256 and in the last verified backup; keeps and lists everything else |
| `astro-backup` | Copies the archive to the NAS over SSH (or to a mounted share), never deleting there, then verifies what it copied (or, with `--full`, the whole copy against `MANIFEST.sha256`) and repairs bad copies from the archive |
| `astro-stack` | Stacks every night of one target from the archive with Siril: plate-solves each frame, registers onto the full mosaic canvas, stacks, and writes the result to the target's `processing/` folder. `--changed` does this for every target with newly queued nights |
| `astro-nightly` | Runs `astro-ingest`, `astro-backup` and `astro-stack --changed` in order, stopping at the first failure |
| `astro-frame-stats` | Measures every frame of one night (sharpness, roundness, background, star count, by mosaic panel), shows what each filter cut would drop, and optionally stacks the night with several filters to compare |
| `astro-sxt` | Splits a stretched TIFF into starless and stars images with RC Astro's StarXTerminator (`rc-astro`), ready to layer in Photoshop |
| `astro-process` | Takes a stacked linear image through crop, background extraction, plate-solve, colour calibration and a two-pass stretch in Siril, choosing every stretch setting from the measured sky level, and writes a 16-bit TIFF for Photoshop. Every run is kept as a numbered attempt, and a new one can start from any step of an earlier one |
| `astro-moon` | Stacks a video of the Moon: keeps the sharpest frames, takes out the shimmer of the air, sharpens, and writes a 16-bit TIFF and a JPG |
| `astro-merge-targets` | Merges one target's raw data into another (two objects in one field of view, such as IC 5070 inside the NGC 7000 mosaic), rewriting the manifest, stacking queue and notes, and routing future sessions to the merged target |
| `astro-dashboard` | A local web dashboard of the archive: hours per target and per site, nights, processed images with side-by-side comparison, and backup status, read live from the folders |
| `astro-index` | A table of every light frame: hours per target and filter, goals, and finding frames by altitude, Moon or sharpness |
| `seestar-split-panels` | Groups a mosaic's subs into one folder per panel by clustering their RA/Dec |
| `seestar-reject-frames` | Finds and sets aside frames spoiled by an obstruction (e.g. a lit tree branch) |
| `seestar-stack-panels` | Stacks each panel into a master with Siril |
| `seestar-prep-panels` | Crops each master to its low-noise area and removes its background gradient |
| `seestar-mosaic` | Plate-solves the panel masters and assembles the mosaic with Siril |

Every command takes `--help`.

### astro-ingest

```
astro-ingest [SOURCE ...] [--dry-run] [--yes] [--no-previews] [--archive PATH] [--site TAG]
             [--night YYYY-MM-DD]
```

`SOURCE` is a Seestar `MyWorks` folder (or anything containing Seestar output);
subfolders are searched. With no `SOURCE`, `ASTRO_SOURCE` is used
(default `/Volumes/Seestar/MyWorks`).

- Light frames → `Targets/<target>/raw/<evening-date>_<scope>[-<SITE>][_mosaic]_<filter>/`,
  with the per-frame JPGs in `previews/`.
- The **evening date** is the date the night started: frames taken before noon
  belong to the previous date, so one night is one folder.
- The **scope** (S50 / S30) is read from each frame's FITS header, so one
  folder can mix frames from different scopes (an app download often does).
- **Sites:** frames from a second location get a site tag after the scope
  (`2026-11-22_S30-TX_LP`), so `astro-stack` never mixes them with home frames.
  Home frames stay untagged, so existing folders are unchanged. The site comes
  from the header's `SITELAT`/`SITELONG`, matched to the nearest entry within
  50 km in `<archive>/_tools/sites.tsv` (`tag<TAB>latitude<TAB>longitude`,
  tag `-` for home). Frames from a location that isn't listed are not copied
  and are reported as an unknown site. Without `sites.tsv` nothing is tagged,
  and frames from two locations more than 50 km apart stop the ingest.
  `--site TX` (or `--site home`) sets the site for every frame instead.
- Extra copies the Seestar app makes as `name_1.fit` are skipped when they're
  identical to `name.fit`.
- On-scope stacks → `seestar-stacks/`. Moon, Sun and planet video and photos →
  `Targets/Moon|Sun|.../raw/<evening-date>_<scope>[-<SITE>]/`.
- **Videos from the app on a Mac** have a random ID for a name and no date inside,
  so `Lunar_video/6061CB1C-....mp4` is filed as `2026-12-23-Lunar-6061CB1C.mp4`.
  The night is a guess from the download time: the evening before, or the same
  evening after 17:00. It's shown before copying; use `--night` if you downloaded
  the video later. The scope and site come from an archived light frame of the
  telescope with the same serial. If there is none (and `sites.tsv` exists), the
  video isn't copied until you give `--site`.
- **Target names:** Seestar names are matched to existing folders by catalog id
  (`NGC 7000` → `NGC7000_North-America-Nebula`), with Caldwell and star-name
  aliases (`C 12` → NGC 6946, `Sadr` → IC 1318). An unknown target gets a new
  folder named by its catalog id; rename it to add a common name, keeping the
  prefix. Extra mappings can go in `<archive>/_tools/targets.tsv`
  (`Seestar name<TAB>folder name`).
- **Safety:** never modifies the source and never overwrites a different file
  in the archive (reported as a conflict). Each copy is read back and compared
  by SHA-256 before it's added to the manifest. Re-running copies only what's new.
- **Stacking queue:** each night that received light frames is appended to
  `<archive>/_tools/stack-queue.tsv` for `astro-stack --changed`. It isn't
  backed up (it's working state, not data).
- Exit status: 0 done or nothing new, 1 failures, conflicts or unknown-site
  frames, 2 cancelled at the confirmation prompt.

### astro-fetch

```
astro-fetch [SOURCE ...] [--dry-run] [--archive PATH] [--dest DIR]
```

For a telescope you cannot plug in, such as a rented one whose files you
download with the Seestar app on a Mac. The app keeps what it downloads in
`~/Library/Containers/com.zwoseestar.iscope/Data/Documents/LocalCache/Download/<serial>/MyWorks/`,
before anything goes to Photos. `astro-fetch` lists the FITS files there over
SSH, skips those already archived (same name and size), already fetched, or
extra `name_1.fit` copies, and copies the rest with tar over SSH into
`<archive>/incoming/<host>/` in the same layout, verifying each file's SHA-256
against one computed on the Mac. Nothing on the Mac is changed. Then run
`astro-ingest <archive>/incoming`.

**Moon, Sun and planet videos** come along too. The app keeps them in
`Data/tmp/<serial>/MyWorks/Lunar_video/`, which macOS may empty at any time, so
fetch soon after downloading one. When SOURCE is the app's `Download` folder,
that folder is searched as well; nothing needs setting up. A video changed in the
last two minutes is left for the next run, in case it's still downloading.

SOURCE is `host:path` (path relative to the home folder) or a local folder;
the default is `ASTRO_FETCH` in the config, e.g.

```
ASTRO_FETCH="hermes:Library/Containers/com.zwoseestar.iscope/Data/Documents/LocalCache/Download"
```

On the Mac: turn on System Settings > General > Sharing > Remote Login, and in
its (i) turn on **Allow full disk access for remote users** (macOS otherwise
hides the app's folder from SSH). Then `ssh-copy-id <mac>` once from the
archive computer.

### astro-clean

```
astro-clean [SOURCE ...] [--dry-run] [--yes] [--archive PATH] [--even-if-app-running]
```

After an ingest and a backup, the copies the files came from only take space.
astro-clean deletes a file only if **both** hold:

1. its SHA-256, computed where the file is, equals the `MANIFEST.sha256` entry
   of an archived file with the same name (for an extra copy `name_1.fit`, of
   `name.fit`; for a video under the app's random ID, of any archived file), and
2. that archived file is older than the start of the last complete, verified
   backup to `ASTRO_NAS`.

Everything else is kept and listed with the reason ("not in the archive",
"same name but different contents", "archived but not yet backed up", ...).
SOURCE is a folder or `host:path`; the default is `<archive>/incoming` plus each
`ASTRO_FETCH` source. A plugged-in telescope can be given explicitly, e.g.
`astro-clean /run/media/$USER/Seestar/MyWorks`. The archive itself is never a
valid source (only `incoming/`). Folders are kept except inside `incoming/`.
A Mac source is skipped while the Seestar app is open there. It asks before
deleting unless `--yes`.

The Seestar app keeps a list of what it has downloaded and does not notice
files removed from its cache: it shows no errors and does not download them
again.

### astro-backup

```
astro-backup [--full] [DESTINATION]
```

`DESTINATION` (default `ASTRO_NAS`) is either:

- **`host:/path` — over SSH (recommended).** rsync sends only new or changed
  files, then the NAS checksums its own copy against `MANIFEST.sha256` and
  reports only mismatches, so nothing is read back over the network. `host` is
  an alias from `~/.ssh/config`, and key-based login must work
  (see [Setting up SSH to the NAS](#setting-up-ssh-to-the-nas)).
- **`/local/path` — a mounted share**, e.g. `/Volumes/home/Astrophotography`.
  Copies with `cp` (macOS's built-in rsync fails on SMB shares) and verifies by
  reading every file back. Much slower, and sensitive to the share dropping.

**What gets verified.** A routine run checks only the files it copied in that
run: each one is checksummed at the destination and compared with the archive.
That keeps a backup after one night's ingest down to minutes. `--full` checks
every file in `MANIFEST.sha256` at the destination, which reads the whole
backup and catches a copy that has gone bad since it was written. Run `--full`
about once a month for each destination; a routine run reminds you when it has
been 30 days or more (the date of the last full check is kept in
`_tools/verified/`).

Either way:

- it never deletes anything on the NAS, and re-running only sends what's missing;
- a NAS file that fails verification is recopied from the archive and checked again;
- a file edited after the manifest was written (e.g. `notes.md`) passes if the
  NAS copy matches the archive's current version;
- the Mac is kept awake for the run (`caffeinate`);
- over SSH in a terminal, rsync shows a live progress line (percent of the total,
  rate, time left). It needs rsync 3.1+ (macOS: `brew install rsync`); without it
  the copy step runs silently. The progress line isn't written to the log;
- over SSH, a dropped connection is retried automatically (6 attempts, 60 s apart;
  `ASTRO_BACKUP_TRIES` / `ASTRO_BACKUP_RETRY_WAIT` to change), and the backup is only
  reported complete if the NAS confirms its checksum pass finished;
- logs go to `<archive>/_tools/logs/`.

#### Setting up SSH to the NAS

On a Synology (DSM 7): enable **Control Panel → Terminal & SNMP → SSH** and
**Control Panel → File Services → rsync**. Only accounts in the *administrators*
group can log in over SSH, and the account needs the rsync privilege
(**Application Privileges → rsync**).

> The SSH port in Terminal & SNMP and the "SSH encryption port" on the rsync tab
> must match. If they differ, plain `ssh` works but rsync over SSH fails with
> "Permission denied, please try again". Port 22 is fine on a home network that
> doesn't forward SSH from the internet.

Then, on the Mac:

```bash
[ -f ~/.ssh/id_ed25519.pub ] || ssh-keygen -t ed25519
ssh-copy-id youruser@nas.local
# DSM home folders are often too permissive for sshd to accept keys:
ssh youruser@nas.local 'chmod 755 ~ && chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys'
printf '\nHost nas\n  HostName nas.local\n  User youruser\n' >> ~/.ssh/config
ssh nas echo ok          # must print "ok" without asking for a password
```

and set `ASTRO_NAS=nas:/volume1/homes/youruser/Astrophotography` in
`~/.config/astro-tools/config`.

If the copy step misbehaves with macOS's built-in rsync (openrsync), install the
standard one with `brew install rsync`; `astro-backup` uses it automatically.

### astro-stack

```
astro-stack TARGET [--nights GLOB] [--exposure S[,S]] [--where CONDITION] [--mix-exposures]
                   [--min-frames N] [--batch-max N] [--work DIR] [--name NAME]
                   [--rebuild] [--keep] [--dry-run]
astro-stack TARGET --nights GLOB --adopt MASTER.fit --frames N
astro-stack --changed [--min-frames N] [--batch-max N] [--work DIR] [--rebuild] [--keep] [--dry-run]
```

Stacks all of a target's raw nights into one image. `TARGET` is the folder name
or a unique prefix (`M31`). Start with `--dry-run`: it lists the nights, which
stored batch masters will be reused, how the rest are batched, and the scratch
space needed.

**Choosing frames.** By default every night goes in. To stack part of the data:

```bash
astro-stack M42 --nights '*_IRCUT'                                  # LP filter off, all exposures
astro-stack M42 --nights '*_IRCUT' --exposure 10                    # only the 10 s frames
astro-stack M42 --nights '*_IRCUT' --where "moon_alt < 0 and altitude > 35"
```

- `--where` takes any condition `astro-index find` does; try it there first to see
  how many frames it leaves. Conditions on Siril's measurements (`fwhm`, `stars`...)
  leave out frames that haven't been measured, and say how many.
- **Exposures are never mixed** unless you ask. When the nights hold more than one,
  each gets a stack of its own: 10 s keeps a bright core from clipping, 30 s is
  cleaner in faint dust, and you can blend the two. `--mix-exposures` puts them in
  one stack, as astro-stack did before it told them apart; use it to go on using
  masters stored from such nights.
- The worst 10% by sharpness and by sky background are still dropped from whatever
  you select.

**Incremental.** Every batch master is kept in
`Targets/<target>/processing/batch-masters/`, with a `.txt` beside it listing
the settings and the nights (with frame counts) that went into it. A later run
reuses any stored master whose nights are all still selected with the same
frame counts, stacks only the nights not covered, and combines all the masters.
A selection from a night is recognized by exactly which frames are in it, so asking
for the same frames again, in any words, reuses the work. So after a new night, re-running `astro-stack M31` stacks just that night. A
master is not reused when one of its nights has gained or lost frames, when the
pipeline settings change, or with `--rebuild` (stack everything again).
Outdated masters stay in the store; delete them when you no longer want them.

**One at a time.** Siril uses most of the free memory, so two stacks at once can run out and
crash. A second `astro-stack` (from a terminal, the dashboard or `astro-nightly`) says what is
running and waits for it, then plans its own work, reusing what the first one stored. The lock
ends by itself with the run that holds it, even if that is killed. `--dry-run` and `--adopt`
don't wait.

`--adopt` puts an existing master (from a run before the store existed) into
the store as covering the nights matched by `--nights`; `--frames` is how many
frames it stacked (for weighting). The file is copied, not moved.

- **Install Siril's local Gaia catalogue first** (Scripts → Siril_Catalog_Installer,
  or download `siril_cat_healpix8_astro.dat` from the Zenodo record named in that
  script and set `core.catalogue_gaia_astro` to it). Plate-solving thousands of
  frames against the online catalogue takes hours and fails whenever the
  server does.
- Frames are read in place from the archive (symlinked, never changed);
  intermediates go to `--work` (default `$ASTRO_WORK`, else `/data/astro-work`).
- Nights are grouped in date order into batches of at most `--batch-max`
  (default 9000) frames, because Siril refuses a sequence of more than 10,000
  files. Each batch: debayer (16-bit) → plate-solve → check that registration
  data was recorded (stops otherwise, deleting nothing) → register onto a canvas
  covering every pointing, dropping the worst 10% by sharpness and by sky
  background → stack (winsorized sigma clipping, noise weighting) → keep the
  batch master and delete the batch's intermediates. With several batches, the
  masters are plate-solved, registered together and averaged, weighted by the
  number of frames in each (by noise with `--mix-exposures`, since frames of
  different lengths don't count the same).
- An interrupted run loses at most the batch in progress: each master goes into
  the store as soon as it's finished.
- Separate files only: Siril 1.4 doesn't record registration data when
  plate-solving a single-file (FITSEQ) sequence.
- Nights with fewer than `--min-frames` (default 50) are skipped, counting each
  exposure on its own and only the frames that meet `--where`; all selected
  nights must share one scope and filter (from the folder names).
- The result (32-bit linear FITS), a README listing the nights, and the log go to
  `Targets/<target>/processing/<date>_siril-<what>_<scope>_<filter>/`. `<what>` is
  `all`, or the exposure (`30s`) when the nights hold others too, and a short code
  for a `--where` condition, which the README spells out. `--name` overrides it.
- Needs Siril 1.4+: `siril-cli` on the PATH, `/Applications/Siril.app`, or the
  Flatpak (`org.siril.Siril`), which must be allowed to see the archive and
  scratch disk: `flatpak override --user --filesystem=/run/media/$USER --filesystem=/data org.siril.Siril`.

**`--changed`** stacks whatever `astro-ingest` queued instead of one target.
For each queued target, the new nights are grouped by scope and filter, and each
group is stacked together with all of that target's nights of the same scope and
filter (mosaic or not), so every result is the target's full stack including the
new night. When the target has several exposures, only those of the new nights are
stacked again. Thanks to the stored batch masters, that costs one small batch plus the
combine. Runs are named `<today>_siril-all_<scope>_<filter>`, e.g.
`2026-10-20_siril-all_S50_IRCUT`.

- Queued nights are dropped with a note, not stacked, when they're Moon/Sun data,
  have fewer than `--min-frames` frames, or their target or night folder can't be
  found. A target renamed since ingest (e.g. `NGC7331` → `NGC7331_Deer-Lick-Galaxy`)
  is still found by its prefix.
- A group's nights leave the queue once its stack succeeds. A failed group stays
  queued for the next run, the remaining groups still run, and the exit status is 1.
- `--dry-run` shows each group's plan and leaves the queue alone.
- A bad night goes in like any other. To leave it out, restack the target by hand
  with `--nights`; the stored masters for the other nights are reused.

### astro-nightly

```
astro-nightly [SOURCE ...] [--yes] [--no-previews] [--no-backup] [--no-stack] [--dry-run]
```

`astro-ingest`, then `astro-backup`, then `astro-stack --changed`, each only if the
one before succeeded, so new data is on the NAS before any stacking starts. The
machine is kept awake for the whole run. `SOURCE`, `--yes` and `--no-previews`
go to `astro-ingest`; without `--yes` it asks once before copying, and everything
after that runs unattended. `--no-backup` skips the backup (e.g. the NAS is off),
`--no-stack` stops after it, and `--dry-run` shows what would be ingested and what's
already queued. The exit status is that of the step that failed.

### astro-frame-stats

```
astro-frame-stats TARGET NIGHT [--compare] [--variants LIST] [--crop X,Y,W,H] [--work DIR] [--dry-run]
```

Use it to choose frame-filter settings from data instead of a fixed percentage.
It debayers and plate-solves one night exactly as `astro-stack` does, then
writes to `Targets/<target>/processing/frame-stats/<night>/`:

- `frames.csv`: every frame's time, mosaic panel, FWHM, weighted FWHM,
  roundness, sky background and star count, as measured by Siril;
- `summary.txt`: the spread of each measure, robust outliers (more than
  3 sigma from the median), how many frames 90/75/60% cuts drop, and the same
  per panel, so a background cut that only removes one panel's (brighter) sky
  shows up;
- `frames_over_time.png`, `histograms.png`: the measures over the night,
  coloured by panel, with the cut lines.

`--compare` then registers and stacks the night once per variant (`all`,
`current` = astro-stack's filter, `wfwhm75`, `wfwhm60`, `outliers`), measures
star FWHM and background noise in the same crop of each, saves a same-stretch
JPG of each crop, and writes `comparison.txt`. Each variant takes a full
register + stack of the night, so start with a smaller night. Re-running
reuses the debayered frames and finished stacks. The scratch folder is printed
at the end; delete it when you're done.

### astro-process

```
astro-process TARGET [RUN] [--crop X,Y,W,H | --crop deep] [--sensor S] [--filter F]
              [--whiteref W] [--bg-degree N] [--sky TARGET] [--saturation A]
              [--dual-band | --no-dual-band] [--ha NM,WIDTH] [--oiii NM,WIDTH]
              [--desat-cyan A] [--no-sxt] [--set STEP.NAME=VALUE]... [--note TEXT]
              [--work DIR] [--dry-run] [--recipe broadband|dual-band|galaxy|nebula]
astro-process TARGET [RUN] --attempt N [--set STEP.NAME=VALUE]... [--from STEP]
              [--edited STEP=FILE]
astro-process TARGET --list
astro-process TARGET [RUN] --settings
```

Automates the Siril half of processing (Step 5 in [PIPELINE.md](PIPELINE.md)) so
every image starts from the same, reasonable point. It works on the newest
`processing/<run>/*_linear.fit` (or the `RUN` given) and writes a
16-bit TIFF to a new folder, `processing/<run>/attempt-NNN/`. The image after
each step (`01_crop`, `02_bg`, `03_spcc`, `04_offset`, `05_stretch1`,
`06_stretch2`, `07_stretched`, `08_final`) is kept in the scratch folder. It
then splits that TIFF into starless and stars images with
[`astro-sxt`](#astro-sxt) when `rc-astro` is installed.

All stretch settings come from the sky level, measured after each step:

- **offset:** black point per channel 5 noise-sigma below the sky (removes the
  grey offset that otherwise washes out the colour);
- **stretch 1:** GHS, luminance, symmetry point just above the sky, D 3, b 6, HP 0.95;
- **stretch 2:** GHS, symmetry point 1.3x the new sky, shadow protection at the
  sky, D 2, b 4;
- **final black point:** puts the sky at `--sky` (default 0.10), never clipping
  more than 0.1% of pixels;
- **saturation** `--saturation` (default 0.5).

The values used are written to the attempt's `README.txt`. The crop defaults to trimming
the empty mosaic edges; background samples are placed automatically, which can
be fooled by a very large galaxy. Treat the result as a starting point: change a
setting and run it again (below), or take over a step by hand.

The SPCC sensor comes from the scope named in the stack's header: S30 Pro (Siril
calls it `Sony IMX585`), S30, S50 Pro or S50. `--sensor` overrides it.

**Dual-band mode** turns on by itself for stacks shot through the LP filter (`FILTER`
is `LP` in the header, or the run name ends in `_LP`). Nebula often fills these
fields, so there is little real sky to measure:

- **background:** a plane fitted only to dark patches with no excess Hα. Siril's
  automatic samples land on faint nebula and subtract it;
- **colour:** SPCC in narrowband mode, Hα 656.3/20 nm and OIII 500.7/30 nm (`--ha`,
  `--oiii`), or a named filter with `--filter`;
- **black point:** per channel, from the same dark patches, so dark dust is neutral
  and faint Hα stays red;
- **stretch:** one GHS pass (`05_stretch`; there is no 06 or 07) that puts the dark
  patches at `--sky` (default 0.08). It lifts faint nebulae hard, and eases off by
  itself for bright ones such as M42 so their detail isn't burned out;
- **saturation:** reds only, 0.3. `--desat-cyan 0.6` also tames the cyan glare of
  bright stars such as Alnitak, but it mutes real OIII, so don't use it on nebulae
  that have some.

**Galaxy recipe** (`--recipe galaxy`, for IR-cut stacks). A large galaxy such as M31 breaks
the assumption that most of the field is sky: automatic background samples land on its halo
and subtract it, and the sky comes out too dark for the outer disk to show.

- **crop:** the well-covered area, as `--crop deep`, but widened where that would cut into the
  galaxy. Shallow outer mosaic panels upset the background and weaken the stretch.
  `--crop auto` keeps everything that has data;
- **background:** finds the galaxy, keeps clear of it by `background.margin` (0.15 of its
  size) to allow for halo too faint to see, and fits the sky that is left. A plane, or a
  curve where a plane isn't enough;
- **black point:** per channel, from that same sky, so it is neutral;
- **blue:** a galaxy's arms are bluer than its core, but seldom blue outright. This moves the
  disk's average colour toward neutral and widens the differences from it, without changing
  brightness or the stars outside the galaxy. It goes beyond the measured colour:
  `--set blue.amount=0` keeps that, 2 is strong;
- **stretch:** one GHS pass that puts the sky at `stretch.sky` (0.10), with its steepest
  point just above the sky. The rule was fitted to two M31 images stretched by hand. Raise
  it to lift the outer disk more. `stretch.fade` (0.5) is how far bright areas fade toward
  white: at 0 they keep their full colour, and a core looks burnt orange;
- **sky:** then darkened to `--sky` (default 0.05) with a black point, which leaves the galaxy
  lifted. `--sky 0.1` keeps the sky as the stretch left it;
- **saturation:** 0.25.

Attempts that start from a galaxy one use the recipe too. Dust-lane contrast and smaller
stars are for Photoshop, with the starless and stars files.

**Nebula recipe** (`--recipe nebula`, for IR-cut stacks). The core of M42 is thousands of times
brighter than the dust around it, so one stretch curve either burns out the core or loses the dust.

- **crop:** `deep`; **background** and **black point:** from dark patches, as in dual-band mode;
- **hydrogen:** if the target also has an LP stack, aligns it and takes the fine detail of the
  hydrogen from whichever stack is cleaner. Broad colour stays as the IR-cut stack has it,
  because the LP filter can't see reflected starlight and would turn blue nebulae purple. The
  LP stack is left out when it makes the hydrogen less than 1.15x cleaner, when its stars are
  over 1.25x wider, or when the two don't show the same structure; the README of the attempt
  says which. `hydrogen.stack` picks a run (default: the newest LP one) or `none`.
  `hydrogen.amount` (1.6) makes the hydrogen stronger than measured; 1 keeps the measured strength;
- **stretch:** lifts faint dust, holds down broad brightness separately and adds the detail back
  on top. `stretch.core` (0.66) is the brightness of the core, `stretch.contrast` (1.4) lifts the
  outer clouds more when lower, `stretch.detail` (2) is the strength of fine structure,
  `stretch.color` (1.2) the colour (1 is as measured), and `--sky` (0.05) the sky.

Siril looks up stars online to calibrate the LP stack's colours. If that fails, the run stops;
run it again later, or add `--set hydrogen.stack=none`.

`--crop deep` (any recipe) keeps the largest rectangle with nearly the lowest noise.
Use it when single-panel and mosaic nights share a stack, to drop the shallow outer
panels and the seam around the deep area.

**Attempts.** Every run is kept as `processing/<run>/attempt-NNN/`, numbered across all
of a target's stacks: the TIFF, its starless and stars versions, a `README.txt`, and
`attempt.json` with every setting, measured value, Siril command and software version.
Nothing is replaced. To try something else, start from an attempt and say what changes:

```bash
astro-process M31 --settings                                  # what can be changed
astro-process M31 --attempt 3 --set stretch.D=2.5 --note "softer"
astro-process M31 --attempt 3 --set background.degree=1 --dry-run
astro-process M31 2026-12-10 --attempt 3                      # the same settings on another stack
astro-process M31 --list
```

- **Only what a change affects runs again.** Each step's image is stored in the scratch
  folder (`$ASTRO_WORK/process/<target>/<run>/`) under a fingerprint of the stack, the
  Siril version and every setting that led to it. You can open those in Siril. Deleting
  them is safe; they are made again when needed. Siril updates start from the beginning.
- **Automatic and set values.** A setting left on `auto` is measured again when an earlier
  step changes. One you set stays, until you set it to `auto` or `default`.
- **Doing a step by hand.** Open the image of the step before in Siril, do your version,
  save it as 32-bit FITS, and carry on from it with
  `--edited background=~/M31_bg.fit`. A copy is kept with the attempt, and attempts that
  start from it use it too, until `--edited none`.
- **`--from STEP`** runs a step and everything after it again even if nothing changed.
- Settings that would repeat an earlier attempt point you to it instead.

Photoshop work isn't part of an attempt: a new attempt is a new base image. Folders named
`auto/` from before attempts existed are left as they are.

### astro-sxt

```
astro-sxt IMAGE... [--depth 16U] [--no-unscreen] [--device auto] [--overwrite] [--dry-run]
```

Runs StarXTerminator through RC Astro's command-line tool, `rc-astro`, which
needs a StarXTerminator licence (the Photoshop or PixInsight one works) and
`rc-astro license` run once on the machine. For each image it writes
`<name>_starless.tif` and `<name>_stars.tif` beside it. The stars are
"unscreened" by default, so the stars layer in blend mode Screen over the
starless one rebuilds the original exactly; `--no-unscreen` gives original minus
starless instead. Images already split are skipped unless `--overwrite`. Set
`RC_ASTRO` if `rc-astro` isn't on your PATH. `astro-process` runs it on its own
TIFF when `rc-astro` is installed (`--no-sxt` to skip).

### astro-moon

```
astro-moon [VIDEO | NIGHT] [--keep 35] [--max-frames 1500] [--scale 1|2]
           [--sharpen none|light|normal|strong] [--bayer auto|none|PATTERN]
           [--out DIR] [--overwrite] [--dry-run]
```

Stacks a video of the Moon. With no argument it takes the newest night in
`Targets/Moon/raw/` that has a video; give the start of a night's name
(`2026-12-23`) or a video file to choose. Each video is stacked on its own.

It measures every frame, keeps the sharpest `--keep` percent, lines them up
(shift and rotation, so long clips are fine), then lines up small patches
separately to take out the shimmer of the air, and averages them at twice the
video's size. Any phase works; sharpening eases off at the Moon's edge, where it
would draw a false bright rim. Frames where the Moon is cut off or dimmed by
cloud are left out.

Results go to `Targets/Moon/processing/<night>/`: `<name>_moon.tif` (finished,
16-bit), `<name>_moon_unsharpened.tif` (to sharpen yourself), a `.jpg`, and a
`.txt` with the settings and measurements. A minute of 4K video takes a few
minutes and about 4 GB of scratch space (in `ASTRO_WORK` when that is set).

**RAW recordings** (`.avi`) hold more detail than the `.mp4` and are used instead of
it when both are there. They are recognized and debayered automatically; if the
Moon comes out orange or blue, give the pattern with `--bayer`.

### astro-merge-targets

```
astro-merge-targets SOURCE DEST [--dry-run] [--yes] [--alias NAME ...] [--archive PATH]
```

For two targets that turn out to be one field of view and should be stacked
together, e.g. `astro-merge-targets IC5070 NGC7000`. SOURCE and DEST are folder
names or unique prefixes. Start with `--dry-run`.

- Moves SOURCE's `raw/` and `seestar-stacks/` into DEST. A night folder that
  exists in both is merged into DEST's. Moves are renames on the archive
  drive, so contents and checksums don't change.
- Refuses to move anything if a file would land on a different existing file;
  a file already at DEST with the same SHA-256 is treated as merged and the
  SOURCE duplicate is removed.
- Rewrites the moved paths in `MANIFEST.sha256` (the old manifest is kept as
  `_tools/MANIFEST.sha256.before-merge-<time>`) and in the stacking queue, and
  rebuilds both targets' `notes.md` tables.
- Adds `"<Seestar name><TAB>DEST"` to `_tools/targets.tsv` (IC5070 → `IC 5070`),
  so future sessions of that object are filed under DEST. `targets.tsv` is
  checked before catalogue-id matching, so this works even while the SOURCE
  folder still exists. Add other names with `--alias`.
- Leaves SOURCE's `notes.md`, `processing/` and `final/` in place and doesn't
  delete the SOURCE folder; tidy it by hand.
- Re-running after an interruption finishes the job.
- Backups never delete, so after the next `astro-backup` the old SOURCE paths
  remain on the NAS and mirror drive beside the new ones. Remove them there by
  hand to reclaim the space.

Afterwards, restack DEST (`astro-stack DEST --dry-run` first): nights whose
frame count changed are restacked, the other stored masters are reused.

### astro-dashboard

```
astro-dashboard [--port 8765] [--host 127.0.0.1] [--archive PATH] [--open] [--read-only]
                [--allow-host NAME] [--tailscale-user LOGIN]
```

Serves a dashboard at <http://127.0.0.1:8765/> showing what the archive holds.
The folders are the only source of truth: every page load reads `Targets/`,
`_tools/` and `incoming/` again (well under a second), so the dashboard is
current as soon as `astro-ingest` or `astro-backup` finishes. The dashboard
itself never writes to the archive; the commands it runs for you do, exactly as
they would from a terminal.

- **Overview**: total integration, hours per night stacked by site, hours by
  site, and a card per target with its newest processed image.
- **Site filter** (top right): every number, chart and list follows it. Sites
  come from session folder names (`S30-TX` is site `TX`; no tag is home) and
  their display names from `_tools/site-names.tsv` (`tag<TAB>name`, `-` for home).
- **Target pages**: integration over time per site, hours by filter and scope,
  every session, and every image in `processing/`, `final/` and
  `seestar-stacks/`. Each astro-stack run shows the hours and nights it used
  (from its `README.txt`; a `final/` folder with the same name inherits them).
  Tick **Compare** on two to four images to view them side by side or, for two,
  with a swipe divider. Comparison links can be bookmarked.
- **Stack**: choose which frames go into a stack. Pick a target and a scope,
  site and filter (one stack never mixes them), then narrow by exposure,
  elevation, Moon, star size and dates, or untick single nights. While you drag,
  the page shows the hours and frames left, what each rule costs, about how much
  more noise that means, and for every night which part is kept. Save a
  selection under a name to use it again: it is a rule, not a list of files, so
  nights you add later are picked up too. **Check the plan and disk space** runs
  `astro-stack --dry-run`; stacking starts from there, after you confirm. The
  page also shows the same `astro-stack` command for the terminal.
  Star size works for frames Siril has measured, which stacking them once does;
  the others are kept, and counted. Frames come from `astro-index`'s table
  (`_tools/frames.sqlite`), which the page keeps up to date; the first time takes
  a few minutes. Selections are in `_tools/selections.json` and are backed up;
  the table is not, so the page is not there with `--backup-copy`.
- **Explore**: the sky as it stood over one of your sites at any moment, with
  the Earth under it. Rise from the ground to orbit, watch daylight cross the
  globe, and see your pictures in their places among the stars, filling in as
  the hours build up. The strip at the top is every night at every site; click
  one to replay it, with a dot for each exposure along the target's path. Pick
  a target to fly to it and, where it has several versions (runs, sites or the
  Seestar's own stack), to compare them lined up on the same stars with
  **Blink** or the **Split** slider.
  Finished images carry no position, so they are placed by matching their stars
  to a stack of the same target, a neighbour or the nights they were made from;
  a picture that cannot be matched is listed with the reason. The first visit
  takes a while as each picture is read, placed and drawn once
  (`tools/dashboard/placing.py`); the results are kept in the cache below.
  Sites need coordinates in `_tools/sites.tsv`. Nothing is loaded from the
  internet; the Earth and star data are in `tools/dashboard/static/explore/`
  (see its `CREDITS.md`). The Earth needs WebGL 2.
- **Sky**: planning for the next 30 nights at each site. Tonight's Moon (phase,
  rise and set), sunset, astronomical darkness, and the dark window with no
  Moon; a chart of every night's dark-and-moonless hours through the lunar
  cycle (click a night to plan it); each target's meridian time, peak altitude,
  dark moonless hours above 30° and distance from the Moon; and an altitude
  chart through the night for up to five targets. Target positions come from
  the FITS headers of their frames; times are local to each site, from an
  optional third column in `_tools/site-names.tsv` (e.g. `TX<TAB>Texas<TAB>America/Chicago`,
  default: this computer's time zone). Computed locally with low-precision
  Sun and Moon formulas: rise, set and twilight times to within a minute or two.
- **Planner** (on the Sky page): each target's *equivalent dark hours*, its
  time above 30° in astronomical dark with each moment weighted by how much the
  Moon brightens the sky behind it (Krisciunas & Schaefer 1991): an hour under a
  sky twice as bright counts as half. Broadband targets (galaxies, IR-cut) take
  the full moonlight; LP targets (emission nebulae through the dual-band filter)
  a fraction of it. A target's type comes from the filters used on it and can be
  switched with a click. For each night and site the planner splits the night
  into up to three stretches of at least an hour, one target each, in time
  order: broadband where one of your broadband targets reaches 80% of its
  moonless value (so moonless dark goes to galaxies), LP while the Moon is up,
  and your ranking breaking ties (each place down the list costs a target 6%).
  A change of target has to earn 0.4 equivalent hours, and each change is
  explained (the Moon setting or rising, a target dropping below 30°). The
  ranked target list, the 80% threshold, the LP filter's moonlight factor and
  each site's darkness can be changed on the page (kept in the browser); a
  site's darkness (SQM) can also be given as a fourth column of
  `_tools/site-names.tsv`. A darker site makes the Moon matter more: from a
  suburban sky, broadband targets are rarely held back.
- **Weather** (on the Sky page), per site, from free sources with no keys:
  an hourly forecast for the next four days in the style of a Clear Sky Chart
  (total, high, mid and low cloud, chance of rain, humidity, wind; darker is
  better) under a strip showing dark, moonlit and twilight hours, from
  [Open-Meteo](https://open-meteo.com) (CC BY 4.0); a satellite loop of the last
  three hours centred on the site, GeoColor or infrared, from NASA GIBS
  (GOES-East, GOES-West or Himawari, whichever sees the site best; frames arrive
  20–60 minutes late); the nearest NWS radar loop for US sites; and the site's
  [Clear Sky Chart](https://www.cleardarksky.com) (with seeing and transparency)
  when its key is the fifth column of `_tools/site-names.tsv` (e.g.
  `StrfrntObsTX`, from the chart's URL). Tonight's card and the suggested plan
  show each night's forecast cloud over astronomical dark. Only coordinates
  rounded to 0.1° (about 10 km) are sent out; forecasts and satellite tiles are
  cached in `~/.cache/astro-tools/dashboard/weather/` (tiles are pruned after
  two days).
- **Backups & pipeline**: each backup destination's last good run, last full
  check and how many sessions it is missing; anything not yet backed up; the
  `incoming/` folder; the stacking queue; free disk space. A destination you no
  longer use (an old external drive) can be **retired**: it leaves the cards,
  status and buttons but keeps its history, and can be brought back. The list
  is kept in `~/.config/astro-tools/dashboard.json`; the primary (`ASTRO_NAS`)
  cannot be retired.

- **Jobs**: runs `astro-ingest`, `astro-backup`, `astro-stack` and
  `astro-nightly` with a live log. Ingest always starts with a dry run whose
  result page offers to copy the new files; stacking has a preview. The same
  buttons appear where they apply (each backup destination, `incoming/`, the
  stacking queue, each target).

Running commands from the page:

- One job at a time, and none while one of these commands is running from a
  terminal. Each runs the repo's script exactly as its installed command would
  (the config is sourced first), in its own process group, so closing the page
  or restarting the dashboard does not stop it; a restarted dashboard picks the
  job up again. **Stop** sends an interrupt (as Ctrl-C), then stops it harder.
- Ingesting `incoming/` is refused while files there changed in the last two
  minutes, since a copy may still be running; the page asks you to confirm.
- Logs are kept in `~/.local/state/astro-tools/dashboard/jobs/` (last 200 jobs).
- Starting or stopping a job needs a token that only the dashboard's own page
  has, a JSON request, and the right `Host`/`Origin`, so another web page open
  in your browser cannot start one. `--read-only` switches commands off; on a
  non-local `--host` they are off unless `--allow-remote-actions`.

A session counts as backed up when nothing in it changed after the start of
the last complete backup to `ASTRO_NAS`. JPG/PNG/TIFF previews and auto-stretched
previews of linear FITS stacks (and Explore's placed pictures) are made on first view and cached in
`~/.cache/astro-tools/dashboard/` (safe to delete). PSD files are not previewed.

It listens on 127.0.0.1 only, as there is no login. To keep it running, use a
systemd user service (`systemctl --user`), or start it when needed.

**Viewing it from other devices (Tailscale).** Run a second, read-only copy
and let `tailscale serve` put it on your tailnet with HTTPS; nothing is exposed
to the internet. The read-only page has no command token, no Jobs tab and no
command buttons, and the server refuses commands whatever is sent.
`--allow-host` lets it answer to the tailnet name (it otherwise answers only to
127.0.0.1, against DNS rebinding) and `--tailscale-user` limits it to your own
tailnet login, which Tailscale Serve passes on with each request, so other
people's devices on the tailnet get a 403:

```
# ~/.config/systemd/user/astro-dashboard-tailnet.service
[Unit]
Description=astro-dashboard, read-only, for this tailnet (behind tailscale serve)
After=network-online.target

[Service]
ExecStart=%h/.local/bin/astro-dashboard --port 8770 --read-only --allow-host MACHINE.TAILNET.ts.net --tailscale-user YOU@EXAMPLE.COM
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
```

```
systemctl --user enable --now astro-dashboard-tailnet
loginctl enable-linger                                  # start it at boot, before you log in
sudo tailscale serve --bg --https=443 http://127.0.0.1:8770
```

Then open `https://MACHINE.TAILNET.ts.net/` from any of your devices
(`tailscale status --json` shows the name as `Self.DNSName`; HTTPS certificates
must be on for the tailnet). `tailscale serve status` shows the setting and
`sudo tailscale serve --https=443 off` removes it. The page works on phones:
charts scale, and the forecast shows two days on narrow screens.

**Hosting a viewer elsewhere (Docker, from the NAS's backup copy).** To keep
the read-only view up when the archive computer is off, run it in a container
on a server, reading the backup copy on the NAS. `--backup-copy` makes it
read-only, leaves out the Backups & pipeline page and backup status (the copy
has no backup logs, stack queue or `incoming/`), and re-reads the share every
5 minutes in the background. New nights and images appear after the next
`astro-backup`. Mount the share read-only (here SMB, with a NAS user that only
has read access), then use `tools/dashboard/compose.example.yaml`:

```
# /etc/fstab (credentials file: username=..., password=..., mode 600, owned by root)
//nas.example.net/homes/you/Astrophotography /mnt/astro-archive cifs ro,credentials=/etc/cifs-astro,uid=1000,gid=1000,vers=3.0,soft,_netdev,nofail 0 0

mkdir -p ~/services/astro-dashboard && cd ~/services/astro-dashboard
git clone https://github.com/theresamclaird/astro-tools.git
cp astro-tools/tools/dashboard/compose.example.yaml compose.yaml   # set --allow-host to your name
docker compose up -d --build
```

and point the reverse proxy at it, e.g. Caddy:
`astro.example.net { reverse_proxy 127.0.0.1:8790 }`. Update with
`git -C astro-tools pull && docker compose up -d --build`.

### astro-index

```
astro-index [update] [--rebuild]
astro-index hours [TARGET]
astro-index find [TARGET] [--where CONDITION] [--files]
astro-index goal TARGET FILTER HOURS [--site TAG]
astro-index goals [TARGET]
```

Keeps a table of every light frame in the archive and answers questions about it:

```bash
astro-index hours M42                       # hours per site, filter and exposure, and how much without the Moon
astro-index goal M42 IRCUT 12 --site TX     # I want 12 hours with the LP filter off, from Texas
astro-index goals                           # what each goal still needs
astro-index find M42 --where "filter = 'IRCUT' and moon_alt < 0 and altitude > 35"
```

- `FILTER` is `LP` or `IRCUT` (what the Seestar uses when its LP filter is off).
- `--where` takes any SQL condition on `target`, `night`, `site` (`home` or a tag),
  `scope`, `filter`, `mosaic`, `exposure`, `gain`, `temp`, `time`, `hours`, `altitude`,
  `moon_alt`, `sun_alt`, `moon_lit` (%), `moon_sep` (degrees from the target), and
  Siril's measurements `fwhm`, `wfwhm`, `roundness`, `background` and `stars`.
  `--files` lists the files instead of counting them per night.
- Hours are what was captured; `astro-stack` leaves out the worst frames.

**The folders stay the source of truth.** The table, `_tools/frames.sqlite`, holds
nothing that can't be read again: delete it whenever you like. It isn't backed up.
Goals are in `_tools/goals.tsv`, which is. The first run reads every frame's header,
which takes a while on a hard drive; you can stop it and carry on later. After that,
each command reads only the folders that changed.

**Siril's measurements** are kept by `astro-stack` from now on, in
`<master>.frames.tsv` beside each batch master, and read from `astro-frame-stats`
reports. Nights stacked before this have none until they're stacked again
(`--rebuild`) or measured with `astro-frame-stats`. `wfwhm` is relative to the other
frames of its batch, and `background` depends on filter and exposure, so compare
those only between like frames; `fwhm` compares anywhere for the same telescope.

### Mosaics

There are two ways to turn a Seestar mosaic into an image:

**1. Per-panel (the `seestar-*` tools).** Best for large mosaics with many
panels (Sadr, NGC 7000):

```bash
seestar-split-panels "Sadr_mosaic_sub"            # dry run: shows the panels it found
seestar-split-panels "Sadr_mosaic_sub" --apply
seestar-reject-frames Sadr_mosaic_panels --scan   # optional: look for obstructed frames
seestar-stack-panels  Sadr_mosaic_panels --only 2 # try one panel first
seestar-stack-panels  Sadr_mosaic_panels
seestar-prep-panels   Sadr_mosaic_panels
seestar-mosaic        Sadr_mosaic_panels
```

Each script's docstring explains its choices in detail (why the panels are
plate-solved rather than star-matched, why background extraction is degree-1,
how the crop is measured, and so on).

**2. One Siril run over every sub.** Plate-solve every frame, register onto
the full mosaic canvas and stack in one pass. This is how the full-week M31
stack was made; see `siril/examples/m31_week.ssf` and `run_m31_week.sh`.

> **Note:** the mosaic tools and the M31 example still expect the original
> Seestar folder layout (`<Target>_mosaic_sub`) and paths on the old T9 drive.
> Updating them to read from the archive's `raw/<night>/` folders and write to
> `processing/` is the next planned change.

## The archive layout

```
<archive>/
  README.md
  MANIFEST.sha256             SHA-256 of every archived file
  Targets/
    M31_Andromeda-Galaxy/
      raw/2026-10-11_S50_mosaic_IRCUT/       light frames, untouched
          previews/                          Seestar per-frame JPGs
      seestar-stacks/                        the scope's own stacks
      processing/<date>_<description>/       working files; can be regenerated
      final/<date>_<description>/            finished images
      notes.md                               sessions table + your notes
  _tools/
    targets.tsv                              optional extra name mappings
    sites.tsv                                observing sites for site tags
    goals.tsv                                hours wanted per target and filter (astro-index)
    frames.sqlite                            astro-index's table; can be deleted, not backed up
    selections.json                          selections saved on the dashboard's Stack page
    site-names.tsv                           optional site names, time zones, SQM and Clear Sky Chart keys (astro-dashboard)
    logs/                                    astro-backup logs
```

`raw/`, `seestar-stacks/`, `final/` and `notes.md` are irreplaceable;
`processing/` can always be rebuilt from `raw/`.

## Tests

```bash
python3 -m unittest discover tests
```

## License

MIT. See [LICENSE](LICENSE).
