# idevice-photo-rescue

Extract the **synced photo library** from an old Apple iPod Touch to your PC —
no paid tools, no shady downloads — using the open-source
[`pymobiledevice3`](https://github.com/doronz88/pymobiledevice3) library.

> **Status: pilot.** Tested and working on an **iPod Touch 3G running iOS 5.1.1**,
> from which 2880 photos were recovered with the manual commands below.
> The `photo_rescue` tool automates that method; it is covered by tests against a
> simulated device but **has not yet been run against a real one**.
> The goal is to extend it to other Apple devices over time.

---

## Key finding

On this iPod, the synced photos are stored as **plain JPGs** under
`/PhotoData/Sync/` (in `NNNSYNCD` subfolders). **There is no proprietary format
to decode** — they copy across with a single command. (Older *classic*
click-wheel iPods are different — they use `.ithmb` files — but that's out of
scope for this pilot.)

---

## Using the tool

With the [requirements](#requirements) installed, the device connected over USB
and **unlocked**, and the virtual environment active:

```bash
# 1. See what is on the device (copies nothing)
python -m photo_rescue scan

# 2. Copy it. If it gets interrupted, run the same command again to continue
python -m photo_rescue pull out/rescue

# 3. Check the copy (the device is no longer needed)
python -m photo_rescue verify out/rescue

# 4. Optional: a second copy sorted by date, without exact duplicates
python -m photo_rescue organize out/rescue out/organized --dry-run
python -m photo_rescue organize out/rescue out/organized
```

- **`pull`** never writes to the device. It saves `rescue-manifest.json` next to
  the photos, with the path, size and SHA-256 of each file. A file only counts as
  copied if its size matches what the device reported.
- **`verify`** re-reads every file and fails if any is missing, was altered, was
  never copied, or if part of the device could not be read. It needs the manifest,
  so it does not work on copies made with the manual commands.
- **`organize`** works on any folder of photos, including manual copies, and leaves
  the original untouched. Photos go to `YYYY/YYYY-MM/` by EXIF date, or to `undated/`
  if they have none (always the case for videos and HEIC). `organize-report.csv`
  lists where each file went and which ones were duplicates.

All commands exit with 0 if everything is fine, 1 if something is missing or
wrong, and 2 if they could not run.

### Locations (profiles)

| Profile | Path | Tested on |
|---|---|---|
| `synced` | `/PhotoData/Sync` | iPod Touch 3G, iOS 5.1.1 (manual commands) |
| `camera` | `/DCIM` | not tested |

All are read by default; use `--profile synced` to pick one. To support another
location, add an entry to `photo_rescue/profiles.py`.

---

## The manual method

These are the original commands, with no tool involved. With the iPod connected over USB, **unlocked**, on the home screen, and the
virtual environment active:

```bash
# 1. Does the device connect? (go/no-go check; prints model, iOS, etc.)
python -m pymobiledevice3 lockdown info

# 2. List the media root (/var/mobile/Media)
python -m pymobiledevice3 afc ls /

# 3. Locate the synced photos (JPGs in SYNCD subfolders)
python -m pymobiledevice3 afc ls -r /PhotoData

# 4. Copy EVERYTHING to the PC (-i = keep going if a file fails)
python -m pymobiledevice3 afc pull /PhotoData/Sync ./out/photos -i
```

`pull` **only copies**; it never deletes or modifies anything on the device.
The commands that write to the iPod are separate and explicit (`rm`, `push`).

### Verify a manual copy

```bash
# How many JPGs were copied?
find ./out/photos -iname '*.jpg' | wc -l

# Any 0-byte corrupt files? (should print nothing)
find ./out/photos -iname '*.jpg' -size 0
```

Open a few JPGs from different folders to confirm they render, and **copy the
result to a second location** (external drive, cloud) before calling the rescue
done. A rescue isn't finished until there are two copies.

---

## Requirements

Tested on **Windows 11**. The `pymobiledevice3` commands are identical on
macOS/Linux; only the venv activation and the drivers differ.

1. **iTunes installed** (Windows) — provides the *Apple Mobile Device USB*
   driver and the `usbmux` service that `pymobiledevice3` needs to talk over USB.
   Without that driver, Windows leaves the iPod in **MTP** mode and only `/DCIM`
   is visible.
2. **Python 3.10+** and a virtual environment:

```bash
python -m venv .venv

# Activate the venv:
source .venv/Scripts/activate     # Windows (Git Bash)
# .\.venv\Scripts\Activate.ps1    # Windows (PowerShell)
# source .venv/bin/activate       # macOS / Linux

pip install -r requirements.txt
```

On PowerShell, if it blocks activation due to the script policy:
`Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`.

To leave the venv: `deactivate`.

---

## If the iPod doesn't show up (Windows: MTP mode)

Check in **Device Manager** that the iPod appears under *Universal Serial Bus
controllers* as **"Apple Mobile Device USB Driver"**. If it instead shows up
under *Portable Devices* as MTP, Windows didn't pick up the Apple driver and you
won't reach `/PhotoData` over AFC (you'll only see `/DCIM`).

What fixed it: Device Manager → right-click the iPod → **Uninstall** (tick
"delete the driver software") → disconnect → **reboot the PC** → reconnect. With
iTunes installed, on reconnect it picks up the Apple driver and moves to
*Universal Serial Bus controllers*.

---

## What we learned

- **Explore the filesystem before assuming anything.** The initial plan assumed
  the photos would be proprietary `.ithmb` files that needed decoding. They
  weren't — they were JPGs. An `afc ls -r /PhotoData` up front would have shown
  that and saved half the design.
- **The CLI avoids the async mess.** `pymobiledevice3` v11 uses an async API
  (`create_using_usbmux` is a coroutine); calling it as a sync function fails
  with `coroutine ... was never awaited`. The CLI wraps all of that — for a
  one-off rescue by hand, it's the simplest, most reliable route. (`photo_rescue` uses the async API
  because resuming and verifying need per-file control.)
- **No paid software or jailbreak needed.** Just the right driver and AFC.

---

## Notes

- **Quality:** it's whatever iTunes put on the device when syncing (here, mostly
  1024×768, with others such as 1152×768 and 1366×768). There's no higher-resolution original inside the iPod; for that
  you'd need the computer it was originally synced from.
- **Dates:** `IMG_XXXX.JPG` filenames don't guarantee chronological order, but
  2828 of the 2880 photos kept an EXIF date, which is what `organize` uses.
- **Duplicates:** 92 of the 2880 files were exact copies of another one.
- **Privacy:** `out/` is in `.gitignore`. Don't push recovered photos to a
  public repository. The manifest contains the device's unique ID (UDID), so
  don't publish it either.
- **License:** this project is MIT. `pymobiledevice3` is GPL-3.0-or-later, so
  distributing a bundle that includes both (such as an `.exe`) would likely have
  to comply with the GPL.

---

## Tests

No device needed:

```bash
python -m unittest
```

---

## Repo structure

```
idevice-photo-rescue/
├── README.md          # this file: the real story + the commands
├── requirements.txt   # pinned dependencies
├── photo_rescue/
│   ├── cli.py         # scan, pull, verify, organize
│   ├── profiles.py    # where photos live on a device
│   ├── device.py      # connection and listing (read-only)
│   ├── rescue.py      # copy, resume and verify
│   ├── manifest.py    # record of what was found and copied
│   └── organize.py    # sort by date, skip duplicates
├── tests/             # run against a simulated device
├── .gitignore         # ignores out/, .venv/, etc.
└── .vscode/           # recommended extensions
```
