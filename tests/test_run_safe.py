"""PR #110 review 1: a run that goes on after an error must not delete, move or merge more than 0.5.3 did.

The rules these tests hold. While --delete-dups deletes, any error reading, deleting or writing a record ends the run:
no more copies are deleted, nothing is converted or gathered, and the exit code is 3. What could not be told (a size not
read, a file number that proves nothing, a record line cut short) is no ground to delete, move or merge. And
--delete-dups and --collect-vr keep, delete and move the files 0.5.3 did, whatever other files lie beside them. No
error makes state.tsv shorter (review 2).

Stand-ins for ffmpeg, but for the class with real ffmpeg. Run from the repository root:
python -m unittest discover -s tests -v
"""
import contextlib, errno, hashlib, itertools, os, random, shutil, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, fake_ffmpeg, fake_probe, junction, remove_junction, state_rows  # noqa: E402
from test_public_review import CONV, NEEDS_REAL, REAL, make, run_script  # noqa: E402
from test_run_robust import LEFT_TYPES, Robust, source_of  # noqa: E402
import av1batch  # noqa: E402

SKIP = (*CONV, "--skip-codec", "h264")  # every stand-in source is H.264: nothing is converted
SMALL = b"small" * 1000  # under the size a folder run takes
KELVIN = "\u212a.mp4"  # the Kelvin sign: another file than K.mp4, but pathlib on Windows calls the two paths equal


def by_script():
    """True when the function that called the patched one was called by av1batch.py itself, not by pathlib or a test."""
    return Path(sys._getframe(2).f_code.co_filename).name == "av1batch.py"


@contextlib.contextmanager
def stat_fails(*paths, times=10 ** 9, error=errno.EACCES):
    """Path.stat of each of these fails this many times, in the script's own calls."""
    real, left = Path.stat, {str(p): times for p in paths}

    def stat(p, *a, **kw):
        if left.get(str(p), 0) and by_script():
            left[str(p)] -= 1
            raise OSError(error, os.strerror(error), str(p))
        return real(p, *a, **kw)
    with mock.patch.object(Path, "stat", stat):
        yield


def in_use(path, *a, **kw):
    raise PermissionError(13, "in use", str(path))


def tree(folder):
    """rel -> bytes of every file in the folder but the script's own."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and ".av1batch" not in p.parts}


def sums(files):
    """rel -> MD5: a comparison that fails is told in a line, not with the bytes of the files."""
    return {rel: hashlib.md5(data).hexdigest() for rel, data in files.items()}


class Safe(Robust):
    """A folder of its own for each test; encoded: the files the stand-in ffmpeg was given."""

    def setUp(self):
        super().setUp()
        for rel in list(self.data):
            (self.root / rel).unlink()
        self.data, self.encoded = {}, []
        self.backup = self.tmp / "Videos_orig"

    def put(self, rel, data):
        self.data[rel] = data
        return self.write(self.root / rel, data)

    def encode(self, cmd, logfile):
        self.encoded.append(source_of(cmd).name)
        return fake_ffmpeg(cmd, logfile)

    def main(self, *argv, **kw):
        kw.setdefault("ffmpeg", self.encode)
        av1batch.RUN_LOG = None  # the last run's, which a test may have removed with its folder
        return super().main(*argv, **kw)

    def state_text(self, text, name="state.tsv"):
        return self.write(self.root / ".av1batch" / name, text.encode() if isinstance(text, str) else text)

    def stopped_at_delete(self, code):
        """The run ended in the delete step: 3, said, and nothing converted."""
        self.assertEqual(code, 3, self.out)
        self.assertEqual(self.encoded, [])
        for text in (self.out, self.log()):
            self.assertIn("Stopping: --delete-dups", text)
            self.assertRegex(text, r"Result: 0 converted, 0 skipped, 0 failed.*; exit code 3")
        self.assertFalse(self.backup.exists())


class SizeUnknown(Safe):
    """A1: a file whose size could not be read when the folder was listed."""

    def test_it_fails_and_is_not_converted(self):
        """Also when it can be read again: whether it is a file to convert was not known when the run chose its files."""
        for times, error, why in ((1, errno.EACCES, "cannot read it"), (2, errno.EACCES, "cannot read it"),
                                  (10 ** 9, errno.EIO, "cannot read it"), (1, errno.ENOENT, "the file is no longer there")):
            with self.subTest(times=times, error=error):
                shutil.rmtree(self.root)
                small, big, ok = self.put("K.mp4", SMALL), self.put("big.mp4", SRC_BYTES), self.put("ok.mp4", SRC_BYTES + b"2")
                self.encoded.clear()
                shutil.rmtree(self.backup, True)
                with stat_fails(small, big, times=times, error=error):
                    self.assertEqual(self.main(self.root, *CONV), 3, self.out)
                self.assertEqual(self.encoded, ["ok.mp4"])
                self.assertEqual((small.read_bytes(), big.read_bytes()), (SMALL, SRC_BYTES))
                self.assertEqual(tree(self.backup), {"ok.mp4": self.data["ok.mp4"]})
                self.assertEqual(self.status(), {"ok.mp4": "done", "K.mp4": "fail", "big.mp4": "fail"})
                for text in (self.out, self.log()):
                    self.assertEqual(text.count(f"FAIL: {why}"), 2, text)
                    self.assertIn("Result: 1 converted, 0 skipped, 2 failed", text)

    def test_tried_again_only_when_it_is_big_enough(self):
        small, big = self.put("K.mp4", SMALL), self.put("big.mp4", SRC_BYTES)
        with stat_fails(small, big, times=1):
            self.assertEqual(self.main(self.root, *CONV), 3, self.out)
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.encoded, [])
        for _ in range(2):
            self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
            self.assertIn("1 video file of 1,000,000 bytes or less left out", self.out)
        self.assertEqual(self.encoded, ["big.mp4"])
        self.assertEqual(small.read_bytes(), SMALL)
        self.assertEqual(tree(self.backup), {"big.mp4": SRC_BYTES})
        self.assertEqual(self.status(), {"big.mp4": "done", "K.mp4": "fail"})

    def test_the_size_read_at_its_turn_counts(self):
        """A file that got small after the run listed it, tried again or not."""
        for opts in ((), ("--retry-failed",)):
            with self.subTest(opts=opts):
                shutil.rmtree(self.root)
                self.put("a.mp4", SRC_BYTES + b"more")
                b = self.put("b.mp4", SRC_BYTES)
                if opts:
                    self.state_text("b.mp4\tfail\t5\t0\t\t0\twhy\n")
                self.encoded.clear()
                shutil.rmtree(self.backup, True)
                ffmpeg = self.at("a.mp4", lambda: b.write_bytes(SMALL), then=self.encode)
                self.assertIsNone(self.main(self.root, *CONV, *opts, ffmpeg=ffmpeg), self.out)
                self.assertEqual((self.encoded, b.read_bytes()), (["a.mp4"], SMALL))
                self.assertEqual(sorted(tree(self.backup)), ["a.mp4"])
                self.assertIn("skip: 1,000,000 bytes or less", self.out)
                self.assertEqual(self.status(), {"a.mp4": "done", **({"b.mp4": "fail"} if opts else {})})

    def test_a_dry_run_says_so(self):
        small = self.put("K.mp4", SMALL)
        with stat_fails(small, times=1):
            self.assertIsNone(self.main(self.root, *CONV, "--dry-run"), self.out)
        self.assertRegex(self.out, r"K\.mp4\n +not converted: cannot read it .*a run records it as failed")

    def test_copies_are_not_deleted(self):
        for data in (SMALL, SRC_BYTES):
            with self.subTest(size=len(data)):
                a, b = self.put("K.mp4", data), self.put("sub/copy.mp4", data)
                with stat_fails(a, b, times=1):
                    code = self.main(self.root, *SKIP, "--delete-dups")
                self.assertEqual(tree(self.root), self.data)
                self.stopped_at_delete(code)

    def test_a_search_leaves_it_out_and_says_so(self):
        a, b = self.put("K.mp4", SMALL), self.put("sub/copy.mp4", SMALL)
        with stat_fails(a, b, times=1):
            self.main(self.root, "--find-dups")
        report = (self.root / ".av1batch" / "duplicates.tsv").read_text(encoding="utf-8")
        self.assertNotIn("copy.mp4", report)
        self.assertIn("could not be read", self.out)

    def test_a_group_with_one_is_not_gathered(self):
        for n, d in ((1, "A"), (2, "B"), (3, "B")):
            self.put(f"VR/{d}/Show_{n}_LR_180.mp4", SRC_BYTES + bytes([n]))
        small = self.put("VR/C/Show_4_LR_180.mp4", SMALL)
        with stat_fails(small, times=1):
            self.assertEqual(self.main(self.root, *SKIP, "--collect-vr"), 3, self.out)
        self.assertEqual(tree(self.root), self.data)
        self.assertIn("not gathered", self.out)
        self.assertIsNone(self.main(self.root, *SKIP, "--collect-vr"), self.out)
        self.assertTrue((self.root / "VR" / "B" / "Show_1_LR_180.mp4").exists(), self.out)


    def test_a_part_that_cannot_be_moved_is_told(self):
        for n, d in ((1, "A"), (2, "B"), (3, "B")):
            self.put(f"VR/{d}/Show_{n}_LR_180.mp4", SRC_BYTES + bytes([n]))
        with mock.patch.object(Path, "rename", in_use):
            self.assertEqual(self.main(self.root, *SKIP, "--collect-vr"), 3, self.out)
        self.assertEqual(tree(self.root), self.data)
        self.assertIn("1 VR group not gathered for an error", self.out)


class TwoFilesOneKey(Safe):
    """A2: two files that are not one, whatever Path or a file number says."""

    def setUp(self):
        super().setUp()
        self.k, self.kelvin = self.put("K.mp4", SMALL), self.put(KELVIN, SRC_BYTES)
        if os.path.samefile(self.k, self.kelvin):
            self.skipTest("this file system gives both names to one file")
        if len(list(self.root.rglob("*.mp4"))) < 2:
            self.skipTest("Path.rglob of this Python (3.8 on Windows) lists one of the two: the other is never an input")

    def test_the_result_of_one_is_not_that_of_the_other(self):
        self.put("K.mp4", SRC_BYTES + b"1")
        self.state_text("K.mp4\tskip_ratio\t5\t5\t1.000\t0\t\n")
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.encoded, [KELVIN])
        self.assertNotIn("more path", self.out)

    def test_the_size_of_one_is_not_that_of_the_other(self):
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.encoded, [KELVIN])
        self.assertEqual(self.k.read_bytes(), SMALL)
        self.assertEqual(tree(self.backup), {KELVIN: SRC_BYTES})
        self.assertIn("1 file of 1,000,000 bytes or less left out", self.out)

    def test_only_the_copy_of_the_big_one_is_deleted(self):
        small, big = self.put("sub/K.mp4", SMALL), self.put("sub/" + KELVIN, SRC_BYTES)
        self.assertIsNone(self.main(self.root, *SKIP, "--delete-dups"), self.out)
        self.assertEqual((small.exists(), big.exists(), self.k.exists(), self.kelvin.exists()), (True, False, True, True))

    def test_a_deleted_one_does_not_take_the_other_out_of_the_run(self):
        self.put("VR/K.mp4", SRC_BYTES)  # kept: a copy under VR
        self.put("K.mp4", SRC_BYTES + b"1")
        self.assertIsNone(self.main(self.root, *CONV, "--delete-dups"), self.out)
        self.assertFalse(self.kelvin.exists())
        self.assertEqual(sorted(self.encoded), ["K.mp4", "K.mp4"])

    def test_hard_links_are_files_of_their_own(self):
        os.link(self.kelvin, self.root / "link.mp4")
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(sorted(self.encoded), sorted([KELVIN, "link.mp4"]))


class FileNumbers(Safe):
    def test_numbers_that_prove_nothing(self):
        """Two files m.mp4 in folders with one number: one file only with one number that is not 0, and one size."""
        one, other = self.put("A/m.mp4", SRC_BYTES), self.put("B/m.mp4", SRC_BYTES + b"more")
        st = lambda size, ino: os.stat_result((0o100644, ino, 7, 1, 0, 0, size, 0, 0, 0))
        with mock.patch.object(av1batch, "folder_id", lambda d: (7, 9)):
            for sizes, ino, same in (((5, 5), 0, False), ((5, 6), 0, False), ((5, 6), 3, False), ((5, 5), 3, True)):
                with self.subTest(sizes=sizes, ino=ino):
                    found = av1batch.same_entries({str(one): st(sizes[0], ino), str(other): st(sizes[1], ino)})
                    self.assertEqual(found, {str(other): str(one)} if same else {})


class DeleteStops(Safe):
    """A3: an error while --delete-dups works ends the run, as it did in 0.5.3, with a reason instead of a traceback."""

    def setUp(self):
        super().setUp()
        for rel in ("a.mp4", "sub/b.mp4", "sub/c.mp4", "sub/d.mp4"):
            self.put(rel, SRC_BYTES)
        self.put("other.mp4", SRC_BYTES + b"other")

    def copies(self):
        return sorted(p.name for p in (self.root / "sub").glob("*") if p.is_file())

    @unittest.skipUnless(os.name == "nt", "an open file can be deleted elsewhere")
    def test_a_copy_another_program_plays(self):
        import ctypes
        k = ctypes.windll.kernel32
        k.CreateFileW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        h = k.CreateFileW(str(self.root / "sub" / "b.mp4"), 0x80000000, 1, None, 3, 0, None)  # others may only read it
        try:
            code = self.main(self.root, *CONV, "--delete-dups")
        finally:
            k.CloseHandle(h)
        self.assertEqual(self.copies(), ["b.mp4", "c.mp4", "d.mp4"])
        self.stopped_at_delete(code)

    def test_the_delete_itself_fails(self):
        real, left = Path.unlink, [1]  # once: elsewhere than on Windows the name goes back by a link and an unlink

        def unlink(p, *a, **kw):
            if p.name.startswith("b.mp4" + av1batch.QUARANTINE[0]) and left[0]:
                left[0] = 0
                raise OSError(errno.EIO, "I/O error", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(Path, "unlink", unlink):
            code = self.main(self.root, *CONV, "--delete-dups")
        self.assertEqual(self.copies(), ["b.mp4", "c.mp4", "d.mp4"])
        self.stopped_at_delete(code)

    def test_a_copy_cannot_be_read_again(self):
        real = av1batch.md5_file
        reads = []

        def md5(p):
            reads.append(Path(p).name)
            if Path(p).name == "c.mp4" and reads.count("c.mp4") == 2:  # the read before its delete
                raise OSError(errno.EIO, "I/O error", str(p))
            return real(p)
        with mock.patch.object(av1batch, "md5_file", md5):
            code = self.main(self.root, *CONV, "--delete-dups")
        self.assertEqual(self.copies(), ["c.mp4", "d.mp4"])  # b went before the error
        self.stopped_at_delete(code)

    def test_a_file_cannot_be_hashed(self):
        real = av1batch.md5_file

        def md5(p):
            if Path(p).name == "d.mp4":
                raise OSError(errno.EIO, "I/O error", str(p))
            return real(p)
        with mock.patch.object(av1batch, "md5_file", md5):
            code = self.main(self.root, *CONV, "--delete-dups")
        self.assertEqual(self.copies(), ["b.mp4", "c.mp4", "d.mp4"])
        self.stopped_at_delete(code)

    def test_the_row_of_a_deleted_copy_cannot_be_written(self):
        for aside in (False, True):  # neither file takes it, or only the one beside state.tsv does
            with self.subTest(kept_beside=aside):
                shutil.rmtree(self.root)
                for rel, data in list(self.data.items()):
                    self.put(rel, data)
                self.encoded.clear()
                real = Path.open

                def full(p, mode="r", *a, **kw):
                    if "r" not in mode and (p.name == "state.tsv" or p.name.startswith("state.unsaved") and not aside):
                        raise OSError(errno.ENOSPC, "No space left on device", str(p))
                    return real(p, mode, *a, **kw)
                with mock.patch.object(Path, "open", full):
                    code = self.main(self.root, *CONV, "--delete-dups")
                self.assertEqual(self.copies(), ["c.mp4", "d.mp4"])
                self.stopped_at_delete(code)
                self.assertIn("dup: deleted sub/b.mp4", self.log())
                rows = av1batch.load_state(self.root / ".av1batch" / "state.tsv")
                self.assertEqual(rows, {"sub/b.mp4": "dup_deleted"} if aside else {})

    def test_the_report_cannot_be_written(self):
        real = Path.open

        def full(p, mode="r", *a, **kw):
            if "w" in mode and p.name == "duplicates.tsv":
                raise OSError(errno.ENOSPC, "No space left on device", str(p))
            return real(p, mode, *a, **kw)
        with mock.patch.object(Path, "open", full):
            code = self.main(self.root, *CONV, "--delete-dups")
        self.stopped_at_delete(code)
        self.assertEqual(self.status(), dict.fromkeys(("sub/b.mp4", "sub/c.mp4", "sub/d.mp4"), "dup_deleted"))

    def test_the_hash_cache_cannot_be_written(self):
        real = Path.write_text

        def full(p, *a, **kw):
            if p.name == "hash_cache.json":
                raise OSError(errno.ENOSPC, "No space left on device", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(Path, "write_text", full):
            code = self.main(self.root, *CONV, "--delete-dups")
            self.assertEqual(self.copies(), ["b.mp4", "c.mp4", "d.mp4"])
            self.stopped_at_delete(code)
            self.assertIsNone(self.main(self.root, "--find-dups"), self.out)  # a search does without it
        self.assertIn("3 file(s)", self.out)
        self.assertIn("hash_cache.json", self.out)

    def test_an_original_in_the_archive_cannot_be_read(self):
        """PowerShell's answer: no such file is an answer, no answer is an error."""
        for said, md5 in ((b"MISSING", None), (b"0" * 32, "0" * 32), (b"", OSError)):
            run = mock.Mock(return_value=av1batch.subprocess.CompletedProcess([], 1, stdout=said, stderr=b""))
            with mock.patch.object(av1batch.subprocess, "run", run):
                if md5 is OSError:
                    self.assertRaises(OSError, av1batch.win_md5, "D:\\a.mp4")
                else:
                    self.assertEqual(av1batch.win_md5("D:\\a.mp4"), md5)

    def test_a_copy_with_two_paths_is_deleted_once(self):
        link = self.root / "link"
        junction(link, self.root / "sub")
        self.addCleanup(lambda: os.path.lexists(link) and remove_junction(link))
        self.assertIsNone(self.main(self.root, *SKIP, "--delete-dups"), self.out)
        self.assertEqual(self.copies(), [])
        self.assertTrue((self.root / "a.mp4").exists())

    def test_nothing_is_gathered_either(self):
        for n, d in ((1, "A"), (2, "B"), (3, "B")):
            self.put(f"VR/{d}/Show_{n}_LR_180.mp4", SRC_BYTES + bytes([n]))
        vr = tree(self.root / "VR")
        with mock.patch.object(av1batch, "remove_verified", in_use):
            code = self.main(self.root, *SKIP, "--delete-dups", "--collect-vr")
        self.stopped_at_delete(code)
        self.assertEqual(tree(self.root / "VR"), vr)

    def test_the_same_run_goes_on_after_the_error_is_gone(self):
        with mock.patch.object(av1batch, "remove_verified", in_use):
            self.stopped_at_delete(self.main(self.root, *CONV, "--delete-dups"))
        self.assertIsNone(self.main(self.root, *CONV, "--delete-dups"), self.out)
        self.assertEqual(self.encoded, ["other.mp4", "a.mp4"])


class OtherTypesBeside(Safe):
    """PR #110 review 2, B1 and B4: files of the types that are not converted change nothing a run does to the others.
    Each test ends as 0.5.3 did, also when a part of the folder was run on its own before."""

    def setUp(self):
        super().setUp()
        self.h264 = ["VR/A/Show_1_LR_180.mp4", "VR/B/Show_2_LR_180.mp4"]

    def vr(self, ext, more=b""):
        for n, rel in enumerate(self.h264):
            self.put(rel, SRC_BYTES + bytes([n]))
        self.put(f"VR/B/Show_3_LR_180{ext}", SRC_BYTES + b"3" + more)

    def probe(self, path):
        info = fake_probe(path)
        if str(path) not in {str(self.root / r) for r in self.h264}:  # wmv2: one that a run with SKIP converts
            info["streams"][0]["codec_name"] = "av1" if Path(path).suffix == ".mkv" else "wmv2"
        return info

    def encode(self, cmd, logfile):
        """An output big enough for a folder run to look at."""
        self.encoded.append(source_of(cmd).name)
        Path(cmd[-1]).write_bytes(b"AV1" + source_of(cmd).read_bytes())
        return 0

    def fresh(self):
        shutil.rmtree(self.root)
        shutil.rmtree(self.backup, True)
        self.root.mkdir()
        self.data.clear()
        self.encoded.clear()

    def run_(self, *argv, sub=""):
        self.assertIsNone(self.main(self.root / sub, *SKIP, "--max-ratio", "9", *argv, probe=self.probe), self.out)

    def moved(self):
        """The folder as it is when the second part went to the first, and no more."""
        want = dict(self.data)
        want["VR/A/Show_2_LR_180.mp4"] = want.pop("VR/B/Show_2_LR_180.mp4")
        return want

    def test_gathered_from_the_folder_above(self):
        for first in ("VR/B", "VR", "", None):
            for ext in LEFT_TYPES:
                with self.subTest(ext):
                    self.fresh()
                    self.vr(ext)
                    if first is not None:
                        self.run_(sub=first)
                    self.run_("--collect-vr")
                    self.assertEqual(sums(tree(self.root)), sums(self.moved()), (first, self.out))
                    self.assertEqual(self.encoded, [])

    def test_copies_from_the_folder_above(self):
        """A copy of what would have been the output of photo.asf, in a deeper folder and in the top one."""
        for copy in ("C/deeper/other.mkv", "a.mkv"):
            for ext in LEFT_TYPES:
                with self.subTest(ext):
                    self.fresh()
                    self.put(f"B/photo{ext}", SRC_BYTES)
                    self.run_(sub="B")
                    self.put(copy, b"AV1" + SRC_BYTES)
                    there = tree(self.root)
                    self.run_("--delete-dups")
                    self.assertEqual(sums(tree(self.root)), sums(there), self.out)
                    self.assertEqual(sums(there), sums(self.data))

    def test_limit_1(self):
        """The one file converted is the one 0.5.3 took, and no group is gathered before its turn."""
        for ext in LEFT_TYPES:
            with self.subTest(ext):
                self.fresh()
                self.vr(ext, b"x" * 50000)
                self.put("other.mp4", SRC_BYTES + b"x" * 1000)
                self.run_("--collect-vr", "--limit", "1")
                self.assertEqual(self.encoded, ["other.mp4"])
                self.data["other.mkv"] = b"AV1" + self.data.pop("other.mp4")
                self.assertEqual(sums(tree(self.root)), sums(self.data), self.out)
                self.assertEqual(sums(tree(self.backup)), sums({"other.mp4": SRC_BYTES + b"x" * 1000}))

    def test_one_output_name(self):
        for ext in LEFT_TYPES:
            with self.subTest(ext):
                self.fresh()
                self.put(f"a{ext}", SRC_BYTES + b"x" * 5000)
                self.put("a.mp4", SRC_BYTES)
                self.run_()
                self.assertEqual(self.encoded, ["a.mp4"])
                self.assertEqual(self.status(), {"a.mp4": "done"})
                self.assertTrue((self.root / f"a{ext}").read_bytes() == self.data[f"a{ext}"])
                self.assertNotIn("conflict", self.out)

    def test_an_mkv_gathered_with_its_group(self):
        """An output is one of its group, as in 0.5.3, whatever lies beside it."""
        self.vr(".asf")
        av1 = lambda p: {**fake_probe(p), "streams": [{**fake_probe(p)["streams"][0], "codec_name": "av1"}]} \
            if str(p).endswith(".mkv") else fake_probe(p)
        for opts in ((), ("--collect-vr",)):
            self.assertIsNone(self.main(self.root, *CONV, "--max-ratio", "9", *opts, probe=av1), self.out)
        self.assertEqual(sorted(tree(self.root)), ["VR/A/Show_1_LR_180.mkv", "VR/A/Show_2_LR_180.mkv",
                                                   "VR/B/Show_3_LR_180.asf"], self.out)


ROW = "\t".join(("{}", "done", "1100000", "100000", "0.091", "3", "out_md5=" + "0" * 32)) + "\n"


class RowsBeside(Safe):
    """A5: state.unsaved.tsv holds whole rows; what is not one is used for nothing and stops nothing."""

    def setUp(self):
        super().setUp()
        self.state, self.aside = (self.root / ".av1batch" / n for n in ("state.tsv", "state.unsaved.tsv"))

    def test_only_whole_rows_are_read(self):
        whole = ROW.format("b.mp4")
        cut = [whole[:n] for n in range(1, len(whole))]  # every place a row can be cut at
        for text in cut:
            self.state_text("b.mp4\tfail\t5\t0\t\t0\twhy\n")
            self.state_text(text, self.aside.name)
            self.assertEqual(av1batch.load_state(self.state), {"b.mp4": "fail"}, text)
        self.state_text(whole, self.aside.name)
        self.assertEqual(av1batch.load_state(self.state), {"b.mp4": "done"})
        for text in ("b.mp4\tdone\n", "b.mp4\tdone\t3\t3\t1.000\t1\t\n", "b.mp4\twhat\t3\t3\t1.000\t1\t\n",
                     "b.mp4\tdone\tx\t3\t1.000\t1\tout_md5=" + "0" * 32 + "\n"):
            self.state_text(text, self.aside.name)
            self.assertEqual(av1batch.load_state(self.state), {"b.mp4": "fail"}, text)

    def test_a_cut_row_is_not_taken_for_a_result(self):
        self.put("b.mp4", SRC_BYTES)
        self.state_text("b.mp4\tfail\t5\t0\t\t0\twhy\n")
        self.state_text("b.mp4\tdone", self.aside.name)
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
        self.assertEqual(self.encoded, ["b.mp4"])
        self.assertFalse(self.aside.exists())
        self.assertIn("1 line", self.out)

    def test_a_cut_row_deletes_nothing(self):
        self.put("d/clip.mkv", SRC_BYTES + b"another video")
        self.put("p/clip.mp4", SRC_BYTES)
        self.write(self.backup / "d" / "clip.mp4", SRC_BYTES)
        for end in ("", "\n"):
            self.state_text(f"d/clip.mp4\tdone\t{len(SRC_BYTES)}{end}", self.aside.name)
            self.assertIsNone(self.main(self.root, *SKIP, "--delete-dups"), self.out)
            self.assertEqual(tree(self.root), self.data)

    def test_a_character_cut_in_two_stops_no_run(self):
        self.put("b.mp4", SRC_BYTES)
        self.state_text(ROW.format("a.mp4").encode() + "한".encode()[:1], self.aside.name)
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.status(), {"a.mp4": "done", "b.mp4": "done"})
        self.assertFalse(self.aside.exists())

    def test_a_write_that_fails_halfway(self):
        """The disk fills up in the middle of a name, in each file and at each try: no row before it is lost, and the
        part of a row it leaves is no result and stops no later run."""
        self.put("a.mp4", SRC_BYTES + b"1")
        self.put("한글.mp4", SRC_BYTES)
        full = []
        ffmpeg = self.at("한글.mp4", lambda: full.append(self.state.read_bytes()), then=self.encode)
        with torn_writes(lambda p: full and p.name.startswith("state."), 1):
            self.assertEqual(self.main(self.root, *CONV, ffmpeg=ffmpeg), 3, self.out)
        self.assertTrue(self.state.read_bytes().startswith(full[0]))
        self.assertEqual(av1batch.load_state(self.state), {"a.mp4": "done"})
        self.assertIsNone(self.main(self.root, *CONV), self.out)

    def test_moved_in_once_however_often_it_is_tried(self):
        rows = [ROW.format("a.mp4"), "b.mp4\tfail\t5\t0\t\t0\twhy\n", ROW.format("b.mp4")]
        real, held = Path.unlink, [3]

        def unlink(p, *a, **kw):
            if p == self.aside and held[0]:
                held[0] -= 1
                raise PermissionError(13, "in use", str(p))
            return real(p, *a, **kw)
        self.state_text("old.mp4\tskip_av1\t5\t0\t\t0\t\n")
        self.state_text("".join(rows), self.aside.name)
        with mock.patch.object(Path, "unlink", unlink), mock.patch.object(av1batch, "STATE_TRIES", 1):
            codes = [self.main(self.root, *CONV) for _ in range(4)]
        self.assertEqual([c if c is None else str(c)[:13] for c in codes], ["Cannot remove"] * 3 + [None], codes)
        self.assertEqual(["\t".join(r) + "\n" for r in state_rows(self.root)], ["old.mp4\tskip_av1\t5\t0\t\t0\t\n", *rows])

    def test_a_move_cut_short_goes_on_where_it_stopped(self):
        rows = [ROW.format(f"{n}.mp4") for n in "abc"]
        for cut in range(0, len("".join(rows)), 7):
            self.state_text("x.mp4\tfail\t5\t0\t\t0\twhy\n" + "".join(rows)[:cut])
            self.state_text("".join(rows), self.aside.name)
            av1batch.save_rows(self.state)
            lines = self.state.read_text(encoding="utf-8").split("\n")
            self.assertEqual([lines.count(r.strip("\n")) for r in rows], [1, 1, 1], cut)
            self.assertEqual(av1batch.load_state(self.state), {"x.mp4": "fail", **dict.fromkeys(("a.mp4", "b.mp4", "c.mp4"),
                                                                                               "done")}, cut)
            self.assertFalse(self.aside.exists())

    def test_a_newer_row_goes_after_an_older_one_of_its_file(self):
        fail = "b.mp4\tfail\t5\t0\t\t0\twhy\n"
        self.state_text(fail + ROW.format("b.mp4"))
        self.state_text(fail, self.aside.name)
        av1batch.save_rows(self.state)
        self.assertEqual(av1batch.load_state(self.state), {"b.mp4": "fail"})


@contextlib.contextmanager
def torn_writes(hit, size, before=lambda p: None):
    """Each write to a file hit(path) is true for leaves only its first size bytes there and fails; before(path) is
    called when the file has been opened."""
    real = Path.open

    class Torn:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def __getattr__(self, name):
            return getattr(self.f, name)

        def write(self, data):
            data = data if isinstance(data, bytes) else data.encode()
            self.f.flush()
            os.write(self.f.fileno(), data[:len(data) - len(data.lstrip(b"\n")) + size])
            raise OSError(errno.ENOSPC, "No space left on device")

    def open_(p, mode="r", *a, **kw):
        if "r" in mode or not hit(p):
            return real(p, mode, *a, **kw)
        f = real(p, mode, *a, **kw)
        before(p)
        return Torn(f)
    with mock.patch.object(Path, "open", open_):
        yield


class NothingCut(Safe):
    """PR #110 review 2, B2: whatever goes wrong, what is in state.tsv stays in it."""
    OLD = "x.mp4\tfail\t100\t0\t\t0\tone\n"
    THEIRS = "theirs.mp4\tfail\t5\t0\t\t0\twritten by another program\n"

    def setUp(self):
        super().setUp()
        self.state = self.state_text(self.OLD)
        self.aside = self.state.with_name("state.unsaved.tsv")

    def row(self, rel="y.mp4", status="fail"):
        av1batch.append_state(self.state, rel, status, 5, 0, 0, "why")

    def text(self):
        return self.state.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")

    def test_held_when_it_is_opened(self):
        """Held without sharing: neither its size nor its name can be seen, until the first try to add a row failed."""
        held, hit = [1], lambda p: held and str(p) == str(self.state)
        real_open, real_stat, real_os_stat, real_lexists = Path.open, Path.stat, os.stat, os.path.lexists

        def open_(p, mode="r", *a, **kw):
            if hit(p):
                if "a" in mode:
                    held.clear()
                in_use(p)
            return real_open(p, mode, *a, **kw)
        refuse = lambda real: lambda p, *a, **kw: in_use(p) if hit(p) else real(p, *a, **kw)
        with mock.patch.object(Path, "open", open_), mock.patch.object(Path, "stat", refuse(real_stat)), \
                mock.patch.object(os, "stat", refuse(real_os_stat)), \
                mock.patch.object(os.path, "lexists", lambda p: not hit(p) and real_lexists(p)):
            self.row()
        self.assertTrue(self.text().startswith(self.OLD), self.text())
        self.assertEqual(av1batch.load_state(self.state), {"x.mp4": "fail", "y.mp4": "fail"})

    def test_a_write_fails_halfway(self):
        for size in (0, 1, 7, 12):
            with self.subTest(size=size):
                self.state_text(self.OLD)
                with torn_writes(lambda p: p == self.state, size):
                    self.row("y.mp4", "skip_ratio")  # kept beside it
                self.assertTrue(self.text().startswith(self.OLD), self.text())
                self.assertEqual(av1batch.load_state(self.state)["y.mp4"], "skip_ratio")
                self.row("z.mp4")
                self.assertEqual({k: av1batch.load_state(self.state)[k] for k in ("x.mp4", "y.mp4", "z.mp4")},
                                 {"x.mp4": "fail", "y.mp4": "skip_ratio", "z.mp4": "fail"})
                self.assertFalse(self.aside.exists())

    def test_another_program_adds_a_row_meanwhile(self):
        """After this one looked at the file, and before its own write fails: at the open or halfway."""
        def add(p):
            with open(p, "r+b") as f:
                if self.THEIRS.encode() not in f.read():
                    f.write(self.THEIRS.encode())
        real = Path.open

        def refused(p, mode="r", *a, **kw):
            if p == self.state and "a" in mode:
                add(p)
                in_use(p)
            return real(p, mode, *a, **kw)
        for how in (torn_writes(lambda p: p == self.state, 3, add), mock.patch.object(Path, "open", refused)):
            with self.subTest(how=how), mock.patch.object(av1batch, "STATE_TRIES", 2):
                self.state_text(self.OLD)
                with how:
                    self.row()
                self.assertTrue(self.text().startswith(self.OLD + self.THEIRS), self.text())
                self.row("z.mp4")
                self.assertEqual({r: s for r, s in av1batch.load_state(self.state).items() if s},
                                 dict.fromkeys(("x.mp4", "theirs.mp4", "y.mp4", "z.mp4"), "fail"))

    def test_another_program_puts_a_new_file_there_meanwhile(self):
        new = self.OLD + self.THEIRS * 3

        def other(p):
            with open(p, "wb") as f:
                f.write(new.encode())
        with torn_writes(lambda p: p == self.state, 3, other):
            self.row()
        self.assertEqual(self.text().count(self.THEIRS), 3)

    def test_a_whole_row_after_a_part_of_it_counts(self):
        """Cut at any byte of it, in the middle of a character too."""
        whole = ROW.format("가나.mp4").encode()
        for n in range(1, len(whole)):
            self.state_text(self.OLD.encode() + whole[:n])
            av1batch.append_state(self.state, "가나.mp4", "skip_ratio", 5, 0, 0, "")
            self.assertTrue(self.state.read_bytes().startswith(self.OLD.encode() + whole[:n]), n)
            st = av1batch.load_state(self.state)
            self.assertEqual((st["x.mp4"], st["가나.mp4"]), ("fail", "skip_ratio"), n)

    def test_a_character_cut_in_two_stops_no_run(self):
        self.put("b.mp4", SRC_BYTES)
        cut = self.OLD.encode() + "한".encode()[:2]
        self.state_text(cut)
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertTrue(self.state.read_bytes().startswith(cut))
        self.assertEqual({k: v for k, v in av1batch.load_state(self.state).items() if v}, {"x.mp4": "fail", "b.mp4": "done"})
        self.assertIsNone(self.main(self.root, *CONV, "--find-dups"), self.out)

    PARTS = [c.encode()[:n] for c in ("é", "€", "\U0001f600") for n in range(1, len(c.encode()))]  # of 2, 3 and 4 bytes

    def test_a_line_that_ends_in_a_part_of_a_character_is_no_result(self):
        """Not what is left of it without that part either: whatever it says, it was not written whole."""
        b = self.put("b.mp4", SRC_BYTES)
        for part in self.PARTS:
            for status in ("done", "skip_av1", "skip_ratio", "fail", "dup_deleted"):
                line = f"b.mp4\t{status}".encode() + part
                for end in (b"", b"\n", b"\r\n", b"\r"):
                    with self.subTest(part=part, status=status, end=end):
                        self.state_text(self.OLD.encode() + line + end)
                        self.assertEqual(av1batch.load_state(self.state).get("b.mp4"), None)
            self.encoded.clear()
            shutil.rmtree(self.backup, True)
            self.write(b, SRC_BYTES)
            if b.with_suffix(".mkv").exists():  # of the part before
                b.with_suffix(".mkv").unlink()
            before = self.state_text(self.OLD.encode() + b"b.mp4\tskip_ratio" + part + b"\n").read_bytes()
            self.assertIsNone(self.main(self.root, *CONV), self.out)
            self.assertEqual(self.encoded, ["b.mp4"])
            self.assertTrue(self.state.read_bytes().startswith(before))

    def test_a_whole_row_before_after_or_beside_such_a_line_counts(self):
        line = ROW.format("b.mp4").encode()[:-2] + b"\xe2\r\n"
        whole = b"b.mp4\tskip_ratio\t5\t5\t1.000\t0\t\n"
        for text, aside in ((whole + line, b""), (line + whole, b""), (line, whole), (whole + line, whole)):
            with self.subTest(text=text, aside=aside):
                self.state_text(text)
                self.state_text(aside, self.aside.name)
                self.assertEqual(av1batch.load_state(self.state), {"b.mp4": "skip_ratio"})
                for _ in range(2):
                    av1batch.save_rows(self.state)
                    self.assertEqual(av1batch.load_state(self.state), {"b.mp4": "skip_ratio"})
                self.assertTrue(self.state.read_bytes().startswith(text))

    def test_such_a_line_deletes_nothing(self):
        """A whole row of a conversion but for the last byte of its hash: without the hash, the video that has the name of
        the output now would be taken for it, and the copy of the original deleted."""
        self.put("video.mkv", SRC_BYTES + b"another video")
        self.put("p/video.mp4", SRC_BYTES)
        self.write(self.backup / "video.mp4", SRC_BYTES)
        row = f"video.mp4\tdone\t{len(SRC_BYTES)}\t5\t0.000\t3\tout_md5=".encode() + b"0" * 31
        for part in self.PARTS:
            with self.subTest(part=part):
                self.put("p/video.mp4", SRC_BYTES)
                self.state_text(row + part + b"\r\n" + ROW.format("other.mp4").encode())
                self.assertIsNone(self.main(self.root, *SKIP, "--delete-dups"), self.out)
                self.assertEqual(sums(tree(self.root)), sums(self.data))
                self.assertIsNone(self.main(self.root, "--find-dups"), self.out)
                self.assertIn("duplicates: 0 file(s)", self.out)

    def test_text_that_is_not_utf_8_still_stops_it(self):
        self.put("한글.mp4", SRC_BYTES)
        before = self.state_text("한글.mp4\tdone\t5\t5\t1.000\t0\t\n".encode("cp949")).read_bytes()
        self.assertIsInstance(self.main(self.root, *CONV), str)
        self.assertEqual((self.encoded, self.state.read_bytes()), ([], before))

    def no_sync(self, times=10 ** 9):
        """The disk does not confirm what is written to state.tsv, this many times."""
        real, left = av1batch.sync_fd, [times]

        def sync(fd):
            if left[0] and os.path.samestat(os.fstat(fd), os.stat(self.state)):
                left[0] -= 1
                raise OSError(errno.EIO, "I/O error")
            return real(fd)
        return mock.patch.object(av1batch, "sync_fd", sync)

    def count(self, rel):
        return sum(line.startswith(rel + "\t") for line in self.text().split("\n"))

    def test_rows_beside_it_stay_until_the_disk_confirms_them_at_the_start(self):
        """Also when state.tsv has them already, by an earlier try or an earlier run."""
        self.put("b.mp4", SRC_BYTES)
        row = ROW.format("a.mp4")
        for there in ("", row):
            with self.subTest(there=there):
                self.state_text(self.OLD + there)
                self.state_text(row, self.aside.name)
                self.encoded.clear()
                for _ in range(2):
                    with self.no_sync(), mock.patch.object(av1batch, "STATE_TRIES", 3):
                        code = self.main(self.root, *SKIP)
                    self.assertIsInstance(code, str, self.out)  # exit code 1
                    self.assertIn("I/O error", code)
                    self.assertEqual(self.aside.read_text(encoding="utf-8"), row)
                    self.assertEqual((self.text(), self.encoded), (self.OLD + row, []))
                self.assertIsNone(self.main(self.root, *SKIP), self.out)
                self.assertFalse(self.aside.exists())
                self.assertEqual(self.text(), self.OLD + row)

    def merge_at_the_end(self, times):
        """A run whose first result goes beside state.tsv, as the file is held then, and whose sync fails so often."""
        self.put("a.mp4", SRC_BYTES + b"1")
        self.put("b.mp4", SRC_BYTES)
        real, held = Path.open, [2]

        def open_(p, mode="r", *a, **kw):
            if held[0] and p == self.state and "a" in mode and self.encoded:
                held[0] -= 1
                in_use(p)
            return real(p, mode, *a, **kw)
        with self.no_sync(times), mock.patch.object(Path, "open", open_), mock.patch.object(av1batch, "STATE_TRIES", 2):
            return self.main(self.root, *CONV)

    def test_rows_beside_it_stay_until_the_disk_confirms_them_in_a_run(self):
        self.assertEqual(self.merge_at_the_end(10 ** 9), 3, self.out)
        self.assertIn("WARNING: cannot write", self.out)
        self.assertIn("exit code 3", self.out)
        self.assertEqual([r.split("\t")[0] for r in av1batch.unsaved_rows(self.state)[0]], ["a.mp4", "b.mp4"])
        self.assertEqual((self.count("a.mp4"), self.count("b.mp4")), (1, 1), self.text())
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertFalse(self.aside.exists())
        self.assertEqual((self.count("a.mp4"), self.count("b.mp4")), (1, 1), self.text())

    def test_confirmed_at_the_second_try(self):
        self.assertIsNone(self.merge_at_the_end(1), self.out)
        self.assertFalse(self.aside.exists())
        self.assertEqual((self.count("a.mp4"), self.count("b.mp4")), (1, 1), self.text())
        self.assertEqual(self.encoded, ["a.mp4", "b.mp4"])

    def test_rows_moved_in_once_when_the_disk_does_not_confirm_them(self):
        """The write went through, and only the sync failed: the next try adds none of them again."""
        self.state_text(ROW.format("a.mp4"), self.aside.name)
        real, left = av1batch.sync_fd, [1]

        def sync(fd):
            if left and left.pop():
                raise OSError(errno.EIO, "I/O error")
            return real(fd)
        with mock.patch.object(av1batch, "sync_fd", sync):
            av1batch.save_rows(self.state, ROW.format("b.mp4").strip("\n"), tries=2)
        self.assertEqual(self.text(), self.OLD + ROW.format("a.mp4") + ROW.format("b.mp4"))


class RootUnreadable(Safe):
    """A7: a folder that cannot be listed is not an empty one."""
    MODES = ((), ("--dry-run",), ("--find-dups",), ("--delete-dups",), ("--collect-vr",), ("--detach",))

    def test_listing_refused(self):
        self.put("a.mp4", SRC_BYTES)
        real = os.scandir

        def scandir(p="."):
            if str(p) == str(self.root):
                raise PermissionError(13, "Permission denied", str(p))
            return real(p)
        for mode in self.MODES:
            with self.subTest(mode=mode), mock.patch.object(os, "scandir", scandir):
                code = self.main(self.root, *CONV, *mode)
                self.assertIn("Cannot list", str(code))
                self.assertFalse((self.root / ".av1batch").exists())

    def test_work_folder_refused(self):
        self.put("a.mp4", SRC_BYTES)
        real = Path.mkdir

        def mkdir(p, *a, **kw):
            if ".av1batch" in p.parts:
                raise PermissionError(13, "Permission denied", str(p))
            return real(p, *a, **kw)
        with mock.patch.object(Path, "mkdir", mkdir):
            for mode in ((), ("--find-dups",), ("--delete-dups",)):
                with self.subTest(mode=mode):
                    self.assertIn("Cannot make", str(self.main(self.root, *CONV, *mode)))
        self.assertEqual(tree(self.root), self.data)

    def test_an_empty_folder_is_fine(self):
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertIn("0 files to process", self.out)


class AnyErrorAnywhere(Safe):
    """The rules, over folders with copies and VR groups and one error at a time.

    allowed() is the rule of 0.5.3 written down apart from the script: of files with the same bytes the first is kept
    (under VR, then the shallower path, then by name), and a VR group over several folders goes to the folder with the most of its files
    (then that of its first part). With an error at any point a run deletes and moves no file outside that, loses no
    content, and when it deletes it ends at the error with exit code 3."""
    LAYOUTS = 12

    def layout(self, rnd):
        files = {}
        for c in range(rnd.randint(1, 3)):
            data = SRC_BYTES + b"copy%d" % c
            for _ in range(rnd.randint(2, 3)):
                files[rnd.choice(("", "sub/", "sub/deep/", "VR/x/")) + f"c{c}{rnd.randint(0, 9)}.mp4"] = data
        for g in range(rnd.randint(1, 2)):
            for n in range(1, rnd.randint(3, 5)):
                ext = rnd.choice((".mp4", ".mp4", ".mkv", ".asf", ".mts"))  # the last two are not looked at
                files[f"VR/{rnd.choice('ABC')}/ABVR-10{g}_{n}{ext}"] = SRC_BYTES + b"vr%d%d" % (g, n)
        part = next((r for r in files if "ABVR-100" in r and r.endswith(".mp4")), None)
        if part and rnd.random() < .5:  # a copy of a part, outside its group
            files["part copy.mp4"] = files[part]
        return files

    def allowed(self, files):
        """(files that may be deleted, file -> the path it may move to)."""
        old = {r: d for r, d in files.items() if Path(r).suffix not in LEFT_TYPES}
        first = lambda r: (r.split("/")[0].lower() != "vr", r.count("/"), r)
        groups = {}
        for r in sorted(old, key=first):
            groups.setdefault(old[r], []).append(r)
        gone = {r for g in groups.values() for r in g[1:]}
        moves = {}
        for g in ("ABVR-100", "ABVR-101"):
            left = sorted(r for r in old if g in r and r not in gone)
            dirs = sorted({r.rpartition("/")[0] for r in left})
            if len(dirs) > 1:
                count = lambda d: sum(r.startswith(d + "/") for r in left)
                target = max(dirs, key=lambda d: (count(d), d == min(left, key=lambda r: Path(r).name).rpartition("/")[0]))
                moves.update({r: target + "/" + Path(r).name for r in left if not r.startswith(target + "/")})
        return gone, moves

    def errors(self, files):
        """One error each: the operation, the file and which call of it fails."""
        deny = lambda p: PermissionError(13, "Permission denied", str(p))

        def patch(owner, name, hit, nth):
            real, seen = getattr(owner, name), [0]

            def f(*a, **kw):
                if hit(*a):
                    seen[0] += 1
                    if seen[0] == nth:
                        raise deny(a[0])
                return real(*a, **kw)
            return mock.patch.object(owner, name, f)
        rels = sorted(files)
        for rel, nth in itertools.product(rels, (1, 2, 3)):
            at = str(self.root / rel)
            yield f"stat {nth} of {rel}", patch(Path, "stat", lambda p, *a, at=at: str(p) == at and by_script_of(3), nth)
        for rel, nth in itertools.product(rels, (1, 2)):
            at = str(self.root / rel)
            yield f"hash {nth} of {rel}", patch(av1batch, "md5_file", lambda p, at=at: str(p) == at, nth)
        for rel in rels:
            at = str(self.root / rel)
            yield f"rename of {rel}", patch(os, "rename", lambda a, b, *x, at=at: str(a) == at, 1)
            yield f"delete of {rel}", patch(Path, "unlink", lambda p, *a, at=at: str(p).startswith(at + av1batch.QUARANTINE[0]), 1)
        for nth in (1, 2, 3):
            yield f"state row {nth}", mock.patch.object(av1batch, "append_rows", self.row_fails(nth))

    def row_fails(self, nth):
        real, seen = av1batch.append_rows, [0]

        def rows(path, *a, **kw):
            seen[0] += 1
            if seen[0] >= nth:
                raise OSError(errno.ENOSPC, "No space left on device", str(path))
            return real(path, *a, **kw)
        return rows

    def probe(self, path):
        info = fake_probe(path)
        if Path(path).suffix in LEFT_TYPES:  # a codec that is converted
            info["streams"][0]["codec_name"] = "wmv2"
        return info

    def run_on(self, files, patch, *opts):
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.backup, ignore_errors=True)
        for rel, data in files.items():
            self.write(self.root / rel, data)
        self.encoded.clear()
        with patch:
            code = self.main(self.root, *SKIP, *opts, probe=self.probe)
        return code, tree(self.root)

    def test_no_more_than_the_rule_allows(self):
        rnd = random.Random(110)
        runs = 0
        with mock.patch.object(av1batch, "STATE_TRIES", 1):
            for n in range(self.LAYOUTS):
                files = self.layout(rnd)
                gone, moves = self.allowed(files)
                code, after = self.run_on(files, contextlib.nullcontext(), "--delete-dups", "--collect-vr")
                olds = {r for r in files if Path(r).suffix not in LEFT_TYPES}
                others = {r: files[r] for r in set(files) - olds}  # of types left as they are
                expected = {moves.get(r, r) for r in olds - gone}
                self.assertIsNone(code, self.out)
                self.assertEqual(set(after), expected | set(others), (files.keys(), self.out))
                faults = list(self.errors(files))
                for name, patch in rnd.sample(faults, min(len(faults), 25)):
                    with self.subTest(layout=n, error=name):
                        code, after = self.run_on(files, patch, "--delete-dups", "--collect-vr")
                        runs += 1
                        self.assertEqual(sums({r: after.get(r, b"") for r in others}), sums(others))
                        here = {r for r in olds if r in after and after[r] == files[r]}
                        there = {r for r in olds - here if r in moves and after.get(moves[r]) == files[r]}
                        self.assertLessEqual(olds - here - there, gone, self.out)
                        self.assertLessEqual({files[r] for r in olds}, set(after.values()), "content lost")
                        if "Stopping: --delete-dups" in self.out:
                            self.assertEqual((code, self.encoded, there), (3, [], set()), self.out)
        self.assertGreater(runs, 200)


def by_script_of(depth):
    return Path(sys._getframe(depth).f_code.co_filename).name == "av1batch.py"


@unittest.skipUnless(REAL, NEEDS_REAL)
class RealCollect(Safe):
    def test_an_asf_stays_and_the_mp4_beside_it_are_gathered(self):
        clip = ("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=3,noise=alls=60:allf=t")
        for n, d, ext, codec in ((1, "A", ".mp4", "libx264"), (2, "B", ".mp4", "libx264"), (3, "B", ".asf", "wmv2")):
            p = self.root / "VR" / d / f"Show_{n}_LR_180{ext}"
            p.parent.mkdir(parents=True, exist_ok=True)
            make(*clip, "-c:v", codec, "-b:v", "5M", "-pix_fmt", "yuv420p", "-threads", "4", p)
            self.assertGreater(p.stat().st_size, av1batch.MIN_BYTES)
        code, out = run_script(self.root, *SKIP, "--preset", "12", "--max-ratio", "9", "--collect-vr")
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(tree(self.root)), ["VR/A/Show_1_LR_180.mp4", "VR/A/Show_2_LR_180.mp4",
                                                   "VR/B/Show_3_LR_180.asf"], out)
        self.assertIn("1 video file of types that are not converted: 1 .asf", out)


if __name__ == "__main__":
    unittest.main()
