"""Read-only access to the device. Nothing in this module writes to it."""

import posixpath
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from pymobiledevice3.exceptions import AfcException, AfcFileNotFoundError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.afc import AfcService


@dataclass(frozen=True)
class RemoteFile:
    path: str
    size: int
    mtime: float


@dataclass
class Listing:
    files: list[RemoteFile] = field(default_factory=list)
    # Paths that could not be examined: they may hide photos, so they are never dropped silently.
    errors: dict[str, str] = field(default_factory=dict)


@asynccontextmanager
async def connect(udid=None):
    """Yield (lockdown, afc) for the given device, or the first one connected."""
    lockdown = await create_using_usbmux(serial=udid)
    try:
        async with AfcService(lockdown=lockdown) as afc:
            yield lockdown, afc
    finally:
        await lockdown.close()


async def list_files(afc, root):
    """List every file below root. Returns None if root does not exist."""
    try:
        await afc.stat(root)
    except AfcFileNotFoundError:
        return None

    listing = Listing()
    pending = [root]
    while pending:
        folder = pending.pop()
        try:
            names = await afc.listdir(folder)
        except AfcException as error:
            listing.errors[folder] = str(error)
            continue
        for name in names:
            path = posixpath.join(folder, name)
            try:
                info = await afc.stat(path)
                if info["st_ifmt"] == "S_IFLNK":
                    info = await afc.stat(await afc.resolve_path(path))
                    if info["st_ifmt"] != "S_IFREG":
                        listing.errors[path] = "link to something other than a file, not followed"
                        continue
            except AfcException as error:
                listing.errors[path] = str(error)
                continue
            if info["st_ifmt"] == "S_IFDIR":
                pending.append(path)
            elif info["st_ifmt"] == "S_IFREG":
                listing.files.append(RemoteFile(path, info["st_size"], info["st_mtime"].timestamp()))
    listing.files.sort(key=lambda file: file.path)
    return listing
