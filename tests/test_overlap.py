"""#57: two runs on one folder at once, the folder named by its drive path (C:\\...) in one and by this PC's
administrative share (\\\\localhost\\C$\\...) in the other, lost originals. Their locks were two files (the MD5 of the
path as written), so the second run started: it deleted the first run's checked temp output, wrote its own under the
same name, and was killed; the first run then took the empty file for its output and deleted the original (path 1).
Or a temp output held open by the other run made the output rename fail and then its removal fail, so the original
stayed in the backup folder without a row in originals.tsv (path 2).

Now the lock is one per folder, by the folder's number; a run's temp outputs have names of their own, and a run does not
remove a temp output of another run going on, nor stops when one cannot be removed; the temp output is checked to be the
one written and checked just before it takes the original's place; and an original moved to the backup folder is
recorded, or moved back.

The classes with "Process" in their name start the script as two processes (tests/overlap_site: ffmpeg and ffprobe
stand-ins, and the moments a run waits at), the second by the share; they run only where the share reaches the temp
folder (Windows). The others run main() in this process with the stand-ins of test_file_loss.
AV1BATCH_OVERLAP_SCRIPT runs the process classes with another copy of the script (to compare with main).
"""
import contextlib, io, json, os, shutil, subprocess, sys, time, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_file_loss import (SCRIPTS, SRC_BYTES, Tmp, av1batch, delete_on_script, fake_ffmpeg, junction, no_fast_path,  # noqa
                            remove_junction, share_of, share_reaches, state_rows)

SITE = HERE / "overlap_site"
SCRIPT = Path(os.environ.get("AV1BATCH_OVERLAP_SCRIPT") or SCRIPTS / "av1batch.py")
CONV = ("--encoder", "svt", "--no-estimate", "--min-free-gb", "0")
FAKE_OUTPUT = b"\x1aE\xdf\xa3" + bytes(100_000 - 4)  # what overlap_site's encodes write


def hold(lock):
    """Take a run's lock on this open lock file, as a run in progress holds it."""
    if os.name == "nt":
        import msvcrt
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def ledger(root):
    """The rows of <root>/.av1batch/originals.tsv, each a list of fields."""
    p = root / ".av1batch" / "originals.tsv"
    return [l.split("\t") for l in p.read_text(encoding="utf-8").split("\n") if l] if p.exists() else []


def tmp_names(cmds):
    """The temp outputs the encodes of a run wrote, by name."""
    return [Path(c[-1]).name for c in cmds if str(c[-1]).endswith(av1batch.TMP_SUFFIX)]


class InProcess(Tmp):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.src = self.write(self.root / "a.mp4", SRC_BYTES)
        self.backup = self.tmp / "Videos_orig" / "a.mp4"

    def convert(self, *extra, ffmpeg=fake_ffmpeg, root=None):
        av1batch.RUN_LOG = None  # as a new process starts: the log of a run before may be gone (or in another folder)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.run_main(root or self.root, *CONV, *extra, ffmpeg=ffmpeg)
        self.out = out.getvalue()
        return code


class OneLockPerFolder(InProcess):
    """1. The lock of a folder is the same file by its drive path, by the share, and by either form of each."""

    def test_lock_by_the_share_stops_a_run_by_the_drive_path(self):
        if not share_reaches(self.tmp):
            self.skipTest(f"this PC's administrative share (\\\\localhost\\X$, Windows) does not reach {self.tmp}")
        names = {av1batch.lock_path(p) for p in (self.root, share_of(self.root, "plain"), share_of(self.root, "long"),
                                                 Path("\\\\?\\" + str(self.root)))}
        self.assertEqual(len(names), 1, names)
        for form in ("plain", "long"):
            with self.subTest(form=form), open(av1batch.lock_path(share_of(self.root, form)), "w") as lock:
                hold(lock)  # a run going on by the share
                code = self.convert()
                self.assertIn("Another av1batch run is already working on", str(code))
                self.assertEqual(self.src.read_bytes(), SRC_BYTES)
                self.assertFalse((self.root / "a.mkv").exists())

    def test_lock_of_one_path_as_before(self):
        with open(av1batch.lock_path(self.root), "w") as lock:
            hold(lock)
            self.assertIn("Another av1batch run is already working on", str(self.convert()))
        self.assertIsNone(self.convert())  # let go: a run starts as before
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)

    def test_folder_number_that_cannot_be_read_stops_the_run(self):
        """A folder whose file system gives no number (st_ino 0), or whose number cannot be read: another run by
        another path could not be told, so the run stops before it changes anything (exit code 1)."""
        real_stat = os.stat
        for fault in ("zero", "error"):
            with self.subTest(fault=fault):
                def stat(p, *a, **kw):
                    if sys._getframe(1).f_code.co_name == "lock_key":
                        if fault == "error":
                            raise PermissionError(13, "Access is denied", str(p))
                        st = real_stat(p, *a, **kw)
                        return os.stat_result((st.st_mode, 0, st.st_dev) + tuple(st)[3:10])
                    return real_stat(p, *a, **kw)
                with mock.patch.object(av1batch.os, "stat", stat):
                    code = self.convert("--delete-original")
                self.assertRegex(str(code), r"Cannot tell whether another av1batch run is working on .* \(its folder "
                                            r"number cannot be read")
                self.assertEqual(self.src.read_bytes(), SRC_BYTES)
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".av1batch", "a.mp4"])
                # --find-dups keeps a report that lists deleted copies when it cannot test the lock (#40)
                report = self.root / ".av1batch" / "duplicates.tsv"
                report.write_text("# k\nsame\t1\t0.0\ta.mp4\tb.mp4\tdeleted\n", encoding="utf-8")
                with mock.patch.object(av1batch.os, "stat", stat):
                    self.assertIn("cannot be checked", str(self.run_main(self.root, "--find-dups")))
                report.unlink()


class TempOutputs(InProcess):
    """2. Each run names its temp outputs on its own; at its start a run leaves alone the temp output of another run
    going on, and goes on past one it cannot remove."""

    def recording(self, cmds):
        def ffmpeg(cmd, logfile):
            cmds.append(cmd)
            return fake_ffmpeg(cmd, logfile)
        return ffmpeg

    def test_two_runs_name_their_temp_outputs_apart(self):
        first, second = [], []
        self.assertIsNone(self.convert("--delete-original", ffmpeg=self.recording(first)))
        shutil.rmtree(self.root / ".av1batch")  # the same file converted again, by a run of its own
        (self.root / "a.mkv").unlink()
        self.write(self.src, SRC_BYTES)
        self.assertIsNone(self.convert("--delete-original", ffmpeg=self.recording(second)))
        (a,), (b,) = tmp_names(first), tmp_names(second)
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith("a.") and a.endswith(av1batch.TMP_SUFFIX), a)

    def test_temp_output_of_a_run_going_on_is_left_alone(self):
        other = self.tmp / "Other"  # another folder, whose run is going on (a folder above or below this one)
        other.mkdir()
        theirs = self.write(self.root / "sub" / ("b." + av1batch.lock_key(other) + "-0123" + av1batch.TMP_SUFFIX), b"x")
        ended = self.write(self.root / ("c." + av1batch.lock_key(self.tmp) + "-0123" + av1batch.TMP_SUFFIX), b"x")
        old = self.write(self.root / ("d" + av1batch.TMP_SUFFIX), b"x")  # named as before #57
        with open(av1batch.lock_path(other), "w") as lock:
            hold(lock)
            self.assertIsNone(self.convert())
        self.assertTrue(theirs.exists(), self.out)
        self.assertFalse(ended.exists())  # no run holds that folder's lock: a leftover
        self.assertFalse(old.exists())
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)

    def test_temp_output_that_cannot_be_removed_does_not_stop_the_run(self):
        held = self.write(self.root / ("b" + av1batch.TMP_SUFFIX), b"x")
        real = Path.unlink

        def unlink(p, *a, **kw):  # (Path.unlink: Python 3.8's does not call os.unlink)
            if p == held:  # another program holds it open (WinError 32)
                raise PermissionError(13, "The process cannot access the file because it is being used", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(Path, "unlink", unlink):
            self.assertIsNone(self.convert())
        self.assertTrue(held.exists())
        self.assertIn(f"cannot remove the temp output {held}", self.out)
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertTrue((self.root / "a.mkv").is_file())


class CheckedOutputOnly(InProcess):
    """3. The temp output takes the original's place only while it is the file that was written and checked, of the
    size it had: emptied, written again or replaced meanwhile, the original is kept (#57 path 1)."""

    def changing(self, how):
        """A strict check (or a test decode, in a backup run) during which another process does how to the output."""
        def change():
            (tmp,) = self.root.glob("*" + av1batch.TMP_SUFFIX)
            if how == "empty":
                tmp.write_bytes(b"")
            elif how == "rewrite":  # the same file, written again to the same size
                time.sleep(0.02)
                with open(tmp, "r+b") as f:
                    f.write(b"\1")
            elif how == "replace":  # another file of the same size under its name
                tmp.unlink()
                time.sleep(0.02)
                tmp.write_bytes(b"\0" * 100_000)
            elif how == "remove":
                tmp.unlink()

        def ffmpeg(cmd, logfile):
            if "-err_detect" in cmd:
                change()
                Path(logfile).write_text("check\n\n", encoding="utf-8")
                return 0
            return fake_ffmpeg(cmd, logfile)
        ffmpeg.strict_check = True
        return ffmpeg, change

    def test_output_changed_during_the_strict_check_keeps_the_original(self):
        for how in ("empty", "rewrite", "replace", "remove"):
            with self.subTest(how=how):
                self.root = self.tmp / how
                self.src = self.write(self.root / "a.mp4", SRC_BYTES)
                code = self.convert("--delete-original", ffmpeg=self.changing(how)[0])
                self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
                self.assertEqual(self.src.read_bytes(), SRC_BYTES)
                self.assertFalse((self.root / "a.mkv").exists())
                self.assertIn("changed after it was written and checked", state_rows(self.root)[-1][-1])

    def test_mkv_source_is_not_replaced_by_a_changed_output(self):
        self.src = self.write(self.root / "b.mkv", SRC_BYTES)
        self.src.with_name("a.mp4").unlink()
        self.assertEqual(self.convert("--delete-original", ffmpeg=self.changing("empty")[0]), av1batch.FAILED_EXIT)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)

    def test_output_changed_during_the_output_check_keeps_the_original_in_place(self):
        for how in ("empty", "replace"):
            with self.subTest(how=how):
                self.root = self.tmp / how
                self.src = self.write(self.root / "a.mp4", SRC_BYTES)
                change, real = self.changing(how)[1], av1batch.check_output

                def check(*a):  # another process changes the output while it is checked
                    change()
                    return real(*a)
                with mock.patch.object(av1batch, "check_output", check):
                    self.assertEqual(self.convert(), av1batch.FAILED_EXIT, self.out)
                self.assertEqual(self.src.read_bytes(), SRC_BYTES)
                self.assertFalse((self.tmp / f"{how}_orig").exists())
                self.assertFalse((self.root / "a.mkv").exists())

    def test_sound_output_as_before(self):
        self.assertIsNone(self.convert("--delete-original"))
        self.assertFalse(self.src.exists())
        self.assertEqual((self.root / "a.mkv").read_bytes(), b"\0" * 100_000)


class BackupIsRecorded(InProcess):
    """4. An original moved to the backup folder is recorded in originals.tsv, or moved back: never moved without a
    row (#57 path 2)."""

    def refuse(self, rename=True, unlink=True, restore=False):
        """The temp output held open by another process (WinError 32): its rename to the output name, its removal, and
        (restore) the original's move back fail."""
        real_rename, real_unlink, real_move = av1batch.rename_no_replace, Path.unlink, av1batch.move_to_backup
        busy = lambda p: PermissionError(13, "The process cannot access the file because it is being used", str(p))

        def rename_(path, target):  # the output's rename to its name (a hard link and an unlink off Windows)
            if rename and str(path).endswith(av1batch.TMP_SUFFIX):
                raise busy(path)
            return real_rename(path, target)

        def unlink_(p, *a, **kw):  # (Path.unlink: Python 3.8's does not call os.unlink)
            if unlink and str(p).endswith(av1batch.TMP_SUFFIX):
                raise busy(p)
            return real_unlink(p, *a, **kw)

        def move(src, dst, *pending):
            if restore and Path(dst) == self.src:
                raise busy(dst)
            return real_move(src, dst, *pending)
        return mock.patch.object(av1batch, "rename_no_replace", rename_), mock.patch.object(Path, "unlink", unlink_), \
            mock.patch.object(av1batch, "move_to_backup", move)

    def test_output_rename_and_removal_refused_puts_the_original_back(self):
        a, b, c = self.refuse()
        with a, b, c:
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse(self.backup.exists())
        self.assertIn("output rename failed", state_rows(self.root)[-1][-1])

    def test_original_that_cannot_go_back_is_recorded_in_the_backup(self):
        """The issue's step 4: the backup folder inside the folder converted, and a later run with --delete-original
        and another backup folder. Its original is recorded, so that run leaves it out."""
        self.backup = self.root / "BK" / "a.mp4"
        a, b, c = self.refuse(restore=True)
        with a, b, c:
            self.assertEqual(self.convert("--backup-dir", self.root / "BK"), av1batch.FAILED_EXIT)
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        rows = ledger(self.root)
        self.assertEqual([r[:2] for r in rows], [["a.mp4", "backup"]])
        self.assertTrue(os.path.samefile(rows[0][2], self.backup))
        self.assertIn(str(self.backup), state_rows(self.root)[-1][-1])
        self.convert("--delete-original", "--retry-failed")
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)

    def test_originals_tsv_that_cannot_be_written_leaves_the_original_in_place(self):
        real_open = os.open

        def open_(path, flags, *a, **kw):  # the row's one write (Originals.record)
            if Path(path).name == av1batch.ORIGINALS and flags & os.O_APPEND:
                raise PermissionError(13, "Access is denied", str(path))
            return real_open(path, flags, *a, **kw)
        with mock.patch.object(os, "open", open_):
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.root / "a.mkv").exists())
        self.assertIn("cannot write", state_rows(self.root)[-1][-1])

    def test_row_that_cannot_be_written_moves_the_original_back(self):
        real = av1batch.Originals.record

        def record(self_, rel, where, *a, **kw):
            if where == "backup":
                raise OSError(28, "No space left on device")
            return real(self_, rel, where, *a, **kw)
        with mock.patch.object(av1batch.Originals, "record", record):
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.root / "a.mkv").exists())
        self.assertEqual(ledger(self.root), [])

    def test_backup_as_before(self):
        self.assertIsNone(self.convert())
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        rows = ledger(self.root)
        self.assertEqual([r[:2] for r in rows], [["a.mp4", "backup"]])
        self.assertEqual(rows[0][2:4], [str(self.backup), str(len(SRC_BYTES))])


class MoveIsSettled(InProcess):
    """#57 review: from the moment an original starts to move into the backup folder until its row in originals.tsv is
    written, an interrupt, or a row that cannot be written (originals.tsv byte-locked by another program), ends with
    the original at its path and no row, or in the backup folder and its row: by where the files are, not by how far
    the move got. What cannot be settled then (originals.tsv cannot be read nor written) is written down and settled by
    the next run before it reads its input; until then the file in the backup folder is no input. Before: an interrupt
    just after the copy across volumes deleted the original (the copy was removed as unfinished), one just after the
    move or before the output rename left the original in the backup folder without a row, and a row written by the
    close of originals.tsv after the original had gone back named a backup that was not there."""

    def interrupt(self, *extra, **kw):
        """Run with the interrupt the patches make (a KeyboardInterrupt, as Ctrl+C), which ends the run."""
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                return self.run_main(self.root, *CONV, *extra, **kw)
        except KeyboardInterrupt:
            return "interrupted"
        finally:
            self.out = out.getvalue()

    def settled(self):
        base = self.root.parent  # (a subtest's folder)
        self.assertEqual(lost(base, {self.src: SRC_BYTES}, [self.root], False), [], self.out)

    def next_run_settles(self, *extra):
        """A run after it: nothing lost, nothing left to settle, the original in the backup folder and recorded."""
        self.assertIsNone(self.convert(*extra), self.out)
        self.settled()
        self.assertIsNone(moving(self.root))
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertEqual([r[:2] for r in ledger(self.root)][-1:], [["a.mp4", "backup"]])

    def once(self, when):
        fired = []

        def fire(*a):
            if not fired and when(*a):
                fired.append(a)
                return True
            return False
        return fire, fired

    def test_interrupt_after_the_copy_deleted_the_original_keeps_the_copy(self):
        """Blocker 1: across volumes the original is copied, then deleted (set aside, checked, deleted). An interrupt
        just after it was deleted: the copy is the only one left."""
        real_unlink = Path.unlink
        fire, fired = self.once(lambda p: p.name.startswith("a.mp4" + av1batch.QUARANTINE[0]))

        def unlink(p, *a, **kw):
            r = real_unlink(p, *a, **kw)
            if fire(p):
                raise KeyboardInterrupt
            return r
        with no_fast_path(self.src), mock.patch.object(Path, "unlink", unlink):
            self.interrupt()
        self.assertTrue(fired)
        self.settled()
        self.next_run_settles()

    def test_interrupt_just_after_the_move(self):
        """Blocker 2: the original has moved; the interrupt comes before anything else."""
        real = av1batch.move_to_backup
        fire, fired = self.once(lambda a, b: Path(a) == self.src)

        def move(a, b, *pending):
            r = real(a, b, *pending)
            if fire(a, b):
                raise KeyboardInterrupt
            return r
        with mock.patch.object(av1batch, "move_to_backup", move):
            self.interrupt()
        self.assertTrue(fired)
        self.settled()
        self.next_run_settles()

    def test_interrupt_just_before_the_output_rename(self):
        """Blocker 2: the original has moved; the interrupt comes as the temp output takes its name."""
        real = av1batch.rename_no_replace
        fire, fired = self.once(lambda p: str(p).endswith(av1batch.TMP_SUFFIX))

        def rename(p, target):
            if fire(p):
                raise KeyboardInterrupt
            return real(p, target)
        with mock.patch.object(av1batch, "rename_no_replace", rename):
            self.interrupt()
        self.assertTrue(fired)
        self.settled()
        self.next_run_settles()

    def test_interrupt_just_after_the_row(self):
        """Blocker 3: the row is written; the interrupt comes before the run knows it is. The original stays in the
        backup folder, where its row says."""
        real = av1batch.Originals.record
        fire, fired = self.once(lambda rel, where: where == "backup")

        def record(self_, rel, where, *a, **kw):
            r = real(self_, rel, where, *a, **kw)
            if fire(rel, where):
                raise KeyboardInterrupt
            return r
        with mock.patch.object(av1batch.Originals, "record", record):
            self.interrupt()
        self.assertTrue(fired)
        self.settled()
        self.next_run_settles()

    def byte_lock(self, let_go="end", refuse_back=False):
        """originals.tsv byte-locked, as another program can, from just before the original moves (Windows: writes and
        reads of it fail) until let_go: 'end' (release() is called), or 'move back' (as the original goes back).
        refuse_back: the move back fails. Returns (patch, release)."""
        if os.name != "nt":
            self.skipTest("a byte lock that makes writes fail is Windows'")
        import msvcrt
        path = self.root / ".av1batch" / av1batch.ORIGINALS
        held = []

        def release():
            for f in held:
                if not f.closed:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    f.close()
        self.addCleanup(release)
        real = av1batch.move_to_backup

        def move(a, b, *pending):
            if Path(a) == self.src and not held:
                path.touch()
                held.append(open(path, "r+"))
                msvcrt.locking(held[0].fileno(), msvcrt.LK_NBLCK, 1)
            if Path(b) == self.src and refuse_back:
                raise PermissionError(13, "The process cannot access the file because it is being used", str(b))
            r = real(a, b, *pending)
            if Path(b) == self.src and let_go == "move back":
                release()
            return r
        return mock.patch.object(av1batch, "move_to_backup", move), release

    def test_locked_originals_tsv_never_leaves_a_row_without_its_backup(self):
        """Blocker 3: the row cannot be written (the lock is let go at the end of the run, or as the original goes
        back: what was left to write then must not be written after it went back)."""
        for let_go in ("move back", "end"):
            with self.subTest(let_go=let_go):
                self.root = self.tmp / let_go.replace(" ", "_") / "Videos"
                self.src = self.write(self.root / "a.mp4", SRC_BYTES)
                self.backup = self.root.parent / "Videos_orig" / "a.mp4"
                patch, release = self.byte_lock(let_go)
                with patch:
                    code = self.convert()
                release()
                self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
                self.settled()
                self.next_run_settles()

    def test_locked_originals_tsv_and_no_way_back_keeps_the_backup_out_of_the_input(self):
        """Blocker 3: the output rename and the move back fail too, so the original stays in the backup folder (under
        the folder converted) without a row. A next run (by --delete-original and another backup folder) that cannot
        write the row nor move it back either stops before it changes anything (review 2, rule 1); the run after that
        records it."""
        self.backup = self.root / "BK" / "a.mp4"
        patch, release = self.byte_lock(refuse_back=True)
        real_rename, real_open = av1batch.rename_no_replace, os.open

        def rename(p, target):
            if str(p).endswith(av1batch.TMP_SUFFIX):
                raise PermissionError(13, "The process cannot access the file because it is being used", str(p))
            return real_rename(p, target)
        with patch, mock.patch.object(av1batch, "rename_no_replace", rename):
            self.assertEqual(self.convert("--backup-dir", self.root / "BK"), av1batch.FAILED_EXIT, self.out)
        release()
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES)
        self.assertEqual(Path(moving(self.root)["dst"]), self.backup)
        self.settled()

        def open_(path, flags, *a, **kw):  # the row's one write (Originals.record)
            if Path(path).name == av1batch.ORIGINALS and flags & os.O_APPEND:
                raise PermissionError(13, "Access is denied", str(path))
            return real_open(path, flags, *a, **kw)
        patch, release = self.byte_lock(refuse_back=True)
        before = videos(self.root)
        with patch, mock.patch.object(os, "open", open_):
            code = self.convert("--delete-original", "--backup-dir", self.root / "other")
        self.assertIn("can be neither recorded", str(code), self.out)
        self.assertEqual(videos(self.root), before)
        self.assertEqual(self.backup.read_bytes(), SRC_BYTES, self.out)
        self.settled()
        self.next_run_settles("--backup-dir", self.root / "BK", "--retry-failed")  # (its first run failed)


OTHER_BYTES = bytes(reversed(SRC_BYTES)) + b"other"  # a second original, of another size


def videos(base):
    """Every file under base but those in a .av1batch folder (logs, records), path -> bytes."""
    out = {}
    for d, dirs, names in os.walk(base):
        dirs[:] = [n for n in dirs if n != ".av1batch"]
        out.update((Path(d) / n, (Path(d) / n).read_bytes()) for n in names)
    return out


class RecoveryRules(InProcess):
    """#57 review 2, as three rules. 1: settling a move a run left (moving.json) moves files or writes rows, and deletes
    nothing; a state it cannot be sure of is left as it is, and the run stops there. 2: a row of originals.tsv is written
    whole or the run stops; a row cut short or run into the next is never taken as a whole row, and the paths in it stay
    out of the input. 3: a moving.json that is there but cannot be read or does not belong to this folder stops a run
    that changes files (exit 1), before it changes any."""

    def tree(self, name, data=SRC_BYTES):
        """A folder of its own under the test's: name/Videos/a.mp4 (data); its backup folder is name/BK."""
        self.root = self.tmp / name / "Videos"
        self.src = self.write(self.root / "a.mp4", data)
        self.bk = self.tmp / name / "BK"
        return self.root

    def stop_at(self, point, *extra):
        """A run that stops at point as a killed run does: the move it wrote down is left as it is, not settled.
        'before move' (nothing moved yet), 'after move' (the original in the backup folder), 'after output' (and its
        output at its name; no row yet)."""
        real_move, real_record = av1batch.move_to_backup, av1batch.Originals.record

        def move(a, b, *pending):
            if Path(a) == self.src and point == "before move":
                raise KeyboardInterrupt
            r = real_move(a, b, *pending)
            if Path(a) == self.src and point == "after move":
                raise KeyboardInterrupt
            return r

        def record(self_, rel, where, *a, **kw):
            if where == "backup" and point == "after output":
                raise KeyboardInterrupt
            return real_record(self_, rel, where, *a, **kw)

        def settle(*a, **kw):  # the kill: nothing settles it
            raise KeyboardInterrupt
        with mock.patch.object(av1batch, "settle_move", settle), mock.patch.object(av1batch, "move_to_backup", move), \
                mock.patch.object(av1batch.Originals, "record", record), self.assertRaises(KeyboardInterrupt):
            self.convert(*extra)
        self.assertIsNotNone(moving(self.root))

    def stops_and_changes_nothing(self, code, base, before):
        self.assertIsInstance(code, str, self.out)  # sys.exit(message): exit code 1
        self.assertIn("moving.json", code)
        self.assertEqual(videos(base), before)

    # ---- rule 2 ----------------------------------------------------------------------------------------------------

    def test_row_cut_short_then_a_run_that_deletes_keeps_every_backup(self):
        """Two originals, the backup folder in the folder converted. The first row's last byte (its line break) is not
        written. Before: that row was taken as whole, the next row ran into it, and a later --delete-original run took
        the second original's backup for an input, converted it and deleted it."""
        self.tree("t")
        self.write(self.root / "b.mp4", OTHER_BYTES)
        bk = self.root / "BK"
        real_write, cut = os.write, []

        def write(fd, data):
            if not cut and b"\tbackup\t" in data:
                cut.append(data)
                return real_write(fd, data[:-1])
            return real_write(fd, data)
        with mock.patch.object(av1batch.os, "write", write):
            self.convert("--backup-dir", bk)
        self.assertTrue(cut)
        first = self.out
        self.convert("--backup-dir", bk, "--retry-failed")  # the rest, by a run as the user would start it
        self.convert("--delete-original", "--retry-failed")
        found = lost(self.root.parent, {self.root / "a.mp4": SRC_BYTES, self.root / "b.mp4": OTHER_BYTES}, [self.root],
                     True)
        self.assertEqual(found, [], first + self.out)
        for name, data in (("a.mp4", SRC_BYTES), ("b.mp4", OTHER_BYTES)):
            self.assertEqual((bk / name).read_bytes(), data, first + self.out)

    def test_row_cut_short_stops_the_run(self):
        self.tree("t")
        self.write(self.root / "b.mp4", OTHER_BYTES)
        real_write, cut = os.write, []

        def write(fd, data):
            if not cut and b"\tbackup\t" in data:
                cut.append(data)
                return real_write(fd, data[:len(data) // 2])
            return real_write(fd, data)
        with mock.patch.object(av1batch.os, "write", write):
            code = self.convert("--backup-dir", self.bk)
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.assertIn("written in part", self.out)
        self.assertEqual(len(ledger(self.root)) and sum(1 for r in ledger(self.root) if len(r) == 5), 1, self.out)
        self.assertEqual(len(list(self.bk.iterdir())), 1, self.out)  # the second original was not moved
        self.assertEqual(lost(self.root.parent, {self.src: SRC_BYTES, self.root / "b.mp4": OTHER_BYTES}, [self.root],
                              False), [], self.out)

    # ---- rule 3 ----------------------------------------------------------------------------------------------------

    def test_moving_record_that_cannot_be_read_stops_a_run_that_deletes(self):
        """The original in the backup folder (in the folder converted) and its output in place, its row not written,
        the move written down; then the record cannot be read, or the folder moved. Before: the run went on without it
        and --delete-original converted the backup and deleted it."""
        faults = ["cut", "not json", "moved"] + (["locked"] if os.name == "nt" else [])
        for fault in faults:
            with self.subTest(fault=fault):
                self.tree(fault.replace(" ", "_"))
                bk = self.root / "BK"
                self.stop_at("after output", "--backup-dir", bk)
                record = self.root / ".av1batch" / "moving.json"
                if fault == "cut":
                    record.write_bytes(record.read_bytes()[:32])
                elif fault == "not json":
                    record.write_bytes(b"\xff\xfe not a record")
                elif fault == "moved":  # the folder that holds it all, renamed
                    moved = self.root.parent.with_name(self.root.parent.name + "-moved")
                    self.root.parent.rename(moved)
                    self.root, bk = moved / "Videos", moved / "Videos" / "BK"
                else:
                    import msvcrt
                    f = open(record, "r+b")
                    self.addCleanup(f.close)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                base = self.root.parent
                before = videos(base)
                code = self.convert("--delete-original", "--retry-failed")
                self.stops_and_changes_nothing(code, base, before)
                self.assertEqual((bk / "a.mp4").read_bytes(), SRC_BYTES)
                if fault == "locked":  # let go: the next run settles it, and the backup stays
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    f.close()
                    self.assertIsNone(self.convert("--delete-original", "--retry-failed"), self.out)
                    self.assertEqual((bk / "a.mp4").read_bytes(), SRC_BYTES, self.out)
                    self.assertIsNone(moving(self.root))
                    self.assertEqual([r[:2] for r in ledger(self.root)], [["a.mp4", "backup"]])

    def test_moving_record_read_as_written_is_settled_and_the_backup_stays(self):
        self.tree("t")
        bk = self.root / "BK"
        self.stop_at("after output", "--backup-dir", bk)
        self.assertIsNone(self.convert("--delete-original", "--retry-failed"), self.out)
        self.assertEqual((bk / "a.mp4").read_bytes(), SRC_BYTES, self.out)
        self.assertIsNone(moving(self.root))
        self.assertEqual([r[:2] for r in ledger(self.root)], [["a.mp4", "backup"]])

    # ---- rule 1 ----------------------------------------------------------------------------------------------------

    def test_backup_path_that_is_the_original_by_a_junction_deletes_nothing(self):
        """Killed before the move; the backup folder, outside the folder converted, then made a junction to that
        folder: the backup path names the original itself. Before: settling deleted it as the move's second name."""
        self.tree("t")
        self.stop_at("before move", "--backup-dir", self.bk)
        self.assertFalse(self.bk.exists())
        junction(self.bk, self.root)
        self.addCleanup(remove_junction, self.bk)  # the link only, before the folders are removed
        self.assertTrue(os.path.samefile(self.bk / "a.mp4", self.src))
        before = videos(self.tmp / "t" / "Videos")
        code = self.convert("--backup-dir", self.bk)
        self.stops_and_changes_nothing(code, self.tmp / "t" / "Videos", before)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)

    def test_backup_path_that_is_the_original_by_the_share_deletes_nothing(self):
        if not share_reaches(self.tmp):
            self.skipTest(f"this PC's administrative share (\\\\localhost\\X$, Windows) does not reach {self.tmp}")
        self.tree("t")
        self.stop_at("before move", "--backup-dir", self.bk)
        record = self.root / ".av1batch" / "moving.json"
        m = json.loads(record.read_text(encoding="utf-8"))
        m["dst"] = str(share_of(self.src, "plain"))  # the record edited: the original by another path
        record.write_text(json.dumps(m), encoding="utf-8")
        before = videos(self.tmp)
        code = self.convert("--backup-dir", self.bk)
        self.stops_and_changes_nothing(code, self.tmp, before)

    def test_moving_record_of_another_folder_changes_nothing(self):
        """A's run killed just after the move, or just after its output took its name; A's moving.json copied into
        B's .av1batch. Before: B's run moved A's backup back to A's folder, or wrote a row naming it in B's record."""
        for point in ("after move", "after output"):
            with self.subTest(point=point):
                a = self.tree(f"A-{point.replace(' ', '_')}")
                self.stop_at(point, "--backup-dir", self.bk)
                b = self.tree(f"B-{point.replace(' ', '_')}", OTHER_BYTES)
                (b / ".av1batch").mkdir()
                shutil.copyfile(a / ".av1batch" / "moving.json", b / ".av1batch" / "moving.json")
                before = videos(self.tmp)
                code = self.convert("--backup-dir", self.bk)
                self.stops_and_changes_nothing(code, self.tmp, before)
                self.assertEqual(ledger(b), [])

    def test_backup_path_holding_another_file_is_not_recorded(self):
        """Killed just after the output took its name; the file at the backup path then replaced by another one (of
        another size). Before: it was recorded as the original's backup."""
        self.tree("t")
        self.stop_at("after output", "--backup-dir", self.bk)
        (self.bk / "a.mp4").write_bytes(OTHER_BYTES)
        before = videos(self.tmp)
        code = self.convert("--backup-dir", self.bk)
        self.stops_and_changes_nothing(code, self.tmp, before)
        self.assertEqual(ledger(self.root), [])


# ---- two processes -----------------------------------------------------------------------------------------------

def start(argv, role, markers, log, pause="", fate="run"):
    env = {k: v for k, v in os.environ.items() if k != av1batch.DETACHED_ENV}
    env.update(PYTHONPATH=os.pathsep.join(filter(None, [str(SITE), env.get("PYTHONPATH")])),
               AV1FAKE_DIR=str(markers), AV1FAKE_ROLE=role, AV1FAKE_PAUSE=pause, AV1FAKE_FATE=fate,
               AV1BATCH_FFDIR=str(markers / "no ffmpeg here"), PYTHONIOENCODING="utf-8")
    with open(log, "wb") as f:
        # --delete-original is turned off in this version: a copy of the script with it on, unless another is given
        script = delete_on_script() if "--delete-original" in argv and SCRIPT == SCRIPTS / "av1batch.py" else SCRIPT
        return subprocess.Popen([sys.executable, str(script), *map(str, argv)], stdout=f, stderr=subprocess.STDOUT,
                                env=env)


def wait_for(test, secs=60):
    end = time.monotonic() + secs
    while not test() and time.monotonic() < end:
        time.sleep(0.02)
    return test()


def end(p, secs=120):
    try:
        return p.wait(timeout=secs)
    except subprocess.TimeoutExpired:
        p.kill()
        return p.wait()


def overlap(base, a_argv, b_argv, pause, fate):
    """Run A (a_argv) until it waits at pause, then B (b_argv) until it ends or holds its output open (fate hold),
    then let A go on and end, then B. Returns (A's exit code, A's output, B's exit code, B's output, whether A
    waited)."""
    markers = base / "markers"
    markers.mkdir(parents=True)
    a = start(a_argv, "A", markers, base / "A.out", pause=pause)
    wait_for(lambda: (markers / "A-paused").exists() or a.poll() is not None)
    waited = (markers / "A-paused").exists()
    b = start(b_argv, "B", markers, base / "B.out", fate=fate)
    wait_for(lambda: b.poll() is not None or (markers / "B-holding").exists())
    (markers / "A-go").touch()
    a_code = end(a)
    (markers / "B-release").touch()
    b_code = end(b)
    read = lambda n: (base / n).read_text(encoding="utf-8", errors="replace")
    return a_code, read("A.out"), b_code, read("B.out"), waited


def files(base):
    """Every file under base but the markers and the runs' output, path -> bytes."""
    out = {}
    for d, dirs, names in os.walk(base):
        dirs[:] = [n for n in dirs if n != "markers"]
        for n in names:
            p = Path(d) / n
            if p.parent != base:
                out[p] = p.read_bytes()
    return out


def moving(root):
    """The move a run of root wrote down and left to settle (.av1batch/moving.json), or None."""
    p = root / ".av1batch" / "moving.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def lost(base, originals, roots, delete):
    """What the runs did that loses an original, or leaves originals.tsv and the files apart. Each of originals (path ->
    bytes) is kept at its path, or where a row of originals.tsv of one of roots names it, or (delete) deleted with its
    output (FAKE_OUTPUT, or the stand-in's of test_file_loss) at its .mkv name. Both ways: a copy of an original away
    from its path that no row names (unless the move a run left to settle names it: the next run settles it before
    anything else), and a last row of a file that names a backup or archive where its original is not. A list of
    findings, empty when none."""
    now = files(base)
    rows = [r for root in roots for r in ledger(root)]
    pending = [m["dst"] for m in map(moving, roots) if m]
    named = lambda p, paths: any(os.path.exists(q) and os.path.samefile(q, p) for q in paths)
    findings = []
    for src, data in originals.items():
        at = [p for p, b in now.items() if b == data and p != src]
        for p in at:
            if not named(p, [r[2] for r in rows if len(r) > 2 and r[1] in ("backup", "archive", "source")]
                         + pending):
                findings.append(f"original of {src.name} at {p}, which no row of originals.tsv names")
        if now.get(src) != data and not at:
            out = now.get(src.with_suffix(".mkv"))
            if not delete or out not in (FAKE_OUTPUT, b"\0" * 100_000):
                findings.append(f"original of {src.name} deleted; output: "
                                f"{'none' if out is None else f'{len(out)} bytes'}")
    for root in roots:
        last = {}
        for r in ledger(root):
            if len(r) > 2:
                last[r[0]] = r
        for rel, r in last.items():
            data = originals.get(root / rel)
            if r[1] in ("backup", "archive") and data is not None and (not os.path.exists(r[2])
                                                                       or Path(r[2]).read_bytes() != data):
                findings.append(f"row of {rel} names {r[2]} ({r[1]}), where its original is not")
    return findings


class TwoPathsProcess(Tmp):
    """The issue's two losses, as two runs of the script: A by the drive path, B by the share."""

    def setUp(self):
        super().setUp()
        if not share_reaches(self.tmp):
            self.skipTest(f"this PC's administrative share (\\\\localhost\\X$, Windows) does not reach {self.tmp}")
        self.root = self.tmp / "Videos"
        self.src = self.write(self.root / "a.mp4", SRC_BYTES)

    def pair(self, extra, pause, fate, b_root=None):
        a = (self.root, *CONV, *extra)
        b = (share_of(b_root or self.root, "plain"), *CONV, *extra)
        return overlap(self.tmp / "run", a, b, pause, fate)

    def test_path_1_empty_output_does_not_delete_the_original(self):
        """B starts during A's strict check, writes its own output under A's temp output's name, and is killed with
        that file empty. Before: A took the empty file for its output, deleted the original, exit code 0."""
        a_code, a_out, b_code, b_out, waited = self.pair(("--delete-original",), "strict", "kill")
        self.assertTrue(waited, a_out)
        self.assertEqual(lost(self.tmp, {self.src: SRC_BYTES}, [self.root], True), [], a_out + b_out)
        self.assertEqual(b_code, 1, b_out)
        self.assertIn("Another av1batch run is already working on", b_out)
        self.assertEqual((a_code, (self.root / "a.mkv").read_bytes()), (0, FAKE_OUTPUT), a_out)

    def test_path_2_original_in_the_backup_is_recorded(self):
        """B starts just before A moves the original to the backup folder, and holds an output under A's temp output's
        name open. Before: A's output rename failed, then its removal (WinError 32), and A stopped with the original
        in the backup folder and no row in originals.tsv."""
        a_code, a_out, b_code, b_out, waited = self.pair((), "move", "hold")
        self.assertTrue(waited, a_out)
        self.assertEqual(lost(self.tmp, {self.src: SRC_BYTES}, [self.root], False), [], a_out + b_out)
        self.assertEqual(b_code, 1, b_out)
        self.assertEqual(a_code, 0, a_out)
        self.assertEqual([r[:2] for r in ledger(self.root)], [["a.mp4", "backup"]])

    def test_run_on_a_folder_below_leaves_the_temp_output_alone(self):
        """B works on a folder below A's (by the share): another folder, so it starts; at its start it leaves A's
        temp output alone, and A converts as if B had not run. B converts nothing (--skip-codec h264)."""
        self.src.unlink()
        self.src = self.write(self.root / "sub" / "a.mp4", SRC_BYTES)
        a = (self.root, *CONV, "--delete-original")
        b = (share_of(self.root / "sub", "plain"), *CONV, "--skip-codec", "h264")
        a_code, a_out, b_code, b_out, waited = overlap(self.tmp / "run", a, b, "strict", "run")
        self.assertTrue(waited, a_out)
        self.assertEqual(b_code, 0, b_out)
        self.assertEqual(a_code, 0, a_out + b_out)
        self.assertEqual((self.root / "sub" / "a.mkv").read_bytes(), FAKE_OUTPUT)
        self.assertFalse(self.src.exists())


if __name__ == "__main__":
    unittest.main()
