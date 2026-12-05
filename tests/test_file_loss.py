"""Regression tests for three ways av1batch could lose a file, on synthetic files in a temp folder.

ffmpeg/ffprobe are replaced by stubs, so no real video, encoder or batch folder is needed.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import av1batch  # noqa: E402

SRC_BYTES = os.urandom(1_100_000)  # above the 1 MB floor for files main() picks up
OLD_BACKUP = b"an earlier, different original that must survive" * 1000


def fake_probe(path):
    av1 = str(path).endswith(av1batch.TMP_SUFFIX)
    return {"format": {"duration": "10.0"},
            "streams": [{"index": 0, "codec_type": "video", "codec_name": "av1" if av1 else "h264",
                         "width": 640, "height": 360, "pix_fmt": "yuv420p"}]}


def fake_ffmpeg(cmd, logfile):
    Path(cmd[-1]).write_bytes(b"\0" * 100_000)  # the "AV1 output", well under --max-ratio
    return 0


def fake_run(cmd, *a, **kw):  # only the encoder check reaches subprocess.run in these runs
    return subprocess.CompletedProcess(cmd, 0, stdout=" V....D libsvtav1  SVT-AV1\n", stderr="")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="av1batch-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(setattr, av1batch, "RUN_LOG", None)

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_main(self, *argv, ffmpeg=fake_ffmpeg):
        with mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]), \
                mock.patch.object(av1batch.subprocess, "run", fake_run), \
                mock.patch.object(av1batch, "probe", fake_probe), \
                mock.patch.object(av1batch, "run_ffmpeg", ffmpeg), \
                mock.patch.object(av1batch, "extract_covers", lambda *a: []), \
                mock.patch.object(av1batch, "decode_errors", lambda *a: None):
            av1batch.main()


def state_rows(root):
    p = root / ".av1batch" / "state.tsv"
    return [l.split("\t") for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


class BackupCollision(Tmp):
    """1. A file already at the default backup path <root>_orig/<rel> must not be overwritten."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.src = self.write(self.root / "sample.mp4", SRC_BYTES)
        self.backup = self.tmp / "Videos_orig" / "sample.mp4"

    def convert(self, ffmpeg=fake_ffmpeg):
        self.run_main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", ffmpeg=ffmpeg)

    def test_normal_backup_keeps_original_bytes(self):
        self.convert()
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertFalse(self.src.exists())
        self.assertTrue((self.root / "sample.mkv").is_file())
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "done"])

    def test_existing_backup_is_not_overwritten(self):
        self.write(self.backup, OLD_BACKUP)
        self.convert()
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        row = state_rows(self.root)[-1]
        self.assertEqual(row[:2], ["sample.mp4", "fail"])
        self.assertIn(av1batch.BACKUP_TAKEN, row[-1])
        self.assertIn(av1batch.BACKUP_TAKEN, (self.root / ".av1batch" / "av1batch.log").read_text(encoding="utf-8"))

    def test_backup_appearing_during_encode_is_not_overwritten(self):
        def ffmpeg_then_backup(cmd, logfile):  # passes the early check, collides at the move
            self.write(self.backup, OLD_BACKUP)
            return fake_ffmpeg(cmd, logfile)
        self.convert(ffmpeg_then_backup)
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "fail"])

    def test_move_to_backup(self):
        self.write(self.backup, OLD_BACKUP)
        self.assertFalse(av1batch.move_to_backup(self.src, self.backup))
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        other = self.tmp / "Videos_orig" / "sub" / "new.mp4"
        self.assertTrue(av1batch.move_to_backup(self.src, other))
        self.assertEqual(other.read_bytes(), SRC_BYTES)
        self.assertFalse(self.src.exists())


class ArchiveIsBackup(Tmp):
    """2. --archive-dir naming the --backup-dir folder must not delete the only backup."""

    def setUp(self):
        super().setUp()
        self.backup = self.tmp / "orig"
        self.kept = self.write(self.backup / "sub" / "only-copy.mp4", SRC_BYTES)

    def test_same_location_spellings(self):
        same = [("/mnt/d/Videos_orig", "D:\\Videos_orig"),
                ("/mnt/d/Videos_orig", "d:/videos_orig/"),
                ("D:\\Videos_orig\\", "D:/VIDEOS_ORIG"),
                ("D:\\a\\x\\..\\Videos_orig", "D:\\a\\Videos_orig"),
                ("D:\\a\\\\Videos_orig", "D:\\a\\Videos_orig")]
        for backup, archive in same:
            self.assertTrue(av1batch.same_location(backup, archive), (backup, archive))
        for backup, archive in [("/mnt/d/Videos_orig", "E:\\Videos_orig"),
                                ("D:\\Videos_orig", "D:\\Videos_orig2"),
                                ("D:\\Videos_orig", "D:\\Videos_orig\\sub")]:
            self.assertFalse(av1batch.same_location(backup, archive), (backup, archive))

    def test_same_location_through_a_link(self):
        link = self.tmp / "link-to-orig"
        if os.name == "nt":  # a junction needs no admin rights
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.backup)], capture_output=True)
            if r.returncode:
                self.skipTest("could not create a junction")
        else:
            link.symlink_to(self.backup, target_is_directory=True)
        self.assertTrue(av1batch.same_location(self.backup, av1batch.win_path(link)))

    def test_archive_backups_keeps_backup_when_archive_is_backup(self):
        archive = str(self.backup).upper() + "\\" if os.name == "nt" else av1batch.win_path(self.backup)
        with mock.patch.object(av1batch.subprocess, "run", side_effect=AssertionError("archive step ran")):
            av1batch.archive_backups(self.backup, archive)
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)

    def test_main_refuses_before_archiving(self):
        root = self.tmp / "Videos"
        root.mkdir()  # empty: nothing to convert, as in the report
        with mock.patch.object(av1batch.shutil, "which", return_value="powershell.exe"), \
                mock.patch.object(av1batch, "archive_backups", side_effect=AssertionError("archive step ran")):
            with self.assertRaises(SystemExit) as cm:
                self.run_main(root, "--encoder", "svt", "--backup-dir", self.backup,
                              "--archive-dir", av1batch.win_path(self.backup) + "\\")
        self.assertIn("backup folder", str(cm.exception.code))
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)

    @unittest.skipUnless(shutil.which("powershell.exe"), "needs Windows PowerShell")
    def test_normal_archive_still_moves(self):
        if os.name != "nt" and not str(self.tmp).startswith("/mnt/"):
            self.skipTest("PowerShell cannot see this temp folder; set TMPDIR to a /mnt/<drive> folder")
        archive = self.tmp / "archive"
        av1batch.archive_backups(self.backup, av1batch.win_path(archive))
        self.assertEqual((archive / "sub" / "only-copy.mp4").read_bytes(), SRC_BYTES)
        self.assertFalse(self.kept.exists())

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "needs Windows PowerShell")
    def test_powershell_step_refuses_self_copy(self):
        # second line of defence, should the folder check above ever miss a spelling
        with mock.patch.object(av1batch, "same_location", return_value=False):
            av1batch.archive_backups(self.backup, str(self.backup).upper())
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)


class DupSelfMatch(Tmp):
    """3. --find-dups/--delete-dups must never treat a file as its own duplicate."""

    def setUp(self):
        super().setUp()
        self.root, self.backup = self.tmp / "Videos", self.tmp / "Videos_orig"
        self.work = self.root / ".av1batch"
        self.work.mkdir(parents=True)
        self.state = self.work / "state.tsv"

    def done(self, rel, size):
        with self.state.open("a", encoding="utf-8") as f:
            f.write(f"{rel}\tdone\t{size}\t1\t\t0\t\n")

    def dups(self, files, delete):
        deleted = av1batch.find_dups(self.root, files, self.state, self.backup, None, self.work, delete)
        rows = [l.split("\t") for l in (self.work / "duplicates.tsv").read_text(encoding="utf-8").splitlines()[1:]]
        return deleted, rows

    def test_missing_output_does_not_match_the_file_itself(self):
        # the report's case: old/sample.mkv done, its output gone; the backup and new/sample.mkv identical
        self.done("old/sample.mkv", len(SRC_BYTES))
        self.write(self.backup / "old" / "sample.mkv", SRC_BYTES)
        new = self.write(self.root / "new" / "sample.mkv", SRC_BYTES)
        for delete in (False, True):
            deleted, rows = self.dups([new], delete)
            self.assertEqual(deleted, [])
            self.assertTrue(all(r[3] != r[4] for r in rows), rows)
            self.assertFalse([r for r in rows if r[0] != "unconfirmed"], rows)
            self.assertEqual(new.read_bytes(), SRC_BYTES)

    def test_identical_files_still_deduplicated(self):
        keep = self.write(self.root / "a" / "x.mp4", SRC_BYTES)
        dup = self.write(self.root / "b" / "deeper" / "x.mp4", SRC_BYTES)
        deleted, rows = self.dups([keep, dup], True)
        self.assertEqual(deleted, [dup])
        self.assertTrue(keep.is_file())
        self.assertFalse(dup.exists())
        self.assertEqual([r[0] for r in rows], ["same"])

    def test_copy_of_converted_original_still_deduplicated(self):
        # old/sample.mp4 was converted and its output later moved; other/sample.mp4 is a copy of the original
        self.done("old/sample.mp4", len(SRC_BYTES))
        self.write(self.backup / "old" / "sample.mp4", SRC_BYTES)
        out = self.write(self.root / "moved" / "sample.mkv", b"av1 output")
        copy = self.write(self.root / "other" / "sample.mp4", SRC_BYTES)
        deleted, rows = self.dups([copy, out], True)
        self.assertEqual(deleted, [copy])
        self.assertTrue(out.is_file())
        self.assertEqual([(r[0], r[3], r[4]) for r in rows], [("converted", "moved/sample.mkv", "other/sample.mp4")])


if __name__ == "__main__":
    unittest.main()
