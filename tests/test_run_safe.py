"""PR #110 review 1: a run that goes on after an error must not delete, move or merge more than 0.5.3 did.

The rules these tests hold. While --delete-dups deletes, any error reading, deleting or writing a record ends the run:
no more copies are deleted, nothing is converted or gathered, and the exit code is 3. What could not be told (a size not
read, a file number that proves nothing, a record line cut short) is no ground to delete, move or merge. And
--delete-dups and --collect-vr keep, delete and move the files 0.5.3 did, whatever types were added since.

Stand-ins for ffmpeg, but for the class with real ffmpeg. Run from the repository root:
python -m unittest discover -s tests -v
"""
import contextlib, errno, itertools, os, random, shutil, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, fake_ffmpeg, fake_probe, junction, remove_junction, state_rows  # noqa: E402
from test_public_review import CONV, NEEDS_REAL, REAL, make, run_script  # noqa: E402
from test_run_robust import NEW_TYPES, Robust, source_of  # noqa: E402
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

    def test_a_small_one_is_not_converted_when_it_can_be_read_again(self):
        small, big = self.put("K.mp4", SMALL), self.put("big.mp4", SRC_BYTES)
        with stat_fails(small, big, times=1):
            self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.encoded, ["big.mp4"])
        self.assertEqual(small.read_bytes(), SMALL)
        self.assertEqual(tree(self.backup), {"big.mp4": SRC_BYTES})
        self.assertEqual(self.status(), {"big.mp4": "done"})  # as for any small file: no row
        self.assertIn("1,000,000 bytes or less", self.out)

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


class NewTypeOutputs(Safe):
    """A4: the .mkv made from a type added since 0.5.3 is none of --collect-vr's and --delete-dups' files."""
    ONE, TWO, ASF = ("VR/A/Show_1_LR_180.mp4", "VR/B/Show_2_LR_180.mp4", "VR/B/Show_3_LR_180.asf")

    def setUp(self):
        super().setUp()
        for n, rel in enumerate((self.ONE, self.TWO, self.ASF)):
            self.put(rel, SRC_BYTES + bytes([n]))

    def probe(self, path):
        info = fake_probe(path)
        if str(path).endswith(".asf"):
            info["streams"][0]["codec_name"] = "wmv2"
        return info

    def moved(self):
        """True when the second part went to the first, as in 0.5.3."""
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("Show_[12]*")) == [
            self.ONE, "VR/A/Show_2_LR_180.mp4"]

    def test_gathered_in_the_run_that_converts_it(self):
        self.assertIsNone(self.main(self.root, *SKIP, "--collect-vr", probe=self.probe), self.out)
        self.assertEqual(self.encoded, [Path(self.ASF).name])
        self.assertTrue(self.moved(), self.out)
        self.assertTrue((self.root / self.ASF).with_suffix(".mkv").exists())

    def test_gathered_in_a_later_run(self):
        self.assertIsNone(self.main(self.root, *SKIP, probe=self.probe), self.out)
        self.assertEqual(self.encoded, [Path(self.ASF).name])
        made = (self.root / self.ASF).with_suffix(".mkv")
        with made.open("ab") as f:  # tags added since, and big enough for a folder run to look at
            f.write(b"\0" * av1batch.MIN_BYTES)
        self.assertIsNone(self.main(self.root, *SKIP, "--collect-vr", probe=self.probe), self.out)
        self.assertTrue(self.moved(), self.out)
        self.assertTrue(made.exists())

    def test_by_the_path_of_a_junction(self):
        """The output counts for no folder by another path to it either."""
        self.assertIsNone(self.main(self.root, *SKIP, probe=self.probe), self.out)
        link = self.root / "VR" / "link"
        junction(link, self.root / "VR" / "B")
        self.addCleanup(lambda: os.path.lexists(link) and remove_junction(link))
        made = self.root / Path(self.ASF).with_suffix(".mkv")
        outputs = av1batch.NewTypeOutputs(self.root, self.root / ".av1batch" / "state.tsv")
        self.assertEqual([outputs.managed(p) for p in (made, link / made.name, self.root / self.TWO, self.root / self.ASF)],
                         [False, False, True, False])

    def test_never_a_duplicate(self):
        out = b"AV1" + SRC_BYTES
        ffmpeg = lambda cmd, log: Path(cmd[-1]).write_bytes(out) and 0
        self.assertIsNone(self.main(self.root, *SKIP, "--max-ratio", "9", probe=self.probe, ffmpeg=ffmpeg), self.out)
        made = (self.root / self.ASF).with_suffix(".mkv")
        copy = self.write(self.root / "copy.mkv", out)
        self.assertIsNone(self.main(self.root, *SKIP, "--delete-dups", probe=self.probe), self.out)
        self.assertEqual((made.exists(), copy.exists()), (True, True), self.out)

    def test_an_output_of_an_old_type_still_counts(self):
        ffmpeg = lambda cmd, log: Path(cmd[-1]).write_bytes(source_of(cmd).read_bytes() + b"AV1") and 0
        av1 = lambda p: {**fake_probe(p), "streams": [{**fake_probe(p)["streams"][0], "codec_name": "av1"}]} \
            if str(p).endswith(".mkv") else fake_probe(p)
        self.assertIsNone(self.main(self.root, *CONV, "--max-ratio", "9", ffmpeg=ffmpeg, probe=av1), self.out)  # all three
        self.assertIsNone(self.main(self.root, *CONV, "--collect-vr", probe=av1), self.out)
        self.assertTrue((self.root / "VR" / "A" / "Show_2_LR_180.mkv").exists(), self.out)
        self.assertTrue((self.root / "VR" / "B" / "Show_3_LR_180.mkv").exists(), self.out)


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

    def test_a_write_that_fails_halfway_leaves_nothing(self):
        """The disk fills up in the middle of a name, in each file and at each try."""
        self.put("a.mp4", SRC_BYTES + b"1")
        self.put("한글.mp4", SRC_BYTES)
        real, full = Path.open, []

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
                os.write(self.f.fileno(), data.lstrip(b"\n")[:1])
                raise OSError(errno.ENOSPC, "No space left on device")

        def open_(p, mode="r", *a, **kw):
            f = real(p, mode, *a, **kw)
            return Torn(f) if full and "r" not in mode and p.name.startswith("state.") else f
        ffmpeg = self.at("한글.mp4", lambda: full.append(1), then=self.encode)
        with mock.patch.object(Path, "open", open_):
            self.assertEqual(self.main(self.root, *CONV, ffmpeg=ffmpeg), 3, self.out)
        self.assertEqual(self.status(), {"a.mp4": "done"})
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


class OneOutputName(Safe):
    """A6: inputs that would make one output: the types 0.5.3 converted come first."""

    def test_the_old_type_is_converted(self):
        self.put("a.mts", SRC_BYTES + b"x" * 5000)
        self.put("a.mp4", SRC_BYTES)
        self.put("b.mp4", SRC_BYTES + b"x" * 9000)
        self.assertIsNone(self.main(self.root, *CONV, "--dry-run"), self.out)
        shown = self.out[self.out.index("a.mts"):]
        self.assertIn("name conflict", shown)
        self.assertLess(self.out.index("GB  a.mp4"), self.out.index("GB  a.mts"))
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.encoded, ["b.mp4", "a.mp4"])
        self.assertEqual(self.status(), {"b.mp4": "done", "a.mp4": "done", "a.mts": "skip_conflict"})
        self.assertEqual((self.root / "a.mts").read_bytes(), self.data["a.mts"])
        for text in (self.out, self.log()):
            self.assertRegex(text, r"skip: a\.mkv already exists.*name conflict")
            self.assertRegex(text, r"Result: .*1 left for a name conflict")

    def test_the_name_is_kept_for_an_old_type_that_waits(self):
        """a.mp4 failed, or is skipped for its codec: with a.mts converted, no later run could convert it."""
        self.put("a.mts", SRC_BYTES + b"x" * 5000)
        self.put("a.mp4", SRC_BYTES)
        fails = lambda cmd, log: 1 if source_of(cmd).name == "a.mp4" else self.encode(cmd, log)
        self.assertEqual(self.main(self.root, *CONV, ffmpeg=fails), 3, self.out)
        self.assertEqual(self.status(), {"a.mp4": "fail"})
        self.assertRegex(self.out, r"name conflict: .*a\.mp4")
        self.assertIsNone(self.main(self.root, *CONV), self.out)  # not tried again, and still waiting
        self.assertEqual((self.encoded, self.status()), ([], {"a.mp4": "fail"}))
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed"), self.out)
        self.assertEqual(self.encoded, ["a.mp4"])

    def test_an_old_type_that_stays_as_it_is_holds_nothing_back(self):
        self.put("a.mts", SRC_BYTES + b"x" * 5000)
        self.put("a.mp4", SRC_BYTES)
        self.state_text("a.mp4\tskip_ratio\t5\t5\t1.000\t0\t\n")
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.encoded, ["a.mts"])

    def test_old_types_keep_their_order(self):
        """Two types of 0.5.3: the bigger one first, as then."""
        self.put("a.avi", SRC_BYTES + b"x" * 5000)
        self.put("a.mp4", SRC_BYTES)
        self.put("a.3gp", SRC_BYTES + b"x" * 9000)
        self.assertIsNone(self.main(self.root, *CONV), self.out)
        self.assertEqual(self.encoded, ["a.avi"])
        self.assertEqual(self.status(), {"a.avi": "done", "a.mp4": "skip_conflict", "a.3gp": "skip_conflict"})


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
                ext = rnd.choice((".mp4", ".mp4", ".mkv", ".asf", ".mts"))
                files[f"VR/{rnd.choice('ABC')}/ABVR-10{g}_{n}{ext}"] = SRC_BYTES + b"vr%d%d" % (g, n)
        part = next((r for r in files if "ABVR-100" in r and r.endswith(".mp4")), None)
        if part and rnd.random() < .5:  # a copy of a part, outside its group
            files["part copy.mp4"] = files[part]
        return files

    def allowed(self, files):
        """(files that may be deleted, file -> the path it may move to)."""
        old = {r: d for r, d in files.items() if Path(r).suffix not in NEW_TYPES}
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
        if Path(path).suffix in NEW_TYPES:  # converted, in the run that gathers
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
                olds = {r for r in files if Path(r).suffix not in NEW_TYPES}
                expected = {moves.get(r, r) for r in olds - gone}
                made = {str(Path(r).with_suffix(".mkv").as_posix()) for r in files if Path(r).suffix in NEW_TYPES}
                self.assertIsNone(code, self.out)
                self.assertEqual(set(after) - made, expected - made, (files.keys(), self.out))
                faults = list(self.errors(files))
                for name, patch in rnd.sample(faults, min(len(faults), 25)):
                    with self.subTest(layout=n, error=name):
                        code, after = self.run_on(files, patch, "--delete-dups", "--collect-vr")
                        runs += 1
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
    def test_an_asf_converted_by_real_ffmpeg_moves_nothing(self):
        clip = ("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=3,noise=alls=60:allf=t")
        for n, d, ext, codec in ((1, "A", ".mp4", "libx264"), (2, "B", ".mp4", "libx264"), (3, "B", ".asf", "wmv2")):
            p = self.root / "VR" / d / f"Show_{n}_LR_180{ext}"
            p.parent.mkdir(parents=True, exist_ok=True)
            make(*clip, "-c:v", codec, "-b:v", "5M", "-pix_fmt", "yuv420p", "-threads", "4", p)
            self.assertGreater(p.stat().st_size, av1batch.MIN_BYTES)
        code, out = run_script(self.root, *SKIP, "--preset", "12", "--max-ratio", "9", "--collect-vr")
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(tree(self.root)), ["VR/A/Show_1_LR_180.mp4", "VR/A/Show_2_LR_180.mp4",
                                                   "VR/B/Show_3_LR_180.mkv"], out)


if __name__ == "__main__":
    unittest.main()
