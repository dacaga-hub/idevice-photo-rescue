"""Copy photos off the device, and check the copy."""

import hashlib
import os
from dataclasses import dataclass, field

from pymobiledevice3.exceptions import AfcException

from .manifest import sha256_of

CHUNK = 1024 * 1024
SAVE_EVERY = 50


class IncompleteRead(Exception):
    pass


@dataclass
class PullResult:
    copied: int = 0
    skipped: int = 0
    failed: dict[str, str] = field(default_factory=dict)


async def copy_file(afc, remote_path, size, mtime, target):
    """Copy one file and return its SHA-256. target only appears once it is complete."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    received = 0
    try:
        handle = await afc.fopen(remote_path)
        try:
            with open(temporary, "wb") as file:
                while received < size:
                    chunk = await afc.fread(handle, min(CHUNK, size - received))
                    if not chunk:
                        break
                    file.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
        finally:
            await afc.fclose(handle)
        if received != size:
            raise IncompleteRead(f"received {received} of {size} bytes")
        os.utime(temporary, (mtime, mtime))
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return digest.hexdigest()


async def pull(afc, listings, manifest, progress=lambda done, total: None):
    """Copy every listed file that is not already copied.

    listings maps each scanned root to its Listing. A file the device refuses to serve is
    recorded and skipped; a lost connection or a full disk stops the run. In both cases the
    manifest is saved, so running again continues from there.
    """
    for root, listing in listings.items():
        manifest.scan_errors = {
            path: error
            for path, error in manifest.scan_errors.items()
            if path != root and not path.startswith(root + "/")
        } | listing.errors

    files = [file for listing in listings.values() for file in listing.files]
    todo = [(file, manifest.expect(file)) for file in files]
    manifest.save()  # before copying: verify must know what is missing if we get cut off

    result = PullResult()
    try:
        for done, (file, entry) in enumerate(todo, start=1):
            if manifest.is_copied(entry):
                result.skipped += 1
            else:
                entry.sha256 = None
                try:
                    entry.sha256 = await copy_file(
                        afc, file.path, file.size, file.mtime, manifest.path_of(entry)
                    )
                    result.copied += 1
                except (AfcException, IncompleteRead) as error:
                    result.failed[file.path] = str(error)
                if result.copied % SAVE_EVERY == 0:
                    manifest.save()
            progress(done, len(todo))
    finally:
        manifest.save()
    return result


def verify(manifest):
    """Re-read every copied file. Returns {path: problem}; empty means the copy is complete."""
    problems = {path: f"could not be examined: {error}" for path, error in manifest.scan_errors.items()}
    for remote, entry in manifest.entries.items():
        path = manifest.path_of(entry)
        if entry.sha256 is None:
            problems[remote] = "never copied"
        elif not path.is_file():
            problems[remote] = f"missing from disk: {path}"
        elif path.stat().st_size != entry.size or sha256_of(path) != entry.sha256:
            problems[remote] = f"contents changed: {path}"
    return problems
