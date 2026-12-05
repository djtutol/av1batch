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


def junction(link, target):
    """A directory link to target: a junction on Windows (no admin rights needed), else a symlink."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if r.returncode:
            raise unittest.SkipTest("could not create a junction")
    else:
        link.symlink_to(target, target_is_directory=True)


def no_fast_path(src):
    """Make rename/link of src fail as across volumes, so move_to_backup takes its copy path."""
    real_rename, real_link = os.rename, os.link

    def refuse(fn):
        def f(a, b, *x, **kw):
            if Path(a) == src:
                raise OSError(18, "Invalid cross-device link")
            return fn(a, b, *x, **kw)
        return f
    return mock.patch.multiple(av1batch.os, rename=refuse(real_rename), link=refuse(real_link))


def state_rows(root):
    p = root / ".av1batch" / "state.tsv"
    return [l.split("\t") for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


class BackupCollision(Tmp):
    """1. A file already at the backup path <root>_orig/<rel> must not be overwritten, however late it appears."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.src = self.write(self.root / "sample.mp4", SRC_BYTES)
        self.backup = self.tmp / "Videos_orig" / "sample.mp4"

    def convert(self, *extra, ffmpeg=fake_ffmpeg):
        self.run_main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=ffmpeg)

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
        self.convert(ffmpeg=ffmpeg_then_backup)
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "fail"])

    def test_backup_appearing_at_the_move_is_not_overwritten(self):
        # Codex P1: every existence check of the backup path finds it free, and the file appears right
        # after the check (another process or root sharing the backup folder); only the move can refuse
        real = os.path.lexists

        def free_then_taken(path):
            if Path(path) == self.backup:
                if not real(path):
                    self.write(self.backup, OLD_BACKUP)
                return False
            return real(path)
        with mock.patch.object(av1batch.os.path, "lexists", free_then_taken):
            self.convert()
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "fail"])

        # the user moves the old backup aside; the retry converts and backs up
        self.backup.rename(self.backup.with_name("sample.old.mp4"))
        self.convert("--retry-failed")
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertEqual(self.backup.with_name("sample.old.mp4").read_bytes(), OLD_BACKUP)
        self.assertTrue((self.root / "sample.mkv").is_file())
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "done"])

    def refuse_output_rename(self):
        real = Path.rename

        def refuse_final(path, target):
            if Path(target) == self.root / "sample.mkv":
                raise PermissionError(13, "output in use")
            return real(path, target)
        return mock.patch.object(Path, "rename", refuse_final)

    def test_failed_output_rename_puts_original_back_then_retry(self):
        # the original was already in the backup when publishing the output failed: it goes back to
        # its place, the run carries on, and --retry-failed converts it
        mtime = self.src.stat().st_mtime
        with self.refuse_output_rename():
            self.convert()
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertAlmostEqual(self.src.stat().st_mtime, mtime, delta=2)
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        row = state_rows(self.root)[-1]
        self.assertEqual(row[:2], ["sample.mp4", "fail"])
        self.assertIn("output rename failed", row[-1])

        self.convert("--retry-failed")
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertTrue((self.root / "sample.mkv").is_file())
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "done"])

    def test_failed_output_rename_and_failed_restore_keeps_backup(self):
        # if the original cannot go back either, it stays in the backup and state.tsv says where
        real = av1batch.move_to_backup

        def no_restore(src, dst):
            if Path(dst) == self.src:
                raise PermissionError(13, "folder locked")
            return real(src, dst)
        with self.refuse_output_rename(), mock.patch.object(av1batch, "move_to_backup", no_restore):
            self.convert()
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        row = state_rows(self.root)[-1]
        self.assertEqual(row[:2], ["sample.mp4", "fail"])
        self.assertIn(str(self.backup), row[-1])

    def test_move_to_backup_copy_path(self):
        # the path taken across volumes (and where hard links are missing): exclusive create, no replace
        self.write(self.backup, OLD_BACKUP)
        with no_fast_path(self.src):
            self.assertFalse(av1batch.move_to_backup(self.src, self.backup))
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        other = self.tmp / "Videos_orig" / "sub" / "new.mp4"
        mtime = self.src.stat().st_mtime
        with no_fast_path(self.src):
            self.assertTrue(av1batch.move_to_backup(self.src, other))
        self.assertEqual(other.read_bytes(), SRC_BYTES)
        self.assertAlmostEqual(other.stat().st_mtime, mtime, delta=2)
        self.assertFalse(self.src.exists())

    def test_move_to_backup_copy_failure_keeps_original(self):
        dst = self.tmp / "Videos_orig" / "sub" / "new.mp4"
        with no_fast_path(self.src), mock.patch.object(av1batch.shutil, "copyfileobj", side_effect=OSError(28, "disk full")):
            with self.assertRaises(OSError):
                av1batch.move_to_backup(self.src, dst)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse(dst.exists())

    @unittest.skipUnless(os.environ.get("AV1BATCH_TEST_OTHER_VOLUME"), "set AV1BATCH_TEST_OTHER_VOLUME to a folder on another volume")
    def test_move_to_backup_other_volume(self):
        other = Path(tempfile.mkdtemp(prefix="av1batch-test-", dir=os.environ["AV1BATCH_TEST_OTHER_VOLUME"]))
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        if other.stat().st_dev == self.tmp.stat().st_dev:
            self.skipTest("AV1BATCH_TEST_OTHER_VOLUME is on the temp folder's volume")
        taken = self.write(other / "taken.mp4", OLD_BACKUP)
        self.assertFalse(av1batch.move_to_backup(self.src, taken))
        self.assertEqual(taken.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        dst = other / "sub" / "sample.mp4"
        self.assertTrue(av1batch.move_to_backup(self.src, dst))
        self.assertEqual(dst.read_bytes(), SRC_BYTES)
        self.assertFalse(self.src.exists())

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
    """2. An archive path that is the backup itself (same folder, or a junction below) must not delete the only backup."""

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
        junction(link, self.backup)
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

    def test_junction_below_archive_root_keeps_backup(self):
        # Codex P1: different roots, but archive/sub is a junction to backup/sub
        archive = self.tmp / "archive"
        junction(archive / "sub", self.backup / "sub")
        with mock.patch.object(av1batch.subprocess, "run", side_effect=AssertionError("archive step ran")):
            av1batch.archive_backups(self.backup, av1batch.win_path(archive))
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "needs Windows PowerShell")
    def test_powershell_step_refuses_junction_then_retry_archives(self):
        # the PowerShell step on its own (as when WSL cannot see the archive drive), then a normal retry
        archive = self.tmp / "archive"
        junction(archive / "sub", self.backup / "sub")
        with mock.patch.object(av1batch, "local_path", lambda w: self.tmp / "not-mounted"):
            av1batch.archive_backups(self.backup, str(archive))
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)
        os.rmdir(archive / "sub")  # removes the junction only
        av1batch.archive_backups(self.backup, str(archive))
        self.assertEqual((archive / "sub" / "only-copy.mp4").read_bytes(), SRC_BYTES)
        self.assertFalse(self.kept.exists())

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "needs Windows PowerShell")
    def test_powershell_step_refuses_self_copy(self):
        # second line of defence, should the folder check above ever miss a spelling
        with mock.patch.object(av1batch, "same_location", return_value=False):
            av1batch.archive_backups(self.backup, str(self.backup).upper())
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)


class DupSelfMatch(Tmp):
    """3. --find-dups/--delete-dups must not delete a copy without proof, nor one file twice."""

    def setUp(self):
        super().setUp()
        self.root, self.backup = self.tmp / "Videos", self.tmp / "Videos_orig"
        self.work = self.root / ".av1batch"
        self.work.mkdir(parents=True)
        self.state = self.work / "state.tsv"

    def done(self, rel, size, out_size=1):
        with self.state.open("a", encoding="utf-8") as f:
            f.write(f"{rel}\tdone\t{size}\t{out_size}\t\t0\t\n")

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

    def test_unrelated_video_of_the_same_name_is_not_the_output(self):
        # Codex P1: output gone; z/sample.mkv is another video that merely shares the name
        self.done("old/sample.mkv", len(SRC_BYTES), 400_000)
        self.write(self.backup / "old" / "sample.mkv", SRC_BYTES)
        new = self.write(self.root / "new" / "sample.mkv", SRC_BYTES)
        other = self.write(self.root / "z" / "sample.mkv", os.urandom(700_000))
        for delete in (False, True):
            deleted, rows = self.dups([new, other], delete)
            self.assertEqual(deleted, [])
            self.assertEqual([(r[0], r[4], r[5]) for r in rows], [("unconfirmed", "new/sample.mkv", "output not found")])
            self.assertEqual(new.read_bytes(), SRC_BYTES)
            self.assertTrue(other.is_file())

    def test_identical_copies_with_missing_output_finish(self):
        # Codex P2: the same two copies used to land in two groups; the second stat of a deleted one crashed
        self.done("old/sample.mkv", len(SRC_BYTES), 400_000)
        self.write(self.backup / "old" / "sample.mkv", SRC_BYTES)
        new = self.write(self.root / "new" / "sample.mkv", SRC_BYTES)
        z = self.write(self.root / "z" / "sample.mkv", SRC_BYTES)
        deleted, rows = self.dups([new, z], True)
        self.assertEqual(deleted, [z])
        self.assertEqual(new.read_bytes(), SRC_BYTES)
        self.assertEqual([(r[0], r[3], r[4], r[5]) for r in rows], [("same", "new/sample.mkv", "z/sample.mkv", "deleted")])

    def test_path_in_two_groups_is_handled_once(self):
        # a by-name output that also matches by size (recorded output size == source size) puts z in a
        # 'same' group and a 'converted' group; it is deleted once, its twin kept, the report written
        self.done("old/sample.mkv", len(SRC_BYTES), len(SRC_BYTES))
        self.write(self.backup / "old" / "sample.mkv", SRC_BYTES)
        new = self.write(self.root / "new" / "sample.mkv", SRC_BYTES)
        z = self.write(self.root / "z" / "sample.mkv", SRC_BYTES)
        deleted, rows = self.dups([new, z], True)
        self.assertEqual(len(deleted), 1)
        self.assertEqual(len([p for p in (new, z) if p.is_file()]), 1)
        self.assertEqual([r[5] for r in rows], ["deleted"])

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
        self.done("old/sample.mp4", len(SRC_BYTES), len(b"av1 output"))
        self.write(self.backup / "old" / "sample.mp4", SRC_BYTES)
        out = self.write(self.root / "moved" / "sample.mkv", b"av1 output")
        copy = self.write(self.root / "other" / "sample.mp4", SRC_BYTES)
        deleted, rows = self.dups([copy, out], True)
        self.assertEqual(deleted, [copy])
        self.assertTrue(out.is_file())
        self.assertEqual([(r[0], r[3], r[4]) for r in rows], [("converted", "moved/sample.mkv", "other/sample.mp4")])


if __name__ == "__main__":
    unittest.main()
