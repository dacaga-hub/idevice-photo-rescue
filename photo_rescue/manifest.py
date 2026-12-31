"""The manifest records what the device had and what was copied, so a rescue can be
resumed after an interruption and checked later without the device."""

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

FILENAME = "rescue-manifest.json"
VERSION = 1
_FORBIDDEN = str.maketrans({char: "_" for char in '<>:"\\|?*'} | {chr(code): "_" for code in range(32)})


class ManifestError(Exception):
    pass


@dataclass
class Entry:
    size: int
    mtime: float
    local: str  # relative to the destination, with forward slashes
    sha256: str | None = None  # None until the file has been copied in full


class Manifest:
    def __init__(self, dest, udid):
        self.dest = Path(dest)
        self.udid = udid
        self.entries: dict[str, Entry] = {}
        self.scan_errors: dict[str, str] = {}
        self._taken: set[str] = set()

    @classmethod
    def load(cls, dest):
        """Return the manifest stored in dest, or None if there is none."""
        path = Path(dest) / FILENAME
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except ValueError as error:
            raise ManifestError(f"{path} is damaged: {error}") from error
        if not isinstance(data, dict) or data.get("version") != VERSION:
            raise ManifestError(f"{path} has an unsupported format")
        manifest = cls(dest, data["udid"])
        manifest.scan_errors = data["scan_errors"]
        manifest.entries = {remote: Entry(**entry) for remote, entry in data["files"].items()}
        manifest._taken = {entry.local.casefold() for entry in manifest.entries.values()}
        return manifest

    def save(self):
        self.dest.mkdir(parents=True, exist_ok=True)
        data = {
            "version": VERSION,
            "udid": self.udid,
            "scan_errors": self.scan_errors,
            "files": {remote: asdict(entry) for remote, entry in sorted(self.entries.items())},
        }
        temporary = self.dest / (FILENAME + ".part")
        temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.dest / FILENAME)

    def path_of(self, entry):
        return self.dest / entry.local

    def is_copied(self, entry):
        """Quick check used to resume. `verify` is the one that re-reads the contents."""
        path = self.path_of(entry)
        return entry.sha256 is not None and path.is_file() and path.stat().st_size == entry.size

    def expect(self, remote):
        """Register a file seen on the device and return its entry."""
        entry = self.entries.get(remote.path)
        if entry and (entry.size, entry.mtime) == (remote.size, remote.mtime):
            return entry
        if entry and entry.sha256 is None:
            entry.size, entry.mtime = remote.size, remote.mtime
            return entry
        # New file, or a different photo that reuses the name of one already rescued:
        # either way it gets its own local name, so nothing already on disk is overwritten.
        entry = Entry(remote.size, remote.mtime, self._free_name(remote.path))
        self.entries[remote.path] = entry
        return entry

    def _free_name(self, remote_path):
        parts = []
        for part in PurePosixPath(remote_path).parts:
            if part == "/":
                continue
            clean = part.translate(_FORBIDDEN).rstrip(". ")
            parts.append(clean or "_")
        base = PurePosixPath(*parts)
        candidate, number = base, 1
        while str(candidate).casefold() in self._taken or (self.dest / candidate).exists():
            number += 1
            candidate = base.with_name(f"{base.stem}~{number}{base.suffix}")
        self._taken.add(str(candidate).casefold())
        return str(candidate)


def sha256_of(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
