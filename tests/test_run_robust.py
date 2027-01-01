"""#58, #75: a long folder run is not ended by one file, and tells of what it did not handle.

One file that is gone or cannot be read fails alone (M13, #58), a state.tsv that another program holds loses no result
(M13), video types that were passed over without a word are converted or counted (M14), a folder that is not there or is
the top of a drive is refused before anything is made (L1, L2), a file whose video could not be read can be tried again
(L3), a run that stops for want of space says so in its exit code (L5, L6), and a dry run says what a run will skip (L8).
What --delete-dups and --collect-vr look at stays as in 0.5.3.

Most tests use the stand-ins of test_file_loss and test_release_usability: no drive is filled, and no real drive's top is
read. The class with real ffmpeg makes short synthetic clips in a temp folder and is skipped without it.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import collections, contextlib, os, shutil, stat, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SCRIPTS, SRC_BYTES, fake_ffmpeg, fake_probe, junction, remove_junction, state_rows  # noqa
from test_public_review import CONV, FFPROBE, NEEDS_REAL, REAL, X264, has_encoders, make, run_script  # noqa: E402
from test_release_usability import FakeFFmpeg, Run  # noqa: E402
import av1batch  # noqa: E402

# what a folder run converted in 0.5.3, and so all that --delete-dups and --collect-vr may ever touch
TYPES_053 = {".mp4", ".m4v", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg", ".webm"}
NEW_TYPES = (".mts", ".m2t", ".trp", ".tp", ".3gp", ".3g2", ".asf", ".ogv", ".f4v")
Usage = collections.namedtuple("Usage", "total used free")


def raw(path):
    """path as Windows takes it unchanged, so a folder name can end in a space; elsewhere path itself."""
    return "\\\\?\\" + str(path) if os.name == "nt" else str(path)


def source_of(cmd):
    return Path(str(cmd[cmd.index("-i") + 1]))


class Robust(Run):
    """A folder of three files, handled in the order a, m, z (the biggest first). Trouble comes to m."""

    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, raw(self.tmp), True)
        self.out, self.data = "", {}
        for n, name in enumerate(("z.mp4", "m.mp4", "a.mp4")):
            self.add(name, n)
        self.m = self.root / "m.mp4"
        wait = mock.patch.object(av1batch, "STATE_WAIT", 0.001, create=True)
        wait.start()
        self.addCleanup(wait.stop)

    def add(self, rel, more=0):
        self.data[rel] = SRC_BYTES + rel.encode() + b"x" * 1000 * more
        return self.write(self.root / rel, self.data[rel])

    def at(self, name, do, then=fake_ffmpeg):
        """A stand-in ffmpeg that calls do() while it encodes the file of this name."""
        def ffmpeg(cmd, logfile):
            if source_of(cmd).name == name:
                do()
            return then(cmd, logfile)
        return ffmpeg

    def status(self):
        return {r[0]: r[1] for r in state_rows(self.root)}

    def backed_up(self):
        b = self.tmp / "Videos_orig"
        return {p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file()}

    def assertConverted(self, *rels):
        """Each has its output, and its original, byte for byte, in the backup folder."""
        for rel in rels:
            self.assertTrue((self.root / rel).with_suffix(".mkv").is_file(), rel + "\n" + self.out)
            self.assertEqual((self.tmp / "Videos_orig" / rel).read_bytes(), self.data[rel], rel)

    def assertNoTemps(self):
        self.assertEqual([p for p in self.root.rglob("*") if p.name.endswith(av1batch.TMP_SUFFIX)], [])


class NormalRun(Robust):
    def test_a_folder_without_trouble_ends_as_in_0_5_3(self):
        code = self.main(self.root, *CONV)
        self.assertIsNone(code, self.out)
        self.assertConverted("a.mp4", "m.mp4", "z.mp4")
        self.assertEqual(self.backed_up(), set(self.data))
        self.assertEqual([r[:2] for r in state_rows(self.root)], [["a.mp4", "done"], ["m.mp4", "done"], ["z.mp4", "done"]])
        self.assertIn("Result: 3 converted, 0 skipped, 0 failed; exit code 0", self.out)
        self.assertEqual(sorted(p.name for p in (self.root / ".av1batch").iterdir() if p.is_file()),
                         ["av1batch.log", "originals.tsv", "state.tsv"])
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertIn("0 files to process", self.out)


class FileGone(Robust):
    """#58, M13: a file that is gone, or cannot be read, when its turn comes."""

    def fails_alone(self, code, why="no longer there"):
        self.assertEqual(code, 3, self.out)
        self.assertConverted("a.mp4", "z.mp4")
        self.assertEqual(self.status(), {"a.mp4": "done", "m.mp4": "fail", "z.mp4": "done"})
        self.assertIn(why, {r[0]: r for r in state_rows(self.root)}["m.mp4"][-1])
        for text in (self.out, self.log()):
            self.assertRegex(text, f"FAIL: .*{why}")
            self.assertIn("Result: 2 converted, 0 skipped, 1 failed", text)
        self.assertFalse(self.m.with_suffix(".mkv").exists())
        self.assertNoTemps()

    def test_before_the_queue_is_made(self):
        real = av1batch.scan_inputs

        def scan(*a):
            found = real(*a)
            self.m.unlink()
            return found
        with mock.patch.object(av1batch, "scan_inputs", scan):
            code = self.main(self.root, *CONV)
        self.fails_alone(code)

    def test_while_the_file_before_it_encodes(self):
        self.fails_alone(self.main(self.root, *CONV, ffmpeg=self.at("a.mp4", self.m.unlink)))

    def test_while_it_encodes(self):
        code = self.main(self.root, *CONV, ffmpeg=self.at("m.mp4", self.m.unlink))
        self.fails_alone(code)
        self.assertNotIn("m.mp4", self.backed_up())

    def test_its_folder_goes_after_it_was_probed(self):
        self.m.unlink()
        del self.data["m.mp4"]
        m = self.add("sub/m.mp4", 1)

        def probe(path):
            info = fake_probe(path)
            if Path(path) == m:
                shutil.rmtree(m.parent)
            return info
        code = self.main(self.root, *CONV, probe=probe)
        self.assertEqual(code, 3, self.out)
        self.assertConverted("a.mp4", "z.mp4")
        self.assertEqual(self.status(), {"a.mp4": "done", "sub/m.mp4": "fail", "z.mp4": "done"})

    def test_no_access(self):
        real = Path.stat

        def refused(p, *a, **kw):  # only for the script's own calls, not those of pathlib or the tests
            if p == self.m and Path(sys._getframe(1).f_code.co_filename).name == "av1batch.py":
                raise PermissionError(13, "Permission denied", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(Path, "stat", refused):
            code = self.main(self.root, *CONV)
        self.fails_alone(code, "cannot read it")
        self.assertEqual(self.m.read_bytes(), self.data["m.mp4"])

    def test_back_again_it_is_converted_with_retry_failed(self):
        self.main(self.root, *CONV, ffmpeg=self.at("a.mp4", self.m.unlink))
        self.write(self.m, self.data["m.mp4"])
        self.assertIsNone(self.main(self.root, *CONV))  # an earlier failure: told, not tried
        self.assertIn("1 failed in earlier runs, not retried: add --retry-failed", self.out)
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
        self.assertConverted("a.mp4", "m.mp4", "z.mp4")

    def test_a_dry_run_tells_it_and_lists_the_rest(self):
        real = av1batch.scan_inputs

        def scan(*a):
            found = real(*a)
            self.m.unlink()
            return found
        with mock.patch.object(av1batch, "scan_inputs", scan):
            self.assertIsNone(self.main(self.root, *CONV, "--dry-run", probe=lambda p: fake_probe(p) if Path(p).exists()
                                        else None), self.out)
        self.assertIn("no longer there", self.out)
        self.assertRegex(self.out, r"GB  z\.mp4")
        self.assertFalse((self.root / ".av1batch").exists())


class TwoPaths(Robust):
    """#58: a junction in the folder to another folder in it gives a file two paths."""

    def setUp(self):
        super().setUp()
        self.m.unlink()
        del self.data["m.mp4"]
        self.add("real/m.mp4", 1)
        self.link = self.root / "link"
        junction(self.link, self.root / "real")
        self.addCleanup(lambda: os.path.lexists(self.link) and remove_junction(self.link))

    def outcome(self):
        """The one row of m, whichever path it was handled by."""
        rows = [r for r in state_rows(self.root) if r[0].endswith("m.mp4")]
        self.assertEqual(len({r[0] for r in rows}), 1, rows)
        return rows[-1][1]

    def test_it_is_converted_once(self):
        encoded = []

        def ffmpeg(cmd, logfile):
            encoded.append(source_of(cmd).name)
            return fake_ffmpeg(cmd, logfile)
        self.assertIsNone(self.main(self.root, *CONV, ffmpeg=ffmpeg), self.out)
        self.assertEqual(encoded, ["a.mp4", "m.mp4", "z.mp4"])
        self.assertConverted("a.mp4", "z.mp4")
        self.assertEqual(self.outcome(), "done")
        if os.name == "nt":  # Path.rglob goes into a junction, not into a symlink: elsewhere only one path is found
            self.assertIn("1 more path to the same file", self.out)
        self.assertEqual([(self.tmp / "Videos_orig" / p).read_bytes() for p in self.backed_up() if p.endswith("m.mp4")],
                         [self.data["real/m.mp4"]])
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertIn("0 files to process", self.out)
        self.assertNotIn("bytes or less left out", self.out)  # its small output by the other path

    def test_two_paths_are_told_for_one_file(self):  # on any system, as by a mount in the folder
        one, other, copy = self.root / "real" / "m.mp4", self.link / "m.mp4", self.add("sub/m.mp4", 1)
        hard = self.root / "sub" / "hard.mp4"  # another name of the same file is a file of its own, as in 0.5.3
        os.link(one, hard)
        paths = (one, other, copy, hard, self.root / "a.mp4")
        self.assertEqual(av1batch.same_entries({p: os.stat(p) for p in paths}), {other: one})
        self.assertEqual(av1batch.same_entries({one: os.stat(one), other: None}), {})  # unreadable: not guessed

    def test_a_failure_by_one_path_is_not_tried_by_the_other(self):
        fails = self.at("m.mp4", lambda: None, then=lambda cmd, log: 1 if source_of(cmd).name == "m.mp4"
                        else fake_ffmpeg(cmd, log))
        self.assertEqual(self.main(self.root, *CONV, ffmpeg=fails), 3, self.out)
        self.assertIn("2 converted, 0 skipped, 1 failed", self.out)
        self.assertEqual(self.outcome(), "fail")
        self.assertIsNone(self.main(self.root, *CONV, ffmpeg=fails), self.out)
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
        self.assertEqual(self.outcome(), "done")

    def test_a_result_from_before_the_junction_holds(self):
        remove_junction(self.link)
        big = lambda cmd, log: Path(cmd[-1]).write_bytes(b"\0" * len(SRC_BYTES)) and 0
        self.assertIsNone(self.main(self.root, *CONV, ffmpeg=big), self.out)
        self.assertEqual(self.status()["real/m.mp4"], "skip_ratio")
        junction(self.link, self.root / "real")
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertIn("0 files to process", self.out)
        self.assertEqual((self.root / "real" / "m.mp4").read_bytes(), self.data["real/m.mp4"])

    def test_delete_dups_does_not_take_it_for_its_own_copy(self):
        self.write(self.root / "sub" / "copy.mp4", self.data["a.mp4"])  # a real copy, deleted
        self.assertIsNone(self.main(self.root, *CONV, "--delete-dups", "--limit", "1"), self.out)
        self.assertFalse((self.root / "sub" / "copy.mp4").exists())
        self.assertEqual((self.root / "real" / "m.mp4").read_bytes(), self.data["real/m.mp4"])


class FolderNameEndsInSpace(Robust):
    """#58: Windows reads a path ending in a space as another folder."""

    def test_its_files_convert_and_so_do_those_after_it(self):
        self.m.unlink()
        del self.data["m.mp4"]
        folder = os.path.join(raw(self.root), "BK ")
        os.makedirs(folder)
        data = SRC_BYTES + b"spaced" + b"x" * 1000
        with open(os.path.join(folder, "m.mp4"), "wb") as f:
            f.write(data)
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertConverted("a.mp4", "z.mp4")
        self.assertEqual(self.status(), {"a.mp4": "done", "BK /m.mp4": "done", "z.mp4": "done"})
        self.assertTrue(os.path.isfile(os.path.join(folder, "m.mkv")))
        backup = self.tmp / "Videos_orig"
        with open(os.path.join(raw(backup), "BK ", "m.mp4"), "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(sorted(os.listdir(raw(backup))), ["BK ", "a.mp4", "z.mp4"])
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertIn("0 files to process", self.out)


class StateHeld(Robust):
    """M13: another program, such as Excel, holds state.tsv: it can be read, not written."""

    def setUp(self):
        super().setUp()
        self.state = self.root / ".av1batch" / "state.tsv"
        self.aside = self.root / ".av1batch" / "state.unsaved.tsv"
        self.addCleanup(self.free)

    def hold(self):
        os.chmod(self.state, stat.S_IREAD)
        if os.access(self.state, os.W_OK) and hasattr(os, "geteuid"):
            self.skipTest("a read-only file does not stop this user")

    def free(self):
        if self.state.exists():
            os.chmod(self.state, stat.S_IREAD | stat.S_IWRITE)

    def test_held_at_the_start_nothing_is_converted(self):
        self.write(self.state, b"old.mp4\tskip_ratio\t1\t1\t1.000\t1\t\n")
        self.hold()
        code = self.main(self.root, *CONV)
        self.assertEqual((type(code), str(code).startswith("Cannot open ")), (str, True), code)  # exit code 1
        self.assertIn("state.tsv", code)
        self.assertIn("no video or record was changed", code)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.glob("*.*") if p.is_file()}, self.data)
        self.assertFalse((self.tmp / "Videos_orig").exists())
        self.free()
        self.assertEqual(self.status(), {"old.mp4": "skip_ratio"})
        self.assertIsNone(self.main(self.root, *CONV), self.out)

    def test_held_for_a_moment(self):
        sleeps = []

        def sleep(secs):
            sleeps.append(secs)
            if len(sleeps) == 2:
                self.free()
        with mock.patch.object(av1batch.time, "sleep", sleep):
            self.assertIsNone(self.main(self.root, *CONV, ffmpeg=self.at("m.mp4", self.hold)), self.out)
        self.assertEqual(len(sleeps), 2)
        self.assertNotIn("WARNING", self.out)
        self.assertEqual(self.status(), dict.fromkeys(self.data, "done"))
        self.assertConverted(*self.data)

    def test_held_for_one_file(self):
        ffmpeg = self.at("m.mp4", self.hold, then=self.at("z.mp4", self.free))
        self.assertIsNone(self.main(self.root, *CONV, ffmpeg=ffmpeg), self.out)
        self.assertConverted(*self.data)
        self.assertIn("WARNING: cannot write", self.out)
        self.assertEqual([r[:2] for r in state_rows(self.root)], [["a.mp4", "done"], ["m.mp4", "done"], ["z.mp4", "done"]])
        self.assertFalse(self.aside.exists())

    def test_held_to_the_end_no_result_is_lost(self):
        code = self.main(self.root, *CONV, ffmpeg=self.at("m.mp4", self.hold))
        self.assertEqual(code, 3, self.out)
        self.assertConverted(*self.data)  # the whole folder was handled
        self.assertEqual(self.status(), {"a.mp4": "done"})
        self.assertIn("some results only in state.unsaved.tsv", self.out)
        self.assertIn("3 converted, 0 skipped, 0 failed", self.out)
        self.assertEqual(av1batch.load_state(self.state), dict.fromkeys(self.data, "done"))
        # a dry run and the next run know all three, also while it is still held
        self.assertIsNone(self.main(self.root, *CONV, "--dry-run"), self.out)
        self.assertIn("0 files to process", self.out)
        self.assertIn("Cannot open", str(self.main(self.root, *CONV)))
        self.assertTrue(self.aside.exists())
        self.free()
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertIn("0 files to process", self.out)
        self.assertEqual(self.status(), dict.fromkeys(self.data, "done"))
        self.assertEqual(len(state_rows(self.root)), 3)
        self.assertFalse(self.aside.exists())
        self.assertConverted(*self.data)

    def test_no_result_can_be_kept_the_run_stops(self):
        def both():
            self.hold()
            self.aside.mkdir()
        self.assertEqual(self.main(self.root, *CONV, ffmpeg=self.at("m.mp4", both)), 3, self.out)
        self.assertConverted("a.mp4", "m.mp4")
        self.assertIn("the result of m.mp4 (done) is not recorded", self.out)
        self.assertIn("1 not started", self.out)
        self.assertEqual((self.root / "z.mp4").read_bytes(), self.data["z.mp4"])  # not touched
        self.assertFalse((self.root / "z.mkv").exists())
        # the next run does not take m, whose output is in its place, for a new file
        self.aside.rmdir()
        self.free()
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertConverted(*self.data)

    def test_interrupted_while_it_waits(self):
        with mock.patch.object(av1batch.time, "sleep", mock.Mock(side_effect=KeyboardInterrupt)):
            with self.assertRaises(KeyboardInterrupt):
                self.main(self.root, *CONV, ffmpeg=self.at("m.mp4", self.hold))
        self.free()
        self.assertEqual(av1batch.load_state(self.state), {"a.mp4": "done", "m.mp4": "done"})
        self.assertConverted("a.mp4", "m.mp4")
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.status(), dict.fromkeys(self.data, "done"))
        self.assertConverted(*self.data)

    def test_delete_dups_stops_when_no_result_can_be_kept(self):
        for n in (1, 2):
            self.write(self.root / "sub" / f"a{n}.mp4", self.data["a.mp4"])
        self.write(self.state, b"old.mp4\tskip_ratio\t1\t1\t1.000\t1\t\n")
        real = av1batch.remove_verified

        def remove(p, *a, **kw):
            done = real(p, *a, **kw)
            if p.parent.name == "sub" and not self.aside.exists():
                self.hold()
                self.aside.mkdir()
            return done
        with mock.patch.object(av1batch, "remove_verified", remove):
            self.main(self.root, *CONV, "--delete-dups", "--limit", "1")
        self.assertEqual(len(list((self.root / "sub").glob("a*.mp4"))), 1, self.out)
        self.assertTrue((self.root / "a.mp4").exists() or "a.mp4" in self.backed_up())


class Types(Robust):
    """M14: the video types a folder run passed over."""

    def test_new_types_are_converted(self):
        for ext in NEW_TYPES:
            self.add(f"clip{ext[1:]}{ext.upper() if ext == '.mts' else ext}")  # cameras write .MTS
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertConverted(*self.data)
        self.assertEqual(self.backed_up(), set(self.data))
        self.assertNotIn("not converted", self.out)

    def test_others_are_counted_and_left(self):
        left = ["DVD/VIDEO_TS/VTS_01_1.VOB", "DVD/VIDEO_TS/VTS_01_2.VOB", "card/clip.mxf", "card/._clip.mxf", "note.txt"]
        for rel in left:
            self.write(self.root / rel, SRC_BYTES)
        said = "2 .vob and 1 .mxf"
        self.assertIsNone(self.main(self.root, *CONV, "--dry-run"), self.out)
        self.assertIn(f"3 video files of types that are not converted: {said}", self.out)
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        for text in (self.out, self.log()):
            self.assertIn(f"3 video files of types that are not converted: {said}", text)
            self.assertIn(f"{said} not converted: types left out", text[text.index("Result: "):])
        self.assertEqual([(self.root / rel).read_bytes() for rel in left], [SRC_BYTES] * len(left))
        self.assertEqual(self.backed_up(), {"a.mp4", "m.mp4", "z.mp4"})
        self.assertEqual(set(self.status()), {"a.mp4", "m.mp4", "z.mp4"})

    def test_the_eta_of_the_progress_pane_counts_the_same_files(self):
        text = (SCRIPTS.parents[2] / "claude-plugin" / "av1-progress" / "hooks" / "eta_plan.py").read_text(encoding="utf-8")
        listed = text[text.index("VIDEO_EXT = ") + len("VIDEO_EXT = "):]
        self.assertEqual(eval(listed[:listed.index("}") + 1]), av1batch.VIDEO_EXT)

    def test_lists_do_not_overlap(self):
        self.assertEqual(av1batch.VIDEO_EXT, TYPES_053 | set(NEW_TYPES))
        self.assertFalse(av1batch.VIDEO_EXT & av1batch.OTHER_EXT)


class SameTargets(Robust):
    """No file of a new type is deleted or moved by --delete-dups or --collect-vr: their files are those of 0.5.3."""

    def test_the_list(self):
        self.assertEqual(av1batch.MANAGED_EXT, TYPES_053)

    def copies(self):
        """Two files of the same bytes for each type."""
        pairs = {}
        for n, ext in enumerate(sorted(TYPES_053 | set(NEW_TYPES)) + [".vob", ".mxf"]):
            data = SRC_BYTES + ext.encode() + b"y" * 10 * (n + 1)
            pairs[ext] = [self.write(self.root / d / f"copy{ext[1:]}{ext}", data) for d in ("one", "one/two")]
        return pairs

    def test_delete_dups(self):
        pairs = self.copies()
        self.main(self.root, *CONV, "--delete-dups", "--limit", "1", "--skip-codec", "h264")
        gone = {ext for ext, ps in pairs.items() if not all(p.exists() for p in ps)}
        self.assertEqual(gone, TYPES_053, self.out)
        rows = (self.root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8").splitlines()[1:]
        self.assertEqual({Path(r.split("\t")[4]).suffix for r in rows}, TYPES_053)

    def test_find_dups_reports_the_same_types(self):
        self.copies()
        self.assertIsNone(self.main(self.root, "--find-dups"), self.out)
        rows = (self.root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8").splitlines()[1:]
        self.assertEqual({Path(r.split("\t")[4]).suffix for r in rows}, TYPES_053)

    def test_collect_vr(self):
        parts = [self.write(self.root / "VR" / f"f{n}" / f"Show_{n}_LR_180{ext}", SRC_BYTES + bytes([n]))
                 for n, ext in enumerate((".mp4", ".mp4", ".mts", ".3gp"), 1)]
        keys = {av1batch.vr_group(p, self.root) for p in parts}
        self.assertEqual(len(keys), 1, keys)  # one group by name
        self.main(self.root, *CONV, "--collect-vr", "--skip-codec", "h264")
        self.assertIn("collect", self.out)
        self.assertEqual([p.exists() for p in parts[2:]], [True, True], self.out)
        self.assertEqual(sum(p.exists() for p in parts[:2]), 1, self.out)

    def test_delete_dups_deletes_nothing_when_a_file_cannot_be_read(self):
        copy = self.write(self.root / "sub" / "a.mp4", self.data["a.mp4"])
        real = Path.stat

        def refused(p, *a, **kw):
            if p == self.m and Path(sys._getframe(1).f_code.co_filename).name == "av1batch.py":
                raise PermissionError(13, "Permission denied", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(Path, "stat", refused):
            code = self.main(self.root, *CONV, "--delete-dups")
        self.assertEqual(copy.read_bytes(), self.data["a.mp4"])
        self.assertEqual(code, 3, self.out)  # as in 0.5.3, the run ends there: nothing is converted
        self.assertIn("Stopping: --delete-dups met an error: cannot read", self.out)
        self.assertFalse((self.tmp / "Videos_orig").exists())


class WrongFolder(Robust):
    """L1, L2: refused with exit code 2 before anything is made."""
    MODES = ((), ("--dry-run",), ("--find-dups",), ("--delete-dups",), ("--collect-vr",), ("--detach",),
             ("--dry-run", "--backup-dir", "B"))

    def refused(self, root, *mode):
        err = mock.Mock()
        with mock.patch.object(sys, "stderr", err):
            code = self.main(root, *mode)
        self.assertEqual(code, 2, (mode, self.out))
        return "".join(str(c.args[0]) for c in err.write.call_args_list)

    def test_no_such_folder_or_a_file(self):
        before = sorted(self.tmp.rglob("*"))
        for root in (self.tmp / "Vidoes", self.tmp / "no" / "such", self.m):
            for mode in self.MODES:
                with self.subTest(root=root.name, mode=mode):
                    self.assertIn("not a folder", self.refused(root, *mode))
                    self.assertEqual(sorted(self.tmp.rglob("*")), before)
        self.assertIn("--try FILE", self.refused(self.m))

    def test_the_top_of_a_drive(self):
        top = Path(self.tmp.anchor)
        never = mock.Mock(side_effect=AssertionError("the drive was read or written"))
        with mock.patch.object(av1batch, "scan_inputs", never), mock.patch.object(Path, "mkdir", never), \
                mock.patch.object(av1batch, "detach", never):
            for mode in self.MODES[:-1]:
                with self.subTest(mode=mode):
                    said = self.refused(top, *mode)
                    self.assertIn("top of a drive", said)
                    self.assertIn("--backup-dir", said)

    def test_the_top_of_a_drive_with_a_backup_folder(self):
        nothing = mock.Mock(return_value=([], [], [], collections.Counter()))
        never = mock.Mock(side_effect=AssertionError("the drive was written"))
        with mock.patch.object(av1batch, "scan_inputs", nothing), mock.patch.object(Path, "mkdir", never):
            code = self.main(Path(self.tmp.anchor), "--dry-run", "--backup-dir", self.tmp / "B")
        self.assertIsNone(code, self.out)
        self.assertIn("0 files to process", self.out)


class Reader(FakeFFmpeg):
    """Also ffprobe asked why it could not read a file."""

    def __call__(self, cmd, *a, **kw):
        if cmd[0] == av1batch.FFPROBE:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="[mov @ 0x1] moov atom not found\nfile: Invalid "
                                                                         "data found when processing input\n")
        return super().__call__(cmd, *a, **kw)


class Unreadable(Robust):
    """L3: a file whose video could not be read, such as one still being copied."""

    def setUp(self):
        super().setUp()
        self.ff = Reader()

    def broken(self, path):
        return None if Path(path) == self.m else fake_probe(path)

    def test_it_fails_and_is_tried_again(self):
        self.assertEqual(self.main(self.root, *CONV, probe=self.broken), 3, self.out)
        self.assertConverted("a.mp4", "z.mp4")
        self.assertEqual(self.status()["m.mp4"], "fail")
        self.assertRegex(self.out, "FAIL: cannot read video stream .*Invalid data found.*--retry-failed")
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.status()["m.mp4"], "fail")
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
        self.assertConverted(*self.data)

    def test_a_skip_noprobe_of_an_earlier_version_is_tried_again(self):
        self.write(self.root / ".av1batch" / "state.tsv", b"m.mp4\tskip_noprobe\t5\t0\t\t0\t\n")
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.status()["m.mp4"], "skip_noprobe")
        self.assertIn("1 with no readable video in earlier runs, not retried: add --retry-failed", self.out)
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
        self.assertConverted(*self.data)

    def test_other_results_are_not_tried_again(self):
        rows = "".join(f"{n}.mp4\t{s}\t5\t0\t\t0\t\n" for n, s in (("a", "skip_ratio"), ("m", "skip_conflict"), ("z", "done")))
        self.write(self.root / ".av1batch" / "state.tsv", rows.encode())
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
        self.assertIn("0 files to process", self.out)

    def test_only_sound_is_a_skip(self):
        def probe(path):
            info = fake_probe(path)
            if Path(path) == self.m:
                info["streams"] = [{"index": 0, "codec_type": "audio", "codec_name": "aac"}]
            return info
        self.assertIsNone(self.main(self.root, *CONV, probe=probe), self.out)
        self.assertEqual(self.status()["m.mp4"], "skip_noprobe")
        self.assertIn("skip: no video in it, only sound", self.out)

    @unittest.skipUnless(os.name == "nt", "a byte-range lock that blocks reading (Windows)")
    def test_held_by_another_program(self):
        import msvcrt
        with open(self.m, "rb+") as f:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 10)
            try:
                code = self.main(self.root, *CONV, probe=self.broken)
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 10)
        self.assertEqual(code, 3, self.out)
        self.assertIn("FAIL: cannot read it (Permission denied)", self.out)


class Space(Robust):
    """L5, L6: free space, without filling a drive."""
    OPTS = ("--encoder", "svt", "--no-estimate")

    def drive(self, free):
        """A drive with this much free, by shutil.disk_usage."""
        self.free = free
        return mock.patch.object(av1batch.shutil, "disk_usage", lambda p: Usage(10 ** 13, 0, self.free))

    def fill(self):
        self.free = 10 ** 10

    def test_a_stop_has_its_own_exit_code(self):
        with self.drive(10 ** 12):
            code = self.main(self.root, *self.OPTS, ffmpeg=self.at("a.mp4", self.fill))
        self.assertEqual(code, 5, self.out)
        self.assertConverted("a.mp4")
        self.assertEqual(self.status(), {"a.mp4": "done"})  # the others are not marked: the next run takes them
        for text in (self.out, self.log()):
            self.assertIn("Stopping: only 10 GB free", text)
            self.assertIn("1 converted, 0 skipped, 0 failed, 2 not started (stopped for want of free space); exit code 5",
                          text)
        self.assertNotIn("--delete-original", self.out)
        with self.drive(10 ** 12):
            self.assertIsNone(self.main(self.root, *self.OPTS), self.out)
        self.assertConverted(*self.data)

    def test_a_failed_file_comes_first(self):
        with self.drive(10 ** 12):
            code = self.main(self.root, *self.OPTS, ffmpeg=self.at("a.mp4", self.fill, then=lambda cmd, log: 1))
        self.assertEqual(code, 3, self.out)
        self.assertIn("stopped for want of free space", self.out)

    def volumes(self, free):
        """The backup folder on another drive with this much free."""
        orig = str(self.tmp / "Videos_orig")
        return lambda p: None if p is None else (2, free) if str(p).startswith(orig) else (1, 10 ** 12)

    def test_no_room_for_the_original_on_the_backup_drive_is_seen_before_the_encode(self):
        encoded = []

        def ffmpeg(cmd, logfile):
            encoded.append(source_of(cmd).name)
            return fake_ffmpeg(cmd, logfile)
        with self.drive(10 ** 12):
            code = self.main(self.root, *self.OPTS, volumes=self.volumes(1000), ffmpeg=ffmpeg)
        self.assertEqual((code, encoded), (5, []), self.out)
        self.assertIn("on the drive of the backup folder", self.out)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.glob("*.mp4")}, self.data)

    def test_the_backup_drive_needs_no_margin(self):  # a run that went to its end in 0.5.3 still does
        with self.drive(10 ** 12):
            self.assertIsNone(self.main(self.root, *self.OPTS, volumes=self.volumes(10 ** 8)), self.out)
        self.assertConverted(*self.data)

    def test_files_on_their_way_to_the_archive_are_waited_for(self):
        free = [1000]
        args = mock.Mock(min_free_gb=30)
        ask = lambda wait: av1batch.no_space(args, self.m, self.tmp / "Videos_orig" / "m.mp4", 10 ** 6, wait)
        with self.drive(10 ** 12), mock.patch.object(
                av1batch, "volume_of", lambda p: (2, free[0]) if "Videos_orig" in str(p) else (1, 10 ** 12)):
            self.assertIn("backup folder", ask(lambda: None))
            self.assertIsNone(ask(lambda: free.__setitem__(0, 10 ** 9)))


class DryRun(Robust):
    """L8: what the number of files and the size of a dry run include."""

    def probe(self, path):
        info = fake_probe(path)
        if Path(path) == self.m:
            info["streams"][0]["codec_name"] = "hevc"
        return info

    def test_hevc_is_told(self):
        self.assertIsNone(self.main(self.root, *CONV, "--dry-run", probe=self.probe), self.out)
        self.assertIn("3 files to process", self.out)
        self.assertIn("files that a run skips once it has read them: AV1, and codec hevc (--skip-codec)", self.out)
        self.assertIn("1 of the 3 files above (0.00 GB) would be skipped: codec hevc (--skip-codec)", self.out)

    def test_not_when_hevc_is_converted(self):
        self.assertIsNone(self.main(self.root, *CONV, "--dry-run", "--skip-codec", "none", probe=self.probe), self.out)
        self.assertNotIn("hevc (--skip-codec)", self.out)
        self.assertNotIn("would be skipped", self.out)


@unittest.skipUnless(REAL, NEEDS_REAL)
class RealTypes(Robust):
    """Each type added, made and converted by real ffmpeg, with the checks of the output as for any other."""

    def setUp(self):
        super().setUp()
        for rel in self.data:
            (self.root / rel).unlink()

    def count(self, path, kind):
        r = subprocess.run([FFPROBE, "-v", "error", "-count_packets", "-select_streams", kind, "-show_entries",
                            "stream=nb_read_packets", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
        return [int(n) for n in r.stdout.replace(",", " ").split()[:1]]

    def test_each_type(self):
        h264 = (*X264, "-g", "30", "-b:v", "5M", "-minrate", "5M", "-c:a", "aac")
        ts = (*h264, "-f", "mpegts")
        kinds = {".mts": (*ts, "-mpegts_m2ts_mode", "1"), ".m2t": ts, ".trp": ts, ".tp": ts, ".3gp": h264, ".3g2": h264,
                 ".f4v": h264, ".asf": ("-c:v", "wmv2", "-b:v", "5M", "-c:a", "wmav2")}
        if has_encoders("libtheora", "libvorbis"):
            kinds[".ogv"] = ("-c:v", "libtheora", "-b:v", "5M", "-c:a", "libvorbis")
        frames = {}
        for ext, how in kinds.items():
            p = self.root / f"clip{ext[1:]}{ext}"
            self.root.mkdir(exist_ok=True)
            make("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=3,noise=alls=60:allf=t", "-f", "lavfi", "-i",
                 "sine=duration=3", *how, p)
            self.assertGreater(p.stat().st_size, av1batch.MIN_BYTES, ext)
            frames[p.name] = self.count(p, "v:0")
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "9")
        self.assertEqual(code, 0, out)
        self.assertEqual({r[0]: r[1] for r in state_rows(self.root)}, dict.fromkeys(frames, "done"), out)
        for name, n in frames.items():
            with self.subTest(name):
                made = (self.root / name).with_suffix(".mkv")
                self.assertEqual(av1batch.main_video(av1batch.probe(made))["codec_name"], "av1")
                self.assertEqual(self.count(made, "v:0"), n)
                self.assertTrue(self.count(made, "a:0")[0] > 0)
                self.assertTrue((self.tmp / "Videos_orig" / name).is_file())

    def test_late_sound_in_a_ts_of_any_name(self):
        """The check of .ts (#97, #100) holds for the other names of a TS: it goes by what ffprobe says the file is."""
        from test_late_audio import RealFiles
        t = RealFiles("test_late_audio_fails_and_the_rest_converts")
        t.setUp()
        self.addCleanup(t.doCleanups)
        parts = t.part(0, 9), t.part(9, 2, "a"), t.part(11, 2)
        for ext in (".mts", ".m2t", ".trp", ".tp"):
            self.write(self.root / f"late{ext[1:]}{ext}", b"".join(parts))
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "9")
        self.assertEqual(code, 3, out)
        rows = state_rows(self.root)
        self.assertEqual([r[1] for r in rows], ["fail"] * 4, out)
        for r in rows:
            self.assertIn("an audio track appears partway", r[-1])
        self.assertEqual(list(self.root.glob("*.mkv")), [])
        self.assertEqual(self.backed_up() if (self.tmp / "Videos_orig").exists() else set(), set())


if __name__ == "__main__":
    unittest.main()
