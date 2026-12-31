"""Command line. Exit codes: 0 all good, 1 something is missing or wrong, 2 could not run."""

import argparse
import asyncio
import sys
from collections import Counter
from pathlib import Path, PurePosixPath

from pymobiledevice3.exceptions import (
    ConnectionFailedToUsbmuxdError,
    ConnectionTerminatedError,
    NoDeviceConnectedError,
    PyMobileDevice3Exception,
)

from . import organize, rescue
from .device import connect, list_files
from .manifest import Manifest, ManifestError
from .profiles import PROFILES


def show_problems(title, problems, limit=20):
    if not problems:
        return
    print(f"\n{title} ({len(problems)}):")
    for path, problem in list(problems.items())[:limit]:
        print(f"  {path}: {problem}")
    if len(problems) > limit:
        print(f"  ... and {len(problems) - limit} more")


def show_progress(done, total):
    if done % 25 == 0 or done == total:
        print(f"\r{done}/{total}", end="\n" if done == total else "", flush=True)


async def scan_device(lockdown, afc, names):
    print(f"Device: {lockdown.product_type}, iOS {lockdown.product_version}")
    listings = {}
    for name in names or PROFILES:
        profile = PROFILES[name]
        listing = await list_files(afc, profile.root)
        if listing is None:
            print(f"[{name}] {profile.root}: not on this device")
            continue
        listings[profile.root] = listing
        size = sum(file.size for file in listing.files) / 1024**2
        kinds = Counter(PurePosixPath(file.path).suffix.lower() or "(none)" for file in listing.files)
        print(f"[{name}] {profile.root}: {len(listing.files)} files, {size:.1f} MB")
        print("    " + ", ".join(f"{kind} {count}" for kind, count in kinds.most_common()))
        if not profile.tested_on:
            print("    note: this location has not been tested on real hardware")
        show_problems("Could not be examined", listing.errors)
    return listings


async def cmd_scan(args):
    async with connect(args.udid) as (lockdown, afc):
        listings = await scan_device(lockdown, afc, args.profile)
    return 0 if listings and not any(listing.errors for listing in listings.values()) else 1


async def cmd_pull(args):
    manifest = Manifest.load(args.dest)
    async with connect(args.udid) as (lockdown, afc):
        if manifest is None:
            manifest = Manifest(args.dest, lockdown.udid)
        elif manifest.udid != lockdown.udid:
            raise ManifestError(f"{args.dest} holds photos from another device; choose another folder")
        listings = await scan_device(lockdown, afc, args.profile)
        if not listings:
            print("Nothing to copy.")
            return 1
        result = await rescue.pull(afc, listings, manifest, show_progress)
    print(f"Copied {result.copied}, already there {result.skipped}, failed {len(result.failed)}")
    show_problems("Failed", result.failed)
    incomplete = result.failed or manifest.scan_errors
    print("\nIncomplete: run pull again to retry." if incomplete else "\nNow run verify to check the copy.")
    return 1 if incomplete else 0


def cmd_verify(args):
    manifest = Manifest.load(args.dest)
    if manifest is None:
        raise ManifestError(f"no manifest in {args.dest}; verify only works on folders created by pull")
    problems = rescue.verify(manifest)
    show_problems("Problems", problems)
    if problems:
        return 1
    print(f"OK: all {len(manifest.entries)} files are present and intact")
    return 0


def cmd_organize(args):
    if not args.source.is_dir():
        raise ValueError(f"{args.source} is not a folder")
    steps = organize.plan(args.source, args.dest)
    unique = [step for step in steps if not step.duplicate_of]
    undated = sum(step.target.parent.name == "undated" for step in unique)
    print(f"{len(steps)} files: {len(unique)} unique ({undated} undated), {len(steps) - len(unique)} duplicates")
    if args.dry_run:
        print("Dry run: nothing was written.")
    else:
        organize.apply(steps, args.dest)
        print(f"Done. Details in {args.dest / organize.REPORT}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m photo_rescue", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    device = argparse.ArgumentParser(add_help=False)
    device.add_argument("--udid", help="device to use (default: the first one connected)")
    device.add_argument(
        "--profile",
        action="append",
        choices=PROFILES,
        help="location to read; can be repeated (default: all). "
        + "; ".join(f"{profile.name}: {profile.description}" for profile in PROFILES.values()),
    )

    command = commands.add_parser("scan", parents=[device], help="list what the device has, copy nothing")
    command.set_defaults(run=cmd_scan)

    command = commands.add_parser("pull", parents=[device], help="copy photos; run again to resume")
    command.add_argument("dest", type=Path)
    command.set_defaults(run=cmd_pull)

    command = commands.add_parser("verify", help="check a copy made by pull; the device is not needed")
    command.add_argument("dest", type=Path)
    command.set_defaults(run=cmd_verify)

    command = commands.add_parser("organize", help="make a second copy sorted by date, without duplicates")
    command.add_argument("source", type=Path)
    command.add_argument("dest", type=Path)
    command.add_argument("--dry-run", action="store_true", help="only show the totals")
    command.set_defaults(run=cmd_organize)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # device file names may not fit the console encoding
    args = build_parser().parse_args(argv)
    try:
        outcome = args.run(args)
        return asyncio.run(outcome) if asyncio.iscoroutine(outcome) else outcome
    except KeyboardInterrupt:
        message = "interrupted; run the same command again to continue"
    except NoDeviceConnectedError:
        message = "no device found; connect it over USB and unlock it"
    except ConnectionFailedToUsbmuxdError:
        message = "cannot reach Apple's USB service; is iTunes installed and running?"
    except (ConnectionTerminatedError, ConnectionError):
        message = "connection to the device lost; reconnect it and run the same command to continue"
    except (PyMobileDevice3Exception, ManifestError, ValueError, OSError) as error:
        message = str(error) or type(error).__name__
    print(f"\nError: {message}", file=sys.stderr)
    return 2
