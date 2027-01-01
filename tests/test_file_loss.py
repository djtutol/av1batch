"""Regression tests for three ways av1batch could lose a file, on synthetic files in a temp folder.

ffmpeg/ffprobe are replaced by stubs, so no real video, encoder or batch folder is needed.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import atexit, contextlib, gc, hashlib, io, json, os, re, shutil, subprocess, sys, tempfile, unittest
from stat import S_ISDIR
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "skills" / "av1batch" / "scripts"  # av1batch.py and setup-windows.ps1 (#11)
sys.path.insert(0, str(SCRIPTS))
import av1batch  # noqa: E402

# the script itself, not the repository root's launcher of the same name
assert Path(av1batch.__file__).resolve() == SCRIPTS / "av1batch.py", av1batch.__file__

# --delete-original is turned off in this version (#79). Its code stays, to be turned back on, and so do its tests: they
# run with it on (DELETE_ORIGINAL_ON) in this process, and as a process with delete_on_script(). The tests of its being
# off (test_public_review.DeleteOriginalOff) turn it off for themselves
DELETE_SWITCH = "\nDELETE_ORIGINAL_ON = False\n"
av1batch.DELETE_ORIGINAL_ON = True
_delete_on = []


def delete_on_script():
    """A copy of av1batch.py with DELETE_ORIGINAL_ON = True, for the tests of --delete-original that run the script as a
    process. Made once, in a temp folder removed when the tests end."""
    if not _delete_on:
        text = (SCRIPTS / "av1batch.py").read_text(encoding="utf-8")
        assert text.count(DELETE_SWITCH) == 1, "the switch of --delete-original is not where the tests expect it"
        folder = Path(tempfile.mkdtemp(prefix="av1batch-delete-on-"))
        atexit.register(shutil.rmtree, folder, True)
        p = folder / "av1batch.py"
        p.write_text(text.replace(DELETE_SWITCH, DELETE_SWITCH.replace("False", "True")), encoding="utf-8")
        _delete_on.append(p)
    return _delete_on[0]

SRC_BYTES = os.urandom(1_100_000)  # above the 1 MB floor for files main() picks up
OLD_BACKUP = b"an earlier, different original that must survive" * 1000


def fake_probe(path):
    av1 = str(path).endswith(av1batch.TMP_SUFFIX)
    return {"format": {"duration": "10.0"}, "frames": [{}],
            "streams": [{"index": 0, "codec_type": "video", "codec_name": "av1" if av1 else "h264",
                         "width": 640, "height": 360, "pix_fmt": "yuv420p",
                         # where the video ends, as ffmpeg's MKV muxer writes it for each track
                         **({"tags": {"DURATION": "00:00:10.000000000"}} if av1 else {})}]}


FAKE_FRAMES = 300  # the frames of a stand-in's source and output: 10 s at 30 fps


def fake_report(cmd, logfile, sizes=((640, 360),), frames=FAKE_FRAMES):
    """What run_ffmpeg records from a real ffmpeg, for a stand-in that plays it: its report (FRAME_SIZES: the picture
    sizes of the video stream the command maps, and ffmpeg's summary of it, written once it is done) and the frame count
    of its final statistics line (FRAMES). Left as they are when the stand-in recorded them itself (a child process
    playing ffmpeg through the real run_ffmpeg writes no report: that is recorded as above)."""
    if av1batch.FRAME_SIZES.get(str(logfile)) == "ffmpeg wrote no report":  # a child process that plays ffmpeg
        del av1batch.FRAME_SIZES[str(logfile)]
    maps = [str(cmd[i + 1]) for i, a in enumerate(cmd[:-1]) if a == "-map" and re.fullmatch(r"0:\d+", str(cmd[i + 1]))]
    stream = maps[0] if maps else "0:0"
    av1batch.FRAME_SIZES.setdefault(str(logfile), {"sizes": {stream: list(sizes)}, "ended": {stream}})
    av1batch.FRAMES.setdefault(str(logfile), frames)


def fake_ffmpeg(cmd, logfile):
    Path(cmd[-1]).write_bytes(b"\0" * 100_000)  # the "AV1 output", well under --max-ratio
    return 0


def as_ffmpeg(stand_in):
    """run_ffmpeg for a stand-in that plays ffmpeg: what it leaves in the log after the command line is taken as the
    stderr run_ffmpeg would have read, and counted the same way (av1batch.SOURCE_ERRORS), unless the stand-in records
    the encode itself. The strict check before an original is deleted (#37: -err_detect explode, no output file) goes
    to the stand-in only if it has strict_check = True; otherwise it finds nothing (exit code 0, no line)."""
    def run(cmd, logfile):
        av1batch.SOURCE_ERRORS.pop(str(logfile), None)
        av1batch.FRAME_SIZES.pop(str(logfile), None)
        av1batch.FRAMES.pop(str(logfile), None)
        if "-err_detect" in cmd and not getattr(stand_in, "strict_check", False):
            Path(logfile).write_text(" ".join(map(str, cmd)) + "\n\n", encoding="utf-8")
            av1batch.SOURCE_ERRORS[str(logfile)] = [0, "", True]
            fake_report(cmd, logfile)
            return 0
        rc = stand_in(cmd, logfile)
        fake_report(cmd, logfile)
        if str(logfile) not in av1batch.SOURCE_ERRORS:
            seen = av1batch.SOURCE_ERRORS[str(logfile)] = [0, "", True]
            try:
                text = Path(logfile).read_bytes().decode(errors="replace").partition("\n")[2]
            except OSError:
                text = ""
            for line in re.split(r"[\r\n]", text):
                av1batch.count_source_error(seen, line.strip())
        return rc
    return run


def fake_run(cmd, *a, **kw):  # only the encoder check reaches subprocess.run in these runs
    return subprocess.CompletedProcess(cmd, 0, stdout=" V....D libsvtav1  SVT-AV1\n", stderr="")


REAL_RUN = subprocess.run


def run_powershell(cmd, *a, **kw):
    """fake_run, but the archive step's PowerShell runs for real (#47: a real archive in a run of main())."""
    return (REAL_RUN if "powershell" in str(cmd[0]).lower() else fake_run)(cmd, *a, **kw)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="av1batch-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(setattr, av1batch, "RUN_LOG", None)
        # A main() that ended in SystemExit can leave its root's lock file open in a reference cycle until the garbage
        # is collected. The lock's name comes from the folder's number, which a later test's new folder can be given
        # again (Linux), so close such a file here: else that test's run finds the folder "already" locked.
        self.addCleanup(gc.collect)

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_main(self, *argv, ffmpeg=fake_ffmpeg, run=fake_run):
        """Run main() as the command line would; returns its exit code (None when main() returns)."""
        with mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]), \
                mock.patch.object(av1batch.subprocess, "run", run), \
                mock.patch.object(av1batch, "probe", fake_probe), \
                mock.patch.object(av1batch, "run_ffmpeg", as_ffmpeg(ffmpeg)), \
                mock.patch.object(av1batch, "extract_covers", lambda *a: []), \
                mock.patch.object(av1batch, "packet_count", lambda *a: FAKE_FRAMES), \
                mock.patch.object(av1batch, "decode_errors", lambda *a: None):
            try:
                av1batch.main()
            except SystemExit as e:
                return e.code


def junction(link, target):
    """A directory link to target: a junction on Windows (no admin rights needed), else a symlink."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if r.returncode:
            raise unittest.SkipTest("could not create a junction")
    else:
        link.symlink_to(target, target_is_directory=True)


def remove_junction(link):
    """Remove a link made by junction(), not what it points to: rmdir for a junction, unlink for a symlink
    (rmdir on a symlink fails with ENOTDIR)."""
    if os.name == "nt":
        os.rmdir(link)
    else:
        os.unlink(link)


def no_fast_path(src):
    """Make rename/link of src to another folder fail as across volumes, so move_to_backup copies.
    (Renames within src's folder, as when a file is set aside to be checked, still work.)"""
    real_rename, real_link = os.rename, os.link

    def refuse(fn):
        def f(a, b, *x, **kw):
            if Path(a) == src and Path(b).parent != src.parent:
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
        return self.run_main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=ffmpeg)

    def test_normal_backup_keeps_original_bytes(self):
        self.assertIsNone(self.convert())  # main() returned: exit code 0
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertFalse(self.src.exists())
        self.assertTrue((self.root / "sample.mkv").is_file())
        row = state_rows(self.root)[-1]
        self.assertEqual(row[:2], ["sample.mp4", "done"])
        self.assertEqual(row[-1], "out_md5=" + hashlib.md5(b"\0" * 100_000).hexdigest())  # the output's bytes

    def test_existing_backup_is_not_overwritten(self):
        self.write(self.backup, OLD_BACKUP)
        self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        row = state_rows(self.root)[-1]
        self.assertEqual(row[:2], ["sample.mp4", "fail"])
        self.assertIn(av1batch.BACKUP_TAKEN, row[-1])
        # the log line says FAIL, as state.tsv, the result line and exit code 3 do (#20 review finding 3)
        self.assertIn("FAIL: " + av1batch.BACKUP_TAKEN,
                      (self.root / ".av1batch" / "av1batch.log").read_text(encoding="utf-8"))

    def test_backup_appearing_during_encode_is_not_overwritten(self):
        def ffmpeg_then_backup(cmd, logfile):  # passes the early check, collides at the move
            self.write(self.backup, OLD_BACKUP)
            return fake_ffmpeg(cmd, logfile)
        self.assertEqual(self.convert(ffmpeg=ffmpeg_then_backup), av1batch.FAILED_EXIT)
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
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
        self.assertEqual(self.backup.read_bytes(), OLD_BACKUP)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "fail"])

        # the user moves the old backup aside; the retry converts and backs up
        self.backup.rename(self.backup.with_name("sample.old.mp4"))
        self.assertIsNone(self.convert("--retry-failed"))
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertEqual(self.backup.with_name("sample.old.mp4").read_bytes(), OLD_BACKUP)
        self.assertTrue((self.root / "sample.mkv").is_file())
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "done"])

    def refuse_output_rename(self):
        real = av1batch.rename_no_replace  # the output's rename to its name (a hard link and an unlink off Windows)

        def refuse_final(path, target):
            if Path(target) == self.root / "sample.mkv":
                raise PermissionError(13, "output in use")
            return real(path, target)
        return mock.patch.object(av1batch, "rename_no_replace", refuse_final)

    def test_failed_output_rename_puts_original_back_then_retry(self):
        # the original was already in the backup when publishing the output failed: it goes back to
        # its place, the run carries on, and --retry-failed converts it
        mtime = self.src.stat().st_mtime
        with self.refuse_output_rename():
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertAlmostEqual(self.src.stat().st_mtime, mtime, delta=2)
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.root / "sample.mkv").exists())
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])
        row = state_rows(self.root)[-1]
        self.assertEqual(row[:2], ["sample.mp4", "fail"])
        self.assertIn("output rename failed", row[-1])

        self.assertIsNone(self.convert("--retry-failed"))
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertTrue((self.root / "sample.mkv").is_file())
        self.assertEqual(state_rows(self.root)[-1][:2], ["sample.mp4", "done"])

    def test_failed_output_rename_and_failed_restore_keeps_backup(self):
        # if the original cannot go back either, it stays in the backup and state.tsv says where
        real = av1batch.move_to_backup

        def no_restore(src, dst, *pending):
            if Path(dst) == self.src:
                raise PermissionError(13, "folder locked")
            return real(src, dst, *pending)
        with self.refuse_output_rename(), mock.patch.object(av1batch, "move_to_backup", no_restore):
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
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

    def replace_at_copystat(self, dst, fail):
        """At the copy path's metadata step, put another file (same size, other bytes) at dst, as a
        process sharing the backup folder could; then go on, or fail like a metadata write could."""
        real, intruder, swapped = shutil.copystat, bytes(b ^ 0xFF for b in SRC_BYTES), []

        def copystat(s, d, *a, **kw):
            try:
                os.replace(self.write(self.tmp / "intruder.bin", intruder), d)
                swapped.append(True)
            except PermissionError:  # Windows: refused while our copy is open
                pass
            if fail:
                raise OSError(5, "metadata write failed")
            return real(s, d, *a, **kw)
        return mock.patch.object(av1batch.shutil, "copystat", copystat), intruder, swapped

    def test_copy_path_target_replaced_keeps_original_and_new_file(self):
        # Codex P1 (follow-up): dst replaced after the exclusive create, at the metadata step
        for fail in (False, True):
            with self.subTest(fail=fail):
                self.write(self.src, SRC_BYTES)
                dst = self.tmp / "Videos_orig" / f"sub{fail}" / "sample.mp4"
                patch, intruder, swapped = self.replace_at_copystat(dst, fail)
                with no_fast_path(self.src), patch:
                    try:
                        moved = av1batch.move_to_backup(self.src, dst)
                    except OSError:
                        moved = False
                if swapped:  # the new file is never deleted, and the original is never deleted for it
                    self.assertFalse(moved)
                    self.assertEqual(dst.read_bytes(), intruder)
                    self.assertEqual(self.src.read_bytes(), SRC_BYTES)
                elif moved:  # Windows kept dst ours: a normal move
                    self.assertEqual(dst.read_bytes(), SRC_BYTES)
                    self.assertFalse(self.src.exists())
                else:  # the injected metadata failure: original kept, our partial copy gone
                    self.assertEqual(self.src.read_bytes(), SRC_BYTES)
                    self.assertFalse(dst.exists())
                self.assertEqual([p for p in dst.parent.iterdir() if p.name != "sample.mp4"], [])

    def test_source_swapped_during_copy_is_not_deleted(self):
        # the original's path gets another file after it was copied: that file is not deleted for it
        dst = self.tmp / "Videos_orig" / "sub" / "sample.mp4"
        real, intruder = shutil.copystat, os.urandom(5000)

        def copystat(s, d, *a, **kw):
            real(s, d, *a, **kw)
            os.replace(self.write(self.tmp / "intruder.bin", intruder), s)
        with no_fast_path(self.src), mock.patch.object(av1batch.shutil, "copystat", copystat):
            with self.assertRaises(OSError):
                av1batch.move_to_backup(self.src, dst)
        self.assertEqual(self.src.read_bytes(), intruder)

    def test_quarantined_leftovers_are_restored(self):
        aside = self.write(self.tmp / "Videos_orig" / "x.mp4.av1arch-0a1b2c3d", OLD_BACKUP)
        aside2 = self.write(self.tmp / "Videos" / "y.mp4.av1del-123-0a1b2c3d", SRC_BYTES)
        taken = self.write(self.tmp / "Videos" / "z.mp4", b"new")
        aside3 = self.write(self.tmp / "Videos" / "z.mp4.av1del-9-ffffffff", OLD_BACKUP)
        for folder in (self.tmp / "Videos_orig", self.tmp / "Videos"):
            av1batch.restore_quarantined(folder)
        self.assertEqual((self.tmp / "Videos_orig" / "x.mp4").read_bytes(), OLD_BACKUP)
        self.assertEqual((self.tmp / "Videos" / "y.mp4").read_bytes(), SRC_BYTES)
        self.assertEqual(taken.read_bytes(), b"new")
        self.assertEqual(aside3.read_bytes(), OLD_BACKUP)  # name taken: left aside, not lost
        self.assertFalse(aside.exists() or aside2.exists())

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
            code = self.run_main(root, "--encoder", "svt", "--backup-dir", self.backup,
                                 "--archive-dir", av1batch.win_path(self.backup) + "\\")
        self.assertIn("backup folder", str(code))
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

    def real_archive(self):
        if not shutil.which("powershell.exe"):
            self.skipTest("needs Windows PowerShell")
        if os.name != "nt" and not str(self.tmp).startswith("/mnt/"):
            self.skipTest("PowerShell cannot see this temp folder; set TMPDIR to a /mnt/<drive> folder")
        return self.tmp / "archive"

    def archive_with_hook(self, archive, hook):
        """archive_backups with PowerShell code run at the named points of the archive step
        ('before-move', 'before-delete'), to put changes exactly at those moments."""
        with mock.patch.dict(os.environ, {"AV1_TEST_HOOK": hook}):
            av1batch.archive_backups(self.backup, av1batch.win_path(archive))

    def test_same_size_and_mtime_other_bytes_is_not_archived(self):
        # Codex P1 (follow-up): an archive file with the backup's size and mtime but other bytes
        archive = self.real_archive()
        other = self.write(archive / "sub" / "only-copy.mp4", bytes(b ^ 0xFF for b in SRC_BYTES))
        st = self.kept.stat()
        os.utime(other, (st.st_atime, st.st_mtime))
        av1batch.archive_backups(self.backup, av1batch.win_path(archive))
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)
        self.assertEqual(other.read_bytes(), bytes(b ^ 0xFF for b in SRC_BYTES))
        self.assertEqual(sorted(p.name for p in self.kept.parent.iterdir()), ["only-copy.mp4"])

    @unittest.skipUnless(os.environ.get("AV1BATCH_TEST_OTHER_VOLUME"), "set AV1BATCH_TEST_OTHER_VOLUME to a folder on another volume")
    def test_archive_to_other_volume(self):
        self.real_archive()
        archive = Path(tempfile.mkdtemp(prefix="av1batch-test-", dir=os.environ["AV1BATCH_TEST_OTHER_VOLUME"]))
        self.addCleanup(shutil.rmtree, archive, ignore_errors=True)
        av1batch.archive_backups(self.backup, av1batch.win_path(archive))
        self.assertEqual((archive / "sub" / "only-copy.mp4").read_bytes(), SRC_BYTES)
        self.assertFalse(self.kept.exists())

    def test_identical_archive_copy_still_counts(self):
        archive = self.real_archive()
        self.write(archive / "sub" / "only-copy.mp4", SRC_BYTES)
        av1batch.archive_backups(self.backup, av1batch.win_path(archive))
        self.assertFalse(self.kept.exists())
        self.assertEqual((archive / "sub" / "only-copy.mp4").read_bytes(), SRC_BYTES)

    def junction_swap_hook(self, archive, marker):
        """At the delete step: drop the archived copy and make archive/sub a junction to backup/sub.
        Writes 'swapped' or 'refused' to marker, so the test knows the hook ran."""
        sub, target = av1batch.win_path(archive / "sub"), av1batch.win_path(self.backup / "sub")
        mark = av1batch.win_path(marker)
        return ("param($at) if ($at -eq 'before-delete') { try { "
                f"Remove-Item -LiteralPath '{sub}' -Recurse -Force -ErrorAction Stop; "
                f"cmd /c mklink /J '{sub}' '{target}' | Out-Null; [IO.File]::WriteAllText('{mark}', 'swapped') "
                f"}} catch {{ [IO.File]::WriteAllText('{mark}', 'refused') }} }}")

    def test_junction_swapped_in_at_delete_keeps_a_copy(self):
        # Codex P1 (follow-up): after the check, archive/sub becomes a junction to backup/sub
        for existing in (False, True):  # a fresh copy (OK) and an identical one already there (SAME)
            with self.subTest(existing=existing):
                archive = self.real_archive() / str(existing)
                self.write(self.kept, SRC_BYTES)
                if existing:
                    self.write(archive / "sub" / "only-copy.mp4", SRC_BYTES)
                marker = self.tmp / f"hook-{existing}.txt"
                self.archive_with_hook(archive, self.junction_swap_hook(archive, marker))
                self.assertTrue(marker.exists(), "the hook did not run")
                copies = [f for f in (self.kept, archive / "sub" / "only-copy.mp4") if f.is_file()]
                self.assertTrue(copies)
                self.assertTrue(all(f.read_bytes() == SRC_BYTES for f in copies))

    def test_new_file_at_backup_path_after_check_is_kept(self):
        # Codex P1 (follow-up): another file is put at the backup path once the copy was checked
        archive = self.real_archive()
        new = av1batch.win_path(self.kept)
        self.archive_with_hook(archive, "param($at) if ($at -eq 'before-delete') { "
                                        f"[IO.File]::WriteAllBytes('{new}', [byte[]](1,2,3)) }}")
        self.assertEqual((archive / "sub" / "only-copy.mp4").read_bytes(), SRC_BYTES)
        self.assertEqual(self.kept.read_bytes(), bytes([1, 2, 3]))

    def test_archive_failure_puts_backup_back_then_retry(self):
        # a file appears at the archive path just before the move: nothing archived, backup back
        # under its name; once that file is gone a retry archives normally
        archive = self.real_archive()
        dst = av1batch.win_path(archive / "sub" / "only-copy.mp4")
        self.archive_with_hook(archive, "param($at) if ($at -eq 'before-move') { "
                                        f"[IO.File]::WriteAllBytes('{dst}', [byte[]](9)) }}")
        self.assertEqual(self.kept.read_bytes(), SRC_BYTES)
        self.assertEqual((archive / "sub" / "only-copy.mp4").read_bytes(), bytes([9]))
        self.assertEqual(sorted(p.name for p in (archive / "sub").iterdir()), ["only-copy.mp4"])
        (archive / "sub" / "only-copy.mp4").unlink()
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
    """3. --find-dups/--delete-dups must not delete a copy without proof, nor one file twice."""

    def setUp(self):
        super().setUp()
        self.root, self.backup = self.tmp / "Videos", self.tmp / "Videos_orig"
        self.work = self.root / ".av1batch"
        self.work.mkdir(parents=True)
        self.state = self.work / "state.tsv"

    def done(self, rel, size, out_size=1, out=None):
        """A state.tsv done row; given the output's bytes it records out_md5, as runs now do.
        Without, it is a row from before out_md5 was recorded."""
        note = f"out_md5={hashlib.md5(out).hexdigest()}" if out is not None else ""
        with self.state.open("a", encoding="utf-8") as f:
            f.write(f"{rel}\tdone\t{size}\t{out_size}\t\t0\t{note}\n")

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
        self.done("old/sample.mkv", len(SRC_BYTES), len(SRC_BYTES), out=SRC_BYTES)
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

    def stale_cache(self, *paths, h="0123456789abcdef0123456789abcdef"):
        """hash_cache.json entries giving these files one MD5 for their current size and mtime: the
        value a cache keeps when a file is replaced by one of the same name, size and mtime."""
        cache = {str(p): [p.stat().st_size, int(p.stat().st_mtime), h] for p in paths}
        (self.work / "hash_cache.json").write_text(json.dumps(cache), encoding="utf-8")

    def test_stale_cached_hash_is_not_ground_for_dup_delete(self):
        # two same-size files with other bytes, which the cache says are equal
        keep = self.write(self.root / "a" / "x.mp4", SRC_BYTES)
        other = bytes(b ^ 0xFF for b in SRC_BYTES)
        dup = self.write(self.root / "b" / "deeper" / "x.mp4", other)
        self.stale_cache(keep, dup)
        deleted, rows = self.dups([keep, dup], True)
        self.assertEqual(deleted, [])
        self.assertEqual(keep.read_bytes(), SRC_BYTES)
        self.assertEqual(dup.read_bytes(), other)
        self.assertEqual([r[5] for r in rows], ["kept: not confirmed by reading the files again"])
        self.assertNotIn("dup_deleted", self.state.read_text(encoding="utf-8") if self.state.exists() else "")

    def test_stale_cached_original_hash_is_not_ground_for_delete(self):
        # the cache says other/sample.mp4 has the bytes of old/sample.mp4's original: it has not
        self.done("old/sample.mp4", len(SRC_BYTES), len(b"av1 output"), out=b"av1 output")
        orig = self.write(self.backup / "old" / "sample.mp4", SRC_BYTES)
        out = self.write(self.root / "moved" / "sample.mkv", b"av1 output")
        other = bytes(b ^ 0xFF for b in SRC_BYTES)
        copy = self.write(self.root / "other" / "sample.mp4", other)
        self.stale_cache(orig, copy)
        deleted, rows = self.dups([copy, out], True)
        self.assertEqual(deleted, [])
        self.assertEqual(copy.read_bytes(), other)
        self.assertTrue(out.is_file())

    def test_stale_cached_hash_of_converted_twins_is_not_ground_for_delete(self):
        # two conversions of same-named, same-size originals the cache says are equal: they are not
        for d, data in (("a/sample.mp4", SRC_BYTES), ("b/sample.mp4", bytes(b ^ 0xFF for b in SRC_BYTES))):
            out = b"output " + d[0].encode()
            self.done(d, len(SRC_BYTES), len(out), out=out)  # outputs are as recorded: only the originals differ
            self.write(self.backup / d, data)
        outs = [self.write(self.root / d / "sample.mkv", b"output " + d.encode()) for d in ("a", "b")]
        self.stale_cache(self.backup / "a/sample.mp4", self.backup / "b/sample.mp4")
        deleted, rows = self.dups(outs, True)
        self.assertEqual(deleted, [])
        self.assertTrue(all(o.is_file() for o in outs))

    def twins(self, recorded=True, a_out=b"output a", b_out=b"output bb"):
        """a/sample.mp4 and b/sample.mp4 converted from one original (backups identical), outputs in
        place; recorded=False writes the rows as runs did before out_md5 was kept."""
        for d, out in (("a", b"output a"), ("b", b"output bb")):  # sizes differ: no byte-dup scan of them
            self.done(f"{d}/sample.mp4", len(SRC_BYTES), len(out), out=out if recorded else None)
            self.write(self.backup / d / "sample.mp4", SRC_BYTES)
        return [self.write(self.root / "a" / "sample.mkv", a_out), self.write(self.root / "b" / "sample.mkv", b_out)]

    def test_converted_twice_outputs_as_recorded_deduplicated(self):
        a, b = self.twins()
        deleted, rows = self.dups([a, b], True)
        self.assertEqual(deleted, [b])
        self.assertEqual(a.read_bytes(), b"output a")
        self.assertEqual([(r[0], r[3], r[4], r[5]) for r in rows], [("converted", "a/sample.mkv", "b/sample.mkv", "deleted")])

    def test_converted_twice_output_not_as_recorded_is_kept(self):
        # Codex (314f42a): equal originals alone used to delete an output; either output not being the
        # bytes its run recorded (replaced by another video of that name) now keeps both
        for a_out, b_out in ((b"output a", b"another video"), (b"another video", b"output bb")):
            with self.subTest(a=a_out, b=b_out):
                shutil.rmtree(self.root / "a", ignore_errors=True)
                shutil.rmtree(self.root / "b", ignore_errors=True)
                self.state.unlink(missing_ok=True)
                a, b = self.twins(a_out=a_out, b_out=b_out)
                deleted, rows = self.dups([a, b], True)
                self.assertEqual(deleted, [])
                self.assertEqual((a.read_bytes(), b.read_bytes()), (a_out, b_out))
                self.assertEqual([r[5] for r in rows], ["kept: not confirmed by reading the files again"])

    def test_converted_twice_without_out_md5_is_kept(self):
        # rows from before out_md5 (still read): nothing shows the files are those outputs
        a, b = self.twins(recorded=False)
        for delete in (False, True):
            deleted, rows = self.dups([a, b], delete)
            self.assertEqual(deleted, [])
            self.assertTrue(a.is_file() and b.is_file())
        self.assertEqual([r[5] for r in rows], ["kept: not confirmed by reading the files again"])

    def test_converted_twice_unreadable_output_is_kept(self):
        a, b = self.twins()
        real = av1batch.md5_file

        def unreadable_b(p):
            if Path(p) == b:
                raise OSError(5, "read error")
            return real(p)
        with mock.patch.object(av1batch, "md5_file", unreadable_b), self.assertRaises(av1batch.DeleteStopped) as stop:
            self.dups([a, b], True)  # a read error ends the deleting, and the run (#75)
        self.assertEqual(stop.exception.deleted, 0)
        self.assertTrue(a.is_file() and b.is_file())

    def test_byte_duplicates_still_removed_beside_unproven_twins(self):
        # ordinary same-bytes copies are removed as before, next to twins that are kept
        a, b = self.twins(recorded=False)
        keep = self.write(self.root / "c" / "x.mp4", SRC_BYTES)
        dup = self.write(self.root / "d" / "deeper" / "x.mp4", SRC_BYTES)
        deleted, rows = self.dups([keep, dup, a, b], True)
        self.assertEqual(deleted, [dup])
        self.assertTrue(keep.is_file() and a.is_file() and b.is_file())

    def test_failed_reread_deletes_nothing(self):
        # true duplicates, hashed earlier (cache); reading them again before the delete fails
        keep = self.write(self.root / "a" / "x.mp4", SRC_BYTES)
        dup = self.write(self.root / "b" / "deeper" / "x.mp4", SRC_BYTES)
        self.stale_cache(keep, dup, h=hashlib.md5(SRC_BYTES).hexdigest())
        with mock.patch.object(av1batch, "md5_file", side_effect=OSError(5, "read error")), \
                self.assertRaises(av1batch.DeleteStopped) as stop:
            self.dups([keep, dup], True)
        self.assertEqual(stop.exception.deleted, 0)
        self.assertTrue(keep.is_file() and dup.is_file())
        deleted, rows = self.dups([keep, dup], True)  # once it reads, the duplicate goes as before
        self.assertEqual(deleted, [dup])
        self.assertTrue(keep.is_file())

    def test_correct_cached_hash_still_deletes_after_reread(self):
        # a cache entry that is right does not block the delete: the read confirms it
        keep = self.write(self.root / "a" / "x.mp4", SRC_BYTES)
        dup = self.write(self.root / "b" / "deeper" / "x.mp4", SRC_BYTES)
        self.stale_cache(keep, dup, h=hashlib.md5(SRC_BYTES).hexdigest())
        deleted, rows = self.dups([keep, dup], True)
        self.assertEqual(deleted, [dup])
        self.assertEqual([r[5] for r in rows], ["deleted"])

    def test_copy_of_converted_original_still_deduplicated(self):
        # old/sample.mp4 was converted and its output later moved; other/sample.mp4 is a copy of the original
        self.done("old/sample.mp4", len(SRC_BYTES), len(b"av1 output"), out=b"av1 output")
        self.write(self.backup / "old" / "sample.mp4", SRC_BYTES)
        out = self.write(self.root / "moved" / "sample.mkv", b"av1 output")
        copy = self.write(self.root / "other" / "sample.mp4", SRC_BYTES)
        deleted, rows = self.dups([copy, out], True)
        self.assertEqual(deleted, [copy])
        self.assertTrue(out.is_file())
        self.assertEqual([(r[0], r[3], r[4]) for r in rows], [("converted", "moved/sample.mkv", "other/sample.mp4")])

    def test_converted_copy_in_place_output_still_deduplicated(self):
        # output where the run wrote it; a row from before out_md5 (6 fields, no note) still reads
        with self.state.open("a", encoding="utf-8") as f:
            f.write(f"old/sample.mp4\tdone\t{len(SRC_BYTES)}\t10\t0.000\t5\n")
        self.write(self.backup / "old" / "sample.mp4", SRC_BYTES)
        out = self.write(self.root / "old" / "sample.mkv", b"av1 output")
        copy = self.write(self.root / "other" / "sample.mp4", SRC_BYTES)
        deleted, rows = self.dups([copy, out], True)
        self.assertEqual(deleted, [copy])
        self.assertTrue(out.is_file())

    def test_same_name_and_size_is_not_proof_of_output(self):
        # Codex P1 (follow-up): output gone; z/sample.mkv has its name and its exact recorded size, but
        # other bytes. Not the output, with out_md5 recorded or (old row) without: the copy is kept
        self.write(self.backup / "old" / "sample.mkv", SRC_BYTES)
        new = self.write(self.root / "new" / "sample.mkv", SRC_BYTES)
        other = self.write(self.root / "z" / "sample.mkv", os.urandom(400_000))
        for recorded in (os.urandom(400_000), None):
            self.state.unlink(missing_ok=True)
            self.done("old/sample.mkv", len(SRC_BYTES), 400_000, out=recorded)
            for delete in (False, True):
                deleted, rows = self.dups([new, other], delete)
                self.assertEqual(deleted, [])
                self.assertEqual([(r[0], r[4], r[5]) for r in rows], [("unconfirmed", "new/sample.mkv", "output not found")])
                self.assertEqual(new.read_bytes(), SRC_BYTES)
                self.assertTrue(other.is_file())

    def test_in_place_file_with_other_bytes_is_not_the_output(self):
        # a file at the output's own path that is not the bytes recorded for it proves nothing either
        self.done("old/sample.mp4", len(SRC_BYTES), 400_000, out=os.urandom(400_000))
        self.write(self.backup / "old" / "sample.mp4", SRC_BYTES)
        other = self.write(self.root / "old" / "sample.mkv", os.urandom(400_000))
        copy = self.write(self.root / "other" / "sample.mp4", SRC_BYTES)
        deleted, rows = self.dups([copy, other], True)
        self.assertEqual(deleted, [])
        self.assertTrue(copy.is_file())

    def swap_on_set_aside(self, target, data):
        """Replace target with other bytes the moment it is about to be set aside for deletion,
        i.e. after every check of it (Codex P1: swap right after p.is_file())."""
        real = os.rename

        def rename(a, b, *x, **kw):
            if Path(a) == target and av1batch.QUARANTINE[0] in str(b) and not target.with_name("swapped").exists():
                fresh = self.write(target.with_name("swapped"), data)
                os.replace(fresh, target)
            return real(a, b, *x, **kw)
        return mock.patch.object(av1batch.os, "rename", rename)

    def test_file_swapped_before_dup_delete_is_kept(self):
        keep = self.write(self.root / "a" / "x.mp4", SRC_BYTES)
        dup = self.write(self.root / "b" / "deeper" / "x.mp4", SRC_BYTES)
        intruder = os.urandom(5000)
        with self.swap_on_set_aside(dup, intruder):
            deleted, rows = self.dups([keep, dup], True)
        self.assertEqual(deleted, [])
        self.assertEqual(dup.read_bytes(), intruder)
        self.assertEqual(keep.read_bytes(), SRC_BYTES)
        self.assertEqual(sorted(p.name for p in dup.parent.iterdir()), ["x.mp4"])  # nothing left aside
        self.assertNotIn("dup_deleted", self.state.read_text(encoding="utf-8") if self.state.exists() else "")

    def test_keeper_swapped_before_dup_delete_keeps_copy(self):
        keep = self.write(self.root / "a" / "x.mp4", SRC_BYTES)
        dup = self.write(self.root / "b" / "deeper" / "x.mp4", SRC_BYTES)
        real = av1batch.remove_verified

        def swap_keep_first(path, expect, also=None, **kw):
            os.replace(self.write(self.tmp / "other.bin", os.urandom(5000)), keep)
            return real(path, expect, also, **kw)
        with mock.patch.object(av1batch, "remove_verified", swap_keep_first):
            deleted, _ = self.dups([keep, dup], True)
        self.assertEqual(deleted, [])
        self.assertEqual(dup.read_bytes(), SRC_BYTES)


class BackupUnderRoot(Tmp):
    """4. #44: originals kept in a backup folder under the folder converted (this run's --backup-dir, or a path
    originals.tsv records as where an original is kept) are not sources and not duplicates: a run with
    --delete-original or --delete-dups never converts or deletes them."""

    LAYOUTS = ("BK", "sub/BK", ".av1batch/BK", "outside", "parent")
    OTHER = b"another video at a path a record names, with other bytes" * 30_000

    def layout(self, name):
        """(root, backup) for --backup-dir <root>\\BK, <root>\\sub\\BK, <root>\\.av1batch\\BK, a folder beside root,
        and root's parent folder (outside root, root inside it)."""
        base = self.tmp / name.replace("/", "_")
        root = base / "Videos"
        backup = {"outside": base / "OUT", "parent": base}.get(name, root / name)
        return root, backup

    def convert(self, root, *extra, ffmpeg=fake_ffmpeg, run=fake_run):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.run_main(root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=ffmpeg,
                                 run=run)
        return code, out.getvalue()

    @staticmethod
    def ledger(root):
        """Last originals.tsv row of each rel."""
        text = (root / ".av1batch" / av1batch.ORIGINALS).read_bytes().decode("utf-8")
        return {f[0]: f for f in (l.rstrip("\r").split("\t") for l in text.split("\n") if l)}

    def assert_original_kept(self, root, rel="a.mp4", data=SRC_BYTES, kept_as="backup"):
        """The file originals.tsv records as rel's original still has the original's SHA-256."""
        where, path = self.ledger(root)[rel][1:3]
        self.assertEqual(where, kept_as)
        self.assertEqual(hashlib.sha256(Path(path).read_bytes()).hexdigest(), hashlib.sha256(data).hexdigest())

    def sources(self, root):
        """rels state.tsv has a conversion outcome or a dup delete for (rows a collect move wrote left out)."""
        p = root / ".av1batch" / "state.tsv"  # rows at LF only, as a name may hold U+2028
        rows = [l.rstrip("\r").split("\t") for l in p.read_bytes().decode("utf-8").split("\n") if l] if p.exists() else []
        return {r[0] for r in rows if not (len(r) > 6 and r[6].startswith(av1batch.MOVED))}

    def test_backup_folder_is_not_converted_again(self):
        # the issue's plain case: convert with --backup-dir, then run again in the same folder with --delete-original
        for name in self.LAYOUTS:
            with self.subTest(backup=name):
                root, backup = self.layout(name)
                self.write(root / "a.mp4", SRC_BYTES)
                self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                self.assertEqual(self.ledger(root)["a.mp4"][2], str(backup / "a.mp4"))
                code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
                self.assertEqual(code, None)
                self.assertIn("0 files to process", out)
                self.assert_original_kept(root)
                self.assertEqual(self.sources(root), {"a.mp4"})
                inside = name in ("BK", "sub/BK")  # .av1batch was always left out of the search
                self.assertEqual("left out as kept originals" in out, inside, out)

    def test_earlier_backup_folder_named_by_originals_tsv(self):
        # review 2 of PR #43, finding 1: an earlier run kept its originals in <root>\previous, and an archive conflict
        # set the original aside there (the state that run leaves, written here). A later run with another backup
        # folder gives it its name back first (#43), then must not take it as a source and delete it.
        for later in ("outside", "BK"):
            with self.subTest(later_backup=later):
                root, backup = self.layout(later)
                self.write(root / "a.mkv", b"\0" * 100_000)  # the AV1 output
                (root / ".av1batch").mkdir(parents=True)
                (root / ".av1batch" / "state.tsv").write_text(f"a.mp4\tdone\t{len(SRC_BYTES)}\t100000\t1.0\t1\t\n",
                                                              encoding="utf-8")
                kept = root / "previous" / "a.mp4"
                aside = self.write(kept.with_name("a.mp4" + av1batch.QUARANTINE[1] + "0a1b2c3d"), SRC_BYTES)
                st = aside.stat()
                # only the row the archive step wrote: the row naming previous\a.mp4 is the one the restore writes
                av1batch.Originals(root / ".av1batch").record("a.mp4", "backup", aside, st.st_size, st.st_mtime_ns)
                code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
                self.assertEqual(code, None)
                self.assertIn("restored", out)
                self.assertIn("0 files to process", out)
                self.assertEqual(self.ledger(root)["a.mp4"][2], str(kept))
                self.assert_original_kept(root)
                self.assertEqual(self.sources(root), {"a.mp4"})

    def test_record_that_does_not_match_the_file_still_keeps_it_out(self):
        # originals.tsv judges by path only: a recorded backup path whose file has other bytes, or a row without the
        # modification time (unreadable when it was written), still keeps that file out; the doubt keeps it, it is
        # not taken as a source. A truncated later row (the archive step's) leaves the complete row before it in force.
        cases = {"other bytes": ("{size}\t{mtime}", self.OTHER, ""),
                 "no mtime": ("{size}\t", SRC_BYTES, ""),
                 "later row truncated": ("{size}\t{mtime}", SRC_BYTES, "a.mp4\tarchive\tE:\\Videos_orig\\a.mp4\t11")}
        for case, (fields, data, after) in cases.items():
            with self.subTest(case=case):
                root, backup = self.layout("outside")
                root = root.with_name(case.replace(" ", "_"))
                kept = self.write(root / "old" / "a.mp4", data)
                st = kept.stat()
                (root / ".av1batch").mkdir(parents=True)
                row = f"a.mp4\tbackup\t{kept}\t" + fields.format(size=len(SRC_BYTES), mtime=st.st_mtime_ns)
                (root / ".av1batch" / av1batch.ORIGINALS).write_text(row + "\n" + after, encoding="utf-8")
                code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
                self.assertEqual(code, None)
                self.assertIn("0 files to process", out)
                self.assertEqual(kept.read_bytes(), data)
                self.assertEqual(self.sources(root), set())

    def test_set_aside_file_a_record_names_stays_out_under_its_name(self):
        # the record of the set-aside original does not match it (another size): the restore writes no new row, and
        # the name the file gets back is still left out, by the path the record gave
        root, backup = self.layout("outside")
        kept = root / "previous" / "a.mp4"
        aside = self.write(kept.with_name("a.mp4" + av1batch.QUARANTINE[1] + "0a1b2c3d"), SRC_BYTES)
        (root / ".av1batch").mkdir(parents=True)
        av1batch.Originals(root / ".av1batch").record("a.mp4", "backup", aside, 12345, aside.stat().st_mtime_ns)
        code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
        self.assertEqual(code, None)
        self.assertIn("restored", out)
        self.assertIn("0 files to process", out)
        self.assertEqual(kept.read_bytes(), SRC_BYTES)
        self.assertEqual(self.ledger(root)["a.mp4"][2], str(aside))  # not advanced: the size does not match
        # review 1 of PR #46, finding 4: a second run too. The record still names only the set-aside name
        code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
        self.assertEqual(code, None)
        self.assertIn("0 files to process", out)
        self.assertEqual(kept.read_bytes(), SRC_BYTES)
        self.assertEqual(self.sources(root), set())

    def test_no_record_this_runs_backup_folder_still_left_out(self):
        # no originals.tsv (removed, or a run before it), or only a truncated row: this run's --backup-dir under root
        # is left out by its place alone
        for case, cut in (("no record", None), ("truncated", 4)):
            with self.subTest(case=case):
                root, backup = self.layout("BK")
                root = root.with_name(case.replace(" ", "_"))
                backup = root / "BK"
                kept = self.write(backup / "a.mp4", SRC_BYTES)
                (root / ".av1batch").mkdir(parents=True)
                if cut:  # the only row, cut inside its path
                    (root / ".av1batch" / av1batch.ORIGINALS).write_text(f"a.mp4\tbackup\t{str(kept)[:-cut]}",
                                                                          encoding="utf-8")
                code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
                self.assertEqual(code, None)
                self.assertIn("0 files to process", out)
                self.assertEqual(kept.read_bytes(), SRC_BYTES)

    def test_backup_reached_through_a_junction_is_left_out(self):
        # review 1 of PR #46, finding 1: the same original by another path. A junction <root>\Z to <root>\BK; <root>\BK
        # itself a junction to <root>\real, or to a folder outside root. Windows: junctions (rglob goes through them);
        # elsewhere symlinks, which rglob does not enter
        for name in ("Z to BK", "BK to real", "BK to outside"):
            for flag in ("--delete-original", "--delete-dups"):
                with self.subTest(layout=name, flag=flag):
                    base = self.tmp / (name.replace(" ", "_") + flag)
                    root, backup = base / "Videos", base / "Videos" / "BK"
                    if name == "Z to BK":
                        backup.mkdir(parents=True)
                        junction(root / "Z", backup)
                    else:
                        target = root / "real" if name == "BK to real" else base / "outside"
                        target.mkdir(parents=True)
                        junction(backup, target)
                    self.write(root / "a.mp4", SRC_BYTES)
                    self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                    code, out = self.convert(root, "--backup-dir", backup, flag)
                    self.assertEqual(code, None, out)
                    self.assertIn("0 files to process", out)
                    self.assert_original_kept(root)
                    self.assertEqual(self.sources(root), {"a.mp4"}, out)

    def test_junction_to_other_input_is_still_converted(self):
        # the control: a junction under root to a folder of other videos outside it is input as before
        base = self.tmp / "input_junction"
        root, backup = base / "Videos", base / "OUT"
        self.write(base / "src" / "c.mp4", SRC_BYTES)
        junction(root / "in", base / "src")
        seen = [p for p in root.rglob("*.mp4")]  # Windows enters the junction; rglob does not enter a symlink
        code, out = self.convert(root, "--backup-dir", backup)
        self.assertEqual(code, None)
        self.assertNotIn("left out as kept originals", out)
        self.assertEqual(self.sources(root), {"in/c.mp4"} if seen else set())
        if seen:
            self.assertEqual(self.ledger(root)["in/c.mp4"][2], str(backup / "in" / "c.mp4"))

    def snapshot(self, root):
        """Bytes of each file under root but the run log and the per-file logs."""
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()
                and p.name != "av1batch.log" and "logs" not in p.relative_to(root).parts}

    def unreadable_ledger_case(self):
        root, backup = self.layout("BK")
        self.write(root / "a.mp4", SRC_BYTES)
        self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
        self.write(root / "x.mp4", SRC_BYTES)  # a copy: --delete-dups would take the original as its duplicate
        return root

    def assert_stopped_unchanged(self, root, before, code):
        self.assertIsInstance(code, str)  # sys.exit(message): exit code 1, no traceback
        self.assertIn("Cannot read", code)
        self.assertIn(str(root / ".av1batch" / av1batch.ORIGINALS), code)
        self.assertEqual(self.snapshot(root), before)

    def test_unreadable_record_stops_before_changing_anything(self):
        # review 1 of PR #46, finding 2: an originals.tsv that exists but cannot be read is not an empty record
        root = self.unreadable_ledger_case()
        before = self.snapshot(root)
        real_open = Path.open

        def refuse(path, mode="r", *a, **kw):
            if path.name == av1batch.ORIGINALS and "r" in mode:
                raise PermissionError(13, "Permission denied", str(path))
            return real_open(path, mode, *a, **kw)
        for flag in ("--delete-original", "--delete-dups", "--find-dups"):
            with self.subTest(flag=flag):
                with mock.patch.object(Path, "open", refuse):
                    code, out = self.convert(root, flag)
                self.assert_stopped_unchanged(root, before, code)

    @unittest.skipUnless(os.name == "nt", "a share lock that refuses reading: Windows")
    def test_record_held_without_read_sharing_stops(self):
        import ctypes
        from ctypes import wintypes
        root = self.unreadable_ledger_case()
        before = self.snapshot(root)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        h = k32.CreateFileW(str(root / ".av1batch" / av1batch.ORIGINALS), 0x80000000, 0x2, None, 3, 0, None)
        self.assertNotEqual(h, wintypes.HANDLE(-1).value)
        try:
            code, out = self.convert(root, "--delete-original")
        finally:
            k32.CloseHandle(wintypes.HANDLE(h))
        self.assert_stopped_unchanged(root, before, code)

    def test_record_rows_split_at_line_feeds_only(self):
        # review 1 of PR #46, finding 3: a file name with U+2028, recorded whole, read whole by the next run
        root, backup = self.layout("BK")
        name = "a\u2028b.mp4"
        self.write(root / name, SRC_BYTES)
        self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
        code, out = self.convert(root, "--delete-original")  # the default backup outside: the record alone keeps it
        self.assertEqual(code, None)
        self.assertIn("0 files to process", out)
        self.assert_original_kept(root, name)
        self.assertEqual(self.sources(root), {name})

    def test_row_after_an_unended_row_starts_on_a_new_line(self):
        # finding 3: the record ends in a row a run left unended; the next row a real run writes must be read whole by
        # a later run (each main() reads originals.tsv again)
        for case in ("path cut", "row whole"):
            with self.subTest(case=case):
                root, backup = self.layout("BK")
                root = root.with_name(case.replace(" ", "_"))
                backup = root / "BK"
                (root / ".av1batch").mkdir(parents=True)
                old = ("z.mp4\tbackup\tC:\\Trunca" if case == "path cut"
                       else f"z.mp4\tbackup\t{self.tmp / 'old.mp4'}\t123\t")
                (root / ".av1batch" / av1batch.ORIGINALS).write_bytes(old.encode())
                self.write(root / "a.mp4", SRC_BYTES)
                self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                text = (root / ".av1batch" / av1batch.ORIGINALS).read_bytes()
                self.assertTrue(text.startswith(old.encode()), text)  # what was there is not changed
                code, out = self.convert(root, "--delete-original")
                self.assertEqual(code, None)
                self.assertIn("0 files to process", out)
                self.assert_original_kept(root)

    def test_delete_dups_keeps_originals_in_the_backup_folder(self):
        # --find-dups and --delete-dups search the same files: the original in the backup folder is neither "a copy
        # of the converted file's original" (it is that original) nor a byte copy of x.mp4 to remove
        for name in ("BK", "sub/BK", "outside"):
            for flag in ("--find-dups", "--delete-dups"):
                with self.subTest(backup=name, flag=flag):
                    root, backup = self.layout(name)
                    root = root.with_name("Videos" + flag)
                    backup = root.with_name("OUT" + flag) if name == "outside" else root / name
                    self.write(root / "a.mp4", SRC_BYTES)
                    self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                    copy = self.write(root / "x.mp4", SRC_BYTES)  # the same bytes under another name
                    code, out = self.convert(root, "--backup-dir", backup, flag)
                    self.assertEqual(code, None)
                    self.assert_original_kept(root)
                    self.assertFalse([r for r in state_rows(root) if r[1] == "dup_deleted"], out)
                    if flag == "--find-dups":
                        self.assertEqual(copy.read_bytes(), SRC_BYTES)
                    dups = (root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
                    self.assertNotIn("BK/", dups)


    @unittest.skipUnless(os.name == "nt", "the \\\\?\\ long form of a path: Windows")
    def test_long_and_plain_forms_of_one_path_are_the_same_place(self):
        # review 2 of PR #46, finding 1: one Windows path given as \\?\C:\... in one place and as C:\... in another
        long = lambda p: Path("\\\\?\\" + str(p))
        cases = {  # (root given long, backup given long, the second run gives --backup-dir)
            "backup long": (False, True, True), "root long": (True, False, True),
            "long backup then default": (False, True, False),
            "both long": (True, True, True), "both plain": (False, False, True)}  # the controls
        for case, (root_long, backup_long, again) in cases.items():
            for flag in ("--delete-original", "--delete-dups", "--find-dups"):
                with self.subTest(case=case, flag=flag):
                    base = self.tmp / (case.replace(" ", "_") + flag)
                    root = long(base / "Videos") if root_long else base / "Videos"
                    backup = long(base / "Videos" / "BK") if backup_long else base / "Videos" / "BK"
                    self.write(base / "Videos" / "a.mp4", SRC_BYTES)
                    self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                    # the record names that file (Python 3.8's resolve() drops the \\?\ prefix, later ones keep it)
                    self.assertTrue(os.path.samefile(self.ledger(root)["a.mp4"][2], base / "Videos" / "BK" / "a.mp4"))
                    code, out = self.convert(root, *(("--backup-dir", backup) if again else ()), flag)
                    self.assertEqual(code, None, out)
                    self.assertIn("1 video file left out as kept originals", out)
                    if flag != "--find-dups":
                        self.assertIn("0 files to process", out)
                    self.assert_original_kept(root)
                    self.assertEqual(self.sources(root), {"a.mp4"}, out)
                    if flag != "--delete-original":
                        dups = (root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
                        self.assertNotIn("BK/", dups)

    def test_converted_twice_output_in_the_backup_folder_is_not_a_duplicate(self):
        # review 2 of PR #46, finding 2: state.tsv records two conversions of the same original, a.mp4 and BK/a.mp4;
        # BK then becomes the backup folder. The output BK/a.mkv is left out as a kept original's place: the
        # "converted twice" comparison, which finds outputs from state.tsv, must not delete it
        base = self.tmp / "twice"
        root, backup = base / "Videos", base / "Videos" / "BK"

        def distinct(cmd, logfile):  # an output of its own bytes for each source
            Path(cmd[-1]).write_bytes(hashlib.sha256(str(cmd[-1]).encode()).digest() * 3125)
            return 0
        for rel in ("a.mp4", "BK/a.mp4"):
            self.write(root / rel, SRC_BYTES)
        self.assertEqual(self.convert(root, "--backup-dir", base / "OUT", ffmpeg=distinct)[0], None)
        for rel in ("a.mp4", "BK/a.mp4"):  # OUT's layout copied into BK, as the review did
            self.write(backup / rel, SRC_BYTES)
        outputs = {rel: (root / rel).read_bytes() for rel in ("a.mkv", "BK/a.mkv")}
        self.assertNotEqual(*outputs.values())
        for flag in ("--find-dups", "--delete-dups"):
            with self.subTest(flag=flag):
                code, out = self.convert(root, "--backup-dir", backup, flag)
                self.assertEqual(code, None, out)
                self.assertIn("3 video files left out as kept originals", out)
                self.assertIn("not checked for duplicates: BK/BK/a.mp4, BK/a.mkv, BK/a.mp4", out)
                self.assertEqual({rel: (root / rel).read_bytes() for rel in outputs}, outputs)
                for p in (backup / "a.mp4", backup / "BK" / "a.mp4", base / "OUT" / "a.mp4", base / "OUT" / "BK" / "a.mp4"):
                    self.assertEqual(p.read_bytes(), SRC_BYTES)
                self.assertFalse([r for r in state_rows(root) if r[1] == "dup_deleted"], out)
                dups = (root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
                self.assertNotIn("BK/", dups)

    def long_tmp(self):
        r"""self.tmp in the \\?\ form, the only one that reaches a folder named 'BK ' or 'BK..'; removed in that form too
        (the plain form cannot remove such a folder)."""
        ext = Path("\\\\?\\" + str(self.tmp))
        if not str(ext.resolve()).startswith("\\\\?\\"):  # main() resolves --backup-dir and the folder converted
            self.skipTest("Path.resolve() drops the \\\\?\\ prefix here (Python 3.8): such a folder cannot be given")
        self.addCleanup(shutil.rmtree, ext, ignore_errors=True)
        return ext

    TRAILING = ("BK ", "BK..", "BK.", "BK")  # the last two are the controls

    @unittest.skipUnless(os.name == "nt", "a folder name ending in a space or dots: Windows")
    def test_backup_folder_named_with_a_trailing_space_or_dots_is_left_out(self):
        # review 3 of PR #46, finding 1: this run's --backup-dir <root>\"BK " (or "BK..") given in the \\?\ form. Read as
        # the last name of a path it is ...\bk, while the files in it are read as ...\bk \a.mp4
        ext = self.long_tmp()
        sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        for name in self.TRAILING:
            for notation in ("both long", "backup long"):
                for case in ("no record", "record and a new file", "--find-dups", "--delete-dups"):
                    with self.subTest(name=name, notation=notation, case=case):
                        base = ext / f"{self.TRAILING.index(name)}_{notation.replace(' ', '_')}_{case.replace(' ', '_')}"
                        root = base / "V" if notation == "both long" else Path(str(base / "V")[4:])
                        backup, kb = base / "V" / name, base / "V" / name  # backup given, and the path the test reads
                        rel = f"{name}/a.mp4"
                        if case == "record and a new file":
                            self.write(base / "V" / "a.mp4", SRC_BYTES)
                            self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                            self.write(kb / "other.mp4", self.OTHER)
                        else:
                            self.write(kb / "a.mp4", SRC_BYTES)
                            if case != "no record":  # the same bytes outside the backup folder
                                self.write(base / "V" / "a.mp4", SRC_BYTES)
                        flag = case if case.startswith("--") else "--delete-original"
                        code, out = self.convert(root, "--backup-dir", backup, flag)
                        if flag == "--delete-dups":  # V\a.mp4 is not a copy of a kept original: it is converted, and
                            # its backup path is taken by the kept original, which is not written over (exit code 3)
                            self.assertEqual(code, 3, out)
                            self.assertIn("a file is already at the backup path", out)
                        else:
                            self.assertEqual(code, None, out)
                        n = 2 if case == "record and a new file" else 1
                        if notation == "backup long" and name == "BK.":
                            # the plain form of root reaches <root>\BK.\a.mp4 as <root>\BK\a.mp4, which is not there:
                            # the search does not see the file at all
                            self.assertNotIn("left out as kept originals", out)
                        else:
                            self.assertIn(f"{n} video file{'s' if n > 1 else ''} left out as kept originals", out)
                        self.assertEqual(sha(kb / "a.mp4"), hashlib.sha256(SRC_BYTES).hexdigest())
                        if n == 2:
                            self.assertEqual((kb / "other.mp4").read_bytes(), self.OTHER)
                        self.assertNotIn(rel, self.sources(base / "V"), out)
                        self.assertNotIn(f"{name}/other.mp4", self.sources(base / "V"), out)
                        if flag == "--delete-original":
                            self.assertIn("0 files to process", out)
                        else:
                            dups = (base / "V" / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
                            self.assertNotIn(name + "/", dups)

    @unittest.skipUnless(os.name == "nt", "a folder name ending in a space: Windows")
    def test_folders_bk_and_bk_space_side_by_side(self):
        # two folders, "BK" and "BK " (samefile false); each given as --backup-dir in turn, --dry-run: which are left out
        ext = self.long_tmp()
        for given, both in (("BK ", True), ("BK", False)):
            with self.subTest(backup=given):
                root = ext / given.replace(" ", "_space") / "V"
                for name in ("BK", "BK "):
                    self.write(root / name / "a.mp4", SRC_BYTES)
                self.assertFalse(os.path.samefile(root / "BK", root / "BK "))
                code, out = self.convert(root, "--backup-dir", root / given, "--dry-run")
                self.assertEqual(code, None, out)
                left = re.search(r"not checked for duplicates: (.*)", out).group(1).split(", ")
                self.assertIn(f"{given}/a.mp4", left)  # the folder given is left out
                # the other one: left out too when "BK " is given (read as the last name, "BK " is "BK"), input when
                # "BK" is given
                self.assertEqual("BK/a.mp4" in left and "BK /a.mp4" in left, both, out)

    def archived_under_root(self, base):
        """<base>\\Videos\\a.mp4 converted with --archive-dir <base>\\Videos\\AR, the archive step run for real (PowerShell):
        (root, archive folder)."""
        root, archive = base / "Videos", base / "Videos" / "AR"
        self.write(root / "a.mp4", SRC_BYTES)
        code, out = self.convert(root, "--archive-dir", archive, run=run_powershell)
        self.assertEqual(code, None, out)
        self.assertEqual(self.ledger(root)["a.mp4"][1:3], ["archive", str(archive / "a.mp4")], out)
        return root, archive

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "a real archive step: Windows PowerShell")
    def test_original_archived_under_root_is_left_out(self):
        # #47-1: the original archived to an --archive-dir under the folder converted (the record says 'archive') is not
        # a source and not a duplicate of the next run, which names the folder as before or in the \\?\ form, gives the
        # same --archive-dir or none, or reaches the archived original through a junction <root>\J to <root>\AR
        long = lambda p: Path("\\\\?\\" + str(p))
        cases = {  # (the later run's folder in the \\?\ form, its --archive-dir, the junction)
            "record only": (False, None, False), "same --archive-dir": (False, "plain", False),
            "root long": (True, None, False), "--archive-dir long": (False, "long", False),
            "junction to AR": (False, None, True)}
        for case, (root_long, again, link) in cases.items():
            for flag in ("--delete-original", "--delete-dups"):
                with self.subTest(case=case, flag=flag):
                    root, archive = self.archived_under_root(self.tmp / ("ar_" + re.sub(r"\W+", "_", case) + flag))
                    if link:
                        junction(root / "J", archive)
                    arg = {"plain": archive, "long": long(archive)}.get(again)
                    code, out = self.convert(long(root) if root_long else root, *(("--archive-dir", arg) if arg else ()),
                                             flag, run=run_powershell)
                    self.assertEqual(code, None, out)
                    n = 2 if link else 1
                    self.assertIn(f"{n} video file{'s' if n > 1 else ''} left out as kept originals", out)
                    self.assertIn("0 files to process", out)
                    self.assert_original_kept(root, kept_as="archive")
                    self.assertEqual(self.sources(root), {"a.mp4"}, out)
                    if flag == "--delete-dups":
                        dups = (root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
                        self.assertNotIn("AR/", dups)
                        self.assertNotIn("J/", dups)

    def test_this_runs_archive_folder_under_root_is_left_out(self):
        # #47-1: a video in this run's --archive-dir under root that no row names (an earlier archive, a record lost),
        # or reached through a junction to that folder: left out by the place alone, as this run's --backup-dir is.
        # x.mp4, the same bytes outside it, is a source (and no copy of a converted original)
        cases = ["plain", "junction to AR"] + (["long"] if os.name == "nt" else [])
        for case in cases:
            for flag in ("--delete-original", "--delete-dups", "--find-dups"):
                with self.subTest(case=case, flag=flag):
                    base = self.tmp / ("this_" + case.replace(" ", "_") + flag)
                    root, archive = base / "Videos", base / "Videos" / "AR"
                    kept = self.write(archive / "b.mp4", SRC_BYTES)
                    if case == "junction to AR":
                        junction(root / "J", archive)
                    if flag != "--delete-original":
                        self.write(root / "x.mp4", SRC_BYTES)
                    arg = Path("\\\\?\\" + str(archive)) if case == "long" else archive
                    seen = {p.relative_to(root).as_posix() for p in root.rglob("b.mp4")}  # rglob enters a junction only
                    with mock.patch.object(av1batch.shutil, "which", lambda n, **k: "powershell.exe"):
                        code, out = self.convert(root, "--archive-dir", arg, flag, run=run_powershell)
                    self.assertEqual(code, None, out)
                    n = len(seen)
                    self.assertIn(f"{n} video file{'s' if n > 1 else ''} left out as kept originals, in "
                                  f"{base / 'Videos_orig'} or {av1batch.win_path(arg)} or where", out)
                    self.assertEqual(kept.read_bytes(), SRC_BYTES)
                    self.assertFalse(seen & self.sources(root), out)
                    self.assertFalse([r for r in state_rows(root) if r[1] == "dup_deleted"], out)
                    if flag == "--delete-original":
                        self.assertIn("0 files to process", out)
                    else:
                        dups = (root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
                        self.assertNotIn("b.mp4", dups)

    def test_trial_dir_in_a_folder_run_stops_before_anything(self):
        # #47: --trial-dir is --try's; a folder run does not leave it out, so a folder run given it stops at the start
        root = self.tmp / "trial" / "Videos"
        h264 = self.write(root / "custom" / "c.mp4", SRC_BYTES)
        for flag in ("--delete-original", "--dry-run"):
            with self.subTest(flag=flag):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    code, out = self.convert(root, "--trial-dir", root / "custom", flag)
                self.assertEqual(code, 2, out)
                self.assertIn("--trial-dir goes with --try FILE only", err.getvalue())
                said = " ".join(err.getvalue().split())
                self.assertIn("move the other videos in that folder out of the folder converted", said)
                self.assertEqual(h264.read_bytes(), SRC_BYTES)
                self.assertEqual(sorted(p.relative_to(root).as_posix() for p in root.rglob("*")), ["custom", "custom/c.mp4"])

    def restore(self, root, rel):
        """README's steps, done here: the output set aside as <stem>.av1.mkv, the original moved back from where the last
        originals.tsv row of rel says it is (renames only: nothing is written over)."""
        where, path = self.ledger(root)[rel][1:3]
        self.assertEqual(where, "backup")
        out = (root / rel).with_suffix(".mkv")
        os.rename(out, out.with_name(Path(rel).stem + ".av1.mkv"))
        os.rename(path, root / rel)

    LINE_BREAKS = {"U+2028": "\u2028", "U+2029": "\u2029", "U+0085": "\u0085", "control": "-"}

    def test_restored_original_with_a_line_break_in_its_name_stays_done(self):
        # #47-2: state.tsv rows split at LF (CRLF) only, as main() reads them (load_state). A name holding U+2028, U+2029
        # or U+0085, converted with --backup-dir <root>\BK and restored as README says: --delete-original converts
        # nothing, and the original stays
        for case, ch in self.LINE_BREAKS.items():
            with self.subTest(name=case):
                root = self.tmp / ("lb_" + case.replace("+", "")) / "Videos"
                rel = f"a{ch}b.mp4"
                self.write(root / rel, SRC_BYTES)
                self.assertEqual(self.convert(root, "--backup-dir", root / "BK")[0], None)
                self.assertIn(f"{rel}\tdone\t".encode(), (root / ".av1batch" / "state.tsv").read_bytes())
                self.restore(root, rel)
                code, out = self.convert(root, "--delete-original")
                self.assertEqual(code, None, out)
                self.assertIn("0 files to process", out)
                self.assertIn("0 converted", out)
                self.assertEqual((root / rel).read_bytes(), SRC_BYTES)
                self.assertEqual(av1batch.load_state(root / ".av1batch" / "state.tsv"), {rel: "done"})

    def test_name_after_a_line_break_is_not_another_files_state(self):
        # #47-2: after U+2028 the name goes on as b.mp4. An unrelated new b.mp4 is a source (it is not 'done'), and a
        # copy of the converted original under its name elsewhere is found as its copy (kind 'converted')
        root = self.tmp / "after" / "Videos"
        rel = "a\u2028b.mp4"
        self.write(root / rel, SRC_BYTES)
        self.assertEqual(self.convert(root, "--backup-dir", root.with_name("OUT"))[0], None)
        new = self.write(root / "b.mp4", self.OTHER)
        self.write(root / "copies" / rel, SRC_BYTES)
        code, out = self.convert(root, "--backup-dir", root.with_name("OUT"), "--find-dups")
        self.assertEqual(code, None, out)
        dups = (root / ".av1batch" / "duplicates.tsv").read_bytes().decode()
        rows = [l.rstrip("\r").split("\t") for l in dups.split("\n")[1:] if l]
        self.assertIn(["converted", hashlib.md5(SRC_BYTES).hexdigest(), "0.00", "a\u2028b.mkv", f"copies/{rel}",
                       "kept (report only)"], rows)
        code, out = self.convert(root, "--backup-dir", root.with_name("OUT"), "--dry-run")
        self.assertEqual(code, None, out)
        self.assertIn("2 files to process", out)  # b.mp4 and copies/<name>
        self.assertIn("b.mp4", re.sub(r"copies/a\u2028b\.mp4", "", out))
        self.assertEqual(new.read_bytes(), self.OTHER)

    def test_state_rows_as_before_without_other_line_breaks(self):
        # #47-2: state.tsv with LF, CRLF or a lone CR, without a last line break, with empty lines or a BOM reads as main()
        # read it before (a text-mode read, then str.splitlines()), when no name holds U+2028 and the like. All three
        # readers (load_state, find_dups, source_error_rows) take their lines from state_lines
        rows = ["a.mp4\tdone\t1100000\t100000\t0.091\t1\tout_md5=0123456789abcdef0123456789abcdef",
                "sub/b c.mkv\tfail\t5\t0\t\t0\tffmpeg rc=1", "x.ts\tskip\t9\t0\t\t0\talready AV1", "a.mp4\tkept\t1\t2\t\t0\t",
                "e.mp4\tdone\t9\t1\t0.111\t1\tout_md5=0123456789abcdef0123456789abcdef source_errors=2 original=source "
                "output=e.av1.mkv"]
        texts = {"LF": "\n".join(rows) + "\n", "CRLF": "\r\n".join(rows) + "\r\n", "no last line break": "\n".join(rows),
                 "CRLF, no last line break": "\r\n".join(rows), "empty lines": "\n\n" + "\n\n".join(rows) + "\n\n",
                 "empty lines, CRLF": "\r\n" + "\r\n\r\n".join(rows) + "\r\n\r\n", "empty": "", "one cut row": "a.mp4\td",
                 "BOM": "\ufeff" + "\r\n".join(rows) + "\r\n", "CR only": "\r".join(rows) + "\r",
                 "lone CR then CRLF": rows[0] + "\r" + "\r\n".join(rows[1:]) + "\r\n", "CR CR LF": "\r\r\n".join(rows)}

        def old_errors(lines):
            out = {}
            for line in lines:
                f = line.split("\t")
                if len(f) >= 2:
                    m = av1batch.SOURCE_ERRORS_ROW.search(f[6]) if f[1] == "done" and len(f) > 6 else None
                    out[f[0]] = (int(m.group(1)), m.group(2), m.group(3)) if m else None
            return {r: v for r, v in out.items() if v}
        for case, text in texts.items():
            with self.subTest(case=case):
                p = self.tmp / (case.replace(" ", "_").replace(",", "") + ".tsv")
                p.write_bytes(text.encode("utf-8"))
                old = p.read_text(encoding="utf-8").splitlines()  # what main() read
                self.assertEqual([l for l in av1batch.state_lines(p) if l], [l for l in old if l])
                self.assertEqual(av1batch.load_state(p), {f[0]: f[1] for f in (l.split("\t") for l in old) if len(f) >= 2})
                self.assertEqual(av1batch.source_error_rows(p), old_errors(old))

    def test_row_after_a_row_cut_short_is_read_on_its_own(self):
        # review 1 of PR #50, findings 1 and 3: state.tsv ends in a row with no LF (a complete row and a CR, a name cut after
        # U+2028, a row cut inside its status). b.mp4 is converted, restored as README says, then --delete-original: its
        # 'done' row is read, so it is not converted and deleted
        endings = {"complete row, CR": "z.mp4\tdone\t6640614\t1800000\t0.271\t1\tout_md5=0123456789abcdef0123456789abcdef\r",
                   "U+2028": "z\u2028", "cut status": "z.mp4\tdo"}
        for case, end in endings.items():
            with self.subTest(case=case):
                root = self.tmp / ("cut_" + re.sub(r"\W+", "_", case)) / "Videos"
                (root / ".av1batch").mkdir(parents=True)
                state = root / ".av1batch" / "state.tsv"
                state.write_bytes(end.encode("utf-8"))
                self.write(root / "b.mp4", SRC_BYTES)
                self.assertEqual(self.convert(root, "--backup-dir", root / "BK")[0], None)
                self.assertTrue(state.read_bytes().startswith(end.encode("utf-8")))  # what was there is not changed
                self.assertEqual(av1batch.load_state(state).get("b.mp4"), "done")
                self.restore(root, "b.mp4")
                code, out = self.convert(root, "--delete-original")
                self.assertEqual(code, None, out)
                self.assertIn("0 converted", out)
                self.assertEqual(hashlib.sha256((root / "b.mp4").read_bytes()).digest(), hashlib.sha256(SRC_BYTES).digest())

    def test_row_main_wrote_after_a_lone_cr_is_read_as_main_read_it(self):
        # finding 1: a state.tsv an earlier version wrote, b.mp4's row right after a row ending in a lone CR. Read as main()
        # read it (b.mp4 'done'): the restored b.mp4 is not converted
        root = self.tmp / "glued" / "Videos"
        (root / ".av1batch").mkdir(parents=True)
        z = "z.mp4\tdone\t6640614\t1800000\t0.271\t1\tout_md5=0123456789abcdef0123456789abcdef\r"
        b = f"b.mp4\tdone\t{len(SRC_BYTES)}\t100000\t0.091\t1\t\r\n"
        (root / ".av1batch" / "state.tsv").write_bytes((z + b).encode("utf-8"))
        self.write(root / "b.mp4", SRC_BYTES)
        self.assertEqual(av1batch.load_state(root / ".av1batch" / "state.tsv"), {"z.mp4": "done", "b.mp4": "done"})
        code, out = self.convert(root, "--delete-original")
        self.assertEqual(code, None, out)
        self.assertIn("0 files to process", out)
        self.assertEqual((root / "b.mp4").read_bytes(), SRC_BYTES)

    def test_append_state_writes_what_it_wrote_before_after_a_line_break(self):
        # finding 1: after a file ending in a line break (or no file) append_state writes the bytes it always wrote (CRLF on
        # Windows, LF elsewhere); after a row cut short, one line break more first
        def before(path, *row):  # append_state as it was
            with path.open("a", encoding="utf-8") as f:
                f.write("\t".join(map(str, row)) + "\n")
        row = ("b.mp4", "done", 5, 1, "0.200", 1, "")
        for case, start in {"no file": None, "empty": b"", "LF": b"z.mp4\tdone\n", "CRLF": b"z.mp4\tdone\r\n",
                            "CR": b"z.mp4\tdone\r", "cut": b"z.mp4\tdo", "U+2028": "z\u2028".encode()}.items():
            with self.subTest(case=case):
                new, old = self.tmp / f"new_{len(case)}_{case.replace('+', '')}", self.tmp / f"old_{case.replace('+', '')}"
                for p in (new, old):
                    if start is not None:
                        p.write_bytes(start)
                av1batch.append_state(new, "b.mp4", "done", 5, 1, 1.0)
                before(old, *row)
                cut = case in ("cut", "U+2028")
                nl = os.linesep.encode()
                self.assertEqual(new.read_bytes(), (start or b"") + nl * cut + old.read_bytes()[len(start or b""):])

    def test_append_state_starts_a_new_line_when_the_end_cannot_be_read(self):
        # review 2 of PR #50: when the last byte of state.tsv cannot be read (or not even its size), the new row starts on
        # a new line, as it does after a row cut short; with no file or an empty one it is written as before. A stand-in
        # for the Windows locks below, on every OS
        target = {}
        open_, stat_ = Path.open, Path.stat

        def no_read(self, mode="r", *a, **k):
            if mode == "rb" and self == target.get("path"):
                raise PermissionError(13, "locked")
            return open_(self, mode, *a, **k)

        def no_stat(self, *a, **k):
            if self == target.get("path"):
                raise PermissionError(13, "locked")
            return stat_(self, *a, **k)
        nl = os.linesep.encode()
        row = b"b.mp4\tdone\t5\t1\t0.200\t1\t" + nl
        cases = {"end not readable, cut name": ("rb", "z ".encode(), "z ".encode() + nl + row),
                 "end not readable, whole row": ("rb", b"z.mp4\tdone" + nl, b"z.mp4\tdone" + nl + nl + row),
                 "size not readable": ("stat", "z\u0085".encode(), "z\u0085".encode() + nl + row),
                 "end not readable, empty file": ("rb", b"", row), "no file": (None, None, row)}
        for case, (what, start, want) in cases.items():
            with self.subTest(case=case):
                p = self.tmp / ("unread_" + re.sub(r"\W+", "_", case) + ".tsv")
                if start is not None:
                    p.write_bytes(start)
                target["path"] = p
                patch = {"rb": lambda: mock.patch.object(Path, "open", no_read), None: contextlib.nullcontext,
                         "stat": lambda: mock.patch.object(Path, "stat", no_stat)}[what]
                with patch():
                    av1batch.append_state(p, "b.mp4", "done", 5, 1, 1.0)
                del target["path"]
                self.assertEqual(p.read_bytes(), want)
                self.assertEqual(av1batch.load_state(p).get("b.mp4"), "done")

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_row_after_a_name_cut_short_stands_alone_while_state_tsv_is_locked(self):
        # review 2 of PR #50, finding 1: state.tsv ends in a name cut short (z<U+2028>, z<U+0085>). While b.mp4 is
        # converted, after the run has read state.tsv, another handle holds it without read sharing, or locks its last
        # byte: the end cannot be read, the append still works. b.mp4's row stands alone, so once b.mp4 is restored as
        # README says, --delete-original leaves it out and the original stays
        for lock in ("no read sharing", "last byte locked"):
            for end in ("z ", "z\u0085"):
                with self.subTest(lock=lock, end=f"U+{ord(end[1]):04X}"):
                    root = self.tmp / f"locked_{lock.split()[0]}_{ord(end[1]):04X}" / "Videos"
                    state = self.locked_state(root, end)
                    code, out, seen = self.convert_locked(root, lock, state)
                    self.assertEqual(code, None, out)
                    self.assertTrue(seen["blocked"])  # the lock kept a reader out of the end
                    data = state.read_bytes()
                    self.assertTrue(data.startswith(end.encode("utf-8") + os.linesep.encode() + b"b.mp4\tdone\t"), data)
                    self.assertEqual(av1batch.load_state(state).get("b.mp4"), "done")
                    self.restore(root, "b.mp4")
                    code, out = self.convert(root, "--delete-original")
                    self.assertEqual(code, None, out)
                    self.assertIn("0 converted", out)
                    self.assertEqual((root / "b.mp4").read_bytes(), SRC_BYTES)

    @unittest.skipUnless(os.name == "nt", "Windows file locks")
    def test_locked_state_tsv_after_a_whole_row_reads_as_unlocked(self):
        # review 2 of PR #50: state.tsv ends in a whole CRLF row and is locked as above while b.mp4 is converted. The row
        # follows one empty line, and load_state, source_error_rows and the lines find_dups reads are those of the same
        # run without a lock
        whole = "z.mp4\tdone\t9\t1\t0.111\t1\tout_md5=0123456789abcdef0123456789abcdef source_errors=2 original=source " \
                "output=z.av1.mkv\r\n"
        got = {}
        for lock in (None, "no read sharing", "last byte locked"):
            with self.subTest(lock=lock):
                root = self.tmp / f"whole_{lock.split()[0] if lock else 'none'}" / "Videos"
                state = self.locked_state(root, whole)
                if lock:
                    code, out, seen = self.convert_locked(root, lock, state)
                    self.assertTrue(seen["blocked"])
                else:
                    code, out = self.convert(root, "--backup-dir", root / "BK")
                self.assertEqual(code, None, out)
                data = state.read_bytes()
                self.assertTrue(data.startswith(whole.encode() + b"\r\n" * bool(lock) + b"b.mp4\tdone\t"), data)
                got[lock] = (av1batch.load_state(state), av1batch.source_error_rows(state),
                             [l.split("\t")[:4] for l in av1batch.state_lines(state) if l])
        self.assertEqual(got["no read sharing"], got[None])
        self.assertEqual(got["last byte locked"], got[None])
        self.assertEqual(got[None][0], {"z.mp4": "done", "b.mp4": "done"})
        self.assertEqual(list(got[None][1]), ["z.mp4"])

    def locked_state(self, root, end):
        (root / ".av1batch").mkdir(parents=True)
        state = root / ".av1batch" / "state.tsv"
        state.write_bytes(end.encode("utf-8"))
        self.write(root / "b.mp4", SRC_BYTES)
        return state

    def convert_locked(self, root, lock, state):
        """Convert root (--backup-dir root\\BK) with state.tsv locked from the first append_state on, as another program
        would hold it after the run's first reads; the lock is taken off when the run ends, also when it fails."""
        import ctypes, msvcrt
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    wintypes.DWORD, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        held, seen, real = [], {"blocked": False}, av1batch.append_state

        def take():
            if lock == "no read sharing":  # GENERIC_READ, FILE_SHARE_WRITE, OPEN_EXISTING
                h = k32.CreateFileW(str(state), 0x80000000, 0x2, None, 3, 0x80, None)
                self.assertNotEqual(h, wintypes.HANDLE(-1).value, ctypes.get_last_error())
                held.append(lambda: k32.CloseHandle(h))
            else:
                fd = os.open(str(state), os.O_RDONLY | os.O_BINARY)
                at = os.fstat(fd).st_size - 1
                os.lseek(fd, at, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

                def free():
                    os.lseek(fd, at, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    os.close(fd)
                held.append(free)
            try:
                with state.open("rb") as f:
                    f.seek(-1, os.SEEK_END)
                    f.read(1)
            except OSError:
                seen["blocked"] = True

        def locked_append(path, *a, **k):
            if path == state and not held:
                take()
            return real(path, *a, **k)
        try:
            with mock.patch.object(av1batch, "append_state", locked_append):
                code, out = self.convert(root, "--backup-dir", root / "BK")
        finally:
            for free in held:
                free()
        return code, out, seen

    @unittest.skipUnless(os.name == "nt", "a drive root: Windows")
    def test_drive_root_as_archive_folder_leaves_input_in(self):
        # review 1 of PR #50, finding 2: --archive-dir C:\ (C:/, C:, c:\, \\?\C:\), the drive of the temp folder, from a
        # working folder under the folder converted, the folder itself and its parent. The archive step would write C:\<rel>
        # (win_path gives C:), so nothing under the folder converted is left out, as main() did. A dry run: nothing is written
        root = self.tmp / "droot" / "Videos"
        for rel in ("top.mp4", "sub/only.mp4", "sub/deep/d.mp4"):
            self.write(root / rel, SRC_BYTES)
        drive = root.drive
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        for cwd in (root / "sub", root, root.parent):
            for form in (drive + "\\", drive + "/", drive, drive.lower() + "\\", "\\\\?\\" + drive + "\\"):
                with self.subTest(cwd=cwd.name, archive=form):
                    os.chdir(cwd)
                    code, out = self.convert(root, "--archive-dir", form, "--dry-run")
                    self.assertEqual(code, None, out)
                    self.assertNotIn("left out as kept originals", out)
                    self.assertIn("3 files to process", out)
                    os.chdir(here)

    def test_folder_id_finds_one_folder_by_two_paths(self):
        # #48: a folder and a link to it (a junction on Windows, a symlink elsewhere) have one folder_id; another
        # folder, a missing one and a file system without file numbers (0) are never taken for it
        real, other = self.tmp / "fid" / "real", self.tmp / "fid" / "other"
        real.mkdir(parents=True)
        other.mkdir()
        link = self.tmp / "fid" / "link"
        junction(link, real)
        self.assertIsNotNone(av1batch.folder_id(real))
        self.assertEqual(av1batch.folder_id(link), av1batch.folder_id(real))
        self.assertNotEqual(av1batch.folder_id(other), av1batch.folder_id(real))
        self.assertIsNone(av1batch.folder_id(self.tmp / "fid" / "missing"))
        no_number = os.stat_result((0o40755, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        with mock.patch.object(av1batch.os, "stat", return_value=no_number):
            self.assertIsNone(av1batch.folder_id(real))
        # a record naming link\a.mp4 names real\a.mp4: the same folder and name; not b.mp4, nor a.mp4 in another folder
        work = self.tmp / "fid" / "work"
        work.mkdir()
        av1batch.Originals(work).record("a.mp4", "backup", link / "a.mp4", 1, 1)
        originals = av1batch.Originals(work)
        self.assertTrue(originals.named_in(av1batch.folder_id(real), "a.mp4"))
        self.assertFalse(originals.named_in(av1batch.folder_id(real), "b.mp4"))
        self.assertFalse(originals.named_in(av1batch.folder_id(other), "a.mp4"))
        self.assertFalse(originals.named_in(None, "a.mp4"))

    def test_folder_found_only_by_its_file_number_is_left_out(self):
        # #48 without a share: os.path.realpath made to leave a link as it is (as it leaves \\localhost\C$\x apart from
        # C:\x), so only the folder's file number tells the backup folder by a link from the folder itself. A link L
        # outside root to <root>\BK, given as --backup-dir, or named by an earlier run's record (then the default backup)
        for case in ("backup by a link", "record by a link"):
            for flag in ("--delete-original", "--delete-dups", "--find-dups"):
                with self.subTest(case=case, flag=flag):
                    base = self.tmp / ("fnum_" + case.replace(" ", "_") + flag)
                    root = base / "Videos"
                    kept = self.write(root / "BK" / "a.mp4", SRC_BYTES)
                    self.write(root / "x.mp4", SRC_BYTES)  # --delete-dups would keep it and delete BK\\a.mp4
                    link = base / "L"
                    junction(link, root / "BK")
                    (root / ".av1batch").mkdir()
                    st = kept.stat()
                    av1batch.Originals(root / ".av1batch").record("a.mp4", "backup", link / "a.mp4", st.st_size,
                                                                  st.st_mtime_ns)
                    extra = ("--backup-dir", link) if case == "backup by a link" else ()
                    if case == "backup by a link":  # no record names the file: the folder alone keeps it out
                        (root / ".av1batch" / av1batch.ORIGINALS).unlink()
                    with mock.patch.object(av1batch.os.path, "realpath", lambda p, *a, **kw: os.path.abspath(p)):
                        code, out = self.convert(root, *extra, flag)
                    self.assertEqual(code, None, out)
                    self.assertIn("1 video file left out as kept originals", out)
                    self.assertEqual(kept.read_bytes(), SRC_BYTES)
                    self.assertFalse([r for r in state_rows(root) if r[0].startswith("BK/")], out)
                    self.assertFalse([r for r in state_rows(root) if r[1] == "dup_deleted"], out)

    def test_hard_linked_inputs_are_still_input(self):
        # #48: the folder's file number is compared, never a file's. Two unrelated inputs hard linked to each other are
        # both converted; a hard link under root to the backup original, under another name, is input too (as before
        # #48), and deleting it after its conversion leaves the original's bytes at the recorded path
        root, backup = self.layout("BK")
        root = root.with_name("hardlinks")
        backup = root / "BK"
        self.write(root / "a.mp4", SRC_BYTES)
        self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
        other = self.write(root / "in" / "p.mp4", self.OTHER)
        try:
            os.link(other, root / "in" / "q.mp4")
            os.link(backup / "a.mp4", root / "z.mp4")
        except OSError as e:
            self.skipTest(f"no hard links here: {e}")
        code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
        self.assertEqual(code, None, out)
        self.assertIn("1 video file left out as kept originals", out)
        self.assertEqual(self.sources(root), {"a.mp4", "in/p.mp4", "in/q.mp4", "z.mp4"}, out)
        self.assert_original_kept(root)


def share_of(p, form):
    """p (a path on a drive, X:\\...) by this PC's administrative share: \\\\localhost\\X$\\... (form 'plain') or
    \\\\?\\UNC\\localhost\\X$\\... (form 'long'). DriveAndSharePath runs only where the share reaches its temp folder."""
    s = str(p)
    return Path(("\\\\?\\UNC\\localhost\\" if form == "long" else "\\\\localhost\\") + s[0] + "$" + s[2:])


def share_reaches(p):
    """True when this PC's administrative share of p's drive can be reached here and is p, in both forms."""
    if os.name != "nt" or not re.match(r"[A-Za-z]:\\", str(p)):
        return False
    try:
        return all(os.path.samefile(share_of(p, form), p) for form in ("plain", "long"))
    except OSError:
        return False


class DriveAndSharePath(Tmp):
    """#48: one folder given by its drive path (C:\\...) in one place and by this PC's administrative share
    (\\\\localhost\\C$\\..., \\\\?\\UNC\\localhost\\C$\\...) in another is one place. Runs only where that share can be
    reached and is the temp folder; no share is made."""

    convert, sources, assert_original_kept = BackupUnderRoot.convert, BackupUnderRoot.sources, \
        BackupUnderRoot.assert_original_kept
    ledger = staticmethod(BackupUnderRoot.ledger)

    def setUp(self):
        super().setUp()
        if not share_reaches(self.tmp):
            self.skipTest(f"this PC's administrative share (\\\\localhost\\X$, Windows) does not reach {self.tmp}")

    def test_drive_and_share_paths_of_one_folder_are_the_same_place(self):
        # the issue's commands: the backup folder by the share (two spellings), the folder converted by the share, and
        # the first run's backup by the share with the default backup in the next run
        cases = {"backup by share": (False, True, True), "root by share": (True, False, True),
                 "backup by share then default": (False, True, False)}
        for case, (root_share, backup_share, again) in cases.items():
            for form in ("plain", "long"):
                for flag in ("--delete-original", "--delete-dups", "--find-dups"):
                    with self.subTest(case=case, form=form, flag=flag):
                        base = self.tmp / f"{case.replace(' ', '_')}_{form}{flag}"
                        local = base / "Videos"
                        self.write(local / "a.mp4", SRC_BYTES)
                        root = share_of(local, form) if root_share else local
                        backup = share_of(local / "BK", form) if backup_share else local / "BK"
                        self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                        self.assertTrue(os.path.samefile(self.ledger(local)["a.mp4"][2], local / "BK" / "a.mp4"))
                        code, out = self.convert(root, *(("--backup-dir", backup) if again else ()), flag)
                        self.assertEqual(code, None, out)
                        self.assertIn("1 video file left out as kept originals", out)
                        self.assert_original_kept(local)
                        self.assertEqual(self.sources(local), {"a.mp4"}, out)
                        if flag != "--delete-original":
                            dups = (local / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
                            self.assertNotIn("BK/", dups)

    def test_both_by_share_or_both_by_drive_as_before(self):
        # the controls: the folder and its backup folder both by the share, or both by the drive path
        for form in ("plain", "long", "drive"):
            with self.subTest(form=form):
                local = self.tmp / f"same_{form}" / "Videos"
                self.write(local / "a.mp4", SRC_BYTES)
                root = local if form == "drive" else share_of(local, form)
                backup = local / "BK" if form == "drive" else share_of(local / "BK", form)
                self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
                self.assertEqual(code, None, out)
                self.assertIn("1 video file left out as kept originals", out)
                self.assert_original_kept(local)
                self.assertEqual(self.sources(local), {"a.mp4"}, out)


def ext_of(p):
    """p (X:\\...) by its extended drive path, \\\\?\\X:\\..., which keeps a last name's trailing space or dot."""
    return Path("\\\\?\\" + str(p))


def reading_a_folder_number():
    """True when os.stat is called by the script to read a folder's number (folder_stat, or main's folder_id), not by
    pathlib or anything else: a fault put there stands for a number that cannot be read, nothing more (#52)."""
    return sys._getframe(2).f_code.co_name in ("folder_stat", "folder_id")


def no_folder_numbers():
    """os.stat made to give no file number (st_ino 0) for every folder, where the script reads a folder's number: a
    file system that gives none. Files, and folders read by anything else, are read as they are."""
    real_stat = os.stat

    def stat(p, *a, **kw):
        st = real_stat(p, *a, **kw)
        return os.stat_result((st.st_mode, 0, st.st_dev) + tuple(st)[3:10]) \
            if S_ISDIR(st.st_mode) and reading_a_folder_number() else st
    return mock.patch.object(av1batch.os, "stat", stat)


VR_PART = "ABC-123-p{}.mp4"  # parts of one VR group (a folder named VR on their path): one base name, ABC-123


def vr_part(n):
    """The bytes of part n of the VR group: the original's for part 5, else other bytes of the same size class."""
    return SRC_BYTES if n == 5 else SRC_BYTES + bytes([n, 0x5a])


class CollectLeavesOriginals(Tmp):
    """#52 (PR #55 review 1, finding 1): --collect-vr gathered a VR group from its folders again, kept originals
    included: an original recorded in the group's folder was moved away from the path originals.tsv names, and a
    later --delete-vr-original run deleted it. A file the run leaves out is never moved, and (PR #55 reviews 2 and 3)
    a run that leaves any file out for safety gathers no group at all: a target folder chosen without that file, or
    after --delete-dups kept another copy, could move other files."""

    convert, sources = BackupUnderRoot.convert, BackupUnderRoot.sources
    ledger = staticmethod(BackupUnderRoot.ledger)

    def first_backup(self, local, backup):
        r"""Part 5 at the top of local, converted with --backup-dir backup (local\VR\A, or that folder by another
        path): originals.tsv records it at VR\A, inside the folder converted."""
        self.write(local / VR_PART.format(5), vr_part(5))
        self.assertEqual(self.convert(local, "--backup-dir", backup)[0], None)
        kept = local / "VR" / "A" / VR_PART.format(5)
        self.assertEqual(kept.read_bytes(), SRC_BYTES)
        self.assertTrue(os.path.samefile(self.ledger(local)[VR_PART.format(5)][2], kept))
        return kept

    def assert_not_gathered(self, local, out):
        """The group stays where it was: part 3 and the recorded part 5 in VR\\A, parts 1, 2, 4 in VR\\B."""
        self.assertRegex(out, r"collect: skipped this run \(\d+ files? left out for safety; run again after they are "
                              r"resolved\)")
        self.assertRegex(out, r"Result: .*VR collect skipped: \d+ files? left out for safety")
        self.assertNotIn("file(s) of ABC-123 ->", out)
        for folder, parts in (("A", (3, 5)), ("B", (1, 2, 4))):
            self.assertEqual({p.name for p in (local / "VR" / folder).iterdir()},
                             {VR_PART.format(n) for n in parts}, out)

    def assert_part5_kept(self, local):
        where, path = self.ledger(local)[VR_PART.format(5)][1:3]
        self.assertEqual(where, "backup")
        self.assertEqual(hashlib.sha256(Path(path).read_bytes()).hexdigest(), hashlib.sha256(SRC_BYTES).hexdigest())

    def test_collect_vr_leaves_a_recorded_original_where_it_is(self):
        # the group's other inputs: part 3 beside the recorded original in VR\A, parts 1, 2, 4 in VR\B. The recorded
        # part 5 is left out of the run, so nothing is gathered: part 3 is not moved either (PR #55 reviews 2 and 3)
        for flag in ("--delete-original", "--delete-dups"):
            with self.subTest(flag=flag):
                local = self.tmp / f"collect{flag}" / "V"
                kept = self.first_backup(local, local / "VR" / "A")
                self.write(local / "VR" / "A" / VR_PART.format(3), vr_part(3))
                for n in (1, 2, 4):
                    self.write(local / "VR" / "B" / VR_PART.format(n), vr_part(n))
                code, out = self.convert(local, "--backup-dir", local.parent / "OUT", "--collect-vr",
                                         "--skip-codec", "h264", flag)
                self.assertEqual(code, None, out)
                self.assertEqual(kept.read_bytes(), SRC_BYTES)
                self.assert_not_gathered(local, out)
                self.assert_part5_kept(local)


class MixedPathsLeftOver(DriveAndSharePath):
    """#52: the three losses #48 left when one PC's drive path and its share are mixed. A folder whose name ends in a
    space or dots, a junction to a folder inside the backup folder, and a folder whose file number cannot be read
    from one of the two. Each keeps the original's bytes at the recorded path with --delete-original and
    --delete-dups. Runs only where the administrative share reaches the temp folder, as DriveAndSharePath."""

    FLAGS = ("--delete-original", "--delete-dups")
    OTHER = BackupUnderRoot.OTHER

    def test_backup_folder_name_ending_in_a_space_or_dots(self):
        probe = ext_of(self.tmp / "probe ")
        probe.mkdir()
        kept_long = str(probe.resolve()).startswith("\\\\?\\")
        probe.rmdir()
        if not kept_long:  # Python 3.8 drops \\?\ when it resolves a path: such a backup folder cannot be given (README)
            self.skipTest("this Python drops \\\\?\\ when it resolves a path, so no backup folder named 'BK ' can be given")
        # finding 2 of PR #51's review 1: no sibling of the plain name. The first run gives the backup folder by one
        # kind of path (an extended path, as the trailing space or dots can only be given), the next run the folder
        # converted by the other kind, with the same --backup-dir or with the default backup
        for name in ("BK ", "BK.."):
            for case in ("backup by share", "root by share", "plain root, backup by share"):
                for again in (True, False):
                    for flag in self.FLAGS:
                        with self.subTest(name=name, case=case, again=again, flag=flag):
                            base = self.tmp / f"tail{name.count('.')}_{case[:5]}{again}{flag}"
                            local = base / "Videos"
                            self.write(local / "a.mp4", SRC_BYTES)
                            if case == "backup by share":
                                root, backup = ext_of(local), share_of(local / name, "long")
                            elif case == "root by share":
                                root, backup = share_of(local, "long"), ext_of(local / name)
                            else:
                                root, backup = local, share_of(local / name, "long")
                            self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                            self.assertTrue(os.path.samefile(self.ledger(local)["a.mp4"][2],
                                                             ext_of(local / name / "a.mp4")))
                            code, out = self.convert(root, *(("--backup-dir", backup) if again else ()), flag)
                            self.assertEqual(code, None, out)
                            self.assertIn("1 video file left out as kept originals", out)
                            self.assert_original_kept(local)
                            self.assertEqual(self.sources(local), {"a.mp4"}, out)

    def test_junction_to_a_folder_inside_the_backup_folder(self):
        # finding 3: <root>\J is a junction to OUT\sub, OUT the backup folder outside root (or <root>\BK\sub, BK under
        # root), and no record names the original (originals.tsv set aside). Backup by share and root by drive, and the
        # other way round; and a dry run with that folder as --archive-dir only
        for at in ("outside", "under root"):
            for case in ("backup by share", "root by share"):
                for flag in self.FLAGS + ("--dry-run",):
                    with self.subTest(at=at, case=case, flag=flag):
                        base = self.tmp / f"sub_{at[:3]}{case[:4]}{flag}"
                        local = base / "Videos"
                        out_dir = base / "OUT" if at == "outside" else local / "BK"
                        self.write(local / "sub" / "a.mp4", SRC_BYTES)
                        root = share_of(local, "plain") if case == "root by share" else local
                        backup = share_of(out_dir, "plain") if case == "backup by share" else out_dir
                        self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                        kept = out_dir / "sub" / "a.mp4"
                        self.assertEqual(kept.read_bytes(), SRC_BYTES)
                        ledger = local / ".av1batch" / av1batch.ORIGINALS
                        ledger.rename(ledger.with_name("set-aside.tsv"))
                        junction(local / "J", out_dir / "sub")
                        where = ("--archive-dir", backup, "--dry-run") if flag == "--dry-run" \
                            else ("--backup-dir", backup, flag)
                        code, out = self.convert(root, *where)
                        self.assertEqual(code, None, out)
                        self.assertIn("1 video file left out as kept originals" if at == "outside"
                                      else "2 video files left out as kept originals", out)
                        self.assertEqual(kept.read_bytes(), SRC_BYTES)
                        self.assertFalse([r for r in state_rows(local) if r[0].startswith(("J/", "BK/"))], out)

    def test_junction_inside_root_is_still_input(self):
        # the root exception, as for a path: a junction under root to another folder under root, the backup folder
        # outside root by share, or root's parent folder (what root holds is input). Dry runs: nothing is written
        for backup_at in ("outside", "parent"):
            with self.subTest(backup=backup_at):
                base = self.tmp / f"inroot_{backup_at}"
                local = base / "Videos"
                self.write(local / "sub" / "a.mp4", SRC_BYTES)
                self.write(local / "b.mp4", self.OTHER)
                junction(local / "J", local / "sub")
                backup = share_of(base / "OUT" if backup_at == "outside" else base, "plain")
                code, out = self.convert(local, "--backup-dir", backup, "--delete-original", "--dry-run")
                self.assertEqual(code, None, out)
                self.assertNotIn("left out", out)
                self.assertIn("2 files to process", out)  # a.mp4 by both paths is one file: converted once (#58)
                self.assertRegex(out, r"1 more path to the same file .*: (sub/a\.mp4 is J/a\.mp4|J/a\.mp4 is sub/a\.mp4)")

    def unreadable(self, folder, how, *more):
        """os.stat made to fail (how 'denied') or give no file number ('no number') for folder (and the folders more)
        by the share, in both spellings, where the script reads a folder's number; any other path or reading, folder by
        its drive path included, is read as it is."""
        real_stat = os.stat
        targets = {os.path.normcase(str(share_of(f, "plain"))) for f in (folder, *more)}

        def stat(p, *a, **kw):
            s = os.path.normcase(os.fspath(p)).rstrip("\\")
            if s.startswith("\\\\?\\unc\\"):
                s = "\\\\" + s[8:]
            if s in targets and reading_a_folder_number():
                if how == "denied":
                    raise PermissionError(13, "Access is denied", os.fspath(p))
                st = real_stat(p, *a, **kw)
                return os.stat_result((st.st_mode, 0, st.st_dev) + tuple(st)[3:10])
            return real_stat(p, *a, **kw)
        return mock.patch.object(av1batch.os, "stat", stat)

    def test_share_folder_number_unreadable(self):
        # finding 4: after a real first backup, the next run cannot read BK's file number by the share (no access, or a
        # file system that gives none) while it reads it by the drive path. The backup folder by share and root by
        # drive, and the other way round. The original is not deleted, and a line says why. In a run with the backup
        # too (PR #55 review 2): converting it would move the original away from the path the record names
        for case in ("backup by share", "root by share"):
            for how in ("denied", "no number"):
                for flag in self.FLAGS + ("backup",):
                    with self.subTest(case=case, how=how, flag=flag):
                        local = self.tmp / f"unread_{case[:4]}{how.replace(' ', '')}{flag}" / "Videos"
                        self.write(local / "a.mp4", SRC_BYTES)
                        root = share_of(local, "plain") if case == "root by share" else local
                        backup = local / "BK" if case == "root by share" else share_of(local / "BK", "plain")
                        self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                        with self.unreadable(local / "BK", how):
                            code, out = self.convert(root, "--backup-dir", backup,
                                                     *((flag,) if flag != "backup" else ()))
                        self.assertEqual(code, None, out)
                        self.assertIn("1 video file left out: cannot tell whether its folder", out)
                        self.assert_original_kept(local)
                        self.assertEqual(self.sources(local), {"a.mp4"}, out)

    def test_share_folder_number_unreadable_as_before_without_a_delete(self):
        # the same folders in runs that change nothing: a dry run and --find-dups go on as before #52 (no new line)
        for how in ("denied", "no number"):
            for extra in (("--dry-run",), ("--dry-run", "--delete-original"), ("--find-dups",)):
                with self.subTest(how=how, extra=extra):
                    local = self.tmp / f"asbefore_{how.replace(' ', '')}{len(extra)}{extra[-1]}" / "Videos"
                    self.write(local / "a.mp4", SRC_BYTES)
                    backup = share_of(local / "BK", "plain")
                    self.assertEqual(self.convert(local, "--backup-dir", backup)[0], None)
                    with self.unreadable(local / "BK", how):
                        code, out = self.convert(local, "--backup-dir", backup, *extra)
                    self.assertEqual(code, None, out)
                    self.assertNotIn("cannot tell whether", out)
                    self.assert_original_kept(local)

    def test_no_file_numbers_anywhere_as_before(self):
        # a file system that gives no file number to any folder (both the folder converted and its backup folder by
        # the drive path): compared by path as before, nothing new is left out, and the new file is converted
        local = self.tmp / "nonumbers" / "Videos"
        self.write(local / "a.mp4", SRC_BYTES)
        backup = local / "BK"
        self.assertEqual(self.convert(local, "--backup-dir", backup)[0], None)
        self.write(local / "new.mp4", self.OTHER)
        with no_folder_numbers():
            code, out = self.convert(local, "--backup-dir", backup, "--delete-original")
        self.assertEqual(code, None, out)
        self.assertNotIn("cannot tell whether", out)
        self.assertIn("1 files to process", out)
        self.assert_original_kept(local)
        self.assertEqual(self.sources(local), {"a.mp4", "new.mp4"}, out)

    def test_no_file_numbers_by_drive_and_share_cannot_be_told(self):
        # PR #55 review 1, finding 2: one volume that gives no folder a number, the folder converted by its drive path
        # and its backup folder by the share. Neither path nor number can tell BK from the folders under root, so a
        # deleting run leaves their videos out with a line: with the same --backup-dir (this run's backup folder), and
        # with the default backup, where only the record names BK (a record of the same name)
        for again in (True, False):
            for flag in self.FLAGS:
                with self.subTest(again=again, flag=flag):
                    local = self.tmp / f"zeros{again}{flag}" / "Videos"
                    self.write(local / "a.mp4", SRC_BYTES)
                    backup = share_of(local / "BK", "plain")
                    self.assertEqual(self.convert(local, "--backup-dir", backup)[0], None)
                    with no_folder_numbers():
                        code, out = self.convert(local, *(("--backup-dir", backup) if again else ()), flag)
                    self.assertEqual(code, None, out)
                    self.assertIn("1 video file left out: cannot tell whether its folder is", out)
                    self.assert_original_kept(local)
                    self.assertEqual(self.sources(local), {"a.mp4"}, out)

    def test_no_file_numbers_by_one_kind_of_path_as_before(self):
        # the controls: the folder converted and its backup folder both by the share (both by the drive path:
        # test_no_file_numbers_anywhere_as_before). Compared by path as before; a new file in a subfolder is converted
        for form in ("plain", "long"):
            with self.subTest(form=form):
                local = self.tmp / f"zeros_share_{form}" / "Videos"
                self.write(local / "a.mp4", SRC_BYTES)
                root, backup = share_of(local, form), share_of(local / "BK", form)
                self.assertEqual(self.convert(root, "--backup-dir", backup)[0], None)
                self.write(local / "sub" / "new.mp4", self.OTHER)
                with no_folder_numbers():
                    code, out = self.convert(root, "--backup-dir", backup, "--delete-original")
                self.assertEqual(code, None, out)
                self.assertNotIn("cannot tell whether", out)
                self.assertIn("1 files to process", out)
                self.assert_original_kept(local)
                self.assertEqual(self.sources(local), {"a.mp4", "sub/new.mp4"}, out)

    def test_line_counts_the_folders_it_cannot_tell(self):
        # PR #55 review 1: two recorded folders that cannot be read; the line names one and counts the other
        local = self.tmp / "twofolders" / "Videos"
        self.write(local / "a.mp4", SRC_BYTES)
        self.assertEqual(self.convert(local, "--backup-dir", share_of(local / "K1", "plain"))[0], None)
        self.write(local / "b.mp4", self.OTHER)
        self.assertEqual(self.convert(local, "--backup-dir", share_of(local / "K2", "plain"))[0], None)
        with self.unreadable(local / "K1", "denied", local / "K2"):
            code, out = self.convert(local, "--delete-original")
        self.assertEqual(code, None, out)
        self.assertRegex(out, r"(?i)2 video files left out: cannot tell whether their folders are \S+k[12] or 1 other "
                              r"folder \(one named for each file\), where originals are kept")
        self.assert_original_kept(local)
        self.assert_original_kept(local, "b.mp4", self.OTHER)

    def test_collect_vr_leaves_a_file_it_cannot_tell(self):
        # finding 1 with a folder that cannot be told: the original recorded by the share in VR\A, whose number the
        # share reading does not give in the next run (root by its drive path). Nothing is gathered: part 3
        # beside it stays too (PR #55 review 2). Also in a run that backs up (no delete option), which leaves part 5 out
        # too: a move would take the original away from the path the record names, where a later run that deletes
        # looks for it
        for flag in self.FLAGS + ("backup",):
            with self.subTest(flag=flag):
                local = self.tmp / f"collect_unsure{flag}" / "V"
                kept = CollectLeavesOriginals.first_backup(self, local, share_of(local / "VR" / "A", "plain"))
                self.write(local / "VR" / "A" / VR_PART.format(3), vr_part(3))
                for n in (1, 2, 4):
                    self.write(local / "VR" / "B" / VR_PART.format(n), vr_part(n))
                with self.unreadable(local / "VR" / "A", "no number"):
                    code, out = self.convert(local, "--backup-dir", share_of(local.parent / "OUT", "plain"),
                                             "--collect-vr", "--skip-codec", "h264", *((flag,) if flag != "backup" else ()))
                self.assertEqual(code, None, out)
                self.assertIn("1 video file left out: cannot tell whether its folder is", out)
                self.assertEqual(kept.read_bytes(), SRC_BYTES)
                CollectLeavesOriginals.assert_not_gathered(self, local, out)
                CollectLeavesOriginals.assert_part5_kept(self, local)

    def test_collect_vr_through_a_junction_then_delete_vr_original(self):
        # the review's run: part 5 recorded in VR\A; part 3 in VR\A, parts 1, 2, 4 in VR\B, parts 1 to 5 in OUT\sub
        # outside root, and the junction VR\ABC-123 to OUT\sub; OUT, by the share, is the next runs' backup folder.
        # The files through the junction are in the backup folder, and part 5 is recorded: nothing is gathered,
        # so nothing moves into the backup folder and the recorded part 5 stays. Then --delete-original --delete-vr-original: part 5's bytes stay recorded
        for flag in self.FLAGS:
            with self.subTest(flag=flag):
                base = self.tmp / f"collect_j{flag}"
                local, out_dir = base / "V", base / "OUT"
                kept = CollectLeavesOriginals.first_backup(self, local, local / "VR" / "A")
                self.write(local / "VR" / "A" / VR_PART.format(3), vr_part(3))
                for n in (1, 2, 4):
                    self.write(local / "VR" / "B" / VR_PART.format(n), vr_part(n))
                for n in range(1, 6):
                    self.write(out_dir / "sub" / VR_PART.format(n), vr_part(n) + b"out")
                junction(local / "VR" / "ABC-123", out_dir / "sub")
                backup = share_of(out_dir, "plain")
                code, out = self.convert(local, "--backup-dir", backup, "--collect-vr", "--skip-codec", "h264", flag)
                self.assertEqual(code, None, out)
                self.assertEqual(kept.read_bytes(), SRC_BYTES)
                CollectLeavesOriginals.assert_not_gathered(self, local, out)
                CollectLeavesOriginals.assert_part5_kept(self, local)
                code, out = self.convert(local, "--backup-dir", backup, "--delete-original", "--delete-vr-original")
                self.assertEqual(code, None, out)
                self.assertEqual(kept.read_bytes(), SRC_BYTES)
                CollectLeavesOriginals.assert_part5_kept(self, local)
                self.assertEqual({p.name for p in (out_dir / "sub").iterdir()}, {VR_PART.format(n) for n in range(1, 6)})
                (local / "VR" / "ABC-123").rmdir()  # the junction, before the temp folder is removed


    def share_outage(self, folder, winerror=None):
        """os.stat made to fail as when the share stops answering during the run: from the first time the script reads
        folder's number by the share, that reading and every later reading of the share's root raise FileNotFoundError
        (with winerror, such as 53 ERROR_BAD_NETPATH, when given: Windows raises those as FileNotFoundError too). The
        readings of the root before it answer. Returns (patch, log): log['root ok'] counts the root's answers before."""
        real_stat = os.stat
        norm = lambda p: re.sub(r"^\\\\\?\\unc\\", r"\\\\", os.path.normcase(os.fspath(p))).rstrip("\\")
        target, share_root = norm(share_of(folder, "plain")), norm(share_of(Path(str(folder)[:3]), "plain"))
        log = {"down": False, "root ok": 0}

        def stat(p, *a, **kw):
            s = norm(p)
            if reading_a_folder_number() and (s == target or (log["down"] and s == share_root)):
                log["down"] = True
                if winerror:
                    raise OSError(0, "The network path was not found", os.fspath(p), winerror)
                raise FileNotFoundError(2, "The system cannot find the path specified", os.fspath(p))
            if s == share_root and reading_a_folder_number():
                log["root ok"] += 1
            return real_stat(p, *a, **kw)
        return mock.patch.object(av1batch.os, "stat", stat), log

    def assert_recorded_at(self, local, rel, kept, data=SRC_BYTES):
        """originals.tsv still records rel's original at kept (by any spelling), and kept holds the original's bytes."""
        where, path = self.ledger(local)[rel][1:3]
        self.assertEqual(where, "backup")
        self.assertTrue(kept.is_file() and os.path.isfile(path), f"{rel}'s original is gone from {kept}")
        self.assertTrue(os.path.samefile(path, kept), path)
        self.assertEqual(hashlib.sha256(kept.read_bytes()).hexdigest(), hashlib.sha256(data).hexdigest())

    def test_share_that_stops_answering_is_not_a_missing_folder(self):
        # PR #55 review 2, finding 1: the next run's backup folder OUT does not exist, so the share's root is read and
        # answers; then the share stops answering, at the recorded BK and at the root. The recorded BK is a folder
        # that cannot be read, never a missing one: its original is not deleted and not moved. With and without a
        # network error number (53, 67), as --delete-original and --delete-dups
        if not isinstance(OSError(0, "x", None, 53), FileNotFoundError):
            self.skipTest("this Python does not raise network path errors as FileNotFoundError")
        for winerror in (None, 53, 67):
            for flag in self.FLAGS:
                with self.subTest(winerror=winerror, flag=flag):
                    local = self.tmp / f"outage{winerror}{flag}" / "Videos"
                    self.write(local / "a.mp4", SRC_BYTES)
                    self.assertEqual(self.convert(local, "--backup-dir", share_of(local / "BK", "plain"))[0], None)
                    kept = local / "BK" / "a.mp4"
                    self.assert_recorded_at(local, "a.mp4", kept)
                    patch, log = self.share_outage(local / "BK", winerror)
                    with patch:
                        code, out = self.convert(local, "--backup-dir", share_of(local.parent / "OUT", "plain"), flag)
                    self.assertEqual(code, None, out)
                    self.assertTrue(log["down"], out)
                    if winerror is None:
                        self.assertGreater(log["root ok"], 0, "the root answered before the share stopped")
                    self.assertIn("1 video file left out: cannot tell whether its folder", out)
                    self.assert_recorded_at(local, "a.mp4", kept)
                    self.assertFalse((local.parent / "OUT" / "BK").exists(), out)

    def test_share_that_stops_answering_then_delete_vr_original_or_collect(self):
        # the same outage at the recorded VR\A (by the share) in --delete-original --delete-vr-original, and in
        # --collect-vr runs (a backup run, and with --delete-dups): the recorded part 5 keeps its path and bytes, and
        # nothing is gathered
        if not isinstance(OSError(0, "x", None, 53), FileNotFoundError):
            self.skipTest("this Python does not raise network path errors as FileNotFoundError")
        runs = {"vr": ("--delete-original", "--delete-vr-original"), "collect": ("--collect-vr", "--skip-codec", "h264"),
                "collect dups": ("--collect-vr", "--skip-codec", "h264", "--delete-dups")}
        for winerror in (None, 53):
            for name, flags in runs.items():
                with self.subTest(winerror=winerror, run=name):
                    local = self.tmp / f"outage_vr{winerror}{name.replace(' ', '')}" / "V"
                    kept = CollectLeavesOriginals.first_backup(self, local, share_of(local / "VR" / "A", "plain"))
                    self.write(local / "VR" / "A" / VR_PART.format(3), vr_part(3))
                    for n in (1, 2, 4):
                        self.write(local / "VR" / "B" / VR_PART.format(n), vr_part(n))
                    patch, log = self.share_outage(local / "VR" / "A", winerror)
                    with patch:
                        code, out = self.convert(local, "--backup-dir", share_of(local.parent / "OUT", "plain"), *flags)
                    self.assertEqual(code, None, out)
                    self.assertTrue(log["down"], out)
                    self.assert_recorded_at(local, VR_PART.format(5), kept)
                    if name != "vr":
                        CollectLeavesOriginals.assert_not_gathered(self, local, out)

    def test_collect_vr_after_dups_moves_no_more_than_before(self):
        # PR #55 review 2, finding 2: part 1 recorded by the share in VR\A; part 3 in VR\A, parts 2 and 4 in VR\B, and
        # VR\other.mp4 with part 1's bytes; no folder numbers by either path; --delete-dups --collect-vr with the
        # default backup. Before #52 part 1 went as other's duplicate and part 3 moved to VR\B. Part 1 is kept now, and
        # a run with a file left out gathers nothing: no file moves (dc04251 moved parts 2 and 4 to VR\A)
        local = self.tmp / "dups_collect" / "V"
        self.write(local / VR_PART.format(1), SRC_BYTES)
        self.assertEqual(self.convert(local, "--backup-dir", share_of(local / "VR" / "A", "plain"))[0], None)
        kept = local / "VR" / "A" / VR_PART.format(1)
        self.assert_recorded_at(local, VR_PART.format(1), kept)
        self.write(local / "VR" / "A" / VR_PART.format(3), vr_part(3))
        for n in (2, 4):
            self.write(local / "VR" / "B" / VR_PART.format(n), vr_part(n))
        self.write(local / "VR" / "other.mp4", SRC_BYTES)
        with no_folder_numbers():
            code, out = self.convert(local, "--delete-dups", "--collect-vr", "--skip-codec", "h264")
        self.assertEqual(code, None, out)
        self.assertIn("collect: skipped this run (1 file left out for safety", out)
        self.assertNotIn("file(s) of ABC-123 ->", out)
        for folder, parts in (("A", (1, 3)), ("B", (2, 4))):
            self.assertEqual({p.name for p in (local / "VR" / folder).iterdir()},
                             {VR_PART.format(n) for n in parts}, out)
        self.assert_recorded_at(local, VR_PART.format(1), kept)

    def video_hashes(self, top):
        """rel -> SHA-256 of every video under top (junctions followed), the script's own folder left out."""
        return {p.relative_to(top).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in top.rglob("*.mp4") if ".av1batch" not in p.parts}

    def dup_of_part1_elsewhere(self, local):
        """PR #55 review 3: VR\A holds parts 1 and 3, VR\B parts 2 and 4; part 1 has SRC_BYTES, which another
        video outside the group has too. Before #52 --delete-dups deleted part 1 as that video's copy and --collect-vr
        then moved part 3 to VR\B."""
        self.write(local / "VR" / "A" / VR_PART.format(1), SRC_BYTES)
        self.write(local / "VR" / "A" / VR_PART.format(3), vr_part(3))
        for n in (2, 4):
            self.write(local / "VR" / "B" / VR_PART.format(n), vr_part(n))

    def assert_nothing_collected(self, local, top, before, out):
        """Parts 1 and 3 still in VR\\A, 2 and 4 in VR\\B, every video's bytes where they were, and the lines."""
        for folder, parts in (("A", (1, 3)), ("B", (2, 4))):
            self.assertEqual({p.name for p in (local / "VR" / folder).iterdir()} if (local / "VR" / folder).is_dir()
                             else set(), {VR_PART.format(n) for n in parts}, out)
        self.assertEqual(self.video_hashes(top), before, out)
        self.assertNotIn("file(s) of ABC-123 ->", out)
        self.assertIn("collect: skipped this run (1 file left out for safety; run again after they are resolved)", out)
        self.assertIn("VR collect skipped: 1 file left out for safety", out)

    def test_collect_vr_skipped_when_the_copy_kept_is_outside_the_group_by_a_junction(self):
        # review 3, counterexample 1: VR\0 a junction to OUT\sub outside root, OUT (by the share) this run's backup
        # folder, OUT\sub\other.mp4 with part 1's bytes. No record, no fault. other.mp4 is left out (it is in the
        # backup folder), so part 1 is no copy to delete; before this, VR\A then held two parts and VR\B two, and
        # --collect-vr moved parts 2 and 4 to VR\A. Now a run that leaves a file out gathers nothing
        base = self.tmp / "dup_junction"
        local, out_dir = base / "V", base / "OUT"
        self.dup_of_part1_elsewhere(local)
        self.write(out_dir / "sub" / "other.mp4", SRC_BYTES)
        junction(local / "VR" / "0", out_dir / "sub")
        self.addCleanup(lambda: (local / "VR" / "0").rmdir())
        before = self.video_hashes(base)
        code, out = self.convert(local, "--backup-dir", share_of(out_dir, "plain"), "--delete-dups", "--collect-vr",
                                 "--skip-codec", "h264")
        self.assertEqual(code, None, out)
        self.assert_nothing_collected(local, base, before, out)

    def test_collect_vr_skipped_when_the_record_names_the_copy_outside_the_group(self):
        # review 3, counterexample 2: the record names VR\other.mp4 (by the share), which has part 1's bytes; no folder
        # numbers by either path, the default backup. VR\other.mp4 is left out (its folder cannot be told), part 1
        # stays, and nothing is gathered
        base = self.tmp / "dup_record"
        local = base / "V"
        self.dup_of_part1_elsewhere(local)
        other = self.write(local / "VR" / "other.mp4", SRC_BYTES)
        (local / ".av1batch").mkdir(parents=True)
        st = other.stat()
        (local / ".av1batch" / av1batch.ORIGINALS).write_text(
            f"other.mp4\tbackup\t{share_of(other, 'plain')}\t{st.st_size}\t{st.st_mtime_ns}\n", encoding="utf-8")
        before = self.video_hashes(base)
        with no_folder_numbers():
            code, out = self.convert(local, "--delete-dups", "--collect-vr", "--skip-codec", "h264")
        self.assertEqual(code, None, out)
        self.assert_nothing_collected(local, base, before, out)

    def test_dry_run_shows_the_collect_skip(self):
        # the same tree as counterexample 2 with --dry-run: the run leaves nothing out, but shows that a run that
        # changes files would skip --collect-vr
        base = self.tmp / "dup_record_dry"
        local = base / "V"
        self.dup_of_part1_elsewhere(local)
        other = self.write(local / "VR" / "other.mp4", SRC_BYTES)
        (local / ".av1batch").mkdir(parents=True)
        st = other.stat()
        (local / ".av1batch" / av1batch.ORIGINALS).write_text(
            f"other.mp4\tbackup\t{share_of(other, 'plain')}\t{st.st_size}\t{st.st_mtime_ns}\n", encoding="utf-8")
        with no_folder_numbers():
            code, out = self.convert(local, "--dry-run", "--delete-dups", "--collect-vr")
        self.assertEqual(code, None, out)
        self.assertIn("collect: skipped this run (1 file left out for safety", out)
        self.assertIn("not gathered in this run", out)


def short_of(p):
    """The 8.3 short name Windows gives the file at p, read here without the script, or None (not Windows, or not read)."""
    if os.name != "nt":
        return None
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    return os.path.basename(buf.value) if ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 32768) else None


class ShortNameRecord(Tmp):
    """#56: originals.tsv names a kept original by its 8.3 short name (LONGVI~1.MP4 for LongVideoName.mp4), which
    main compared by name and so took the long-named original as input. The file whose short name a record gives, in
    the folder the record names, is left out, and a file whose short name cannot be read is left out of such a folder.
    Windows, on a volume with 8.3 names on (the temp folder's); elsewhere these tests skip and say why."""

    convert, sources = BackupUnderRoot.convert, BackupUnderRoot.sources
    FLAGS = ("--delete-original", "--delete-dups")
    OTHER = BackupUnderRoot.OTHER

    def setUp(self):
        super().setUp()
        if os.name != "nt":
            self.skipTest("8.3 short names: Windows")
        probe = self.write(self.tmp / "LongProbeName.mp4", b"")
        if short_of(probe) in (None, probe.name):
            self.skipTest(f"no 8.3 short names on the volume of {self.tmp}")
        probe.unlink()

    def tree(self, name, variant, spell=lambda p: p):
        """root V with V\\old\\LongVideoName.mp4 (an earlier run's backup folder under root, the original kept there) and
        a record naming it by its short name, its folder spelt by spell. Variant 'missing': the file the record was
        written for is gone, and another file of the folder has its short name now. Returns (root, that file)."""
        root = self.tmp / name / "V"
        orig = self.write(root / "old" / "LongVideoName.mp4", SRC_BYTES)
        s = short_of(orig)
        if variant == "missing":
            orig.unlink()
            orig = self.write(root / "old" / "LongVideoOther.mp4", SRC_BYTES)
            self.assertEqual(short_of(orig), s)
        st = orig.stat()
        (root / ".av1batch").mkdir(parents=True)
        (root / ".av1batch" / av1batch.ORIGINALS).write_text(
            f"LongVideoName.mp4\tbackup\t{spell(root / 'old') / s}\t{st.st_size}\t{st.st_mtime_ns}\n", encoding="utf-8")
        return root, orig

    def test_record_by_short_name_keeps_the_long_named_original(self):
        # the issue's case: with each option that deletes, the file at the recorded short name keeps its bytes. With
        # --delete-dups a shallower copy x.mp4 is the one kept, so main deleted the original as its copy
        spellings = {"drive": lambda p: p}
        if share_reaches(self.tmp):  # the record by this PC's share, root by its drive path: found by folder number
            spellings["share"] = lambda p: share_of(p, "plain")
        for spelling, spell in spellings.items():
            for variant in ("exists", "missing"):
                for flag in self.FLAGS:
                    with self.subTest(spelling=spelling, variant=variant, flag=flag):
                        root, orig = self.tree(f"{spelling}_{variant}{flag}", variant, spell)
                        copy = flag == "--delete-dups" and self.write(root / "x.mp4", SRC_BYTES)
                        code, out = self.convert(root, "--backup-dir", root.parent / "OUT", flag)
                        self.assertEqual(code, None, out)
                        self.assertIn("1 video file left out as kept originals", out)
                        self.assertEqual(orig.read_bytes(), SRC_BYTES)
                        # the copy is input (converted, its original to the backup), and no file is deleted as a copy
                        self.assertEqual(self.sources(root), {"x.mp4"} if copy else set(), out)
                        self.assertFalse([r for r in state_rows(root) if r[1] == "dup_deleted"], out)

    def test_short_name_that_cannot_be_read(self):
        # a file whose short name cannot be read is left out of a folder a record names by a short name: it may be the
        # file the record names. A file in another folder is input as before
        root, orig = self.tree("unread", "exists")
        other = self.write(root / "sub" / "LongVideoName.mp4", self.OTHER)
        with mock.patch.object(av1batch, "short_name", lambda p: None):
            code, out = self.convert(root, "--backup-dir", root.parent / "OUT", "--delete-original")
        self.assertEqual(code, None, out)
        self.assertIn("1 video file left out as kept originals", out)
        self.assertEqual(orig.read_bytes(), SRC_BYTES)
        self.assertEqual(self.sources(root), {"sub/LongVideoName.mp4"}, out)
        self.assertFalse(other.exists())  # converted, and its original deleted

    def test_record_folder_by_share_that_cannot_be_read(self):
        # the record names the short name by this PC's share, whose folder number cannot be read: the long-named file
        # in that folder cannot be told from the one the record names, and a run that deletes leaves it out (#52)
        if not share_reaches(self.tmp):
            self.skipTest(f"this PC's administrative share (\\\\localhost\\X$) does not reach {self.tmp}")
        for flag in self.FLAGS:
            with self.subTest(flag=flag):
                root, orig = self.tree(f"unreadshare{flag}", "exists", lambda p: share_of(p, "plain"))
                with MixedPathsLeftOver.unreadable(self, root / "old", "denied"):
                    code, out = self.convert(root, "--backup-dir", root.parent / "OUT", flag)
                self.assertEqual(code, None, out)
                self.assertIn("1 video file left out: cannot tell whether its folder", out)
                self.assertEqual(orig.read_bytes(), SRC_BYTES)
                self.assertEqual(self.sources(root), set(), out)

    def test_volume_without_short_names_as_before(self):
        # where a file has no short name but its own (8.3 names off on its volume), a record of a short-shaped name names
        # only a file of that very name: LongVideoName.mp4 is input, as before #56
        root, orig = self.tree("off", "exists")
        with mock.patch.object(av1batch, "short_name", lambda p: os.path.basename(str(p))):
            code, out = self.convert(root, "--backup-dir", root.parent / "OUT", "--delete-original")
        self.assertEqual(code, None, out)
        self.assertNotIn("left out", out)
        self.assertEqual(self.sources(root), {"old/LongVideoName.mp4"}, out)


class ShortShapedRecordAsBefore(Tmp):
    """#56's controls, on every system: a record whose name only looks like a short name, and no file has it, changes
    nothing; and elsewhere than Windows a name is only itself."""

    convert, sources = BackupUnderRoot.convert, BackupUnderRoot.sources

    def test_short_shaped_record_of_no_file_changes_nothing(self):
        root = self.tmp / "V"
        orig = self.write(root / "old" / "LongVideoName.mp4", SRC_BYTES)
        st = orig.stat()
        (root / ".av1batch").mkdir(parents=True)
        (root / ".av1batch" / av1batch.ORIGINALS).write_text(
            f"Other.mp4\tbackup\t{root / 'old' / 'QQQQQQ~7.MP4'}\t{st.st_size}\t{st.st_mtime_ns}\n", encoding="utf-8")
        code, out = self.convert(root, "--backup-dir", self.tmp / "OUT", "--delete-original")
        self.assertEqual(code, None, out)
        self.assertNotIn("left out", out)
        self.assertEqual(self.sources(root), {"old/LongVideoName.mp4"}, out)

    @unittest.skipIf(os.name == "nt", "Windows gives files 8.3 short names")
    def test_no_short_names_elsewhere(self):
        p = self.write(self.tmp / "LongVideoName.mp4", b"")
        self.assertEqual(av1batch.short_name(p), "LongVideoName.mp4")
        o = av1batch.Originals(self.tmp)
        o.keep(str(self.tmp / "LONGVI~1.MP4"))
        self.assertEqual(o.short_names(), frozenset())


class DupsBesideFilesLeftOut(Tmp):
    """#56, PR #60 reviews 1 and 2: a file left out for safety takes away the duplicate groups it was in, and with them
    the copy each kept, so another group deleted a path main (6708612) kept. Now a run that leaves any file out for
    safety deletes no copy at all ('delete-dups: skipped this run'); a run that leaves none out deletes what main does.
    old\\LongVideoOther.mp4 has the bytes of an earlier conversion's original:
      one:   D\\x.mp4 converted from them, and x.mp4 a copy at the root (review 1)
      two:   D\\ and E\\LongVideoOther.mp4 both converted from them, two outputs of other bytes (review 2)
      chain: D\\LongVideoOther.mp4 converted from them, and its output the original of G\\LongVideoOther.mkv, converted
             to H\\LongVideoOther.mkv (review 2's second case)
    A: the record names old; B: it names a file outside root of old's short name, by a share whose folder number
    cannot be read. MAIN: what main deleted (names as below), read from runs of main's script."""

    convert = BackupUnderRoot.convert
    N = "LongVideoOther"
    MAIN = {("one", "A", "long"): {"x"}, ("one", "A", "short"): {"old"}, ("one", "B", "long"): {"old"},
            ("one", "B", "short"): {"old"},
            ("two", "A", "long"): {"E"}, ("two", "A", "short"): {"old"}, ("two", "B", "long"): {"old"},
            ("two", "B", "short"): {"old"},
            ("chain", "A", "long"): {"D"}, ("chain", "A", "short"): {"old"}, ("chain", "B", "long"): {"old"},
            ("chain", "B", "short"): {"old"}}

    def history(self, base, root, kind):
        """The earlier conversions of kind, and the files whose deletion is watched: name -> path."""
        out, n = base / "OUT", self.N
        md5 = lambda b: hashlib.md5(b).hexdigest()
        row = lambda rel, src, dst: f"{rel}\tdone\t{len(src)}\t{len(dst)}\t1.0\t1\tout_md5={md5(dst)}\n"
        if kind == "one":
            self.write(root / "D" / "x.mp4", SRC_BYTES)
            self.assertEqual(self.convert(root, "--backup-dir", out)[0], None)
            return {"x": self.write(root / "x.mp4", SRC_BYTES)}
        (root / ".av1batch").mkdir(parents=True)
        state = root / ".av1batch" / "state.tsv"
        if kind == "two":
            y1, y2 = b"first output " * 9000, b"second output" * 9000
            for d, y in (("D", y1), ("E", y2)):
                self.write(out / d / f"{n}.mp4", SRC_BYTES)
                self.write(root / d / f"{n}.mkv", y)
            state.write_text(row(f"D/{n}.mp4", SRC_BYTES, y1) + row(f"E/{n}.mp4", SRC_BYTES, y2), encoding="utf-8")
            return {"D": root / "D" / f"{n}.mkv", "E": root / "E" / f"{n}.mkv"}
        y, z = bytes(range(256)) * 4200, b"the last output" * 70_000  # both above the 1 MB floor, as inputs
        self.write(out / "D" / f"{n}.mp4", SRC_BYTES)
        self.write(root / "D" / f"{n}.mkv", y)
        self.write(out / "G" / f"{n}.mkv", y)
        self.write(root / "H" / f"{n}.mkv", z)
        state.write_text(row(f"D/{n}.mp4", SRC_BYTES, y) + row(f"G/{n}.mkv", y, z), encoding="utf-8")
        return {"D": root / "D" / f"{n}.mkv", "H": root / "H" / f"{n}.mkv"}

    def case(self, kind, case, names, *flags):
        """(names of the files deleted, output) of a run with flags."""
        base = self.tmp / f"{kind}{case}{names}{''.join(flags)}"
        root = base / "V"
        watched = self.history(base, root, kind)
        old = watched["old"] = self.write(root / "old" / f"{self.N}.mp4", SRC_BYTES)
        named = self.write(base / "Outside" / "LongVideoThird.mp4", SRC_BYTES) if case == "B" else old
        if case == "B" or names == "short":
            if short_of(old) in (None, old.name) or short_of(old) != short_of(named):
                self.skipTest("no 8.3 short names here, or not the same short name in both folders")
        rec = named.with_name(short_of(named)) if names == "short" else named
        rec = share_of(rec, "plain") if case == "B" else rec
        st = named.stat()
        (root / ".av1batch").mkdir(parents=True, exist_ok=True)
        with (root / ".av1batch" / av1batch.ORIGINALS).open("a", encoding="utf-8") as f:
            f.write(f"old.mp4\tbackup\t{rec}\t{st.st_size}\t{st.st_mtime_ns}\n")
        backups = lambda: {q: q.read_bytes() for q in (base / "OUT").rglob("*") if q.is_file()}
        before = backups()
        with MixedPathsLeftOver.unreadable(self, named.parent, "denied") if case == "B" else contextlib.nullcontext():
            code, out = self.convert(root, "--backup-dir", base / "OUT", "--skip-codec", "h264", *flags)
        self.assertEqual(code, None, out)
        self.assertEqual(backups(), before)  # the originals in the backup folder are kept as they were
        return {k for k, f in watched.items() if not f.exists()}, out

    def test_a_run_that_leaves_a_file_out_deletes_no_copy(self):
        for kind in ("one", "two", "chain"):
            for case in ("A", "B"):
                if case == "B" and not share_reaches(self.tmp):
                    continue  # B needs this PC's administrative share to reach the temp folder
                gone = {}
                for names in ("long", "short"):
                    with self.subTest(kind=kind, case=case, names=names):
                        gone[names], out = self.case(kind, case, names, "--delete-dups")
                        self.assertLessEqual(gone[names], self.MAIN[kind, case, names], out)  # no path main kept
                        if "left out" in out:  # old, recorded, or its folder cannot be told: nothing deleted
                            self.assertEqual(gone[names], set(), out)
                            self.assertIn("delete-dups: skipped this run (1 file left out for safety; run again after "
                                          "they are resolved)", out)
                            self.assertIn("(delete-dups skipped: 1 file left out for safety)", out)  # Result line
                            self.assertNotIn("dup: deleted", out)
                        else:  # none left out: as main
                            self.assertEqual(gone[names], self.MAIN[kind, case, names], out)
                if len(gone) == 2:
                    self.assertLessEqual(gone["short"], gone["long"])

    def test_dry_run_and_find_dups_show_the_skip(self):
        # a run that changes nothing shows what --delete-dups would do, and the report marks the copies kept
        for flags, line in ((("--dry-run", "--delete-dups"), "delete-dups: skipped this run (1 file left out"),
                            (("--find-dups",), "delete-dups: a run with --delete-dups would delete no copy (1 file")):
            with self.subTest(flags=flags):
                gone, out = self.case("one", "A", "long", *flags)
                self.assertEqual(gone, set(), out)
                self.assertIn(line, out)
                self.assertNotIn("delete-dups skipped: 1 file", out)  # no Result line in a run that changes nothing
                root = self.tmp / f"oneAlong{''.join(flags)}" / "V"
                self.assertIn("x.mp4\tkept (report only)", (root / ".av1batch" / "duplicates.tsv").read_text("utf-8"))
        # a run that skips still writes the report, each copy kept for the skip
        gone, out = self.case("one", "A", "long", "--delete-dups")
        dups = (self.tmp / "oneAlong--delete-dups" / "V" / ".av1batch" / "duplicates.tsv").read_text("utf-8")
        self.assertIn("x.mp4\tkept (delete-dups skipped: 1 file left out for safety)", dups)

if __name__ == "__main__":
    unittest.main()
