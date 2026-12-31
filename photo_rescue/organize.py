"""Build a copy of the photos sorted by date, without exact duplicates.

The source is never modified.
"""

import csv
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image

from .manifest import sha256_of

MEDIA = {".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff", ".heic", ".mov", ".mp4", ".m4v"}
REPORT = "organize-report.csv"
_EXIF_IFD = 0x8769
_DATE_TIME, _DATE_ORIGINAL, _DATE_DIGITIZED = 306, 36867, 36868


@dataclass(frozen=True)
class Step:
    source: Path
    target: Path
    duplicate_of: Path | None = None


def date_taken(path):
    """EXIF date, or None. File times are not used: they may just be the sync date."""
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            details = exif.get_ifd(_EXIF_IFD)
    except Exception:  # Pillow raises many types on damaged or unsupported files
        return None
    for value in (details.get(_DATE_ORIGINAL), details.get(_DATE_DIGITIZED), exif.get(_DATE_TIME)):
        try:
            return datetime.strptime(str(value).strip("\0 ")[:19], "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
    return None


def plan(source, dest):
    """Decide what goes where, without touching the disk."""
    source, dest = Path(source).resolve(), Path(dest).resolve()
    if source == dest or source in dest.parents or dest in source.parents:
        raise ValueError("source and destination must not contain each other")
    steps, first_seen, taken = [], {}, set()
    for path in sorted(source.rglob("*")):
        if path.suffix.lower() not in MEDIA or not path.is_file():
            continue
        digest = sha256_of(path)
        if digest in first_seen:
            original = first_seen[digest]
            steps.append(Step(path, original.target, original.source))
            continue
        taken_at = date_taken(path)
        if taken_at:
            folder = dest / f"{taken_at:%Y}" / f"{taken_at:%Y-%m}"
            name = f"{taken_at:%Y%m%d_%H%M%S}_{path.name}"
        else:
            folder, name = dest / "undated", path.name
        target = folder / name
        if str(target).casefold() in taken:  # same name, different photo
            target = folder / f"{Path(name).stem}_{digest[:12]}{path.suffix}"
        taken.add(str(target).casefold())
        first_seen[digest] = Step(path, target)
        steps.append(first_seen[digest])
    return steps


def apply(steps, dest):
    """Carry out the plan and write a CSV report. Safe to run again."""
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    for step in steps:
        if step.duplicate_of:
            continue
        if step.target.exists():
            if sha256_of(step.target) == sha256_of(step.source):
                continue
            raise FileExistsError(f"{step.target} already exists with different contents")
        step.target.parent.mkdir(parents=True, exist_ok=True)
        temporary = step.target.with_name(step.target.name + ".part")
        try:
            shutil.copy2(step.source, temporary)
            os.replace(temporary, step.target)
        finally:
            temporary.unlink(missing_ok=True)
    with open(dest / REPORT, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["source", "organized_as", "duplicate_of"])
        for step in steps:
            writer.writerow([step.source, step.target.relative_to(dest), step.duplicate_of or ""])
