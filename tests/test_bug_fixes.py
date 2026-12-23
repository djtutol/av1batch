"""Regression tests for bug issues #9 (exit code when a file fails), #10 (detached runs with spaces in the
path), #17 (VR taken from a 'vr' anywhere in the path), #27 (small files left out without a word), #28 (4:2:2
and 4:4:4 sources failing on NVENC), #31 (a source with read errors replaced by a shorter output), #34 (damage the
GPU decoder passes over without an error line) and #37 (damage the CPU decoder passes over without one unless given
-err_detect explode), on synthetic files in a temp folder.

ffmpeg/ffprobe are replaced by stubs, except in the one detached run that starts a real background process and the
classes that need real ffmpeg (skipped without it).
Run from the repository root:  python -m unittest discover -s tests -v
"""
import _thread, errno, hashlib, io, json, os, re, shutil, subprocess, sys, threading, time, unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import REPO, SCRIPTS, SRC_BYTES, Tmp, delete_on_script, fake_probe, state_rows  # noqa: E402
from test_release_usability import Run, ledger, status  # noqa: E402
import av1batch  # noqa: E402

REAL_RUN_FFMPEG = av1batch.run_ffmpeg  # the tests patch it; some stand-ins run the real one on a child process

FFMPEG = shutil.which("ffmpeg", path=os.environ.get("AV1BATCH_FFDIR"))

CONV = ("--encoder", "svt", "--no-estimate", "--min-free-gb", "0")


def fail_on(name):
    """A stand-in ffmpeg that fails for the file called name and converts every other one."""
    def ffmpeg(cmd, logfile):
        src = Path(cmd[cmd.index("-i") + 1])
        if src.name == name:
            return 1
        Path(cmd[-1]).write_bytes(b"\0" * 100_000)
        return 0
    return ffmpeg


class ExitCode(Run):
    """#9: a run with a failed file ends with FAILED_EXIT, and the last line counts done, skipped and failed."""

    def setUp(self):
        super().setUp()
        self.write(self.root / "good.mp4", SRC_BYTES)
        self.write(self.root / "bad.mp4", SRC_BYTES + b"b")

    def last_line(self):
        return self.log().strip().splitlines()[-1]

    def test_failed_file_gives_nonzero_exit_code(self):
        code = self.main(self.root, *CONV, ffmpeg=fail_on("bad.mp4"))
        self.assertEqual(code, av1batch.FAILED_EXIT)
        self.assertNotIn(av1batch.FAILED_EXIT, (0, 1, 2, 130))  # apart from success, setup, arguments, interrupt
        self.assertIn("Result: 1 converted, 0 skipped, 1 failed; exit code 3", self.last_line())
        self.assertEqual(sorted(r[1] for r in state_rows(self.root)), ["done", "fail"])

    def test_all_converted_exits_zero(self):
        self.assertIsNone(self.main(self.root, *CONV))  # main() returns: exit code 0
        self.assertIn("Result: 2 converted, 0 skipped, 0 failed; exit code 0", self.last_line())

    def test_skips_are_counted_and_do_not_fail(self):
        self.write(self.root / "good.mkv", b"taken")  # good.mp4's output name is taken: skip_conflict
        self.assertIsNone(self.main(self.root, *CONV))
        # good.mkv itself is a video file of 1,000,000 bytes or less: left out, and said so (#27)
        self.assertIn("Result: 1 converted, 1 skipped, 0 failed (1 file of 1,000,000 bytes or less left out); "
                      "exit code 0", self.last_line())

    def test_earlier_failure_is_reported_but_not_retried(self):
        self.assertEqual(self.main(self.root, *CONV, ffmpeg=fail_on("bad.mp4")), av1batch.FAILED_EXIT)
        self.write(self.root / "new.mp4", SRC_BYTES + b"n")
        self.assertIsNone(self.main(self.root, *CONV))
        self.assertIn("Result: 1 converted, 0 skipped, 0 failed (1 failed in earlier runs, not retried: "
                      "add --retry-failed); exit code 0", self.last_line())
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"))
        self.assertIn("Result: 1 converted, 0 skipped, 0 failed; exit code 0", self.last_line())

    def test_files_left_by_limit_are_counted_as_not_started(self):
        self.assertIsNone(self.main(self.root, *CONV, "--limit", "1"))
        self.assertIn("Result: 1 converted, 0 skipped, 0 failed, 1 not started; exit code 0", self.last_line())


def interrupted_ffmpeg(cmd, logfile):
    """A stand-in ffmpeg that leaves partial output, then gets Ctrl+C."""
    Path(cmd[-1]).write_bytes(b"partial")
    raise KeyboardInterrupt


class Interrupt(Run):
    """#20 review finding 2: Ctrl+C ends with 130 and removes the partial output, on Windows too."""

    def test_run_ffmpeg_stops_a_real_child_and_passes_the_interrupt_on(self):
        # a child that keeps writing progress, as ffmpeg does; Ctrl+C reaches only this process. Before the fix,
        # Windows raised ValueError (Unsupported signal 2) here instead of KeyboardInterrupt, and the run ended with 1
        script = "import sys, time\nfor i in range(600):\n    sys.stderr.write('frame=%d\\r' % i); sys.stderr.flush(); time.sleep(0.1)\n"
        started = []
        real_popen = subprocess.Popen

        def popen(*a, **kw):
            started.append(real_popen(*a, **kw))
            return started[-1]
        timer = threading.Timer(1.0, _thread.interrupt_main)
        with mock.patch.object(av1batch.subprocess, "Popen", popen), redirect_stdout(io.StringIO()):
            timer.start()
            try:
                with self.assertRaises(KeyboardInterrupt):
                    av1batch.run_ffmpeg([sys.executable, "-c", script], self.tmp / "ffmpeg.log")
            finally:
                timer.cancel()
        self.assertIsNotNone(started[0].poll())  # the child has ended, so its output can be removed

    def test_folder_run_ends_with_130_and_removes_partial_output(self):
        src = self.write(self.root / "clip.mp4", SRC_BYTES)
        self.assertEqual(self.main(self.root, *CONV, ffmpeg=interrupted_ffmpeg), 130)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertEqual(list(self.root.rglob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertFalse((self.root / "clip.mkv").exists())

    def test_folder_run_interrupted_in_the_output_check(self):
        src = self.write(self.root / "clip.mp4", SRC_BYTES)
        with mock.patch.object(av1batch, "check_output", side_effect=KeyboardInterrupt):
            self.assertEqual(self.main(self.root, *CONV), 130)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertEqual(list(self.root.rglob("*" + av1batch.TMP_SUFFIX)), [])

    def test_try_ends_with_130_and_leaves_no_reserved_file(self):
        src = self.write(self.root / "clip.mp4", SRC_BYTES)
        out_dir = self.root / av1batch.TRIAL_DIR
        self.assertEqual(self.main("--try", src, ffmpeg=interrupted_ffmpeg), 130)
        self.assertEqual(sorted(p.name for p in out_dir.iterdir() if p.suffix == ".mkv"), [])
        with mock.patch.object(av1batch, "check_output", side_effect=KeyboardInterrupt):
            self.assertEqual(self.main("--try", src), 130)
        self.assertEqual(sorted(p.name for p in out_dir.iterdir() if p.suffix == ".mkv"), [])
        self.assertEqual(src.read_bytes(), SRC_BYTES)

    def try_interrupted(self, src, covers):
        try:
            return self.main("--try", src, covers=covers)
        except KeyboardInterrupt:  # (unittest would stop every test here)
            self.fail("--try let Ctrl+C in the cover extraction through")

    def test_try_interrupted_in_the_cover_extraction_leaves_no_file(self):
        """#21: Ctrl+C while --try extracted a cover left the reserved output and temp output, both empty (and the
        empty log), and a re-run wrote '<name>.av1 (2).mkv'."""
        src = self.write(self.root / "clip.mp4", SRC_BYTES)
        out_dir = self.root / av1batch.TRIAL_DIR
        folders = []

        def covers(src, info, work):
            folders.append(work)
            return interrupted_covers(src, info, work)
        self.assertEqual(self.try_interrupted(src, covers), 130)
        self.assertEqual(list(out_dir.iterdir()), [])
        self.assertFalse(folders[0].exists())  # the cover begun went with its temp folder
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertEqual(self.main("--try", src), 0)  # the re-run gets the first name
        self.assertEqual(sorted(p.name for p in out_dir.iterdir()), ["clip.av1.mkv", "clip.av1.mkv.log"])

    def test_try_interrupted_in_the_cover_extraction_leaves_files_of_those_names_alone(self):
        src = self.write(self.root / "clip.mp4", SRC_BYTES)
        out_dir = self.root / av1batch.TRIAL_DIR
        names = ("clip.av1.mkv", "clip.av1.av1tmp.mkv", "clip.av1.mkv.log")  # the user's files, not this run's
        for name in names:
            self.write(out_dir / name, name.encode())
        self.assertEqual(self.try_interrupted(src, interrupted_covers), 130)
        self.assertEqual({p.name: p.read_bytes() for p in out_dir.iterdir()}, {n: n.encode() for n in names})

    def test_folder_run_interrupted_in_the_cover_extraction_leaves_no_output(self):
        """#21, the same moment in a folder run: no output name is reserved there and the temp output is not begun,
        so the original stays alone in its folder (Ctrl+C ends the run as at the probe or the sample estimate)."""
        src = self.write(self.root / "clip.mp4", SRC_BYTES)
        with self.assertRaises(KeyboardInterrupt):
            self.main(self.root, *CONV, covers=interrupted_covers)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".av1batch", "clip.mp4"])
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertIsNone(self.main(self.root, *CONV))  # a re-run converts it
        self.assertTrue((self.root / "clip.mkv").is_file())


def interrupted_covers(src, info, work):
    """A stand-in extract_covers that has begun writing a cover, then gets Ctrl+C."""
    (work / "cover0.jpg").write_bytes(b"partial")
    raise KeyboardInterrupt


def hold(lock):
    """Take a run's lock on this open lock file, as a run in progress holds it."""
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


class FakeChild:
    """subprocess.Popen stand-in for the background run: keeps the command and runs nothing. polls gives what each
    poll() returns (the last one repeats; None: still running); at poll number ready_at it creates the ready file
    that a real run creates once it holds the root's lock. Its output lines get the token's tag, as a real run's do
    (#22); output may also be a function of the token that gives the bytes as they are."""

    def __init__(self, polls=(None,), output=b"", ready_at=None, ready_pid=5555):
        self.polls, self.output, self.ready_at, self.ready_pid, self.calls, self.n = list(polls), output, ready_at, \
            ready_pid, [], 0
        self.awake = []  # macOS: the caffeinate that --detach starts beside the run, kept apart from calls

    def __call__(self, cmd, **kw):
        if cmd[0] == "caffeinate":
            self.awake.append(cmd)
            return mock.Mock()
        self.calls.append((cmd, kw))
        token = kw["env"][av1batch.DETACHED_ENV]  # the run builds its ready file from the token, in its root
        output = self.output(token) if callable(self.output) else \
            b"".join(f"[{token}] ".encode() + line for line in self.output.splitlines(keepends=True))
        out = kw.get("stdout")
        if isinstance(out, int):
            os.write(out, output)
        elif out not in (None, subprocess.DEVNULL):
            out.write(output)
        self.pid, self.ready = 4321, av1batch.ready_path(Path(cmd[2]).resolve() / ".av1batch", token)
        return self

    def poll(self):
        if self.n == self.ready_at:
            self.ready.write_text(f"{self.ready_pid}\n", encoding="utf-8")
        rc = self.polls[min(self.n, len(self.polls) - 1)]
        self.n += 1
        return rc


class Detach(Run):
    """#10: --detach starts the run again in the background itself, with the folder as one argument.
    #20 review finding 1: it reports success only once the run holds the lock, never on a timer."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "My Videos"
        self.root.mkdir()

    def detach(self, *argv, child=None, start_secs=60, env_value=None):
        child = child or FakeChild(ready_at=0)
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]), \
                mock.patch.object(av1batch.subprocess, "Popen", child), \
                mock.patch.multiple(av1batch, DETACH_START_SECS=start_secs, DETACH_POLL_SECS=0), \
                mock.patch.dict(os.environ), redirect_stdout(out):
            os.environ.pop(av1batch.DETACHED_ENV, None)
            if env_value is not None:
                os.environ[av1batch.DETACHED_ENV] = env_value
            try:
                code = av1batch.main()
            except SystemExit as e:
                code = e.code
        self.out = out.getvalue()
        return code, child

    def test_path_with_spaces_is_one_argument(self):
        code, child = self.detach(self.root, "--delete-original", "--detach")
        self.assertEqual(code, 0)
        cmd, kw = child.calls[0]
        self.assertEqual(cmd[1], str(SCRIPTS / "av1batch.py"))
        self.assertEqual(cmd[2:], [str(self.root), "--delete-original", "--detach"])  # never split, never quoted
        self.assertNotIn("shell", kw)
        token = kw["env"][av1batch.DETACHED_ENV]
        self.assertRegex(token, r"^[0-9a-f]{12}$")  # a token, never a path
        self.assertFalse(av1batch.ready_path(self.root / ".av1batch", token).exists())  # read and removed
        self.assertIs(kw["stdin"], subprocess.DEVNULL)
        if os.name == "nt":
            for flag in (subprocess.CREATE_NEW_PROCESS_GROUP, subprocess.CREATE_NO_WINDOW):
                self.assertTrue(kw["creationflags"] & flag)
        else:
            self.assertTrue(kw["start_new_session"])
        self.assertIn("Started in the background: PID 5555", self.out)  # the run's own PID, from the ready file
        self.assertIn(str(self.root / ".av1batch" / "av1batch.log"), self.out)
        self.assertIn(str(self.root / ".av1batch" / "run.out"), self.out)

    def test_run_that_ends_at_once_reports_its_code_and_output(self):
        code, _ = self.detach(self.root, "--detach",
                              child=FakeChild([1], f"Another av1batch run is already working on {self.root}.\n".encode()))
        self.assertEqual(code, 1)
        self.assertIn("ended before it started converting, exit code 1", self.out)
        self.assertIn("Another av1batch run is already working", self.out)

    def test_run_that_fails_after_a_while_is_not_reported_as_started(self):
        # the review's case: the run lives on past any fixed wait (an encoder test), then finds the lock taken
        child = FakeChild([None] * 40 + [1], "Another av1batch run is already working on it.\n".encode())
        code, _ = self.detach(self.root, "--detach", child=child)
        self.assertEqual(code, 1)
        self.assertNotIn("Started", self.out)
        self.assertIn("Another av1batch run is already working", self.out)

    def test_output_of_an_earlier_run_is_not_shown_as_this_one(self):
        out = self.root / ".av1batch" / "run.out"
        out.parent.mkdir()
        out.write_bytes(b"\n=== 2026-01-01 00:00:00 --detach 0123456789ab: python av1batch.py x --detach\n"
                        b"Another av1batch run is already working on x.\n")
        code, _ = self.detach(self.root, "--detach", child=FakeChild([1], b"No usable AV1 encoder.\n"))
        self.assertEqual(code, 1)
        self.assertIn("No usable AV1 encoder", self.out)
        self.assertNotIn("Another av1batch run", self.out)

    def test_lines_of_another_run_after_this_header_are_not_shown(self):
        """#22: a second run on the root appended its header and lines (its PID, its Result line with exit code 0)
        between this run's header and this run's own failure, and the failure screen showed them as this run's."""
        def overlapping(token):
            other = "ba9876543210"
            return (f"\n=== 2026-12-13 10:00:00 --detach {other}: python av1batch.py x --encoder svt --detach\n"
                    f"[{other}] === run start (pid 7777): x --encoder svt --detach\n"
                    f"[{other}]     \r    frame=   12 fps=3\n"  # its progress line, written whole (#40)
                    f"[{token}] Cannot run ffmpeg. Fix: install it.\n"
                    f"[{other}] Result: 0 converted, 0 skipped, 0 failed; exit code 0\n").encode()
        code, _ = self.detach(self.root, "--detach", child=FakeChild([1], overlapping))
        self.assertEqual(code, 1)
        shown = self.out.split("Its output")[1]
        self.assertIn("    Cannot run ffmpeg. Fix: install it.\n", shown)
        for other in ("7777", "Result:", "exit code 0", "frame="):
            self.assertNotIn(other, shown)
        text = (self.root / ".av1batch" / "run.out").read_text(encoding="utf-8")  # both runs' lines stay
        self.assertIn("Cannot run ffmpeg", text)
        self.assertIn("Result: 0 converted, 0 skipped, 0 failed; exit code 0", text)

    def test_tag_inside_another_runs_line_is_not_this_runs(self):
        """#40: another run's line held this run's tag in its text (a --backup-dir path with it); it was shown on this
        run's failure screen. Only a line that starts with the tag is this run's."""
        def overlapping(token):
            other = "ba9876543210"
            return (f"\n=== 2026-12-13 10:00:00 --detach {other}: python av1batch.py x --detach\n"
                    f"[{other}]     backup_dir=D:\\B [{token}] Result fake\n"
                    f"[{token}] Cannot run ffmpeg. Fix: install it.\n"
                    f"[{other}] Result: 0 converted, 0 skipped, 0 failed; exit code 0\n").encode()
        code, _ = self.detach(self.root, "--detach", child=FakeChild([1], overlapping))
        self.assertEqual(code, 1)
        shown = self.out.split("Its output")[1]
        self.assertIn("    Cannot run ffmpeg. Fix: install it.\n", shown)
        for other in ("Result fake", "Result:", "backup_dir"):
            self.assertNotIn(other, shown)

    def test_a_line_flushed_in_pieces_goes_out_whole(self):
        """#40: a run flushed part of a line ('one'), another run then wrote a whole line, and the first run ended its
        line ('two'): run.out had 'one[other] Result: 0' as this run's line, and 'two' was lost. A line now goes out
        whole once it ends; one not ended when the run exits goes out with a line end."""
        out = self.root / ".av1batch" / "run.out"
        out.parent.mkdir()
        header = "=== 2026-12-13 10:00:00 --detach 0123456789ab: "
        out.write_text(header + "python av1batch.py x --detach\n", encoding="utf-8")
        with open(out, "a", encoding="utf-8", newline="") as stream:
            a, b = av1batch.Tagged(stream, "0123456789ab"), av1batch.Tagged(stream, "ba9876543210")
            a.write("one")
            a.flush()
            b.write("Result: 0 converted, 0 skipped, 0 failed; exit code 0\n")
            a.write("two\n")
            a.write("\r    frame=   12 fps=3")  # a progress line the run never ended
            a.end_line()
            b.end_line()  # nothing left: writes nothing
        self.assertEqual(out.read_bytes().decode("utf-8").split("\n")[1:],  # LF only: "\r" stays in its line
                         ["[ba9876543210] Result: 0 converted, 0 skipped, 0 failed; exit code 0",
                          "[0123456789ab] onetwo", "[0123456789ab] \r    frame=   12 fps=3", ""])
        self.assertEqual(av1batch.detach_output(out, header, "0123456789ab"), ["onetwo"])

    def test_progress_updates_do_not_pile_up(self):
        """#42 6: every progress update of an encode stayed in the line until it ended (17,280 a day at one per 5 s). A
        progress update written right after another now replaces it; other text in the line stays."""
        stream = io.StringIO()
        t = av1batch.Tagged(stream, "0123456789ab")
        for i in range(17_280):
            print("\r    " + f"frame={i:6d} fps=30".ljust(110), end="", file=t, flush=True)
            if i == 5:
                t.write("note")  # not a progress update: kept, and the next update does not replace it
            self.assertLess(len(t.buf), 300)
        print(file=t)
        line = stream.getvalue()
        self.assertEqual(line.split("\r"), ["[0123456789ab] ", "    frame=     5 fps=30".ljust(114) + "note",
                                            "    frame= 17279 fps=30".ljust(114) + "\n"])

    def test_background_run_tags_its_own_lines(self):
        token = "0123456789ab"
        with mock.patch.dict(os.environ, {av1batch.DETACHED_ENV: token}):
            self.assertIsNone(self.main(self.root, *CONV, "--detach"))
        lines = self.out.splitlines()
        self.assertTrue(lines)
        self.assertEqual([l for l in lines if not l.startswith(f"[{token}] ")], [])
        self.assertIn(f"=== run start (pid {os.getpid()})", self.log())  # the log is as before, untagged
        self.assertNotIn(f"[{token}]", self.log())

    def test_no_confirmation_within_the_limit_is_not_success(self):
        code, _ = self.detach(self.root, "--detach", child=FakeChild([None]), start_secs=0)
        self.assertEqual(code, 1)
        self.assertIn("Could not confirm that the background run started", self.out)

    def test_run_that_started_and_finished_returns_its_own_code(self):
        code, _ = self.detach(self.root, "--detach", child=FakeChild([3], ready_at=0))
        self.assertEqual(code, 3)
        self.assertIn("started and has already finished, exit code 3", self.out)

    def test_two_runs_writing_run_out_at_once_keep_every_line(self):
        """#20 review finding 5: a second --detach on a busy root appended its header and its 'Another run' line,
        and the first run, writing on, wrote over them (Windows: an inherited handle writes at its own position)."""
        out = self.root / ".av1batch" / "run.out"
        out.parent.mkdir()
        writer = "import sys, time\nfor i in range(50):\n    print(sys.argv[1], i, flush=True); time.sleep(0.01)\n"
        children = []
        for name in ("first", "second"):
            fd = av1batch.append_fd(out)
            os.write(fd, f"=== header {name}\n".encode())
            children.append(subprocess.Popen([sys.executable, "-c", writer, name], stdout=fd, stderr=subprocess.STDOUT))
            os.close(fd)
        for c in children:
            c.wait()
        lines = out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 102)
        self.assertEqual([l for l in lines if l.startswith("===")], ["=== header first", "=== header second"])
        for name in ("first", "second"):
            self.assertEqual(sorted(int(l.split()[1]) for l in lines if l.startswith(name + " ")), list(range(50)))

    def test_background_run_creates_the_ready_file_only_once_it_holds_the_lock(self):
        token = "0123456789ab"
        ready = av1batch.ready_path(self.root / ".av1batch", token)
        with mock.patch.dict(os.environ, {av1batch.DETACHED_ENV: token}):
            self.assertIsNone(self.main(self.root, *CONV, "--detach"))
        self.assertEqual(ready.read_text(encoding="ascii"), f"{os.getpid()}\n")
        ready.unlink()
        lock = open(av1batch.lock_path(self.root.resolve()), "w")  # another run holds the root
        self.addCleanup(lock.close)
        hold(lock)
        with mock.patch.dict(os.environ, {av1batch.DETACHED_ENV: token}):
            self.assertIn("Another av1batch run", str(self.main(self.root, *CONV, "--detach")))
        self.assertFalse(ready.exists())

    def test_path_in_the_variable_never_changes_that_file(self):
        """#20 review round 2: the variable set to the path of an existing video (and a .tmp beside it) in a run
        without --detach. Before, the video became the run's PID and was gone; now the variable is ignored."""
        clip = self.write(self.root / "clip.mp4", SRC_BYTES)
        side = self.write(self.root / "clip.mp4.tmp", b"another file")
        with mock.patch.dict(os.environ, {av1batch.DETACHED_ENV: str(clip)}):
            self.assertIsNone(self.main(self.root, *CONV))
        backup = self.root.with_name("My Videos_orig") / "clip.mp4"
        self.assertEqual(backup.read_bytes(), SRC_BYTES)  # converted, and the original backed up whole
        self.assertEqual(side.read_bytes(), b"another file")
        self.assertEqual(list((self.root / ".av1batch").glob("detach-*")), [])

    def test_token_without_detach_writes_nothing(self):
        token = "0123456789ab"
        with mock.patch.dict(os.environ, {av1batch.DETACHED_ENV: token}):
            self.assertIsNone(self.main(self.root, *CONV))
        self.assertEqual(list((self.root / ".av1batch").glob("detach-*")), [])

    def test_old_value_1_with_detach_leaves_files_named_1_alone(self):
        """#20 review round 2: the old internal value '1' with --detach touched '1' and '1.tmp' in the working
        folder. Now it is not a token: this run starts its own background run, and those files stay as they are."""
        cwd = self.tmp / "work dir"
        one, one_tmp = self.write(cwd / "1", b"file one"), self.write(cwd / "1.tmp", b"file one tmp")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(cwd)
        code, child = self.detach(self.root, "--detach", env_value="1")
        self.assertEqual(code, 0)
        self.assertEqual(len(child.calls), 1)  # it started a background run of its own, with a fresh token
        self.assertRegex(child.calls[0][1]["env"][av1batch.DETACHED_ENV], r"^[0-9a-f]{12}$")
        self.assertEqual((one.read_bytes(), one_tmp.read_bytes()), (b"file one", b"file one tmp"))

    def test_existing_ready_file_is_neither_written_over_nor_removed(self):
        token = "0123456789ab"
        ready = self.write(av1batch.ready_path(self.root / ".av1batch", token), b"not ours")
        with mock.patch.dict(os.environ, {av1batch.DETACHED_ENV: token}):
            self.assertIsNone(self.main(self.root, *CONV, "--detach"))
        self.assertEqual(ready.read_bytes(), b"not ours")
        self.assertIn("cannot create the --detach start signal", self.log())

    def test_detach_is_only_for_a_folder_conversion(self):
        for extra in (("--dry-run",), ("--find-dups",)):
            with mock.patch("sys.stderr", io.StringIO()):
                code, child = self.detach(self.root, "--detach", *extra)
            self.assertEqual((code, child.calls), (2, []), extra)
        with mock.patch("sys.stderr", io.StringIO()):
            code, child = self.detach(self.tmp / "no such folder", "--detach")
        self.assertEqual((code, child.calls), (2, []))
        self.assertFalse((self.tmp / "no such folder").exists())

    @unittest.skipUnless(FFMPEG, "needs ffmpeg (PATH or AV1BATCH_FFDIR)")
    def test_real_lock_conflict_after_a_slow_start_is_reported(self):
        """The review's reproduction: the root's lock is held, and the background run is slowed past the old 5 s
        wait before it gets to the lock (a sitecustomize that sleeps only in it). --detach must return 1."""
        site = self.tmp / "slow start"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            f"import os, time\nif os.environ.get({av1batch.DETACHED_ENV!r}):\n    time.sleep(7)\n", encoding="utf-8")
        lock = open(av1batch.lock_path(self.root.resolve()), "w")
        self.addCleanup(lock.close)
        hold(lock)
        env = {k: v for k, v in os.environ.items() if k != av1batch.DETACHED_ENV}
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(site), env.get("PYTHONPATH")]))
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, str(SCRIPTS / "av1batch.py"), str(self.root), "--detach"],
                           capture_output=True, timeout=300, encoding="utf-8", errors="replace", env=env)
        self.assertGreater(time.monotonic() - t0, 7)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Started", r.stdout)
        self.assertIn("Another av1batch run is already working", r.stdout)

    def test_real_failure_screen_leaves_out_another_runs_lines(self):
        """#22, the review's reproduction with a real background run: it is slowed after its header is written (a
        sitecustomize that sleeps only in it) and finds no ffmpeg; meanwhile another run on the root appends its
        header, its PID and its Result line to run.out. The failure screen shows only this run's lines."""
        site = self.tmp / "slow start"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            f"import os, time\nif os.environ.get({av1batch.DETACHED_ENV!r}):\n    time.sleep(4)\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in (av1batch.DETACHED_ENV, "AV1BATCH_FFDIR")}
        system = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")] if os.name == "nt" else []
        env.update(PYTHONPATH=str(site), AV1BATCH_FFDIR=str(self.tmp / "no ffmpeg here"),
                   PATH=os.pathsep.join([os.path.dirname(sys.executable), *system]))  # no ffmpeg on it either
        out = self.root / ".av1batch" / "run.out"
        p = subprocess.Popen([sys.executable, str(SCRIPTS / "av1batch.py"), str(self.root), "--detach"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        deadline = time.monotonic() + 60
        while not (out.exists() and "--detach " in out.read_text(encoding="utf-8")) and time.monotonic() < deadline:
            time.sleep(0.05)
        fd = av1batch.append_fd(out)  # the other run, after this run's header
        os.write(fd, b"\n=== 2026-12-13 10:00:00 --detach ba9876543210: python av1batch.py x --encoder svt --detach\n"
                     b"[ba9876543210] Started in the background: PID 7777.\n"
                     b"[ba9876543210] Result: 0 converted, 0 skipped, 0 failed; exit code 0\n")
        os.close(fd)
        shown = p.communicate(timeout=120)[0].decode("utf-8", errors="replace")
        self.assertEqual(p.returncode, 1, shown)
        self.assertIn("Cannot run", shown)
        for other in ("7777", "Result:", "exit code 0"):
            self.assertNotIn(other, shown)
        text = out.read_text(encoding="utf-8")  # both runs' lines stay
        self.assertIn("Cannot run", text)
        self.assertIn("Result: 0 converted, 0 skipped, 0 failed; exit code 0", text)

    @unittest.skipUnless(FFMPEG, "needs ffmpeg (PATH or AV1BATCH_FFDIR)")
    def test_real_background_run_gets_the_folder_with_spaces(self):
        """The script started as a user would, in a folder with spaces: the background run gets that folder."""
        self.real_background_run(SCRIPTS / "av1batch.py")

    @unittest.skipUnless(FFMPEG, "needs ffmpeg (PATH or AV1BATCH_FFDIR)")
    def test_real_background_run_through_the_root_launcher(self):
        """#11: `python av1batch.py <root> --detach` in the repository folder, through the launcher left there: the
        background run is the script in skills/av1batch/scripts, and the exit code comes back."""
        self.real_background_run(REPO / "av1batch.py")
        header = next(line for line in (self.root / ".av1batch" / "run.out").read_text(encoding="utf-8").splitlines()
                      if line.startswith("=== "))
        self.assertIn(str(SCRIPTS / "av1batch.py"), header)
        self.assertNotIn(str(REPO / "av1batch.py"), header)

    def real_background_run(self, script):
        clip = self.root / "sub folder" / "a clip.mp4"
        clip.parent.mkdir()
        clip.write_bytes(b"\0" * 1000)  # under the 1 MB floor: nothing to convert, the run ends at once
        r = subprocess.run([sys.executable, str(script), str(self.root), "--detach"],
                           capture_output=True, timeout=120, encoding="utf-8", errors="replace",
                           env={k: v for k, v in os.environ.items() if k != av1batch.DETACHED_ENV})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = self.root / ".av1batch" / "av1batch.log"
        deadline = time.monotonic() + 120
        while not (log.exists() and "Result:" in log.read_text(encoding="utf-8")) and time.monotonic() < deadline:
            time.sleep(0.5)
        text = log.read_text(encoding="utf-8")
        self.assertIn(f"backup_dir={self.root.with_name('My Videos_orig')}", text)
        self.assertIn("0 files to process", text)
        self.assertIn("exit code 0", text)
        self.assertNotIn("unrecognized arguments", (self.root / ".av1batch" / "run.out").read_text(encoding="utf-8"))


WARNING = "WARNING: this run deletes files."


class DeleteWarning(Run):
    """A run that deletes files prints a block first: what it deletes, that it cannot be undone, and the checks to do
    before. It asks nothing and goes on as before."""

    detach = Detach.detach

    def setUp(self):
        super().setUp()
        self.src = self.write(self.root / "a.mp4", SRC_BYTES)
        self.backup = self.tmp / "Videos_orig"

    def block(self):
        lines = self.out.splitlines()
        start = lines.index(next(l for l in lines if l.startswith(WARNING))) - 1
        end = lines.index("=" * 78, start + 1)
        return lines[start:end + 1]

    def test_delete_original_prints_the_block_and_goes_on(self):
        self.assertIsNone(self.main(self.root, *CONV, "--delete-original"))
        block = "\n".join(self.block())
        for text in (f"instead of being moved to {self.backup}", "cannot be brought back",
                     f"VR originals are still moved to {self.backup}",
                     "1. Try one file: --try FILE, and play its output.",
                     f"2. Run without --delete-original: the originals are moved to {self.backup}.",
                     "3. Play several of that run's outputs yourself, to the end.",
                     f"4. Delete {self.backup} by hand once you are sure of them.",
                     "5. Only then use --delete-original.", "This run goes on now, as asked."):
            self.assertIn(text, block)
        self.assertNotIn("--delete-dups", block)
        self.assertLess(self.out.index(WARNING), self.out.index("=== run start"))  # before anything is done
        self.assertNotIn(WARNING, self.log())
        # the run itself is as before: converted, original deleted, nothing backed up
        self.assertEqual(state_rows(self.root)[-1][:2], ["a.mp4", "done"])
        self.assertFalse(self.src.exists())
        self.assertTrue((self.root / "a.mkv").is_file())
        self.assertFalse(self.backup.exists())

    def test_delete_vr_original_and_delete_dups(self):
        self.assertIsNone(self.main(self.root, *CONV, "--delete-original", "--delete-vr-original", "--delete-dups"))
        block = "\n".join(self.block())
        self.assertIn("VR originals are deleted too (--delete-vr-original).", block)
        self.assertIn("--delete-dups: at the start, of each set of videos with the same content, one is kept", block)
        self.assertIn(f"run --find-dups and read {self.root / '.av1batch' / 'duplicates.tsv'}", block)
        self.assertIn("5. Only then use --delete-original.", block)

    def test_delete_dups_alone(self):
        self.assertIsNone(self.main(self.root, *CONV, "--delete-dups"))
        block = "\n".join(self.block())
        self.assertIn("--delete-dups: at the start", block)
        self.assertNotIn("--delete-original", block)
        self.assertEqual(state_rows(self.root)[-1][:2], ["a.mp4", "done"])
        self.assertTrue((self.backup / "a.mp4").is_file())  # originals are backed up as usual

    def test_runs_that_delete_nothing_print_no_block(self):
        for argv in ((), ("--delete-vr-original",), ("--dry-run", "--delete-original", "--delete-dups"),
                     ("--find-dups", "--delete-dups")):
            with self.subTest(argv=argv):
                self.main(self.root, *CONV, *argv)
                self.assertNotIn(WARNING, self.out)
        self.main("--try", self.root / "a.mkv", *CONV, "--delete-original")  # --try never deletes its file
        self.assertNotIn(WARNING, self.out)
        self.assertTrue((self.root / "av1batch-trial" / "a.av1.mkv").is_file())

    def test_detach_prints_it_here_and_the_background_run_does_not(self):
        code, _ = self.detach(self.root, "--delete-original", "--detach")
        self.assertEqual(code, 0)
        self.assertLess(self.out.index(WARNING), self.out.index("Started in the background"))
        with mock.patch.dict(os.environ, {av1batch.DETACHED_ENV: "0123456789ab"}):
            self.assertIsNone(self.main(self.root, *CONV, "--delete-original", "--detach"))
        self.assertNotIn(WARNING, self.out)
        self.assertFalse(self.src.exists())


class DupReportDuringRun(Run):
    """#29: a search for duplicates while a run that deleted copies was going on wrote over that run's report. The
    deleted copies stay recorded in state.tsv and av1batch.log, which are only appended to; and a search does not
    write over a report that lists deleted copies while another run holds the root."""

    def setUp(self):
        super().setUp()
        self.write(self.root / "a.mkv", SRC_BYTES)
        self.write(self.root / "sub" / "b.mkv", SRC_BYTES)  # the same bytes, deeper: the copy deleted
        self.report = self.root / ".av1batch" / "duplicates.tsv"

    def delete_dups(self):
        # h264 left as it is: the run only deletes the copy (stub ffprobe says h264)
        self.assertIsNone(self.main(self.root, *CONV, "--delete-dups", "--skip-codec", "h264"))
        report = self.report.read_text(encoding="utf-8")
        self.assertIn("\ta.mkv\tsub/b.mkv\tdeleted\n", report)
        return report

    def hold_root(self):
        lock = open(av1batch.lock_path(self.root.resolve()), "w")  # the run still going on this root
        self.addCleanup(lock.close)
        hold(lock)

    def test_search_during_the_run_leaves_its_report(self):
        report = self.delete_dups()
        self.hold_root()
        for extra in (("--find-dups",), ("--dry-run", "--delete-dups")):
            with self.subTest(extra=extra):
                code = self.main(self.root, *extra)
                self.assertIn("lists deleted duplicate copies (--delete-dups): it is not written over", str(code))
                self.assertEqual(self.report.read_text(encoding="utf-8"), report)

    def test_deleted_copies_stay_recorded_when_the_report_is_rewritten(self):
        self.delete_dups()
        self.assertIsNone(self.main(self.root, "--find-dups"))  # no run going on: the report is written anew
        self.assertNotIn("deleted", self.report.read_text(encoding="utf-8"))
        self.assertEqual([(r[0], r[1], r[6]) for r in state_rows(self.root)],
                         [("sub/b.mkv", "dup_deleted", "same as a.mkv")])
        self.assertIn("dup: deleted sub/b.mkv (same as a.mkv)", self.log())
        # the search let go of the lock it tested: a run starts as before
        self.assertIsNone(self.main(self.root, *CONV, "--skip-codec", "h264"))

    def test_search_during_a_run_without_deleted_copies_goes_on(self):
        self.assertIsNone(self.main(self.root, "--find-dups"))
        self.hold_root()
        self.report.write_text("# old\tkind\n", encoding="utf-8")
        self.assertIsNone(self.main(self.root, "--find-dups"))  # provisional, as before; nothing deleted to lose
        self.assertIn("\ta.mkv\tsub/b.mkv\tkept (report only)\n", self.report.read_text(encoding="utf-8"))

    def search(self, report, held):
        """--find-dups over a report of these bytes, with or without another run holding the root. Returns the exit
        code (None: 0), and whether the report was left as it was."""
        self.report.parent.mkdir(parents=True, exist_ok=True)
        self.report.write_bytes(report)
        if held:
            self.hold_root()
        code = self.main(self.root, "--find-dups")
        return code, self.report.read_bytes() == report

    def test_unusual_reports_end_without_a_traceback(self):
        """#40: bytes that are not UTF-8 ended the search with UnicodeDecodeError, whether or not a run held the root;
        a name with U+2028 in a kept row was taken for a deleted row; a report that cannot be read was written over.
        A report is read as bytes, split at LF only, and a deleted row is six fields or more, the last 'deleted'."""
        deleted = b"same\t0123\t0.00\ta.mkv\tsub/b.mkv\tdeleted\r\n"
        cases = [  # name, report, another run holds the root, search goes on (writes the report anew)
            ("not UTF-8, nothing deleted", b"# 2026 kind\n\xff\xfe\tkept (report only)\n", False, True),
            ("not UTF-8, nothing deleted, held", b"# 2026 kind\n\xff\xfe\tkept (report only)\n", True, True),
            ("not UTF-8 and a deleted row, held", b"# 2026 kind\xff\n" + deleted, True, False),
            ("not UTF-8 and a deleted row", b"# 2026 kind\xff\n" + deleted, False, True),
            ("U+2028 in a kept name, held",
             "# 2026 kind\nsame\t0123\t0.00\ta.mkv\tdeleted\u2028abc.mp4\tkept (report only)\n".encode(), True, True),
            ("deleted row without a header line, held", deleted, True, False),
            ("deleted with a space after it, held", deleted.replace(b"deleted", b"deleted "), True, False),
        ]
        for name, report, held, goes_on in cases:
            with self.subTest(name):
                self.root = self.tmp / name / "Videos"
                self.setUp_files()
                code, same = self.search(report, held)
                if goes_on:
                    self.assertIsNone(code, self.out)
                    self.assertIn("\ta.mkv\tsub/b.mkv\tkept (report only)\n", self.report.read_text(encoding="utf-8"))
                else:
                    self.assertIn("lists deleted duplicate copies (--delete-dups): it is not written over", str(code))
                    self.assertTrue(same)

    def setUp_files(self):
        self.write(self.root / "a.mkv", SRC_BYTES)
        self.write(self.root / "sub" / "b.mkv", SRC_BYTES)
        self.report = self.root / ".av1batch" / "duplicates.tsv"

    def test_report_that_cannot_be_read_is_not_written_over(self):
        # a folder where the report should be: reading it fails (not 'no report'), and writing it would fail too.
        # Before: the check let the search go on, and it ended with a traceback
        self.report.mkdir(parents=True)
        code = self.main(self.root, "--find-dups")
        self.assertRegex(str(code), r"duplicates\.tsv cannot be read \(.+\): it is not written over\. ")
        self.assertTrue(self.report.is_dir())

    def test_lock_file_that_cannot_be_opened_stops_the_search(self):
        """#40: with a deleted row, a lock file that cannot be opened for appending (read-only) ended the search with
        PermissionError. Whether another run holds the root is then not known: the report is kept, in one line."""
        report = b"# 2026 kind\nsame\t0123\t0.00\ta.mkv\tsub/b.mkv\tdeleted\n"
        lock = Path(av1batch.lock_path(self.root.resolve()))
        open(lock, "w").close()
        os.chmod(lock, 0o444)
        self.addCleanup(lambda: (os.chmod(lock, 0o644), lock.unlink()))
        try:
            open(lock, "a").close()
            self.skipTest("a read-only file opens for appending here (run as root?)")
        except PermissionError:
            pass
        code, same = self.search(report, held=False)
        self.assertRegex(str(code), r"lists deleted duplicate copies \(--delete-dups\), and whether another av1batch "
                                    r"run is working on .+ cannot be checked \(.+\): it is not written over\.")
        self.assertTrue(same)
        os.chmod(lock, 0o644)
        self.assertIsNone(self.search(report, held=False)[0])  # nothing deleted to lose, no other run: goes on
        self.assertNotIn("deleted", self.report.read_text(encoding="utf-8"))

    def test_lock_check_errors_end_in_one_line_apart_from_a_held_lock(self):
        """#42 3: with a deleted row, an OSError seeking in the lock file or letting go of the lock ended the search
        with a traceback, and any error taking the lock was said as another run working on the root. These now keep
        the report and say that it cannot be checked; a lock another run holds is said as before."""
        report = b"# 2026 kind\nsame\t0123\t0.00\ta.mkv\tsub/b.mkv\tdeleted\n"
        mod, name = (av1batch.fcntl, "flock") if av1batch.fcntl else (av1batch.msvcrt, "locking")
        real_lock, real_open = getattr(mod, name), open
        let_go = mod.LOCK_UN if av1batch.fcntl else mod.LK_UNLCK
        lock_file = str(av1batch.lock_path(self.root.resolve()))

        class SeekFails:
            def __init__(self, f):
                self.f = f

            def seek(self, *a):
                raise OSError(5, "Input/output error")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.f.close()

            def __getattr__(self, attr):
                return getattr(self.f, attr)

        def lock_fails(at):
            def lock(f, mode, *a):
                if (mode == let_go) == (at == "let go"):
                    raise OSError(5, "Input/output error")
                return real_lock(f, mode, *a)
            return mock.patch.object(mod, name, lock)
        seek_fails = mock.patch.object(av1batch, "open", create=True, new=lambda p, *a, **kw: (
            SeekFails(real_open(p, *a, **kw)) if str(p) == lock_file else real_open(p, *a, **kw)))
        for case, patch in (("seek", seek_fails), ("take", lock_fails("take")), ("let go", lock_fails("let go"))):
            with self.subTest(case):
                with patch:
                    code, same = self.search(report, held=False)
                self.assertRegex(str(code), r"lists deleted duplicate copies \(--delete-dups\), and whether another "
                                            r"av1batch run is working on .+ cannot be checked \(.*Input/output error\): "
                                            r"it is not written over\.")
                self.assertNotIn("Another av1batch run is working", str(code))
                self.assertTrue(same)
        code, same = self.search(report, held=True)  # held by another run: said as that
        self.assertRegex(str(code), r"^Another av1batch run is working on .+ it is not written over\.")
        self.assertTrue(same)


class VrName(Run):
    """#17: a name is VR only with VR standing apart or in a release code; resolution is unchanged."""

    def test_names_with_vr_inside_a_word_are_not_vr(self):
        for rel in ("driver.mp4", "DVR/clip.mp4", "DVR\\clip.mp4", "survival.mp4", "Survival Guide/ep1.mp4",
                    "DVR-001.mp4", "DVR-123.mp4", "DVR123.mp4", "DVR2023.mp4", "2VR.mp4", "hevr.mp4", "vroom.mp4"):
            self.assertIsNone(av1batch.is_vr(rel, {"width": 1920, "height": 1080}), rel)

    def test_vr_names_stay_vr(self):
        for rel, part in (("ABCVR-123.mp4", "ABCVR-123.mp4"), ("abcvr-123.mp4", "abcvr-123.mp4"),
                          ("x/[VR] some title.mp4", "[VR] some title.mp4"), ("title_VR_.mp4", "title_VR_.mp4"),
                          ("VR/ABC-123 part 1/ABC-123A.mp4", "VR"), ("VR\\clip.mp4", "VR"),
                          ("title VR180.mp4", "title VR180.mp4"), ("VRXY-123.mp4", "VRXY-123.mp4"),
                          # codes without a hyphen (#20 review finding 6): main kept these originals too
                          ("ABCVR123.mp4", "ABCVR123.mp4"), ("xyzvr00123.mp4", "xyzvr00123.mp4"),
                          ("13xyvr00123.mp4", "13xyvr00123.mp4"), ("ABCVRA-123.mp4", "ABCVRA-123.mp4"),
                          ("VRXY00123.mp4", "VRXY00123.mp4")):
            self.assertEqual(av1batch.is_vr(rel, {"width": 1920, "height": 1080}), f"name ({part})", rel)

    def test_korean_letters_next_to_vr_count_as_a_boundary(self):
        """Only Latin letters and digits join VR into a word: Korean names that run VR into the word keep their
        original (#20 review finding 4)."""
        for rel in ("한글VR영상.mp4", "VR한글.mp4", "한글VR.mp4", "영상/VR영상/clip.mp4"):
            self.assertIsNotNone(av1batch.is_vr(rel, {"width": 1920, "height": 1080}), rel)

    def test_resolution_rule_is_unchanged(self):
        self.assertEqual(av1batch.is_vr("driver.mp4", {"width": 4096, "height": 2048}), "resolution (4096x2048)")
        self.assertEqual(av1batch.is_vr("clip.mp4", {"width": 2160, "height": 2160}), "resolution (2160x2160)")
        self.assertIsNone(av1batch.is_vr("clip.mp4", {"width": 3840, "height": 2160}))
        self.assertIsNone(av1batch.is_vr("clip.mp4", {"width": 1920, "height": 1920}))

    def test_delete_original_deletes_dvr_and_keeps_vr_with_the_reason_logged(self):
        self.write(self.root / "DVR" / "clip.mp4", SRC_BYTES)
        self.write(self.root / "driver.mp4", SRC_BYTES + b"d")
        self.write(self.root / "[VR] title.mp4", SRC_BYTES + b"v")
        self.assertEqual(self.main(self.root, *CONV, "--delete-original"), None)
        backup = self.tmp / "Videos_orig"
        self.assertFalse((backup / "DVR" / "clip.mp4").exists())
        self.assertFalse((backup / "driver.mp4").exists())
        self.assertTrue((backup / "[VR] title.mp4").is_file())
        log = self.log()
        self.assertIn("VR by name ([VR] title.mp4); its original is kept despite --delete-original", log)
        self.assertEqual(log.count("VR by "), 1)

    def test_code_without_hyphen_keeps_its_original_under_delete_original(self):
        self.write(self.root / "ABCVR123.mp4", SRC_BYTES)
        self.write(self.root / "DVR123.mp4", SRC_BYTES + b"d")
        self.assertIsNone(self.main(self.root, *CONV, "--delete-original"))
        backup = self.tmp / "Videos_orig"
        self.assertTrue((backup / "ABCVR123.mp4").is_file())
        self.assertFalse((backup / "DVR123.mp4").exists())
        self.assertIn("VR by name (ABCVR123.mp4)", self.log())

    def test_groups_use_the_same_name_rule(self):
        root = self.root
        self.assertEqual(av1batch.vr_group(root / "DVR" / "ABC-123A.mp4", root), root / "DVR" / "ABC-123A.mp4")
        self.assertEqual(av1batch.vr_group(root / "VR" / "x" / "ABC-123A.mp4", root), ("name", ("abc", 123)))


def chroma_probe(path):
    """fake_probe, with the source's pixel format taken from its name: '422' yuv422p, '444' yuv444p, else 4:2:0."""
    info = fake_probe(path)
    name = Path(path).name
    if not name.endswith(av1batch.TMP_SUFFIX):
        info["streams"][0]["pix_fmt"] = "yuv422p" if "422" in name else "yuv444p" if "444" in name else "yuv420p"
    return info


# what real ffmpeg (n9.1, -loglevel error) wrote for an H.264 source with zeroed video packets: without -xerror
# it leaves the broken packets out and exits 0
BROKEN_LOG = ("[h264 @ 000001bfc9e10f80] Invalid NAL unit size (0 > 26632).\n"
              "[h264 @ 000001bfc9e10f80] missing picture in access unit with size 26636\n"
              "[vist#0:0/h264 @ 000001bfc7af6800] [dec:h264 @ 000001bfc9e10640] Error submitting packet to decoder: "
              "Invalid data found when processing input\n")
# what it writes for a sound source: SVT-AV1's settings (whatever the log level) and the stats line
SOUND_LOG = ("Svt[info]: -------------------------------------------\n"
             "Svt[info]: SVT [version]:\tSVT-AV1 Encoder Lib v4.3.0-152-g5fdf6b2f3\n"
             "frame=   45 fps=0.0 q=-0.0 size=       0KiB time=00:00:01.46 bitrate=N/A speed=2.9x elapsed=0:00:00.50    \r"
             "frame=   90 fps=0.0 q=-0.0 Lsize=     383KiB time=00:00:02.96 bitrate=N/A speed=2.9x elapsed=0:00:01.01    \n")


# what real ffmpeg (n9.1, RTX 4060 driver 621.14) wrote for a sound 10-bit H.264 source asked to decode on the GPU,
# which cannot: it decodes it on the CPU instead, all of it (an automatic choice of NVENC, as a folder run has it)
HWDEC_FALLBACK_LOG = ("[h264 @ 000002471653bac0] Hardware is lacking required capabilities\r\n"
                      "[h264 @ 000002471653bac0] Failed setup for format cuda: hwaccel initialisation returned error.\r\n"
                      "[h264 @ 000002471653bac0] Hardware is lacking required capabilities\r\n"
                      "[h264 @ 000002471653bac0] Failed setup for format cuarray: hwaccel initialisation returned error.\r\n"
                      "frame=   90 fps=0.0 q=93.0 Lsize=     226KiB time=00:00:03.00 bitrate= 617.6kbits/s speed=15.4x "
                      "elapsed=0:00:00.19    \r\n")


def child_ffmpeg(text, then=None):
    """A stand-in that runs the real run_ffmpeg on a child process playing ffmpeg: it writes text to its stderr and a
    100,000-byte output. then(logfile) runs after it, as something else might do to the log."""
    script = ("import sys; open(sys.argv[1], 'wb').write(bytes(100000)); "
              "sys.stderr.buffer.write(bytes.fromhex(sys.argv[2])); sys.stderr.flush()")

    def run(cmd, logfile):
        rc = REAL_RUN_FFMPEG([sys.executable, "-c", script, cmd[-1], text.encode().hex()], logfile)
        if then:
            then(logfile)
        return rc
    return run


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_log(cmd, logfile, text):
    """The log as run_ffmpeg writes it: the command line, an empty line, then what ffmpeg wrote."""
    with open(logfile, "w", encoding="utf-8", newline="") as f:  # Path.write_text has no newline before 3.10
        f.write(" ".join(map(str, cmd)) + "\n\n" + text)


class NvencRefuses:
    """A stand-in ffmpeg on an NVIDIA GPU whose AV1 encoder takes 4:2:0 only: av1_nvenc fails for the files
    whose name has '422' or '444' (as 'Provided device doesn't support required NVENC features' does), and
    anything else is converted. A file whose name has 'broken' has decode errors: as real ffmpeg does, it is
    converted, shorter, with the errors in its log, unless the command has -xerror, which ends it with an error.
    calls: (file name, encoder, GPU decode, -xerror) of each run."""

    def __init__(self, svt_works=True, out_bytes=100_000):
        self.svt_works, self.out_bytes, self.calls = svt_works, out_bytes, []

    def __call__(self, cmd, logfile):
        src, enc = Path(cmd[cmd.index("-i") + 1]), cmd[cmd.index("-c:v") + 1]
        self.calls.append((src.name, enc, "-hwaccel" in cmd, "-xerror" in cmd))
        if (enc == "av1_nvenc" and ("422" in src.name or "444" in src.name)) or (enc == "libsvtav1" and not self.svt_works):
            Path(logfile).write_text(f"[{enc} @ 0x1] Provided device doesn't support required NVENC features\n")
            return 4294967256  # what Windows reports for ffmpeg's -40
        if "broken" in src.name and "-xerror" in cmd:
            Path(cmd[-1]).write_bytes(b"partial")
            Path(logfile).write_text("[h264 @ 0x1] Invalid NAL unit size (0 > 33116).\n")
            return 183
        write_log(cmd, logfile, BROKEN_LOG if "broken" in src.name else SOUND_LOG)
        Path(cmd[-1]).write_bytes(b"\0" * self.out_bytes)
        return 0

    def encoders(self, name):
        return [c[1] for c in self.calls if c[0] == name]

    def strict(self, name):
        return [c[3] for c in self.calls if c[0] == name]


class NvencPixelFormat(Run):
    """#28: with --encoder auto on NVENC, a file NVENC cannot encode (4:2:2, 4:4:4) is tried again with SVT in the
    same run, folder runs and --try alike, and the log says so and, once converted, that the output is 4:2:0.
    PR #30 review 1: the SVT retry stops at a decode error in the source (-xerror), so a damaged file fails and
    keeps its original; a build without libsvtav1 says what to do."""

    def setUp(self):
        super().setUp()
        self.ffmpeg = NvencRefuses()

    def run_folder(self, *extra):
        return self.main(self.root, "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=self.ffmpeg, probe=chroma_probe)

    def test_folder_run_retries_with_svt_and_says_so(self):
        for name in ("a422.mp4", "b444.mp4", "c420.mp4"):
            self.write(self.root / name, SRC_BYTES + name.encode())
        self.assertIsNone(self.run_folder())  # exit code 0
        log = self.log()
        self.assertIn("encoder=nvenc", log)
        self.assertIn("Result: 3 converted, 0 skipped, 0 failed; exit code 0", log)
        self.assertEqual(sorted(r[1] for r in state_rows(self.root)), ["done"] * 3)
        # the GPU decode retry as before, then SVT; a 4:2:0 file is encoded once, with NVENC
        self.assertEqual(self.ffmpeg.encoders("a422.mp4"), ["av1_nvenc", "av1_nvenc", "libsvtav1"])
        self.assertEqual(self.ffmpeg.encoders("b444.mp4"), ["av1_nvenc", "av1_nvenc", "libsvtav1"])
        self.assertEqual(self.ffmpeg.encoders("c420.mp4"), ["av1_nvenc"])
        self.assertEqual(log.count("retrying with libsvtav1"), 2)
        # ends with the preset: the progress pane reads it
        self.assertIn("a422.mp4.cpu.log); retrying with libsvtav1 (CPU, stops at the first decode error in the source), "
                      "svt preset 6", log)
        self.assertEqual(self.ffmpeg.strict("a422.mp4"), [False, False, True])  # only the SVT retry is strict
        self.assertEqual(self.ffmpeg.strict("c420.mp4"), [False])
        # after that file's done: line
        self.assertLess(log.index("done:", log.index("a422.mkv")), log.index("yuv422p is not 4:2:0"))
        self.assertIn("source pixel format yuv422p is not 4:2:0; libsvtav1 encodes 4:2:0 only", log)
        self.assertIn("source pixel format yuv444p is not 4:2:0", log)
        self.assertEqual(log.count("is not 4:2:0"), 2)
        self.assertIn("a file NVENC cannot encode is tried again with libsvtav1", log)

    def test_try_retries_with_svt(self):
        src = self.write(self.root / "clip 422.mp4", SRC_BYTES)
        self.assertEqual(self.main("--try", src, ffmpeg=self.ffmpeg, probe=chroma_probe), 0)
        self.assertEqual(self.ffmpeg.encoders(src.name), ["av1_nvenc", "av1_nvenc", "libsvtav1"])
        self.assertTrue((self.root / av1batch.TRIAL_DIR / "clip 422.av1.mkv").is_file())
        self.assertIn("retrying with libsvtav1 (CPU, stops at the first decode error in the source), svt preset 6",
                      self.out)
        self.assertEqual(self.ffmpeg.strict(src.name), [False, False, True])
        self.assertIn("source pixel format yuv422p is not 4:2:0", self.out.split("output:")[1])
        self.assertEqual(src.read_bytes(), SRC_BYTES)

    def test_explicit_nvenc_has_no_fallback(self):
        self.write(self.root / "a422.mp4", SRC_BYTES)
        self.assertEqual(self.run_folder("--encoder", "nvenc"), av1batch.FAILED_EXIT)
        self.assertEqual(self.ffmpeg.encoders("a422.mp4"), ["av1_nvenc", "av1_nvenc"])
        self.assertEqual(state_rows(self.root)[-1][1], "fail")
        self.assertNotIn("libsvtav1", self.log())

    def test_build_without_svt_fails_as_before(self):
        self.ff.listed = self.ff.works = {"av1_nvenc"}
        self.write(self.root / "a422.mp4", SRC_BYTES)
        self.assertEqual(self.run_folder(), av1batch.FAILED_EXIT)
        self.assertEqual(self.ffmpeg.encoders("a422.mp4"), ["av1_nvenc", "av1_nvenc"])
        self.assertIn("FAIL (ffmpeg rc=4294967256), see ", self.log())
        # what to do instead, with options that exist
        self.assertIn("this ffmpeg build has no libsvtav1, so the file was not tried with SVT. Check with "
                      "--check-encoder, point AV1BATCH_FFDIR at a build with libsvtav1, then re-run with "
                      "--retry-failed --encoder svt", self.log())

    def test_try_in_a_build_without_svt_says_what_to_do(self):
        self.ff.listed = self.ff.works = {"av1_nvenc"}
        src = self.write(self.root / "clip 422.mp4", SRC_BYTES)
        self.assertEqual(self.main("--try", src, ffmpeg=self.ffmpeg, probe=chroma_probe), av1batch.FAILED_EXIT)
        self.assertIn("this ffmpeg build has no libsvtav1", self.out)
        self.assertIn("run --try again with --encoder svt", self.out)

    def test_damaged_source_fails_in_the_svt_retry_and_keeps_its_original(self):
        # an MKV: fake_probe gives no nb_frames, so the frame count check cannot catch a shorter output
        src = self.write(self.root / "broken422.mkv", SRC_BYTES)
        self.assertEqual(self.run_folder("--delete-original"), av1batch.FAILED_EXIT)
        # #34: with --delete-original the NVENC encode already decodes on the CPU, so no GPU decode attempt comes first
        self.assertEqual(self.ffmpeg.strict(src.name), [False, True])
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertEqual(list(self.root.rglob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertEqual(state_rows(self.root)[-1][:2], ["broken422.mkv", "fail"])
        self.assertIn("Invalid NAL unit size", state_rows(self.root)[-1][6])
        log = self.log()
        self.assertIn("FAIL (ffmpeg rc=183), see ", log)
        self.assertIn("Result: 0 converted, 0 skipped, 1 failed; exit code 3", log)
        self.assertNotIn("is not 4:2:0", log)
        self.assertFalse((self.root / ".av1batch" / "originals.tsv").exists()
                         and "broken422" in (self.root / ".av1batch" / "originals.tsv").read_text(encoding="utf-8"))

    def test_try_on_a_damaged_source_fails(self):
        src = self.write(self.root / "broken 422.mkv", SRC_BYTES)
        self.assertEqual(self.main("--try", src, ffmpeg=self.ffmpeg, probe=chroma_probe), av1batch.FAILED_EXIT)
        self.assertEqual(self.ffmpeg.strict(src.name), [False, False, True])
        self.assertEqual(list((self.root / av1batch.TRIAL_DIR).glob("*.mkv")), [])  # its .log stays, as before
        self.assertNotIn("is not 4:2:0", self.out)
        self.assertEqual(src.read_bytes(), SRC_BYTES)

    def test_note_only_for_a_converted_file(self):
        self.write(self.root / "a422.mp4", SRC_BYTES)
        self.assertIsNone(self.run_folder("--max-ratio", "0.01"))  # converted, then kept as not worth it
        self.assertEqual(state_rows(self.root)[-1][1], "skip_ratio")
        self.assertNotIn("is not 4:2:0", self.log())
        self.assertEqual(self.main("--try", self.root / "a422.mp4", "--encoder", "svt", "--dry-run",
                                   ffmpeg=self.ffmpeg, probe=chroma_probe), 0)
        self.assertNotIn("is not 4:2:0", self.out)

    def test_svt_failing_too_records_the_svt_log(self):
        self.ffmpeg.svt_works = False
        self.write(self.root / "a422.mp4", SRC_BYTES)
        self.assertEqual(self.run_folder(), av1batch.FAILED_EXIT)
        log = self.log()
        self.assertIn("a422.mp4.svt.log", log.split("FAIL (ffmpeg rc=")[1].splitlines()[0])
        self.assertIn("libsvtav1 @ 0x1", state_rows(self.root)[-1][6])
        self.assertIn("Result: 0 converted, 0 skipped, 1 failed; exit code 3", log)
        self.assertNotIn("is not 4:2:0", log)  # nothing was converted

    def test_try_failing_with_both_says_fail(self):
        self.ffmpeg.svt_works = False
        src = self.write(self.root / "clip 444.mp4", SRC_BYTES)
        self.assertEqual(self.main("--try", src, ffmpeg=self.ffmpeg, probe=chroma_probe), av1batch.FAILED_EXIT)
        self.assertEqual(self.ffmpeg.encoders(src.name), ["av1_nvenc", "av1_nvenc", "libsvtav1"])
        self.assertIn("FAIL: ffmpeg rc=", self.out)

    def test_svt_from_the_start_notes_the_pixel_format(self):
        self.write(self.root / "a422.mp4", SRC_BYTES)
        self.write(self.root / "c420.mp4", SRC_BYTES + b"c")
        self.assertIsNone(self.run_folder("--encoder", "svt"))
        self.assertEqual(self.ffmpeg.encoders("a422.mp4"), ["libsvtav1"])
        self.assertEqual(self.ffmpeg.strict("a422.mp4"), [False])  # as given: not strict (unchanged)
        self.assertEqual(self.log().count("is not 4:2:0"), 1)


FFPROBE = shutil.which("ffprobe", path=os.environ.get("AV1BATCH_FFDIR"))


@unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg and ffprobe (PATH or AV1BATCH_FFDIR)")
class StrictSvtRealFFmpeg(Tmp):
    """PR #30 review 1, with real ffmpeg: the conversion command the SVT retry runs (strict) ends with an error on
    a 4:2:2 MKV with zeroed video packets, where the same command without -xerror makes a shorter output and
    exits 0; a sound 4:2:2 MKV converts either way. (The retry itself needs NVENC to fail; NvencPixelFormat
    covers that with a stand-in.)"""

    def setUp(self):
        super().setUp()
        self.good, self.broken = self.tmp / "good.mkv", self.tmp / "broken.mkv"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=2", "-c:v", "libx264",
                        "-pix_fmt", "yuv422p", str(self.good)], check=True)
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pos,size",
                            "-of", "json", str(self.good)], capture_output=True, text=True, check=True)
        data = bytearray(self.good.read_bytes())
        for p in json.loads(r.stdout)["packets"][30:]:  # the second half, past the 4-byte block header
            start = int(p["pos"]) + 4
            data[start:start + int(p["size"])] = bytes(int(p["size"]))
        self.broken.write_bytes(bytes(data))

    def encode(self, src, strict):
        info = av1batch.probe(src)
        vs = av1batch.main_video(info)
        args = SimpleNamespace(encoder="svt", preset=12, crf=30, no_hwdec=True)
        out = self.tmp / (src.stem + ("-strict" if strict else "") + av1batch.TMP_SUFFIX)
        cmd = av1batch.build_cmd(args, src, out, info, vs, strict=strict)
        return subprocess.run(cmd, capture_output=True, timeout=300).returncode

    def test_strict_svt_fails_on_decode_errors_and_converts_a_sound_file(self):
        self.assertNotIn("nb_frames", av1batch.main_video(av1batch.probe(self.broken)))  # MKV: no frame count
        self.assertEqual(self.encode(self.good, strict=True), 0)
        self.assertNotEqual(self.encode(self.broken, strict=True), 0)
        self.assertEqual(self.encode(self.broken, strict=False), 0)  # why the retry needs it


class SourceErrors(Run):
    """#31: a source that gives errors while it is read (a damaged MKV gives no frame count to check the output
    against) is still converted, but its original is neither deleted nor replaced, even with --delete-original; the
    log, state.tsv, the Result line and the exit code (4) say so, and later runs say it again."""

    def setUp(self):
        super().setUp()
        self.ffmpeg = NvencRefuses()

    def run_folder(self, *extra):
        return self.main(self.root, "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=self.ffmpeg, probe=chroma_probe)

    def last_line(self):
        return self.log().strip().splitlines()[-1]

    def assert_kept_in_place(self, src, out_name, more=""):
        self.assertEqual(src.read_bytes(), SRC_BYTES)  # at its own path, unchanged
        self.assertEqual((self.root / out_name).read_bytes(), b"\0" * 100_000)
        self.assertEqual(list(self.root.rglob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertFalse((self.tmp / "Videos_orig").exists())
        row = state_rows(self.root)[-1]
        self.assertEqual(row[:2], [src.name, "done"])
        self.assertRegex(row[6], rf"^out_md5=[0-9a-f]{{32}} source_errors=3 original=source output={re.escape(out_name)}$")
        self.assertEqual(ledger(self.root)[src.name][:2], ["source", str(src)])
        log = self.log()
        self.assertIn(f"original: kept at {src} (not deleted despite --delete-original: errors reading the source)", log)
        self.assertIn("note: errors reading the source: ffmpeg reported 3 lines (first: [h264 @ 000001bfc9e10f80] "
                      "Invalid NAL unit size (0 > 26632).; log: ", log)
        self.assertNotIn("original: deleted", log)
        self.assertIn("Result: 1 converted, 0 skipped, 0 failed (1 converted from a source with errors reading it, "
                      f"original kept{more}); exit code 4 (see the 'errors reading the source' notes above)",
                      self.last_line())

    def test_damaged_mkv_with_svt_and_delete_original_keeps_its_original(self):
        # the issue's case: an MKV (no frame count), --encoder svt --delete-original. Before: done, replaced by the output
        src = self.write(self.root / "broken.mkv", SRC_BYTES)
        code = self.run_folder("--encoder", "svt", "--delete-original")
        self.assertEqual(self.ffmpeg.strict(src.name), [False])  # converted as before: not strict
        self.assert_kept_in_place(src, "broken.av1.mkv")  # beside it, named as --try names its outputs
        self.assertEqual(code, av1batch.SOURCE_ERRORS_EXIT)

    def test_damaged_mkv_on_nvenc_keeps_its_original(self):
        src = self.write(self.root / "broken.mkv", SRC_BYTES)
        code = self.run_folder("--encoder", "nvenc", "--delete-original")
        self.assertEqual(self.ffmpeg.encoders(src.name), ["av1_nvenc"])
        self.assert_kept_in_place(src, "broken.av1.mkv")
        self.assertEqual(code, av1batch.SOURCE_ERRORS_EXIT)

    def test_damaged_mkv_with_auto_picking_nvenc_keeps_its_original(self):
        src = self.write(self.root / "broken.mkv", SRC_BYTES)  # 4:2:0: NVENC takes it, no SVT retry
        code = self.run_folder("--delete-original")
        self.assertEqual(self.ffmpeg.encoders(src.name), ["av1_nvenc"])
        self.assert_kept_in_place(src, "broken.av1.mkv")
        self.assertEqual(code, av1batch.SOURCE_ERRORS_EXIT)

    def test_damaged_mp4_keeps_its_original_beside_the_output(self):
        src = self.write(self.root / "broken.mp4", SRC_BYTES)
        code = self.run_folder("--encoder", "svt", "--delete-original")
        self.assert_kept_in_place(src, "broken.mkv")
        self.assertEqual(code, av1batch.SOURCE_ERRORS_EXIT)

    def test_a_taken_output_name_gets_the_next_number(self):
        src = self.write(self.root / "broken.mkv", SRC_BYTES)
        taken = self.write(self.root / "broken.av1.mkv", b"someone else's file")
        code = self.run_folder("--encoder", "svt", "--delete-original")
        self.assertEqual(taken.read_bytes(), b"someone else's file")
        self.assert_kept_in_place(src, "broken.av1 (2).mkv", "; 1 file of 1,000,000 bytes or less left out")
        self.assertEqual(code, av1batch.SOURCE_ERRORS_EXIT)

    def test_backup_mode_moves_the_original_as_before_and_says_so(self):
        src = self.write(self.root / "broken.mkv", SRC_BYTES)
        self.assertEqual(self.run_folder("--encoder", "svt"), av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual((self.tmp / "Videos_orig" / "broken.mkv").read_bytes(), SRC_BYTES)
        self.assertEqual(src.read_bytes(), b"\0" * 100_000)  # the output, as for any file in backup mode
        row = state_rows(self.root)[-1]
        self.assertRegex(row[6], r" source_errors=3 original=backup output=broken\.mkv$")
        self.assertEqual(ledger(self.root)["broken.mkv"][0], "backup")
        self.assertIn("note: errors reading the source", self.log())
        self.assertIn("(1 converted from a source with errors reading it, original kept); exit code 4", self.last_line())

    def test_a_later_run_leaves_it_alone_and_says_it_again(self):
        src = self.write(self.root / "broken.mkv", SRC_BYTES)
        self.assertEqual(self.run_folder("--encoder", "svt", "--delete-original"), av1batch.SOURCE_ERRORS_EXIT)
        for extra in ((), ("--retry-failed",)):
            self.assertIsNone(self.run_folder("--encoder", "svt", "--delete-original", *extra))  # exit code 0
            self.assertEqual(self.ffmpeg.encoders(src.name), ["libsvtav1"])  # not converted again
            self.assertEqual(src.read_bytes(), SRC_BYTES)
            run = self.log().split("=== run start")[-1]
            self.assertIn("1 file converted in earlier runs from a source with errors reading it; play each output "
                          "before deleting its original:\n", run)
            self.assertIn(f"    broken.av1.mkv: 3 error lines; original kept at broken.mkv\n", run)
            # the output, 100,000 bytes, is not counted as a small file left out
            self.assertIn("Result: 0 converted, 0 skipped, 0 failed (1 converted in earlier runs from a source with "
                          "errors reading it, listed at the start); exit code 0", self.last_line())
        self.assertIsNone(self.main(self.root, "--dry-run", ffmpeg=self.ffmpeg, probe=chroma_probe))
        self.assertIn("broken.av1.mkv: 3 error lines; original kept at broken.mkv", self.out)

    def test_progress_pane_counts_the_original_as_kept(self):
        self.write(self.root / "broken.mkv", SRC_BYTES)
        self.run_folder("--encoder", "svt", "--delete-original")
        t = status(self.root)["totals"]
        self.assertEqual((t["done"], t["kept_files"], t["kept_same_files"], t["unknown_files"]), (1, 1, 1, 0))
        self.assertIn(f"originals: {len(SRC_BYTES) / 1e9:.2f} GB left in place (errors reading the source)", self.log())

    def test_sound_files_are_unchanged(self):
        # SVT's Svt[info] lines and the stats lines are not errors reading the source
        a, b = self.write(self.root / "a.mkv", SRC_BYTES), self.write(self.root / "b.mp4", SRC_BYTES + b"b")
        self.assertIsNone(self.run_folder("--encoder", "svt", "--delete-original"))  # exit code 0
        self.assertEqual(a.read_bytes(), b"\0" * 100_000)  # replaced by its output, as before
        self.assertFalse(b.exists())
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.is_file()), ["a.mkv", "b.mkv"])
        # and the strict check's time apart (#37)
        self.assertTrue(all(re.fullmatch(r"out_md5=[0-9a-f]{32} check_secs=\d+\.\d", r[6]) for r in state_rows(self.root)))
        self.assertEqual({r[0] for r in ledger(self.root).values()}, {"deleted"})
        self.assertNotIn("errors reading the source", self.log())
        self.assertIn("Result: 2 converted, 0 skipped, 0 failed; exit code 0", self.last_line())

    def test_a_failure_takes_exit_code_3(self):
        self.write(self.root / "broken.mkv", SRC_BYTES)
        self.write(self.root / "x422.mkv", SRC_BYTES + b"x")  # fails on NVENC, no fallback with --encoder nvenc
        self.assertEqual(self.run_folder("--encoder", "nvenc", "--delete-original"), av1batch.FAILED_EXIT)
        self.assertIn("(1 converted from a source with errors reading it, original kept); exit code 3 (see the FAIL "
                      "lines above)", self.last_line())

    def test_try_says_so_and_exits_4(self):
        src = self.write(self.root / "broken.mkv", SRC_BYTES)
        self.assertEqual(self.main("--try", src, "--encoder", "svt", ffmpeg=self.ffmpeg, probe=chroma_probe),
                         av1batch.SOURCE_ERRORS_EXIT)
        self.assertTrue((self.root / av1batch.TRIAL_DIR / "broken.av1.mkv").is_file())
        self.assertIn("note: errors reading the source: ffmpeg reported 3 lines", self.out.split("output:")[1])
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        good = self.write(self.root / "good.mkv", SRC_BYTES)
        self.assertEqual(self.main("--try", good, "--encoder", "svt", ffmpeg=self.ffmpeg, probe=chroma_probe), 0)
        self.assertNotIn("errors reading the source", self.out)

    def test_source_errors_reads_only_what_concerns_the_source(self):
        # counted from what run_ffmpeg reads from ffmpeg's stderr (a child playing ffmpeg here), not from the log file
        broken_first = "[h264 @ 000001bfc9e10f80] Invalid NAL unit size (0 > 26632)."
        cases = [(SOUND_LOG, (0, "", True)),
                 (SOUND_LOG + BROKEN_LOG + "    Last message repeated 4 times\n", (3, broken_first, True)),
                 # a file that ends early: a demuxer error (real ffmpeg, an MKV cut short by 512 bytes)
                 ("frame=   90 fps=0.0\r[in#0/matroska,webm @ 00000193237d2880] File ended prematurely\n",
                  (1, "[in#0/matroska,webm @ 00000193237d2880] File ended prematurely", True)),
                 ("[vost#0:0/libsvtav1 @ 0x1] x\n[out#0/matroska @ 0x1] y\n[av1_nvenc @ 0x1] z\n", (0, "", True)),
                 ("[h264 @ 0x1] Invalid NAL unit size (0 > 3).", (1, "[h264 @ 0x1] Invalid NAL unit size (0 > 3).", True)),
                 # PR #33 review 1, finding 4: the GPU giving a sound 10-bit H.264 source over to the CPU decoder
                 (HWDEC_FALLBACK_LOG, (0, "", True)),
                 # ... but those exact lines only: another line of the same decoder still counts, alongside them too
                 (HWDEC_FALLBACK_LOG + BROKEN_LOG, (3, broken_first, True)),
                 ("[h264 @ 0x1] Hardware is lacking required capabilities for this stream\n",
                  (1, "[h264 @ 0x1] Hardware is lacking required capabilities for this stream", True)),
                 ("[hevc @ 0x1] Failed setup for format cuda: hwaccel initialisation returned error.\n",
                  (1, "[hevc @ 0x1] Failed setup for format cuda: hwaccel initialisation returned error.", True))]
        log = self.tmp / "x.log"
        with redirect_stdout(io.StringIO()):
            for text, want in cases:
                self.assertEqual(child_ffmpeg(text)(["ffmpeg", "-i", "Error in the name.mkv", str(self.tmp / "o")], log),
                                 0)
                self.assertEqual(av1batch.source_errors(log), want, text)
        self.assertEqual(av1batch.source_errors(self.tmp / "never-run.log"), (0, "", False))  # not checked

    def assert_original_stays(self, src, before, runs):
        """Run each of runs (argv, ffmpeg) in turn; src is still at its path with the SHA-256 before after each one.
        Returns their exit codes."""
        codes = []
        for argv, ffmpeg in runs:  # each run, and the next one too
            codes.append(self.main(self.root, "--no-estimate", "--min-free-gb", "0", *argv, ffmpeg=ffmpeg,
                                   probe=av1_probe))
            self.assertTrue(src.is_file(), f"{src} gone after {argv}:\n{self.out}")
            self.assertEqual(sha(src), before, f"{src} changed after {argv}:\n{self.out}")
        return codes

    def test_a_log_that_cannot_be_read_again_does_not_count_as_sound(self):
        # PR #33 review 1, finding 1: the log was opened again to count the errors; held open by another program,
        # removed, empty or holding the command line only, it gave 0 and the original was replaced. They are now
        # counted from ffmpeg's stderr as it is read
        def empty(log):
            Path(log).write_bytes(b"")

        def command_only(log):
            Path(log).write_bytes(b"ffmpeg -i broken.mkv out.mkv\n\n")
        for name, then in (("removed", os.remove), ("empty", empty), ("command line only", command_only)):
            with self.subTest(name):
                self.root = self.tmp / name / "Videos"
                src = self.write(self.root / "broken.mkv", SRC_BYTES)
                codes = self.assert_original_stays(src, sha(src), [
                    (("--encoder", "svt", "--delete-original"), child_ffmpeg(BROKEN_LOG, then)),
                    (("--encoder", "svt", "--delete-original"), child_ffmpeg(BROKEN_LOG, then)),
                    (("--encoder", "nvenc", "--delete-original"), child_ffmpeg("", then))])
                self.assertEqual(codes, [av1batch.SOURCE_ERRORS_EXIT, None, None], self.log())
                self.assertIn("note: errors reading the source: ffmpeg reported 3 lines", self.log())
                self.assertEqual((self.root / "broken.av1.mkv").stat().st_size, 100_000)

    def run_with(self, ffmpeg, *extra):
        return self.main(self.root, "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=ffmpeg, probe=av1_probe)

    def test_an_encode_not_checked_to_its_end_keeps_its_original(self):
        # stderr not read to its end (a record left incomplete): not known to be sound, so kept as with errors,
        # and the lines already counted are kept too
        def unchecked(n, first):
            def run(cmd, logfile):
                Path(cmd[-1]).write_bytes(b"\0" * 100_000)
                av1batch.SOURCE_ERRORS[str(logfile)] = [n, first, False]
                return 0
            return run
        src = self.write(self.root / "a.mkv", SRC_BYTES)
        self.assertEqual(self.run_with(unchecked(0, ""), "--encoder", "svt", "--delete-original"),
                         av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertRegex(state_rows(self.root)[-1][6], r" source_errors=unchecked original=source output=a\.av1\.mkv$")
        log = self.log()
        self.assertIn(f"original: kept at {src} (not deleted despite --delete-original: errors reading the source "
                      "could not be checked)", log)
        self.assertIn("note: errors reading the source could not be checked", log)
        self.assertIn("(1 converted without a check for errors reading the source, original kept); exit code 4",
                      self.last_line())
        self.assertIsNone(self.run_with(fake_ffmpeg_sound, "--encoder", "svt", "--delete-original"))
        self.assertEqual(src.read_bytes(), SRC_BYTES)  # not converted again
        self.assertIn("    a.av1.mkv: errors reading the source not checked; original kept at a.mkv\n", self.log())

        b = self.write(self.root / "b.mp4", SRC_BYTES + b"b")
        self.assertEqual(self.run_with(unchecked(2, "[h264 @ 0x1] x"), "--encoder", "svt", "--delete-original"),
                         av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual(b.read_bytes(), SRC_BYTES + b"b")
        self.assertIn("note: errors reading the source: ffmpeg reported at least 2 lines (first: [h264 @ 0x1] x;",
                      self.log())
        self.assertRegex(state_rows(self.root)[-1][6], r" source_errors=2 original=source output=b\.mkv$")
        self.assertEqual(self.main("--try", b, "--encoder", "svt", ffmpeg=unchecked(0, ""), probe=chroma_probe),
                         av1batch.SOURCE_ERRORS_EXIT)
        self.assertIn("note: errors reading the source could not be checked", self.out)

    def test_sound_10_bit_h264_given_over_to_the_cpu_decoder_is_sound(self):
        # PR #33 review 1, finding 4: those lines alone were taken for errors reading the source
        def hw(text):
            def run(cmd, logfile):
                write_log(cmd, logfile, text)
                Path(cmd[-1]).write_bytes(b"\0" * 100_000)
                return 0
            return run
        src = self.write(self.root / "p10.mkv", SRC_BYTES)
        self.assertIsNone(self.run_with(hw(HWDEC_FALLBACK_LOG), "--delete-original"))  # exit code 0
        self.assertEqual(src.read_bytes(), b"\0" * 100_000)  # replaced by its output, as on main
        self.assertNotIn("errors reading the source", self.log())
        other = self.write(self.root / "x" / "p10.mkv", SRC_BYTES + b"x")
        self.assertEqual(self.run_with(hw(HWDEC_FALLBACK_LOG + BROKEN_LOG), "--delete-original"),
                         av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual(other.read_bytes(), SRC_BYTES + b"x")
        self.assertIn("ffmpeg reported 3 lines (first: [h264 @ 000001bfc9e10f80] Invalid NAL unit size", self.log())

    def test_collect_vr_leaves_a_kept_original_and_its_output_where_they_are(self):
        # PR #33 review 1, finding 2: --collect-vr moved a kept original and its output into the group's folder,
        # where state.tsv knew neither, and the next run converted the original again and replaced it
        a = self.write(self.root / "VR" / "ABC-123" / "ABC-123A broken.mkv", SRC_BYTES)
        b = self.write(self.root / "VR" / "b" / "ABC-123B broken.mkv", SRC_BYTES + b"b")
        c = self.write(self.root / "VR" / "b" / "ABC-123C.mkv", SRC_BYTES + b"c")  # sound: collected as before
        opts = ("--delete-original", "--delete-vr-original", "--collect-vr")
        # this run, then the next ones: on NVENC (the GPU decoder may say nothing of the damage), and once more
        codes = self.assert_original_stays(b, sha(b), [(("--encoder", "svt", *opts), self.ffmpeg)]
                                           + [(("--encoder", "nvenc", *opts), fake_ffmpeg_sound)] * 2)
        self.assertEqual(sha(a), sha(self.write(self.tmp / "a", SRC_BYTES)))
        self.assertEqual(codes, [av1batch.SOURCE_ERRORS_EXIT, None, None])
        log = self.log()
        self.assertIn(f"collect: {Path('VR/b/ABC-123B broken.mkv')} left in place: original kept at its own path "
                      "(errors reading the source)\n", log)
        self.assertIn(f"collect: {Path('VR/b/ABC-123B broken.av1.mkv')} left in place: output of VR/b/ABC-123B "
                      "broken.mkv, whose original is kept at its own path\n", log)
        self.assertTrue((self.root / "VR" / "ABC-123" / "ABC-123C.mkv").is_file())  # the sound file was collected
        self.assertFalse(c.exists())
        self.assertTrue((self.root / "VR" / "b" / "ABC-123B broken.av1.mkv").is_file())

    def test_collect_vr_in_a_later_run_leaves_them_too(self):
        # outputs above the 1 MB floor, as real ones are, so the group still spans two folders in the later run
        b = self.write(self.root / "VR" / "b" / "ABC-123B broken.mkv", SRC_BYTES * 2)
        self.write(self.root / "VR" / "ABC-123" / "ABC-123A.mkv", SRC_BYTES * 2)
        self.ffmpeg.out_bytes = 1_050_000
        self.assertEqual(self.run_with(self.ffmpeg, "--encoder", "svt", "--delete-original", "--delete-vr-original"),
                         av1batch.SOURCE_ERRORS_EXIT)
        opts = ("--encoder", "nvenc", "--delete-original", "--delete-vr-original", "--collect-vr")
        self.assert_original_stays(b, sha(self.write(self.tmp / "b", SRC_BYTES * 2)),
                                   [(opts, fake_ffmpeg_sound)] * 2)
        self.assertIn(f"collect: {Path('VR/b/ABC-123B broken.mkv')} left in place", self.log())
        self.assertTrue((self.root / "VR" / "b" / "ABC-123B broken.av1.mkv").is_file())

    def test_delete_dups_leaves_a_kept_original(self):
        # PR #33 review 1, finding 3: --delete-dups took the kept original for a copy of another file and deleted it,
        # then the other copy was converted and deleted: no copy of the original was left
        src = self.write(self.root / "z" / "broken.ts", SRC_BYTES)
        self.assertEqual(self.run_with(self.ffmpeg, "--encoder", "svt", "--delete-original"), av1batch.SOURCE_ERRORS_EXIT)
        before = sha(src)
        self.write(self.root / "copy.ts", SRC_BYTES)  # the same bytes, at a shallower path: the copy kept by rank
        self.assertIsNone(self.run_with(self.ffmpeg, "--find-dups"))
        self.assert_original_stays(src, before, [(("--encoder", "nvenc", "--delete-dups", "--delete-original"),
                                                  fake_ffmpeg_sound)] * 2)
        log = self.log()
        self.assertIn("dup: kept z/broken.ts (same as copy.ts): original kept for errors reading the source", log)
        self.assertNotIn("dup: deleted z/broken.ts", log)
        self.assertIn("z/broken.mkv: 3 error lines; original kept at z/broken.ts", log.split("=== run start")[-1])

    def test_delete_dups_leaves_the_output_of_a_kept_original(self):
        # the same for its output: a copy of it at a name ranked first is not a reason to delete it
        big = SRC_BYTES * 3
        src = self.write(self.root / "broken.mkv", big)
        ffmpeg = NvencRefuses(out_bytes=1_500_000)  # above the 1 MB floor, so --delete-dups looks at it
        self.assertEqual(self.run_with(ffmpeg, "--encoder", "svt", "--delete-original"), av1batch.SOURCE_ERRORS_EXIT)
        out = self.root / "broken.av1.mkv"
        self.write(self.root / "a.mkv", out.read_bytes())
        self.assertIsNone(self.run_with(ffmpeg, "--encoder", "svt", "--delete-dups", "--delete-original"))
        self.assertEqual(out.read_bytes(), b"\0" * 1_500_000)
        self.assertEqual(src.read_bytes(), big)
        self.assertIn("dup: kept broken.av1.mkv (same as a.mkv): output of broken.mkv, original kept", self.log())

    def test_a_later_run_says_where_a_file_is_no_longer_found(self):
        # PR #33 review 1, finding 6: the list said "original kept at" whatever was there; it says what it finds now
        src = self.write(self.root / "broken.mkv", SRC_BYTES)
        self.assertEqual(self.run_folder("--encoder", "svt", "--delete-original"), av1batch.SOURCE_ERRORS_EXIT)
        (self.root / "broken.av1.mkv").rename(self.tmp / "elsewhere.mkv")
        self.assertIsNone(self.run_folder("--encoder", "svt", "--delete-original"))
        self.assertIn("    broken.av1.mkv (not found at this recorded path): 3 error lines; original kept at broken.mkv\n",
                      self.log().split("=== run start")[-1])
        src.unlink()  # the user played the output and deleted the original: the note is still given, as found
        self.assertIsNone(self.run_folder("--encoder", "svt", "--delete-original"))
        self.assertIn("    broken.av1.mkv (not found at this recorded path): 3 error lines; original not found at its "
                      "recorded path broken.mkv\n", self.log().split("=== run start")[-1])


def av1_probe(path):
    """chroma_probe, and an output a run left (a name with '.av1.') is AV1, as ffprobe finds it."""
    info = chroma_probe(path)
    if ".av1." in Path(path).name:
        info["streams"][0]["codec_name"] = "av1"
    return info


def fake_ffmpeg_sound(cmd, logfile):
    """A sound encode that writes nothing to its log: a source with no errors, or a GPU decoder that says nothing."""
    Path(cmd[-1]).write_bytes(b"\0" * 100_000)
    return 0


@unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg and ffprobe (PATH or AV1BATCH_FFDIR)")
class SourceErrorsRealFFmpeg(Tmp):
    """#31 with real ffmpeg, the whole script as a user runs it: an MKV (no frame count) with its second half of video
    packets zeroed, converted with --encoder svt --delete-original, keeps its original; a sound MKV and MP4 are
    converted and their originals deleted as before."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.root.mkdir()
        good = self.root / "good.mkv"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2", "-f", "lavfi", "-i",
                        "sine=d=2", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(good)],
                       check=True)
        subprocess.run([FFMPEG, "-v", "error", "-i", str(good), "-c", "copy", str(self.root / "sound.mp4")], check=True)
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pos,size",
                            "-of", "json", str(good)], capture_output=True, text=True, check=True)
        data = bytearray(good.read_bytes())
        for p in json.loads(r.stdout)["packets"][30:]:  # the second half, past the 4-byte block header
            start = int(p["pos"]) + 4
            data[start:start + int(p["size"])] = bytes(int(p["size"]))
        self.broken = self.root / "broken.mkv"
        self.broken.write_bytes(bytes(data))
        self.broken_bytes = bytes(data)
        for p in self.root.iterdir():  # above the floor for a folder run
            self.assertGreater(p.stat().st_size, av1batch.MIN_BYTES, p.name)

    def test_damaged_mkv_keeps_its_original_and_sound_files_convert(self):
        self.assertNotIn("nb_frames", av1batch.main_video(av1batch.probe(self.broken)))  # MKV: no frame count
        r = subprocess.run([sys.executable, str(delete_on_script()), str(self.root), "--encoder", "svt",
                            "--preset", "12", "--delete-original", "--no-estimate", "--min-free-gb", "0"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        self.assertEqual(self.broken.read_bytes(), self.broken_bytes, r.stdout)  # before: replaced by the output
        self.assertEqual(r.returncode, av1batch.SOURCE_ERRORS_EXIT, r.stdout + r.stderr)
        out = av1batch.probe(self.root / "broken.av1.mkv")
        self.assertEqual(av1batch.main_video(out)["codec_name"], "av1")
        rows = {r[0]: r for r in state_rows(self.root)}
        self.assertEqual({k: v[1] for k, v in rows.items()}, {"broken.mkv": "done", "good.mkv": "done", "sound.mp4": "done"})
        self.assertIn("source_errors=", rows["broken.mkv"][6])
        for name in ("good.mkv", "sound.mp4"):
            self.assertNotIn("source_errors", rows[name][6])
        self.assertFalse((self.root / "sound.mp4").exists())  # deleted, as before
        for name in ("good.mkv", "sound.mkv"):  # good.mkv replaced by its output, as before
            self.assertEqual(av1batch.main_video(av1batch.probe(self.root / name))["codec_name"], "av1")
        self.assertIn("Result: 3 converted, 0 skipped, 0 failed (1 converted from a source with errors reading it, "
                      "original kept); exit code 4", r.stdout)


class GpuDecoderSaysNothing:
    """A stand-in ffmpeg on an NVIDIA GPU whose decoder, as NVDEC does for some damage (#34), says nothing of the damage
    in a file whose name has 'broken': with GPU decode (-hwaccel) the encode writes no error line, and the same encode
    decoding on the CPU writes the decoder's errors (BROKEN_LOG); both make an output and exit 0.
    calls: (file name, GPU decode) of each encode."""

    def __init__(self):
        self.calls = []

    def __call__(self, cmd, logfile):
        src, gpu = Path(cmd[cmd.index("-i") + 1]), "-hwaccel" in cmd
        self.calls.append((src.name, gpu))
        write_log(cmd, logfile, BROKEN_LOG if "broken" in src.name and not gpu else SOUND_LOG)
        Path(cmd[-1]).write_bytes(b"\0" * 100_000)
        return 0

    def gpu(self, name):
        return [g for n, g in self.calls if n == name]


class GpuDecodeDamage(Run):
    """#34: a source whose damage the GPU decoder passes over without an error line was converted on NVENC with GPU
    decode, and --delete-original then deleted or replaced its original. An original the run deletes or replaces is now
    decoded on the CPU, so the errors keep it at its own path (#31's path: source_errors, originals.tsv 'source', exit
    code 4, listed again later). Where no original is deleted, the GPU still decodes."""

    def setUp(self):
        super().setUp()
        self.ffmpeg = GpuDecoderSaysNothing()

    def run_folder(self, *extra):
        return self.main(self.root, "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=self.ffmpeg, probe=av1_probe)

    def test_damaged_mkv_and_ts_keep_their_originals_through_a_second_run(self):
        # the issue's two cases: an MKV replaced by its output, a TS deleted. Before: exit code 0 and both gone
        for opts in (("--delete-original",), ("--encoder", "nvenc", "--delete-original")):  # auto picks NVENC here
            with self.subTest(opts):
                self.root = self.tmp / "-".join(opts) / "Videos"
                self.ffmpeg.calls.clear()
                mkv = self.write(self.root / "a broken.mkv", SRC_BYTES + b"a")
                ts = self.write(self.root / "b broken.ts", SRC_BYTES)
                before = {p: (sha(p), p.stat().st_size) for p in (mkv, ts)}
                codes = []
                for run in range(2):
                    codes.append(self.run_folder(*opts))
                    for p, (h, size) in before.items():  # at the same path, the same bytes, after each run
                        self.assertTrue(p.is_file(), f"{p.name} gone after run {run + 1}:\n{self.log()}")
                        self.assertEqual((sha(p), p.stat().st_size), (h, size), f"{p.name} changed after run {run + 1}")
                self.assertEqual(codes, [av1batch.SOURCE_ERRORS_EXIT, None])
                # each encoded once, decoded on the CPU; the second run converts neither again
                self.assertEqual((self.ffmpeg.gpu(mkv.name), self.ffmpeg.gpu(ts.name)), ([False], [False]))
                rows = {r[0]: r for r in state_rows(self.root)}
                self.assertRegex(rows[mkv.name][6], r" source_errors=3 original=source output=a broken\.av1\.mkv$")
                self.assertRegex(rows[ts.name][6], r" source_errors=3 original=source output=b broken\.mkv$")
                self.assertEqual({k: v[0] for k, v in ledger(self.root).items()}, {mkv.name: "source", ts.name: "source"})
                for out in ("a broken.av1.mkv", "b broken.mkv"):
                    self.assertEqual((self.root / out).read_bytes(), b"\0" * 100_000)
                first, second = self.log().split("=== run start")[1:]
                self.assertEqual(first.count("    CPU decode (--delete-original): the GPU decoder passes over some damage\n"), 2)
                self.assertIn(f"original: kept at {mkv} (not deleted despite --delete-original: errors reading the "
                              "source)", first)
                self.assertIn("(2 converted from a source with errors reading it, originals kept); exit code 4", first)
                self.assertIn("2 files converted in earlier runs from a source with errors reading it", second)
                self.assertIn("b broken.mkv: 3 error lines; original kept at b broken.ts\n", second)

    def test_sound_files_are_replaced_and_deleted_as_before(self):
        a, b = self.write(self.root / "a.mkv", SRC_BYTES), self.write(self.root / "b.mp4", SRC_BYTES + b"b")
        self.assertIsNone(self.run_folder("--delete-original"))  # exit code 0
        self.assertEqual(a.read_bytes(), b"\0" * 100_000)  # replaced by its output
        self.assertFalse(b.exists())
        self.assertEqual((self.root / "b.mkv").read_bytes(), b"\0" * 100_000)
        self.assertEqual({r[0] for r in ledger(self.root).values()}, {"deleted"})
        self.assertEqual((self.ffmpeg.gpu("a.mkv"), self.ffmpeg.gpu("b.mp4")), ([False], [False]))
        self.assertNotIn("errors reading the source", self.log())

    def test_gpu_still_decodes_where_no_original_is_deleted(self):
        vr = self.write(self.root / "VR" / "c broken.mkv", SRC_BYTES + b"c")  # VR: backed up despite --delete-original
        self.assertIsNone(self.run_folder("--delete-original"))  # as on main: the GPU says nothing of the damage
        self.assertEqual(self.ffmpeg.gpu(vr.name), [True])
        self.assertEqual((self.tmp / "Videos_orig" / "VR" / "c broken.mkv").read_bytes(), SRC_BYTES + b"c")
        b = self.write(self.root / "b broken.mp4", SRC_BYTES + b"b")  # the default backup
        self.assertIsNone(self.run_folder())
        self.assertEqual(self.ffmpeg.gpu(b.name), [True])
        self.assertEqual((self.tmp / "Videos_orig" / "b broken.mp4").read_bytes(), SRC_BYTES + b"b")
        self.assertNotIn("CPU decode (", self.log())
        t = self.write(self.tmp / "t broken.mp4", SRC_BYTES)  # --try never deletes its original
        self.assertEqual(self.main("--try", t, ffmpeg=self.ffmpeg, probe=av1_probe), 0)
        self.assertEqual(self.ffmpeg.gpu(t.name), [True])
        s = self.write(self.root / "s broken.mp4", SRC_BYTES + b"s")  # --no-hwdec: on the CPU already, no note
        self.assertEqual(self.run_folder("--delete-original", "--no-hwdec"), av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual((self.ffmpeg.gpu(s.name), s.read_bytes()), ([False], SRC_BYTES + b"s"))
        self.assertNotIn("CPU decode (", self.log())


# what real ffmpeg (N-122095, -loglevel error) wrote for the strict check (-err_detect explode) of an HEVC MP4 whose
# video packets 1-15 had all but the first third of each payload zeroed: the encode's decode wrote no line for it, and
# this check exited 0 (#37). The "[null @" lines are the discard muxer's, and not counted
EXPLODE_LOG = ("[vist#0:0/hevc @ 000001f550b19f00] [dec:hevc @ 000001f550bfee80] Decoding error: Invalid data found "
               "when processing input\r\n"
               "    Last message repeated 14 times\r\n"
               "[null @ 000001f552bf8fc0] Application provided invalid, non monotonically increasing dts to muxer in "
               "stream 0: 15 >= 12\r\n"
               "frame=  120 fps=0.0 q=-0.0 Lsize=N/A time=00:00:04.03 bitrate=N/A speed=16.6x "
               "elapsed=0:00:00.24    \r\n")


class StrictDecoderOnly:
    """A stand-in ffmpeg for #37: a file whose name has 'silent' has damage that the encode's decode writes no line for,
    as the HEVC decoder does for some damage, and the strict check (-err_detect explode) writes EXPLODE_LOG for it and
    exits 0. 'failcheck': the strict check exits 1 with no line. 'broken': the encode itself writes BROKEN_LOG.
    interrupt: a Ctrl+C in the strict check of a file whose name has it.
    calls: (file name, 'check' or 'encode') of each run."""
    strict_check = True

    def __init__(self, interrupt=None):
        self.calls, self.interrupt = [], interrupt

    def __call__(self, cmd, logfile):
        src = Path(cmd[cmd.index("-i") + 1])
        if "-err_detect" in cmd:
            self.calls.append((src.name, "check"))
            if self.interrupt and self.interrupt in src.name:
                raise KeyboardInterrupt
            write_log(cmd, logfile, EXPLODE_LOG if "silent" in src.name else "")
            return 1 if "failcheck" in src.name else 0
        self.calls.append((src.name, "encode"))
        write_log(cmd, logfile, BROKEN_LOG if "broken" in src.name else SOUND_LOG)
        Path(cmd[-1]).write_bytes(b"\0" * 100_000)
        return 0

    def runs(self, name):
        return [k for n, k in self.calls if n == name]


class StrictCheck(Run):
    """#37: damage the encode's decode writes no line for (common in HEVC) let --delete-original delete or replace the
    original. An original the run deletes or replaces, from an encode with no error reading the source, is now decoded
    once more with -err_detect explode; its lines, or a check that fails without one, keep the original at its own path
    as the encode's own errors do (#31's path: source_errors, originals.tsv 'source', exit code 4, listed again later).
    ffmpeg can exit 0 after such errors: the lines decide. Runs that delete no original run no such check."""

    def setUp(self):
        super().setUp()
        self.ffmpeg = StrictDecoderOnly()

    def run_folder(self, *extra, ffmpeg=None):
        return self.main(self.root, "--no-estimate", "--min-free-gb", "0", *extra, ffmpeg=ffmpeg or self.ffmpeg,
                         probe=av1_probe)

    def test_damage_only_the_strict_check_reports_keeps_its_original_and_the_rest_convert(self):
        for opts in (("--encoder", "svt", "--delete-original"), ("--delete-original",)):  # auto picks NVENC here
            with self.subTest(opts):
                self.root = self.tmp / "-".join(opts) / "Videos"
                self.ffmpeg.calls.clear()
                mkv = self.write(self.root / "a silent.mkv", SRC_BYTES + b"a")
                mp4 = self.write(self.root / "b silent.mp4", SRC_BYTES + b"b")
                c, d = self.write(self.root / "c.mkv", SRC_BYTES + b"c"), self.write(self.root / "d.mp4", SRC_BYTES)
                before = {p: sha(p) for p in (mkv, mp4)}
                codes = []
                for run in range(2):
                    codes.append(self.run_folder(*opts))
                    for p, h in before.items():  # at the same path, the same bytes, after each run
                        self.assertTrue(p.is_file(), f"{p.name} gone after run {run + 1}:\n{self.log()}")
                        self.assertEqual(sha(p), h, f"{p.name} changed after run {run + 1}")
                self.assertEqual(codes, [av1batch.SOURCE_ERRORS_EXIT, None])
                for p in (mkv, mp4, c, d):  # each encoded once and checked once; the second run neither
                    self.assertEqual(self.ffmpeg.runs(p.name), ["encode", "check"], p.name)
                rows = {r[0]: r for r in state_rows(self.root)}
                self.assertRegex(rows[mkv.name][6], r"^out_md5=[0-9a-f]{32} check_secs=\d+\.\d source_errors=1 "
                                                    r"original=source output=a silent\.av1\.mkv$")
                self.assertRegex(rows[mp4.name][6], r" source_errors=1 original=source output=b silent\.mkv$")
                self.assertEqual({k: v[0] for k, v in ledger(self.root).items()},
                                 {mkv.name: "source", mp4.name: "source", c.name: "deleted", d.name: "deleted"})
                self.assertEqual(c.read_bytes(), b"\0" * 100_000)  # replaced by its output, as before
                self.assertFalse(d.exists())
                for name in (c.name, d.name):
                    self.assertRegex(rows[name][6], r"^out_md5=[0-9a-f]{32} check_secs=\d+\.\d$")
                first, second = self.log().split("=== run start")[1:]
                self.assertEqual(first.count("    strict check (--delete-original): decoding the video once more on "
                                             "the CPU (-err_detect explode)\n"), 4)
                self.assertIn(f"original: kept at {mkv} (not deleted despite --delete-original: errors reading the "
                              "source)", first)
                self.assertIn("note: errors reading the source: ffmpeg reported 1 line (first: [vist#0:0/hevc @ "
                              "000001f550b19f00] [dec:hevc @ 000001f550bfee80] Decoding error: Invalid data found when "
                              "processing input; log: ", first)
                self.assertIn("a silent.mkv.check.log). The output may be missing parts", first)
                # the check's own time, apart from the encode's (secs and speed stay the encode's)
                self.assertEqual(len(re.findall(r"    strict check: \d+\.\d s, exit code 0, 1 error line\n", first)),
                                 2)
                self.assertEqual(len(re.findall(r"    strict check: \d+\.\d s, exit code 0, 0 error lines\n",
                                                first)), 2)
                self.assertIn("Result: 4 converted, 0 skipped, 0 failed (2 converted from a source with errors reading "
                              "it, originals kept); exit code 4", first)
                self.assertIn("2 files converted in earlier runs from a source with errors reading it", second)
                self.assertIn("b silent.mkv: 1 error line; original kept at b silent.mp4\n", second)

    def test_a_check_that_fails_without_a_line_keeps_the_original_as_unchecked(self):
        src = self.write(self.root / "x failcheck.mkv", SRC_BYTES)
        self.assertEqual(self.run_folder("--encoder", "svt", "--delete-original"), av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertRegex(state_rows(self.root)[-1][6], r" source_errors=unchecked original=source "
                                                       r"output=x failcheck\.av1\.mkv$")
        log = self.log()
        self.assertIn("(not deleted despite --delete-original: errors reading the source could not be checked)", log)
        # told apart from messages not all read
        self.assertIn("note: errors reading the source could not be checked (the strict check ended with exit code 1 "
                      "and no error line; log: ", log)
        self.assertNotIn("messages were not all read", log)
        self.assertIn("(1 converted without a check for errors reading the source, original kept); exit code 4", log)

    def test_an_encode_with_errors_keeps_its_original_without_the_check(self):
        src = self.write(self.root / "broken silent.mkv", SRC_BYTES)
        self.assertEqual(self.run_folder("--encoder", "svt", "--delete-original"), av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual(self.ffmpeg.runs(src.name), ["encode"])  # kept already: the encode's 3 lines
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertRegex(state_rows(self.root)[-1][6], r" source_errors=3 original=source ")
        self.assertNotIn("strict check", self.log())

    def test_no_check_where_no_original_is_deleted(self):
        # the default backup, a VR original without --delete-vr-original, --try: as on main, no check, and the silent
        # damage is not caught (the original is backed up or left as it is)
        b = self.write(self.root / "b silent.mp4", SRC_BYTES + b"b")
        self.assertIsNone(self.run_folder("--encoder", "svt"))
        vr = self.write(self.root / "VR" / "c silent.mkv", SRC_BYTES + b"c")
        self.assertIsNone(self.run_folder("--encoder", "svt", "--delete-original"))
        self.assertEqual((self.tmp / "Videos_orig" / "b silent.mp4").read_bytes(), SRC_BYTES + b"b")
        self.assertEqual((self.tmp / "Videos_orig" / "VR" / "c silent.mkv").read_bytes(), SRC_BYTES + b"c")
        t = self.write(self.tmp / "t silent.mp4", SRC_BYTES)
        self.assertEqual(self.main("--try", t, "--encoder", "svt", ffmpeg=self.ffmpeg, probe=av1_probe), 0)
        self.assertEqual([k for _, k in self.ffmpeg.calls], ["encode"] * 3)
        self.assertNotIn("strict check", self.log() + self.out)
        self.assertEqual(sorted(p.name for p in (self.root / ".av1batch" / "logs").iterdir()),
                         ["VR__c silent.mkv.log", "b silent.mp4.log"])

    def test_delete_dups_leaves_an_original_the_check_kept(self):
        src = self.write(self.root / "z" / "silent.ts", SRC_BYTES)
        self.assertEqual(self.run_folder("--encoder", "svt", "--delete-original"), av1batch.SOURCE_ERRORS_EXIT)
        self.write(self.root / "copy.ts", SRC_BYTES)  # the same bytes, at a shallower path: the copy kept by rank
        self.assertIsNone(self.run_folder("--find-dups"))
        for _ in range(2):
            self.run_folder("--encoder", "svt", "--delete-dups", "--delete-original", ffmpeg=fake_ffmpeg_sound)
            self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertIn("dup: kept z/silent.ts (same as copy.ts): original kept for errors reading the source",
                      self.log())
        self.assertNotIn("dup: deleted z/silent.ts", self.log())

    def test_interrupted_in_the_check_removes_the_output_and_leaves_the_original(self):
        src = self.write(self.root / "a silent.mkv", SRC_BYTES)
        code = self.run_folder("--encoder", "svt", "--delete-original", ffmpeg=StrictDecoderOnly(interrupt="silent"))
        self.assertEqual(code, 130)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertEqual(list(self.root.rglob("*" + av1batch.TMP_SUFFIX)), [])
        self.assertEqual([r[1] for r in state_rows(self.root)], [])
        self.assertIn("Interrupted. Partial output removed; re-run to resume.", self.log())

    def test_the_check_command_and_what_counts(self):
        vs = {"index": 2}
        cmd = av1batch.strict_check_cmd(Path("a.mp4"), vs)
        self.assertEqual(cmd[1:], ["-hide_banner", "-nostdin", "-loglevel", "error", "-stats", "-stats_period", "5",
                                   "-err_detect", "explode", "-threads", "4", "-i", "a.mp4", "-map", "0:2", "-f", "null",
                                   "-"])
        self.assertEqual(av1batch.strict_check_cmd(Path("a.AVI"), vs)[8:12],
                         ["-err_detect", "explode", "-fflags", "+genpts"])
        seen = [0, "", False]
        for line in re.split(r"[\r\n]", EXPLODE_LOG):
            av1batch.count_source_error(seen, line.strip())
        self.assertEqual(seen[:2], [1, "[vist#0:0/hevc @ 000001f550b19f00] [dec:hevc @ 000001f550bfee80] Decoding "
                                       "error: Invalid data found when processing input"])
        # only the discard muxer's timestamp note is left out: any other "[null @" line counts, in any log
        for line, n in (("[null @ 0x55d0c1a2b3c0] Application provided invalid, non monotonically increasing dts to "
                         "muxer in stream 0: 7 >= 7", 0),
                        ("[null @ 000001f552bf8fc0] pts (12) < dts (15) in stream 0", 1),
                        ("[null @ 000001f552bf8fc0] Application provided invalid, non monotonically increasing dts to "
                         "muxer in stream 0: 15 >= 12 (more)", 1)):
            seen = [0, "", False]
            av1batch.count_source_error(seen, line)
            self.assertEqual(seen[0], n, line)

    def test_the_note_tells_a_failed_check_from_messages_not_all_read(self):
        log = Path("x.check.log")
        self.assertIn("(the strict check ended with exit code 1 and no error line; log: x.check.log)",
                      av1batch.source_errors_note(0, "", log, False, 1))
        self.assertIn("(ffmpeg's messages were not all read; log: x.check.log)",
                      av1batch.source_errors_note(0, "", log, False))


def utf8_len(s):
    return len(s.encode())


class NameCapped(StrictDecoderOnly):
    """StrictDecoderOnly on a file system that refuses a file name over 255 bytes, as Linux file systems do."""

    def __call__(self, cmd, logfile):
        if utf8_len(Path(logfile).name) > 255:
            raise OSError(errno.ENAMETOOLONG, "File name too long", str(logfile))
        return super().__call__(cmd, logfile)


class LogNames(Run):
    """#37 (PR #53, review 1): a log is named after the file's path in the folder (its / as __), cut from the front to
    251 bytes of UTF-8 so that '.log' fits in the 255-byte cap on file names. The strict check's '.check.log' took the
    same cut, so a cut name of 246 to 251 bytes gave a check log name of 256 to 261: on a file system that refuses
    it, the run stopped with the original in place, a temp output left and no state row. Now each suffix cuts the
    name to fit (log_file); the .log keeps its name, and a name cut further ends with a short hash of the path."""

    def bodies(self):
        """rel -> the bytes of its cut .log name without '.log': 245 to 251 bytes, from Korean (3 bytes), a 4-byte
        char and ASCII, with the path's / between folder and file."""
        out = {}
        for want in range(245, 252):
            for char in ("가", "😀"):
                for tail in ("x.mkv", "😀.mkv", "가😀.mkv"):
                    head = want - 2 - utf8_len(tail)  # folder bytes; '__' takes 2
                    rel = char * (head // utf8_len(char)) + "a" * (head % utf8_len(char)) + "/" + tail
                    self.assertEqual(utf8_len(rel.replace("/", "__")), want, rel)
                    out[rel] = want
        return out

    def test_each_suffix_fits_and_the_log_keeps_its_name(self):
        old = lambda rel: rel.replace("/", "__")[-150:].encode()[-251:].decode(errors="ignore") + ".log"
        for rel, n in self.bodies().items():
            with self.subTest(rel=rel, bytes=n):
                self.assertEqual(av1batch.log_file(self.tmp, rel), self.tmp / old(rel))
                for suffix in (".check.log", ".cpu.log", ".svt.log"):
                    name = av1batch.log_file(self.tmp, rel, suffix).name
                    self.assertLessEqual(utf8_len(name), 255, name)
                    self.assertTrue(name.endswith(suffix))
                    if n + utf8_len(suffix) <= 255:  # as before: the .log's name with this suffix
                        self.assertEqual(name, old(rel)[:-4] + suffix)
                    else:
                        self.assertRegex(name, r"~[0-9a-f]{8}" + re.escape(suffix) + "$")
        # a short path keeps the names it had
        self.assertEqual(av1batch.log_file(self.tmp, "a/b c.mp4", ".check.log").name, "a__b c.mp4.check.log")

    def test_two_cut_names_that_meet_get_apart(self):
        long = "가" * 80
        # the same last 245 bytes: one .check.log without the hash
        a, b = av1batch.log_file(self.tmp, f"A/{long}/x.mkv", ".check.log"), \
            av1batch.log_file(self.tmp, f"B/{long}/x.mkv", ".check.log")
        self.assertNotEqual(a, b)
        # the same last 251 bytes: the .log names meet, as before; the check logs do not
        c, d = f"{'가' * 60}/{long}/x.mkv", f"{'나' * 60}/{long}/x.mkv"
        self.assertEqual(av1batch.log_file(self.tmp, c), av1batch.log_file(self.tmp, d))
        self.assertNotEqual(av1batch.log_file(self.tmp, c, ".check.log"), av1batch.log_file(self.tmp, d, ".check.log"))

    def test_a_long_korean_path_is_checked_and_the_run_goes_on(self):
        # review 1's case: folder 240 bytes, file 5 bytes; cut name 247 bytes, .log 251, .check.log was 257
        long = "가" * 80
        sound = self.write(self.root / long / "x.mkv", SRC_BYTES + b"x")
        silent = self.write(self.root / "A" / long / "x silent.mkv", SRC_BYTES + b"s")  # the same tail as B's
        other = self.write(self.root / "B" / long / "x silent.mkv", SRC_BYTES + b"o")
        nxt = self.write(self.root / "z.mp4", SRC_BYTES + b"z")
        ffmpeg = NameCapped()
        code = self.main(self.root, "--no-estimate", "--min-free-gb", "0", "--encoder", "svt", "--delete-original",
                         ffmpeg=ffmpeg, probe=av1_probe)
        self.assertEqual(code, av1batch.SOURCE_ERRORS_EXIT)
        self.assertEqual(sorted(ffmpeg.calls), sorted([(n, k) for n in ("x.mkv", "x silent.mkv", "x silent.mkv", "z.mp4")
                                                       for k in ("encode", "check")]))
        self.assertEqual(sound.read_bytes(), b"\0" * 100_000)  # replaced by its output
        self.assertFalse(nxt.exists())  # the next file: converted, its original deleted
        self.assertEqual(silent.read_bytes(), SRC_BYTES + b"s")  # kept: the check's line
        self.assertEqual(other.read_bytes(), SRC_BYTES + b"o")
        self.assertEqual(list(self.root.rglob("*" + av1batch.TMP_SUFFIX)), [])
        rows = {r[0]: r for r in state_rows(self.root)}
        self.assertEqual({rel: r[1] for rel, r in rows.items()},
                         {f"{long}/x.mkv": "done", f"A/{long}/x silent.mkv": "done",
                          f"B/{long}/x silent.mkv": "done", "z.mp4": "done"})
        logs = sorted((self.root / ".av1batch" / "logs").iterdir())
        self.assertTrue(all(utf8_len(p.name) <= 255 for p in logs), [utf8_len(p.name) for p in logs])
        checks = [p for p in logs if p.name.endswith(".check.log")]
        self.assertEqual(len(checks), 4)  # A's and B's apart, though their cut names are the same
        self.assertIn(f"{long}__x.mkv.log", [p.name for p in logs])  # the .log as before
        self.assertIn("Result: 4 converted, 0 skipped, 0 failed (2 converted from a source with errors reading "
                      "it, originals kept); exit code 4", self.log())


class FailingPipe:
    """A child's stderr pipe whose reads fail (OSError) once `after` bytes have been read, or at its end when after is
    None (the child has finished and exited 0 by then)."""

    def __init__(self, pipe, after):
        self.pipe, self.after, self.read_bytes = pipe, after, 0

    def read(self, n=-1):
        if self.after is not None and self.read_bytes >= self.after:
            raise OSError(5, "Input/output error")
        data = self.pipe.read(n)
        if not data and self.after is None:
            raise OSError(5, "Input/output error")
        self.read_bytes += len(data)
        return data

    def close(self):
        self.pipe.close()


# a child playing ffmpeg: writes a 100,000-byte output, then its stats line for up to 10 s (or exits at once, 'quick')
PLAYS_FFMPEG = ("import sys, time\nopen(sys.argv[1], 'wb').write(bytes(100000))\n"
                "for i in range(1 if sys.argv[2] == 'quick' else 200):\n"
                "    sys.stderr.write('frame=%d fps=30\\r' % i); sys.stderr.flush()\n"
                "    time.sleep(0 if sys.argv[2] == 'quick' else 0.05)\n")


class StderrReadFails(Run):
    """#35: reading ffmpeg's stderr failing (OSError from the pipe) ended the run with a traceback and exit code 1, with
    no Result line. ffmpeg is now ended, the attempt counts as failed (as an ffmpeg error does), and the run goes on to
    the next file. The original of that file is not deleted, moved or replaced, and no output of it is committed: the
    real child below has written a whole output when the read fails."""

    def setUp(self):
        super().setUp()
        self.children = []

    def popen(self, after):
        real = subprocess.Popen

        def popen(*a, **kw):
            p = real(*a, **kw)
            p.stderr = FailingPipe(p.stderr, after)
            self.children.append(p)
            self.addCleanup(p.stderr.close)
            return p
        return popen

    def ffmpeg(self, names, after=20):
        """A stand-in that runs the real run_ffmpeg on a child playing ffmpeg; for the sources in names, the pipe of
        its stderr fails."""
        def run(cmd, logfile):
            src = Path(cmd[cmd.index("-i") + 1])
            child = [sys.executable, "-c", PLAYS_FFMPEG, cmd[-1], "quick" if src.name not in names or after is None
                     else "slow"]
            if src.name not in names:
                return REAL_RUN_FFMPEG(child, logfile)
            with mock.patch.object(av1batch.subprocess, "Popen", self.popen(after)):
                return REAL_RUN_FFMPEG(child, logfile)
        return run

    def test_run_ffmpeg_ends_the_child_and_returns_a_failure(self):
        log = self.tmp / "ffmpeg.log"
        for after in (20, None):  # while the child writes on; at the end of a child that exited 0
            with self.subTest(after=after), redirect_stdout(io.StringIO()) as out:
                self.children.clear()
                with mock.patch.object(av1batch.subprocess, "Popen", self.popen(after)):
                    rc = REAL_RUN_FFMPEG([sys.executable, "-c", PLAYS_FFMPEG, str(self.tmp / "out.mkv"),
                                          "slow" if after else "quick"], log)
                self.assertNotEqual(rc, 0)
                self.assertIsNotNone(self.children[0].poll())  # the child has ended
                self.assertEqual(av1batch.source_errors(log)[2], False)  # not checked to its end
                self.assertIn("av1batch: reading ffmpeg's messages failed", log.read_text(errors="replace"))
                self.assertIn("reading ffmpeg's messages failed", out.getvalue())

    def test_folder_run_records_a_failure_keeps_the_original_and_goes_on(self):
        # SVT deleting and backing up; NVENC with GPU decode, retried with CPU decode; auto picking NVENC, deleting
        # (CPU decode), retried with SVT. Every attempt of a and m fails the same way
        for opts in (("--encoder", "svt", "--delete-original"), ("--encoder", "svt"), ("--encoder", "nvenc"),
                     ("--delete-original",)):
            for after in (20, None):
                with self.subTest(opts=opts, after=after):
                    self.root = self.tmp / f"{'-'.join(opts)} {after}" / "Videos"
                    a = self.write(self.root / "a.mkv", SRC_BYTES + b"a")  # an MKV: its output would take its name
                    m = self.write(self.root / "m.mp4", SRC_BYTES + b"m")
                    z = self.write(self.root / "z.mp4", SRC_BYTES)  # converted after them, as usual
                    ffmpeg = self.ffmpeg({"a.mkv", "m.mp4"}, after)
                    code = self.main(self.root, "--no-estimate", "--min-free-gb", "0", *opts, ffmpeg=ffmpeg,
                                     probe=av1_probe)
                    self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
                    for src, data in ((a, SRC_BYTES + b"a"), (m, SRC_BYTES + b"m")):
                        self.assertEqual(src.read_bytes(), data)
                    backup = self.root.with_name("Videos_orig")
                    self.assertFalse((backup / "a.mkv").exists() or (backup / "m.mp4").exists())
                    left = sorted(p.name for p in self.root.iterdir() if p.is_file())
                    self.assertEqual(left, ["a.mkv", "m.mp4", "z.mkv"])  # no temp output, no output of a or m
                    rows = {r[0]: r[1] for r in state_rows(self.root)}
                    self.assertEqual(rows, {"a.mkv": "fail", "m.mp4": "fail", "z.mp4": "done"})
                    self.assertEqual(set(ledger(self.root)), {"z.mp4"})  # no record of where a or m went
                    if "--delete-original" in opts:
                        self.assertFalse(z.exists())
                    else:
                        self.assertEqual((backup / "z.mp4").read_bytes(), SRC_BYTES)
                    log = self.log()
                    self.assertIn("reading ffmpeg's messages failed", log)
                    self.assertIn("Result: 1 converted, 0 skipped, 2 failed; exit code 3", log)
                    self.assertNotIn("Traceback", self.out)
                    for p in self.children:
                        self.assertIsNotNone(p.poll())

    def test_try_fails_and_leaves_the_original(self):
        src = self.write(self.root / "a.mp4", SRC_BYTES)
        out_dir = self.root / av1batch.TRIAL_DIR
        for after in (20, None):
            with self.subTest(after=after):
                self.assertEqual(self.main("--try", src, "--encoder", "svt", ffmpeg=self.ffmpeg({"a.mp4"}, after),
                                           probe=av1_probe), av1batch.FAILED_EXIT)
                self.assertEqual(src.read_bytes(), SRC_BYTES)
                self.assertEqual(sorted(p.name for p in out_dir.iterdir() if p.suffix == ".mkv"), [])
                self.assertIn("reading ffmpeg's messages failed", self.out)
                self.assertIn("FAIL: ffmpeg rc=", self.out)


def ended(p):
    """True when child p has ended: on Windows its process handle is signalled. Popen's returncode can be set before
    that (a kill refused while the process is ending), so poll() alone does not tell (#43 review)."""
    if os.name == "nt":
        import _winapi
        return _winapi.WaitForSingleObject(int(p._handle), 0) == _winapi.WAIT_OBJECT_0
    return p.poll() is not None


class FailingWrites:
    """A file or terminal whose write (method 'write') or flush ('flush') raises OSError once armed(data, n) has held
    for a write, n counting the writes."""

    def __init__(self, f, method, armed):
        self.f, self.method, self.armed, self.n, self.on = f, method, armed, 0, False

    def write(self, data):
        self.n += 1
        self.on = self.on or self.armed(data, self.n)
        if self.on and self.method == "write":
            raise OSError(28, "No space left on device")
        return self.f.write(data)

    def flush(self):
        if self.on and self.method == "flush":
            raise OSError(28, "No space left on device")
        return self.f.flush()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.f.close()

    def __getattr__(self, name):
        return getattr(self.f, name)


class ChildEndedFirst(Run):
    """#42: 1, writing the log or the terminal failing (OSError) was reported as reading ffmpeg's messages failing
    and counted as a failed encode (exit code 3); before #35 it ended the run with the error, as it does again, and
    ffmpeg is now ended before the error goes on. 2, reading failed and ending ffmpeg then failed (kill raised
    PermissionError) or was interrupted (Ctrl+C at the kill or the wait): the caller went on, and removed the temp
    output, while the child still ran (WinError 32 on Windows, exit code 1, the temp output left). Now run_ffmpeg
    returns, or passes the error on, only once the child has ended."""

    popen = StderrReadFails.popen

    def setUp(self):
        super().setUp()
        self.children = []

    @staticmethod
    def child(out, mode):
        """A child playing ffmpeg for 10 s ('slow') or 2 s ('short')."""
        return [sys.executable, "-c", PLAYS_FFMPEG.replace("200", "40") if mode == "short" else PLAYS_FFMPEG, str(out),
                "slow"]

    def run_child(self, mode, log):
        """The real run_ffmpeg on a child: what it returned or raised, and whether each child had ended by then."""
        try:
            result = REAL_RUN_FFMPEG(self.child(self.tmp / "out.mkv", mode), log)
        except (OSError, KeyboardInterrupt) as e:
            result = e
        return result, [ended(p) for p in self.children]

    def test_write_errors_are_not_called_read_errors_and_end_the_child(self):
        log = self.tmp / "ffmpeg.log"
        real_open = open
        for target, method, armed in (("log", "write", lambda d, n: n > 30), ("log", "flush", lambda d, n: n > 1),
                                      ("terminal", "write", lambda d, n: "frame=" in d)):
            with self.subTest(target=target, method=method):
                self.children.clear()
                out = io.StringIO()
                term = FailingWrites(out, method, armed) if target == "terminal" else out
                opener = (lambda *a, **kw: FailingWrites(real_open(*a, **kw), method, armed)) if target == "log" \
                    else real_open
                with mock.patch.object(av1batch.subprocess, "Popen", self.popen(10 ** 9)), \
                        mock.patch.object(av1batch, "open", opener, create=True), redirect_stdout(term):
                    result, ended = self.run_child("slow", log)
                self.assertIsInstance(result, OSError)
                self.assertEqual(result.errno, 28)
                self.assertEqual(ended, [True])
                self.assertNotIn("reading ffmpeg's messages failed", out.getvalue() + log.read_text(errors="replace"))

    def popen_ending_fails(self, how):
        """Children whose stderr fails after 20 bytes, and whose ending fails once: how is 'kill' (PermissionError,
        the child goes on), 'ctrl+c at kill' or 'ctrl+c at wait' (KeyboardInterrupt before it acts)."""
        failing = self.popen(20)

        def popen(*a, **kw):
            p = failing(*a, **kw)
            real_kill, real_wait, once = p.kill, p.wait, []

            def kill():
                if not once and how in ("kill", "ctrl+c at kill"):
                    once.append(1)
                    if how == "kill":
                        raise PermissionError(13, "Access is denied")
                    raise KeyboardInterrupt
                return real_kill()

            def wait(*wa, **wkw):
                if not once and how == "ctrl+c at wait":
                    once.append(1)
                    raise KeyboardInterrupt
                return real_wait(*wa, **wkw)
            p.kill, p.wait = kill, wait
            return p
        return popen

    def test_ending_the_child_fails_or_is_interrupted_after_a_read_error(self):
        log = self.tmp / "ffmpeg.log"
        for how in ("kill", "ctrl+c at kill", "ctrl+c at wait"):
            with self.subTest(how=how), redirect_stdout(io.StringIO()):
                self.children.clear()
                with mock.patch.object(av1batch.subprocess, "Popen", self.popen_ending_fails(how)):
                    result, ended = self.run_child("short" if how == "kill" else "slow", log)
                self.assertEqual(ended, [True])
                if how == "kill":  # waited for the child to end by itself, and failed the attempt
                    self.assertIsInstance(result, int)
                    self.assertNotEqual(result, 0)
                else:
                    self.assertIsInstance(result, KeyboardInterrupt)

    def test_folder_run_keeps_the_original_and_removes_the_temp_output_after_the_child(self):
        for how in ("kill", "ctrl+c at kill"):
            with self.subTest(how=how):
                self.children.clear()
                self.root = self.tmp / how / "Videos"
                a = self.write(self.root / "a.mkv", SRC_BYTES + b"a")
                running = []  # whether a child still ran when run_ffmpeg gave the caller back control

                def ffmpeg(cmd, logfile):
                    with mock.patch.object(av1batch.subprocess, "Popen", self.popen_ending_fails(how)):
                        try:
                            return REAL_RUN_FFMPEG(self.child(cmd[-1], "short" if how == "kill" else "slow"), logfile)
                        finally:
                            running.append(not all(ended(p) for p in self.children))
                code = self.main(self.root, "--encoder", "svt", "--delete-original", "--no-estimate",
                                 "--min-free-gb", "0", ffmpeg=ffmpeg, probe=av1_probe)
                self.assertEqual(running, [False])
                self.assertEqual(code, av1batch.FAILED_EXIT if how == "kill" else 130, self.out)
                self.assertNotIn("Traceback", self.out)
                self.assertEqual(a.read_bytes(), SRC_BYTES + b"a")
                self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.is_file()), ["a.mkv"])


# a child playing ffmpeg that holds its output open until it exits, as ffmpeg does, for argv[2] x 0.05 s
HOLDS_OUTPUT = ("import sys, time\nf = open(sys.argv[1], 'wb'); f.write(bytes(100000)); f.flush()\n"
                "for i in range(int(sys.argv[2])):\n"
                "    sys.stderr.write('frame=%d fps=30\\r' % i); sys.stderr.flush(); time.sleep(0.05)\n")


@unittest.skipUnless(os.name == "nt", "Popen takes a cached exit code only on Windows (TerminateProcess refused)")
class ChildHandleEnded(Run):
    """#43 review finding 1: on Windows, a kill refused while ffmpeg is ending (ERROR_ACCESS_DENIED) makes Popen take
    the exit code from GetExitCodeProcess; wait() and poll() then return at once although the process has not ended
    and still holds its output open. end_child returned, and the caller's removal of the temp output failed (WinError
    32, exit code 1, the temp output left). The review hit it with real SVT: the read fails, the first wait is
    interrupted, and the kill asked again is refused. Here the children hold their output open, ending takes them a
    while (the end asked for leaves them running, ~2 s), and a refused kill sets returncode as CPython does.
    The earlier tests missed it: their children did not hold the output open (an early removal still worked), they
    took poll() for ended, and the folder test did not interrupt the wait."""

    def setUp(self):
        super().setUp()
        self.children = []

    def popen(self, case):
        """case: 'wait interrupted' (read fails; the first wait gets Ctrl+C; a kill asked again is refused), 'kill
        refused' (read fails; the first kill is refused, exit code cached) or 'second ctrl+c' (Ctrl+C while reading,
        then again during the wait; a kill asked after the terminate is refused)."""
        real = subprocess.Popen

        def popen(*a, **kw):
            p = real(*a, **kw)
            self.children.append(p)
            pipe, n, asked, waits = p.stderr, [0], [], []

            class Pipe:
                def read(self, size=-1):
                    if n[0] >= 20:
                        if case == "second ctrl+c":
                            raise KeyboardInterrupt
                        raise OSError(5, "Input/output error")
                    data = pipe.read(size)
                    n[0] += len(data)
                    return data

                def close(self):
                    pipe.close()
            p.stderr = Pipe()
            self.addCleanup(pipe.close)
            real_wait = p.wait

            def end():  # asked to end: the process is ending (it runs out its ~2 s); asked again, refused
                if asked or case == "kill refused":
                    p.returncode = 1  # what CPython's terminate() does on ERROR_ACCESS_DENIED once it has an exit code
                asked.append(1)

            def wait(*wa, **wkw):
                if not waits and case in ("wait interrupted", "second ctrl+c"):
                    waits.append(1)
                    raise KeyboardInterrupt
                return real_wait(*wa, **wkw)
            p.kill = p.terminate = end
            p.wait = wait
            return p
        return popen

    def ffmpeg(self, case):
        def run(cmd, logfile):
            child = [sys.executable, "-c", HOLDS_OUTPUT, cmd[-1], "40"]
            with mock.patch.object(av1batch.subprocess, "Popen", self.popen(case)):
                return REAL_RUN_FFMPEG(child, logfile)
        return run

    def test_folder_run_removes_the_temp_output_once_the_child_has_ended(self):
        for case, code in (("wait interrupted", 130), ("kill refused", av1batch.FAILED_EXIT), ("second ctrl+c", 130)):
            with self.subTest(case):
                self.children.clear()
                self.root = self.tmp / case / "Videos"
                a = self.write(self.root / "a.mkv", SRC_BYTES + b"a")
                got = self.main(self.root, "--encoder", "svt", "--delete-original", "--no-estimate", "--min-free-gb",
                                "0", ffmpeg=self.ffmpeg(case), probe=av1_probe)
                self.assertEqual(got, code, self.out)
                self.assertNotIn("Traceback", self.out)
                self.assertEqual([ended(p) for p in self.children], [True])
                self.assertEqual(a.read_bytes(), SRC_BYTES + b"a")
                self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.is_file()), ["a.mkv"])  # removed

    def test_try_removes_its_files_once_the_child_has_ended(self):
        for case, code in (("wait interrupted", 130), ("kill refused", av1batch.FAILED_EXIT), ("second ctrl+c", 130)):
            with self.subTest(case):
                self.children.clear()
                src = self.write(self.tmp / case / "a.mp4", SRC_BYTES)
                got = self.main("--try", src, "--encoder", "svt", ffmpeg=self.ffmpeg(case), probe=av1_probe)
                self.assertEqual(got, code, self.out)
                self.assertNotIn("Traceback", self.out)
                self.assertEqual([ended(p) for p in self.children], [True])
                self.assertEqual(src.read_bytes(), SRC_BYTES)
                out_dir = src.parent / av1batch.TRIAL_DIR
                self.assertEqual(sorted(p.name for p in out_dir.iterdir() if p.suffix == ".mkv"), [])


def nvenc_works():
    """True when this machine's ffmpeg encodes with av1_nvenc (an NVIDIA GPU with an AV1 encoder)."""
    return bool(FFMPEG and FFPROBE) and av1batch.probe_encoder("nvenc")[0]


@unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg and ffprobe (PATH or AV1BATCH_FFDIR)")
class GpuDecodeDamageRealFFmpeg(Tmp):
    """#34 with real ffmpeg on an NVIDIA GPU, the whole script as a user runs it (--encoder auto picks NVENC): the two
    damaged sources of the issue, made as PR #33's review made them, keep their originals through a second run; a
    sound MP4 is converted and its original deleted as before, and a sound MKV is replaced by its output in place (#38).
    (RTX 4060, ffmpeg n9.1: with GPU decode both damaged files gave no error line and their originals were replaced and
    deleted.) Skipped where NVENC does not encode."""

    def setUp(self):
        super().setUp()
        if not nvenc_works():
            self.skipTest("needs an NVIDIA GPU that encodes AV1 (av1_nvenc)")
        self.root = self.tmp / "Videos"
        self.root.mkdir()
        good = self.tmp / "good.mkv"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3", "-f",
                        "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3", "-c:v", "libx264", "-pix_fmt",
                        "yuv420p", "-preset", "ultrafast", "-qp", "0", "-g", "30", "-c:a", "aac", str(good)], check=True)
        subprocess.run([FFMPEG, "-v", "error", "-i", str(good), "-c", "copy", str(self.root / "sound.mp4")], check=True)
        shutil.copyfile(good, self.root / "intact.mkv")  # a sound MKV: its output takes its name
        packets = lambda p: json.loads(subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pos,size", "-of", "json", str(p)],
            capture_output=True, text=True, check=True).stdout)["packets"]
        # a slice partly damaged: from the 76th video packet on, all but the first third of each payload zeroed
        data = bytearray(good.read_bytes())
        for p in packets(good)[75:]:
            start, size = int(p["pos"]) + 4, int(p["size"])  # past the 4-byte block header
            data[start + size // 3:start + size] = bytes(size - size // 3)
        (self.root / "slice.mkv").write_bytes(bytes(data))
        # a TS whose last video packet is cut short: the first 163 of 180 video packets, less 40 TS packets at the end
        full = self.tmp / "full.ts"
        subprocess.run([FFMPEG, "-v", "error", "-stream_loop", "1", "-i", str(good), "-c", "copy", "-f", "mpegts",
                        str(full)], check=True)
        (self.root / "partial.ts").write_bytes(full.read_bytes()[:int(packets(full)[163]["pos"]) - 188 * 40])
        self.damaged = {n: (self.root / n).read_bytes() for n in ("slice.mkv", "partial.ts")}
        for p in self.root.iterdir():  # above the floor for a folder run
            self.assertGreater(p.stat().st_size, av1batch.MIN_BYTES, p.name)

    def test_damaged_sources_keep_their_originals_and_a_sound_file_converts(self):
        codes = []
        for run in range(2):
            r = subprocess.run([sys.executable, str(delete_on_script()), str(self.root), "--delete-original",
                                "--preset", "12", "--no-estimate", "--min-free-gb", "0"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            codes.append(r.returncode)
            for name, data in self.damaged.items():  # before: slice.mkv replaced by its output, partial.ts deleted
                self.assertEqual((self.root / name).read_bytes(), data, f"{name} after run {run + 1}:\n{r.stdout}")
            if run == 0:
                self.assertIn("encoder=nvenc", r.stdout)
                self.assertIn("Result: 4 converted, 0 skipped, 0 failed (2 converted from a source with errors reading "
                              "it, originals kept); exit code 4", r.stdout)
                self.assertIn("CPU decode (--delete-original)", r.stdout)
        self.assertEqual(codes, [av1batch.SOURCE_ERRORS_EXIT, 0])
        rows = {r[0]: r for r in state_rows(self.root)}
        self.assertRegex(rows["slice.mkv"][6], r" source_errors=\d+ original=source output=slice\.av1\.mkv$")
        self.assertRegex(rows["partial.ts"][6], r" source_errors=\d+ original=source output=partial\.mkv$")
        for name in ("sound.mp4", "intact.mkv"):
            self.assertEqual(rows[name][1], "done")
            self.assertNotIn("source_errors", rows[name][6])
        self.assertFalse((self.root / "sound.mp4").exists())  # deleted, as before
        self.assertEqual({k: v[0] for k, v in ledger(self.root).items() if k in ("sound.mp4", "intact.mkv")},
                         {"sound.mp4": "deleted", "intact.mkv": "deleted"})
        self.assertFalse((self.root / "intact.av1.mkv").exists())  # the output took the original's name, in place
        for name in ("slice.av1.mkv", "partial.mkv", "sound.mkv", "intact.mkv"):
            self.assertEqual(av1batch.main_video(av1batch.probe(self.root / name))["codec_name"], "av1")


def has_encoder(name):
    r = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True)
    return any(line.split()[1:2] == [name] for line in r.stdout.splitlines())


@unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg and ffprobe (PATH or AV1BATCH_FFDIR)")
class StrictCheckRealFFmpeg(Tmp):
    """#37 with real ffmpeg, the whole script as a user runs it (--encoder svt --delete-original): an HEVC MKV whose
    last video packet has all but the first third of its payload zeroed, and an MP4 of the same stream with packets
    1-15 zeroed that way, give no error line when decoded as the encode decodes them; -err_detect explode writes error
    lines for both and still exits 0 (ffmpeg N-122095 and n9.1). Their originals are now kept at their own path; a
    sound HEVC MKV and a sound H.264 MP4 are converted and their originals deleted as before. Skipped without libx265
    (to make the HEVC files)."""

    def setUp(self):
        super().setUp()
        if not has_encoder("libx265"):
            self.skipTest("needs an ffmpeg with libx265 (to make the HEVC sources)")
        self.root = self.tmp / "Videos"
        self.root.mkdir()
        src = ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=2", "-f", "lavfi", "-i",
               "sine=frequency=440:sample_rate=48000:duration=2"]
        good = self.root / "sound.mkv"
        subprocess.run([FFMPEG, "-v", "error", *src, "-c:v", "libx265", "-preset", "veryfast", "-crf", "13", "-pix_fmt",
                        "yuv420p", "-g", "60", "-x265-params", "pools=4:log-level=error", "-c:a", "aac", str(good)],
                       check=True)
        subprocess.run([FFMPEG, "-v", "error", *src, "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt",
                        "yuv420p", "-c:a", "aac", str(self.root / "h264.mp4")], check=True)
        packets = json.loads(subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pos,size", "-of", "json",
             str(good)], capture_output=True, text=True, check=True).stdout)["packets"]

        def zeroed(which):
            data = bytearray(good.read_bytes())
            for p in which:
                start, size = int(p["pos"]) + 4, int(p["size"])  # past the 4-byte block header
                data[start + size // 3:start + size] = bytes(size - size // 3)
            return bytes(data)
        (self.root / "last.mkv").write_bytes(zeroed(packets[-1:]))
        front = self.tmp / "front.mkv"
        front.write_bytes(zeroed(packets[1:16]))
        subprocess.run([FFMPEG, "-v", "error", "-i", str(front), "-map", "0", "-c", "copy",
                        str(self.root / "front.mp4")], check=True)
        self.damaged = {n: (self.root / n).read_bytes() for n in ("last.mkv", "front.mp4")}
        for p in self.root.iterdir():  # above the floor for a folder run
            self.assertGreater(p.stat().st_size, av1batch.MIN_BYTES, p.name)

    def test_damage_only_explode_reports_keeps_its_original_and_sound_files_convert(self):
        for name in self.damaged:  # the shape of #37: no line without explode; lines, and still exit code 0, with it
            path = self.root / name
            vs = av1batch.main_video(av1batch.probe(path))
            plain = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-i", str(path), "-map",
                                    f"0:{vs['index']}", "-f", "null", "-"], capture_output=True, text=True)
            self.assertEqual((plain.returncode, plain.stderr), (0, ""), name)
            strict = subprocess.run(av1batch.strict_check_cmd(path, vs), capture_output=True, text=True)
            self.assertEqual(strict.returncode, 0, name)
            self.assertIn("Invalid data found when processing input", strict.stderr, name)
        r = subprocess.run([sys.executable, str(delete_on_script()), str(self.root), "--encoder", "svt",
                            "--preset", "12", "--delete-original", "--skip-codec", "none", "--no-estimate",
                            "--min-free-gb", "0", "--max-ratio", "2"],  # sizes of so short a file are not the point
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        for name, data in self.damaged.items():  # before: last.mkv replaced by its output, front.mp4 deleted
            self.assertEqual((self.root / name).read_bytes(), data, f"{name}:\n{r.stdout}")
        self.assertEqual(r.returncode, av1batch.SOURCE_ERRORS_EXIT, r.stdout + r.stderr)
        self.assertIn("Result: 4 converted, 0 skipped, 0 failed (2 converted from a source with errors reading it, "
                      "originals kept); exit code 4", r.stdout)
        rows = {r[0]: r for r in state_rows(self.root)}
        self.assertRegex(rows["last.mkv"][6], r" source_errors=\d+ original=source output=last\.av1\.mkv$")
        self.assertRegex(rows["front.mp4"][6], r" source_errors=\d+ original=source output=front\.mkv$")
        for name in ("sound.mkv", "h264.mp4"):
            self.assertEqual(rows[name][1], "done")
            self.assertNotIn("source_errors", rows[name][6])
        self.assertFalse((self.root / "h264.mp4").exists())  # deleted, as before
        self.assertFalse((self.root / "sound.av1.mkv").exists())  # the output took the original's name, in place
        for name in ("last.av1.mkv", "front.mkv", "sound.mkv", "h264.mkv"):
            self.assertEqual(av1batch.main_video(av1batch.probe(self.root / name))["codec_name"], "av1")


class SmallFiles(Run):
    """#27: files of 1,000,000 bytes or less are still left out, but a dry run and a real run say how many and why."""

    def setUp(self):
        super().setUp()
        self.write(self.root / "tiny.mp4", SRC_BYTES[:217_503])
        self.write(self.root / "exact.mp4", SRC_BYTES[:1_000_000])  # the boundary: left out
        self.write(self.root / "over.mp4", SRC_BYTES[:1_000_001])  # one byte more: converted

    def test_dry_run_says_how_many_are_left_out_and_why(self):
        self.assertIsNone(self.main(self.root, "--dry-run"))
        self.assertIn("1 files to process", self.out)
        self.assertIn("2 video files of 1,000,000 bytes or less left out", self.out)
        self.assertIn("over.mp4", self.out)
        self.assertNotIn("exact.mp4", self.out)
        self.assertNotIn("tiny.mp4", self.out)

    def test_run_says_it_in_the_log_and_the_result_line(self):
        self.assertIsNone(self.main(self.root, *CONV))
        log = self.log()
        self.assertIn("2 video files of 1,000,000 bytes or less left out", log)
        self.assertIn("Result: 1 converted, 0 skipped, 0 failed (2 files of 1,000,000 bytes or less left out); "
                      "exit code 0", log.strip().splitlines()[-1])
        self.assertEqual([r[0] for r in state_rows(self.root)], ["over.mp4"])
        self.assertEqual((self.root / "exact.mp4").read_bytes(), SRC_BYTES[:1_000_000])

    def test_one_file_and_an_earlier_failure_share_the_brackets(self):
        (self.root / "tiny.mp4").unlink()
        self.assertEqual(self.main(self.root, *CONV, ffmpeg=fail_on("over.mp4")), av1batch.FAILED_EXIT)
        self.write(self.root / "new.mp4", SRC_BYTES + b"n")
        self.assertIsNone(self.main(self.root, *CONV))
        self.assertIn("1 video file of 1,000,000 bytes or less left out", self.log())
        self.assertIn("Result: 1 converted, 0 skipped, 0 failed (1 failed in earlier runs, not retried: add "
                      "--retry-failed; 1 file of 1,000,000 bytes or less left out); exit code 0", self.log())

    def test_small_outputs_of_earlier_conversions_are_not_counted(self):
        (self.root / "tiny.mp4").unlink()
        (self.root / "exact.mp4").unlink()
        self.assertIsNone(self.main(self.root, *CONV))  # over.mkv: a 100,000-byte output
        self.assertIsNone(self.main(self.root, *CONV))
        self.assertTrue((self.root / "over.mkv").is_file())
        self.assertNotIn("left out", self.log())

    def test_try_still_converts_a_small_file(self):
        self.assertEqual(self.main("--try", self.root / "tiny.mp4"), 0)
        self.assertTrue((self.root / av1batch.TRIAL_DIR / "tiny.av1.mkv").is_file())


class OutputCheckRepeatedNote(unittest.TestCase):
    """A sound output failed its check with "decode at 0s: rc=0     Last message repeated 1 times" (0.5.0): the check
    leaves out the discard muxer's "[null @" timestamp notes, but not the count ffmpeg writes when it repeats one."""

    NOTE = ("[null @ 0000014ec6cac200] Application provided invalid, non monotonically increasing dts to muxer in "
            "stream 1: 11264 >= 11246\n")
    ERROR = "[mp3float @ 000002a1fa7078c0] Header missing\n"
    REPEAT = "    Last message repeated 1 times\n"

    def check(self, stderr, rc=0):
        done = SimpleNamespace(returncode=rc, stderr=stderr, stdout="")
        with mock.patch.object(av1batch.subprocess, "run", return_value=done):
            return av1batch.decode_errors("out.mkv", 100.0, False)

    def test_a_repeated_note_is_not_an_error(self):
        self.assertIsNone(self.check(self.NOTE + self.REPEAT))
        self.assertIsNone(self.check((self.NOTE + self.REPEAT) * 2))

    def test_a_repeated_error_is_still_an_error(self):
        self.assertEqual(self.check(self.ERROR + self.REPEAT), "decode at 0s: rc=0 " + self.ERROR.strip())

    def test_an_error_among_notes_is_still_an_error(self):
        note, error = self.NOTE + self.REPEAT, self.ERROR + self.REPEAT
        for text in (note + error, error + note):
            self.assertEqual(self.check(text), "decode at 0s: rc=0 " + self.ERROR.strip(), text)

    def test_a_failed_decode_with_only_notes_is_still_an_error(self):
        for text in (self.NOTE, self.NOTE + self.REPEAT):
            self.assertIn("decode at 0s: rc=1", self.check(text, rc=1) or "", text)


@unittest.skipUnless(FFMPEG and FFPROBE, "needs ffmpeg and ffprobe (PATH or AV1BATCH_FFDIR)")
class OutputCheckRepeatedNoteRealFFmpeg(Tmp):
    """The same with real ffmpeg: a sound H.264 + AAC MP4 whose audio times step back 12 packets partway, copied to MKV
    as a conversion copies its audio. No AV1 encode: whether the note appears depends on how the encoder's packets are
    interleaved with the audio (NVENC's gave it, SVT-AV1's did not)."""

    def setUp(self):
        super().setUp()
        mp4, self.mkv = self.tmp / "step.mp4", self.tmp / "step.mkv"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3", "-f", "lavfi", "-i",
                        "sine=r=48000:d=3", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "4", "-c:a", "aac",
                        "-bsf:a", "setts=ts='if(gte(N,20),TS-12*1024,TS)'", str(mp4)], capture_output=True, check=True)
        subprocess.run([FFMPEG, "-v", "error", "-i", str(mp4), "-c", "copy", str(self.mkv)], capture_output=True,
                       check=True)

    def check(self, path):
        """(decode_errors' answer, what ffmpeg wrote for it)."""
        real, wrote = subprocess.run, []

        def run(*args, **kwargs):
            r = real(*args, **kwargs)
            wrote.append(r.stderr)
            return r

        with mock.patch.object(av1batch.subprocess, "run", run):
            return av1batch.decode_errors(path, 3.0, False), "".join(wrote)

    def test_a_sound_file_passes_and_a_damaged_one_does_not(self):
        problem, wrote = self.check(self.mkv)
        self.assertIsNone(problem, wrote)
        if not re.search(r"^\[null @ .*\n +Last message repeated \d+ times", wrote, re.M):
            self.skipTest(f"this ffmpeg does not repeat the timestamp note here: {wrote!r}")
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pos,size", "-of",
                            "json", str(self.mkv)], capture_output=True, text=True, check=True)
        data = bytearray(self.mkv.read_bytes())
        for p in json.loads(r.stdout)["packets"][40:60]:  # past the 4-byte block header
            start = int(p["pos"]) + 4
            data[start:start + int(p["size"])] = b"\xff" * int(p["size"])
        broken = self.tmp / "broken.mkv"
        broken.write_bytes(bytes(data))
        problem, wrote = self.check(broken)
        self.assertIn("[null @", wrote)
        self.assertRegex(problem or "", r"^decode at 0s: rc=\d+ .*\[", wrote)
        self.assertNotIn("[null @", problem)


if __name__ == "__main__":
    unittest.main()
