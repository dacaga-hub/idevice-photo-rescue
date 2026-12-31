import asyncio
import io
import posixpath
import tempfile
import unittest
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image
from pymobiledevice3.exceptions import AfcException, AfcFileNotFoundError, ConnectionTerminatedError

from photo_rescue import cli, organize, rescue
from photo_rescue.device import list_files
from photo_rescue.manifest import Manifest

ROOT = "/PhotoData/Sync"


class FakeAfc:
    """In-memory stand-in for AfcService, limited to the read calls we use."""

    def __init__(self, files):
        self.files = dict(files)
        self.mtime = datetime(2012, 5, 1)
        self.broken, self.truncated, self.links = set(), set(), {}
        self.bad_dirs = set()
        self.disconnect_at = None
        self.opened = []
        self.handles = {}

    def _names(self, folder):
        prefix = folder.rstrip("/") + "/"
        paths = [*self.files, *self.links]
        return sorted({path[len(prefix):].split("/")[0] for path in paths if path.startswith(prefix)})

    async def listdir(self, folder):
        if folder in self.bad_dirs:
            raise AfcException("denied", 10)
        return self._names(folder)

    async def stat(self, path):
        if path in self.links:
            kind, size = "S_IFLNK", 0
        elif path in self.files:
            kind, size = "S_IFREG", len(self.files[path])
        elif self._names(path):
            kind, size = "S_IFDIR", 0
        else:
            raise AfcFileNotFoundError("not found", 8)
        return {"st_ifmt": kind, "st_size": size, "st_mtime": self.mtime}

    async def resolve_path(self, path):
        return posixpath.join(posixpath.dirname(path), self.links[path])

    async def fopen(self, path):
        if len(self.opened) == self.disconnect_at:
            raise ConnectionTerminatedError()
        self.opened.append(path)
        if path in self.broken:
            raise AfcException("read error", 4)
        data = self.files[path]
        self.handles[len(self.opened)] = io.BytesIO(data[:-1] if path in self.truncated else data)
        return len(self.opened)

    async def fread(self, handle, size):
        return self.handles[handle].read(size)

    async def fclose(self, handle):
        del self.handles[handle]


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.dest = self.tmp / "copy"
        self.afc = FakeAfc({f"{ROOT}/100SYNCD/IMG_{n}.JPG": bytes([n]) * (n + 1) for n in range(5)})

    def pull(self):
        async def go():
            manifest = Manifest.load(self.dest) or Manifest(self.dest, "u1")
            listings = {ROOT: await list_files(self.afc, ROOT)}
            return await rescue.pull(self.afc, listings, manifest)

        return asyncio.run(go())

    def problems(self):
        return rescue.verify(Manifest.load(self.dest))


class PullTest(Base):
    def test_copies_everything_and_keeps_time(self):
        self.assertEqual(self.pull().copied, 5)
        self.assertEqual(self.problems(), {})
        copy = self.dest / "PhotoData/Sync/100SYNCD/IMG_3.JPG"
        self.assertEqual(copy.read_bytes(), b"\x03" * 4)
        self.assertEqual(copy.stat().st_mtime, self.afc.mtime.timestamp())
        self.assertEqual(list(self.dest.rglob("*.part")), [])
        self.assertEqual(self.afc.handles, {})

    def test_multi_chunk_file(self):
        self.afc.files[f"{ROOT}/big.JPG"] = b"abcdefg" * 400_000
        self.pull()
        self.assertEqual(self.problems(), {})

    def test_resumes_after_disconnection(self):
        self.afc.disconnect_at = 2
        with self.assertRaises(ConnectionTerminatedError):
            self.pull()
        self.assertEqual(list(self.problems().values()), ["never copied"] * 3)
        self.afc.disconnect_at = None
        result = self.pull()
        self.assertEqual((result.copied, result.skipped), (3, 2))
        self.assertEqual(len(self.afc.opened), 5)
        self.assertEqual(self.problems(), {})

    def test_unreadable_and_truncated_files_are_reported(self):
        self.afc.broken = {f"{ROOT}/100SYNCD/IMG_1.JPG"}
        self.afc.truncated = {f"{ROOT}/100SYNCD/IMG_2.JPG"}
        result = self.pull()
        bad = self.afc.broken | self.afc.truncated
        self.assertEqual((result.copied, set(result.failed)), (3, bad))
        self.assertEqual(set(self.problems()), bad)
        self.assertFalse((self.dest / "PhotoData/Sync/100SYNCD/IMG_2.JPG").exists())

    def test_unlistable_folder_fails_verify_until_it_is_read(self):
        self.afc.files[f"{ROOT}/101SYNCD/IMG_9.JPG"] = b"x"
        self.afc.bad_dirs = {f"{ROOT}/101SYNCD"}
        self.pull()
        self.assertEqual(set(self.problems()), self.afc.bad_dirs)
        self.afc.bad_dirs = set()
        self.pull()
        self.assertEqual(self.problems(), {})

    def test_verify_detects_damage_and_pull_repairs_missing(self):
        self.pull()
        folder = self.dest / "PhotoData/Sync/100SYNCD"
        (folder / "IMG_3.JPG").write_bytes(b"XXXX")  # same size
        (folder / "IMG_4.JPG").unlink()
        self.assertEqual(len(self.problems()), 2)
        self.assertEqual(self.pull().copied, 1)
        self.assertEqual(len(self.problems()), 1)

    def test_reused_name_does_not_overwrite_rescued_photo(self):
        self.pull()
        self.afc.files[f"{ROOT}/100SYNCD/IMG_0.JPG"] = b"another photo"
        self.assertEqual(self.pull().copied, 1)
        folder = self.dest / "PhotoData/Sync/100SYNCD"
        self.assertEqual((folder / "IMG_0.JPG").read_bytes(), b"\x00")
        self.assertEqual((folder / "IMG_0~2.JPG").read_bytes(), b"another photo")

    def test_file_link_is_copied_and_awkward_names_stay_inside(self):
        self.afc.links[f"{ROOT}/link.JPG"] = "100SYNCD/IMG_4.JPG"
        self.afc.files[f"{ROOT}/link.JPG"] = self.afc.files[f"{ROOT}/100SYNCD/IMG_4.JPG"]
        self.afc.files[f"{ROOT}/a:b?.JPG"] = b"1"
        self.afc.files[f"{ROOT}/A_b_.jpg"] = b"2"  # clashes once cleaned, ignoring case
        self.afc.files[f"{ROOT}/..\\..\\evil.JPG"] = b"3"
        self.assertEqual(self.pull().copied, 9)
        self.assertEqual(self.problems(), {})
        self.assertEqual([path.name for path in self.tmp.iterdir()], ["copy"])


class CliTest(Base):
    def run_cli(self, *args, udid="u1"):
        @asynccontextmanager
        async def connect(_udid):
            yield SimpleNamespace(udid=udid, product_type="iPod3,1", product_version="5.1.1"), self.afc

        out = io.StringIO()
        with mock.patch.object(cli, "connect", connect), redirect_stdout(out), redirect_stderr(out):
            code = cli.main([str(arg) for arg in args])
        return code, out.getvalue()

    def test_scan_writes_nothing(self):
        code, out = self.run_cli("scan")
        self.assertEqual(code, 0)
        self.assertIn("5 files", out)
        self.assertIn("/DCIM: not on this device", out)
        self.assertEqual(self.afc.opened, [])

    def test_pull_then_verify(self):
        self.assertEqual(self.run_cli("pull", self.dest)[0], 0)
        self.assertEqual(self.run_cli("verify", self.dest)[0], 0)

    def test_other_device_and_missing_manifest_are_refused(self):
        self.run_cli("pull", self.dest)
        self.assertEqual(self.run_cli("pull", self.dest, udid="u2")[0], 2)
        self.assertEqual(self.run_cli("verify", self.tmp)[0], 2)

    def test_failed_file_gives_exit_code_1(self):
        self.afc.broken = {f"{ROOT}/100SYNCD/IMG_1.JPG"}
        self.assertEqual(self.run_cli("pull", self.dest)[0], 1)
        self.assertEqual(self.run_cli("verify", self.dest)[0], 1)


class OrganizeTest(Base):
    def photo(self, name, color, date=None):
        path = self.tmp / "src" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        exif = Image.Exif()
        if date:
            exif.get_ifd(0x8769)[36867] = date
        Image.new("RGB", (8, 8), color).save(path, exif=exif)
        return path

    def test_sorts_and_skips_duplicates(self):
        first = self.photo("a/IMG_1.JPG", "red", "2012:03:04 05:06:07")
        (self.tmp / "src/b").mkdir()
        copy = self.tmp / "src/b/IMG_7.JPG"
        copy.write_bytes(first.read_bytes())
        self.photo("c/IMG_1.JPG", "blue", "2012:03:04 05:06:07")  # same name and date
        self.photo("IMG_2.JPG", "green", "0000:00:00 00:00:00")
        (self.tmp / "src/notes.txt").write_text("ignored")

        for _ in range(2):  # running again must be harmless
            steps = organize.plan(self.tmp / "src", self.dest)
            organize.apply(steps, self.dest)
        self.assertEqual(len(steps), 4)
        self.assertEqual([step.source.name for step in steps if step.duplicate_of], ["IMG_7.JPG"])
        self.assertEqual(len(list((self.dest / "2012/2012-03").iterdir())), 2)
        self.assertTrue((self.dest / "2012/2012-03/20120304_050607_IMG_1.JPG").exists())
        self.assertTrue((self.dest / "undated/IMG_2.JPG").exists())
        self.assertTrue(copy.exists())

    def test_refuses_nested_folders(self):
        with self.assertRaises(ValueError):
            organize.plan(self.tmp, self.dest)


if __name__ == "__main__":
    unittest.main()
