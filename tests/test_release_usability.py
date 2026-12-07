"""Regression tests for the first-release usability changes, on synthetic files in a temp folder:
space accounting kept apart from the video reduction, a dry run that leaves no state folder, VR folder
regrouping only on request, and encoder diagnosis / automatic choice.

ffmpeg/ffprobe are replaced by stubs, so no real video, encoder or GPU is needed.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import io, json, os, subprocess, sys, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, Tmp, fake_ffmpeg, fake_probe, state_rows  # noqa: E402
import av1batch  # noqa: E402

GB = 10 ** 9
OUT_BYTES = 100_000  # what fake_ffmpeg writes
STATUS_PY = Path(__file__).resolve().parents[1] / "claude-plugin" / "av1-progress" / "hooks" / "status.py"


class FakeFFmpeg:
    """subprocess.run stand-in: lists the given encoders and answers test encodes as told."""

    def __init__(self, listed=("av1_nvenc", "libsvtav1"), works=("av1_nvenc", "libsvtav1"), dav1d=True):
        self.listed, self.works, self.dav1d, self.tests = set(listed), set(works), dav1d, []

    def __call__(self, cmd, *a, **kw):
        if "-encoders" in cmd:
            out = "".join(f" V....D {e}  x\n" for e in sorted(self.listed))
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
        if "-decoders" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=" V....D libdav1d  x\n" if self.dav1d else "", stderr="")
        if "lavfi" in cmd:
            enc = cmd[cmd.index("-c:v") + 1]
            self.tests.append(enc)
            if enc in self.works:
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=f"[{enc} @ 0x1] No capable devices found\n")
        raise AssertionError(f"unexpected command {cmd}")


class Run(Tmp):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.ff = FakeFFmpeg()

    def main(self, *argv, volumes=None, ffmpeg=fake_ffmpeg):
        out = io.StringIO()
        patches = [mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]),
                   mock.patch.object(av1batch.subprocess, "run", self.ff),
                   mock.patch.object(av1batch, "probe", fake_probe),
                   mock.patch.object(av1batch, "run_ffmpeg", ffmpeg),
                   mock.patch.object(av1batch, "extract_covers", lambda *a: []),
                   mock.patch.object(av1batch, "decode_errors", lambda *a: None)]
        if volumes:
            patches.append(mock.patch.object(av1batch, "volume_of", volumes))
        code = None
        for p in patches:
            p.start()
        try:
            with redirect_stdout(out):
                av1batch.main()
        except SystemExit as e:
            code = e.code
        finally:
            for p in reversed(patches):
                p.stop()
        self.out = out.getvalue()
        return code

    def log(self):
        p = self.root / ".av1batch" / "av1batch.log"
        return p.read_text(encoding="utf-8") if p.exists() else ""


class FakeDrives:
    """Volumes by path prefix (prefix -> volume id, None: unreadable) with free bytes per volume (None:
    unreadable), standing in for dev_of / volume_of / drive_visible."""

    def __init__(self, mounts, free):
        self.mounts = {str(Path(k)): v for k, v in mounts.items()}
        self.free = free

    def dev_of(self, path):
        p = str(Path(path))
        best = max((m for m in self.mounts if p == m or p.startswith(m.rstrip(os.sep) + os.sep)), key=len, default=None)
        return None if best is None or self.mounts[best] is None else (self.mounts[best], Path(best))

    def volume_of(self, path):
        d = self.dev_of(path) if path is not None else None
        f = self.free.get(d[0]) if d else None
        return None if f is None else (d[0], f)

    def patch(self):
        return mock.patch.multiple(av1batch, dev_of=self.dev_of, volume_of=self.volume_of,
                                   drive_visible=lambda p: self.dev_of(p) is not None)


ROOT, BACKUP = Path("/v/Videos"), Path("/v/Videos_orig")
ARCHIVE = "E:\\Videos_orig"


def drive_lines(report):
    return [l.strip() for l in report.splitlines() if l.strip().startswith("drive of")]


class SpaceReport(unittest.TestCase):
    """Issue 2: the video reduction, where the originals went and each drive's free-space change are apart."""

    def space(self, drives, extra=(), archive=None):
        with drives.patch():
            return av1batch.Space([(str(ROOT), ROOT), (str(BACKUP), BACKUP), *extra], archive)

    def report(self, drives, sp):
        with drives.patch():
            return "\n".join(sp.report(ROOT, BACKUP))

    def test_default_backup_on_same_drive_is_not_counted_as_freed(self):
        # the issue's case: 10 GB original -> 4 GB output, original kept on the same drive
        d = FakeDrives({"/v": 1}, {1: 100 * GB})
        sp = self.space(d)
        with d.patch():
            sp.converted("a.mp4", ROOT / "a.mkv", 10 * GB, 4 * GB, BACKUP / "a.mp4")
        d.free[1] = 96 * GB
        r = self.report(d, sp)
        self.assertIn("video size: 10.00 GB -> 4.00 GB (6.00 GB smaller", r)
        self.assertIn("10.00 GB kept in", r)
        self.assertIn("same drive as the folder", r)
        lines = drive_lines(r)
        self.assertEqual(len(lines), 1, r)  # one drive, counted once
        self.assertIn("expected -4.00 GB free from file sizes", lines[0])
        self.assertIn("observed 96.0 GB free (was 100.0 GB, -4.00 GB", lines[0])

    def test_deleted_original_frees_the_reduction(self):
        d = FakeDrives({"/v": 1}, {1: 100 * GB})
        sp = self.space(d)
        with d.patch():
            sp.converted("a.mp4", ROOT / "a.mkv", 10 * GB, 4 * GB, None)
        d.free[1] = 106 * GB
        r = self.report(d, sp)
        self.assertIn("originals: 10.00 GB deleted", r)
        self.assertIn("expected +6.00 GB free", r)
        self.assertIn("+6.00 GB; includes any other writes", r)

    def test_backup_on_another_drive(self):
        d = FakeDrives({"/v": 1, "/v/Videos_orig": 2}, {1: 100 * GB, 2: 500 * GB})
        sp = self.space(d)
        with d.patch():
            sp.converted("a.mp4", ROOT / "a.mkv", 10 * GB, 4 * GB, BACKUP / "a.mp4")
        r = self.report(d, sp)
        lines = drive_lines(r)
        self.assertEqual(len(lines), 2, r)
        self.assertIn("expected +6.00 GB", lines[0])
        self.assertIn("expected -10.00 GB", lines[1])
        self.assertNotIn("same drive", r)

    def test_source_in_a_folder_mounted_from_another_drive(self):
        # review finding 3: a junction under the folder leads to drive 2; its conversion counts there
        junc = ROOT / "junc"
        d = FakeDrives({"/v": 1, str(junc): 2}, {1: 100 * GB, 2: 300 * GB})
        sp = self.space(d, extra=[(None, junc)])
        with d.patch():
            sp.converted("junc/a.mp4", junc / "a.mkv", 10 * GB, 4 * GB, None)
        r = self.report(d, sp)
        lines = drive_lines(r)
        self.assertEqual(len(lines), 2, r)
        self.assertTrue(lines[0].startswith("drive of " + str(ROOT)) and "expected +0.00 GB" in lines[0], r)
        self.assertTrue(lines[1].startswith("drive of " + str(junc)) and "expected +6.00 GB" in lines[1], r)

    def test_backup_path_mounted_from_another_drive(self):
        d = FakeDrives({"/v": 1, "/v/Videos_orig/big": 2}, {1: 100 * GB, 2: 300 * GB})
        sp = self.space(d, extra=[(None, BACKUP / "big")])
        with d.patch():
            sp.converted("big/a.mp4", ROOT / "big" / "a.mkv", 10 * GB, 4 * GB, BACKUP / "big" / "a.mp4")
        lines = drive_lines(self.report(d, sp))
        self.assertIn("expected +6.00 GB", lines[0])
        self.assertIn("expected -10.00 GB", lines[1])
        self.assertIn("kept in " + str(BACKUP) + " (not on the folder's drive)", self.report(d, sp))

    def test_unreadable_drive_keeps_the_sign(self):
        # review finding 7: a positive change on an unreadable drive printed "expected --6.00 GB"
        d = FakeDrives({"/v/Videos": None, "/v/Videos_orig": None}, {})
        sp = self.space(d)
        with d.patch():
            sp.converted("a.mp4", ROOT / "a.mkv", 10 * GB, 4 * GB, None)
        r = self.report(d, sp)
        self.assertNotIn("--", r)
        lines = drive_lines(r)
        self.assertEqual(len(lines), 2, r)  # two unreadable places are not merged into one guess
        self.assertIn("drive of " + str(ROOT) + ": expected +6.00 GB free from file sizes; observed: not available", lines[0])
        self.assertIn("drive of " + str(BACKUP) + ": expected +0.00 GB", lines[1])

    def test_observed_lookup_failure_is_qualified(self):
        d = FakeDrives({"/v": 1}, {1: 100 * GB})
        sp = self.space(d)
        with d.patch():
            sp.converted("a.mp4", ROOT / "a.mkv", 10 * GB, 4 * GB, BACKUP / "a.mp4")
        d.free[1] = None
        r = self.report(d, sp)
        self.assertIn("expected -4.00 GB free from file sizes; observed: not available", r)

    def archive(self, word, archive_dev=3):
        d = FakeDrives({"/v": 1, str(av1batch.local_path(ARCHIVE)): archive_dev}, {1: 100 * GB, 3: 900 * GB})
        sp = self.space(d, archive=ARCHIVE)
        with d.patch():
            sp.converted("a.mp4", ROOT / "a.mkv", 10 * GB, 4 * GB, BACKUP / "a.mp4")
            sp.archived_one("a.mp4", word)
            sp.archived_one("old.mp4", "OK")  # an earlier run's backup: not this run's to count
        return self.report(d, sp)

    def test_archived_original_counts_on_the_archive_drive(self):
        r = self.archive("OK")
        self.assertIn("10.00 GB moved on to " + ARCHIVE, r)
        lines = drive_lines(r)
        self.assertEqual(len(lines), 2, r)
        self.assertIn("expected +6.00 GB", lines[0])
        self.assertIn("expected -10.00 GB", lines[1])

    def test_original_already_in_archive_is_not_charged_again(self):
        # review finding 2: 'already there' wrote nothing to the archive drive
        r = self.archive("SAME")
        self.assertIn("10.00 GB already in " + ARCHIVE, r)
        lines = drive_lines(r)
        self.assertIn("expected +6.00 GB", lines[0])
        self.assertIn("expected +0.00 GB", lines[1])

    def test_unmounted_archive_drive_is_qualified(self):
        r = self.archive("OK", archive_dev=None)
        lines = drive_lines(r)
        self.assertIn("expected +6.00 GB", lines[0])
        self.assertIn("drive of " + ARCHIVE + ": expected -10.00 GB free from file sizes; observed: not available", lines[1])


class ArchiveDriveVisibility(unittest.TestCase):
    def test_unmounted_wsl_drive_is_not_measured_through_its_parent(self):
        with mock.patch.object(av1batch, "drive_visible", lambda p: False), \
                mock.patch.object(av1batch, "volume_of", lambda p: (1, 5 * GB)):
            sp = av1batch.Space([], ARCHIVE)
        self.assertEqual(sp.archive_key, ("?", ARCHIVE))
        self.assertIsNone(sp.vols[sp.archive_key]["start"])


class SpaceInRun(Run):
    def test_default_run_reports_kept_original_on_same_drive(self):
        self.write(self.root / "a.mp4", SRC_BYTES)
        vols = {}

        def volumes(p):  # same drive for the folder and its backup; free space drops by the output
            vols[p] = vols.get(p, 0) + 1
            return (7, 50 * GB - (OUT_BYTES if vols[p] > 1 else 0))
        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", volumes=volumes)
        log = self.log()
        self.assertNotIn("Saved", log)
        self.assertIn("video size: 0.00 GB -> 0.00 GB", log)
        self.assertIn("kept in " + str(self.tmp / "Videos_orig") + " (same drive as the folder", log)
        self.assertIn("expected -0.00 GB free from file sizes", log)
        self.assertIn("Finished. Video size", log)
        self.assertIn("backup_dir=" + str(self.tmp / "Videos_orig"), log)
        self.assertEqual(state_rows(self.root)[-1][:2], ["a.mp4", "done"])

    def test_status_py_keeps_reduction_and_kept_originals_apart(self):
        self.write(self.root / "a.mp4", SRC_BYTES)
        self.write(self.root / "b.mp4", SRC_BYTES + b"b")
        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0")
        (self.tmp / "Videos_orig" / "b.mp4").unlink()  # one original deleted by hand since
        r = subprocess.run([sys.executable, str(STATUS_PY), str(self.root)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        s = json.loads(r.stdout)
        t = s["totals"]
        self.assertEqual(t["done"], 2)
        self.assertNotIn("saved_gb", t)
        self.assertAlmostEqual(t["video_saved_gb"], (2 * len(SRC_BYTES) + 1 - 2 * OUT_BYTES) / GB)
        self.assertEqual(t["kept_files"], 1)
        self.assertAlmostEqual(t["kept_gb"], len(SRC_BYTES) / GB)
        self.assertIs(s["backup_same_drive"], True)
        self.assertIsNone(s["backup_free_gb"])

    def test_status_py_reads_custom_backup_dir_from_log(self):
        self.write(self.root / "a.mp4", SRC_BYTES)
        custom = self.tmp / "elsewhere"
        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", "--backup-dir", custom)
        r = subprocess.run([sys.executable, str(STATUS_PY), str(self.root)], capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout)["totals"]["kept_files"], 1, r.stderr)

    def test_status_py_on_a_folder_never_run(self):
        self.root.mkdir()
        r = subprocess.run([sys.executable, str(STATUS_PY), str(self.root)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / ".av1batch").exists())


class DryRun(Run):
    """Issue 3: a dry run changes nothing, not even a state folder, and runs no test encode."""

    def test_dry_run_leaves_no_state_folder_and_moves_nothing(self):
        src = self.write(self.root / "a.mp4", SRC_BYTES)
        before = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self.assertIsNone(self.main(self.root, "--dry-run"))
        self.assertEqual(sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*")), before)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertIn("1 files to process", self.out)
        self.assertEqual(self.ff.tests, [])  # report-only: no test encode
        self.assertIn("not test-encoded", self.out)

    def test_dry_run_notes_backup_on_same_drive(self):
        self.write(self.root / "a.mp4", SRC_BYTES)
        self.main(self.root, "--dry-run")
        self.assertIn("same drive", self.out)

    def test_dry_run_with_existing_state_reads_only(self):
        self.write(self.root / "a.mp4", SRC_BYTES)
        work = self.root / ".av1batch"
        self.write(work / "state.tsv", b"a.mp4\tfail\t1\t0\t\t0\tx\n")
        self.main(self.root, "--dry-run")
        self.assertEqual(sorted(p.name for p in work.rglob("*")), ["state.tsv"])
        self.assertIn("0 files to process", self.out)


class VrCollect(Run):
    """Issue 3: VR files of one name in several folders are gathered only with --collect-vr."""

    def setUp(self):
        super().setUp()
        self.a = self.write(self.root / "VR" / "ABC-123 part 1" / "ABC-123A.mp4", SRC_BYTES)
        self.b = self.write(self.root / "VR" / "ABC-123 part 2" / "ABC-123B.mp4", SRC_BYTES + b"b")

    def convert(self, *extra):
        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", *extra)

    def test_default_keeps_folders(self):
        self.convert()
        self.assertTrue((self.root / "VR" / "ABC-123 part 1" / "ABC-123A.mkv").is_file())
        self.assertTrue((self.root / "VR" / "ABC-123 part 2" / "ABC-123B.mkv").is_file())
        self.assertNotIn("collect:", self.log())

    def test_collect_vr_gathers_on_request(self):
        self.convert("--collect-vr")
        outs = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*.mkv"))
        self.assertEqual(len({Path(o).parent for o in outs}), 1, outs)
        self.assertIn("collect:", self.log())

    def test_dry_run_mentions_the_option(self):
        self.main(self.root, "--dry-run")
        self.assertIn("add --collect-vr", self.out)


class EncoderChoice(Run):
    """Issue 4: auto tests NVENC then SVT with a short generated encode; explicit choices are kept."""

    def setUp(self):
        super().setUp()
        self.write(self.root / "a.mp4", SRC_BYTES)

    def run_auto(self, *extra):
        return self.main(self.root, "--no-estimate", "--min-free-gb", "0", *extra)

    def test_nvenc_works(self):
        self.assertIsNone(self.run_auto())
        self.assertEqual(self.ff.tests, ["av1_nvenc"])  # SVT is not tried, and NVENC only once
        self.assertIn("encoder=nvenc", self.log())
        self.assertIn("encoder choice: auto: av1_nvenc test encode OK", self.log())

    def test_nvenc_fails_falls_back_to_svt(self):
        self.ff.works = {"libsvtav1"}
        self.assertIsNone(self.run_auto())
        self.assertEqual(self.ff.tests, ["av1_nvenc", "libsvtav1"])
        log = self.log()
        self.assertIn("encoder=svt", log)
        self.assertIn("auto: libsvtav1 test encode OK; av1_nvenc: test encode failed: [av1_nvenc @ 0x1] No capable", log)
        self.assertEqual(state_rows(self.root)[-1][:2], ["a.mp4", "done"])

    def test_nvenc_missing_from_build_uses_svt(self):
        self.ff.listed = {"libsvtav1"}
        self.run_auto()
        self.assertEqual(self.ff.tests, ["libsvtav1"])
        self.assertIn("av1_nvenc: not in this ffmpeg build", self.log())

    def test_both_fail_exits_with_fix(self):
        self.ff.works = set()
        code = self.run_auto()
        self.assertIn("No usable AV1 encoder", str(code))
        self.assertIn("Fix:", str(code))
        self.assertIn("libsvtav1: test encode failed", str(code))
        self.assertEqual((self.root / "a.mp4").read_bytes(), SRC_BYTES)
        self.assertEqual(state_rows(self.root), [])

    def test_explicit_nvenc_is_kept_without_test(self):
        self.ff.works = set()  # a test would fail; an explicit choice is not second-guessed
        self.assertIsNone(self.run_auto("--encoder", "nvenc"))
        self.assertEqual(self.ff.tests, [])
        self.assertIn("encoder=nvenc", self.log())

    def test_explicit_encoder_missing_from_build_still_exits(self):
        self.ff.listed = {"libsvtav1"}
        code = self.run_auto("--encoder", "nvenc")
        self.assertIn("has no av1_nvenc encoder", str(code))

    def test_find_dups_runs_no_test_encode(self):
        self.main(self.root, "--find-dups")
        self.assertEqual(self.ff.tests, [])

    def test_check_encoder_reports_both_and_choice(self):
        self.ff.works = {"libsvtav1"}
        self.assertEqual(self.main("--check-encoder"), 0)
        self.assertIn("av1_nvenc  (--encoder nvenc): test encode failed", self.out)
        self.assertIn("libsvtav1  (--encoder svt): test encode OK", self.out)
        self.assertIn("auto picks: svt", self.out)
        self.assertIn("update the NVIDIA driver", self.out)

    def test_check_encoder_nvenc(self):
        self.assertEqual(self.main("--check-encoder"), 0)
        self.assertIn("auto picks: nvenc", self.out)

    def test_check_encoder_both_fail(self):
        self.ff.works, self.ff.dav1d = set(), False
        self.assertEqual(self.main("--check-encoder"), 1)
        self.assertIn("No usable AV1 encoder. Fix:", self.out)
        self.assertIn("libdav1d   (AV1 decoder used to check outputs): missing", self.out)

    def test_root_still_required_for_a_run(self):
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.main(), 2)


def status(root):
    r = subprocess.run([sys.executable, str(STATUS_PY), str(root)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def ledger(root):
    p = root / ".av1batch" / av1batch.ORIGINALS
    rows = {}
    for line in p.read_text(encoding="utf-8").splitlines() if p.exists() else []:
        f = line.split("\t")
        rows[f[0]] = f[1:]
    return rows


class ArchiveOutcome(Run):
    """Review findings 1 and 2: where an original ends up is recorded from the archive step's real outcome."""

    def setUp(self):
        super().setUp()
        self.arch = self.tmp / "archive"
        self.arch.mkdir()
        self.word = "OK"
        self.write(self.root / "sub" / "clip.mkv", SRC_BYTES)  # same stem as its output

    def powershell(self, cmd, *a, env=None, **kw):
        """The archive step's PowerShell, acting as told: OK copies and removes the backup, SAME removes it
        (the archive already has it), CONFLICT leaves it."""
        if "powershell.exe" not in cmd[0]:
            return self.ff(cmd, *a, **kw)
        src, dst = Path(env["AV1_SRC"]), av1batch.local_path(env["AV1_DST"])
        if self.word == "OK":
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
        if self.word in ("OK", "SAME"):
            src.unlink()
        return subprocess.CompletedProcess(cmd, 0, stdout=self.word.encode() + b"\r\n", stderr=b"")

    def convert(self):
        with mock.patch.object(av1batch.shutil, "which", lambda n, **k: "powershell.exe"),                 mock.patch.object(av1batch.subprocess, "run", self.powershell):
            self.main_no_run_patch()

    def main_no_run_patch(self):
        argv = [self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", "--archive-dir", str(self.arch)]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]), \
                mock.patch.object(av1batch, "probe", fake_probe), \
                mock.patch.object(av1batch, "run_ffmpeg", fake_ffmpeg), \
                mock.patch.object(av1batch, "extract_covers", lambda *a: []), \
                mock.patch.object(av1batch, "decode_errors", lambda *a: None), redirect_stdout(out):
            av1batch.main()
        self.out = out.getvalue()

    def test_archived_original_is_recorded_at_its_archive_path(self):
        self.convert()
        where, path, size = ledger(self.root)["sub/clip.mkv"]
        self.assertEqual(where, "archive")
        self.assertEqual(av1batch.local_path(path).read_bytes(), SRC_BYTES)
        self.assertIn("archive: sub/clip.mkv -> " + path, self.log())
        self.assertIn("moved on to", self.log())
        self.assertEqual(status(self.root)["totals"]["archived_files"], 1)

    def test_archive_conflict_keeps_the_backup_location(self):
        # the archive holds other bytes at that name: the original stays in the backup, and the record says so
        self.word = "CONFLICT"
        other = self.write(self.arch / "sub" / "clip.mkv", b"unrelated bytes")
        self.convert()
        where, path, size = ledger(self.root)["sub/clip.mkv"]
        self.assertEqual(where, "backup")
        self.assertEqual(Path(path).read_bytes(), SRC_BYTES)
        self.assertEqual(other.read_bytes(), b"unrelated bytes")
        self.assertIn("kept on backup disk, sub/clip.mkv", self.log())
        t = status(self.root)["totals"]
        self.assertEqual((t["kept_files"], t["archived_files"]), (1, 0))

    def test_original_already_in_archive_is_not_charged_to_it(self):
        self.word = "SAME"
        self.convert()
        self.assertEqual(ledger(self.root)["sub/clip.mkv"][0], "archive")
        log = self.log()
        self.assertIn("(already there)", log)
        self.assertIn("already in " + str(self.arch), log)
        self.assertNotIn("moved on to", log)


@unittest.skipUnless(os.name == "nt" and os.environ.get("AV1BATCH_TEST_OTHER_VOLUME"),
                     "Windows junction test: set AV1BATCH_TEST_OTHER_VOLUME to a folder on another volume")
class JunctionOnOtherVolume(Run):
    """Review finding 3, on real volumes: a conversion inside a junction to another drive counts there."""

    def test_conversion_in_junction_counts_on_its_drive(self):
        import tempfile
        from test_file_loss import junction
        other = Path(tempfile.mkdtemp(prefix="av1batch-test-", dir=os.environ["AV1BATCH_TEST_OTHER_VOLUME"]))
        self.addCleanup(__import__("shutil").rmtree, other, ignore_errors=True)
        self.root.mkdir()
        if os.stat(other).st_dev == os.stat(self.root).st_dev:
            self.skipTest("AV1BATCH_TEST_OTHER_VOLUME is on the temp folder's volume")
        junction(self.root / "j", other)
        self.write(other / "a.mp4", SRC_BYTES)
        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", "--delete-original")
        lines = [l.split(" ", 2)[2] for l in self.log().splitlines() if l.split(" ", 2)[-1].strip().startswith("drive of")]
        self.assertEqual(len(lines), 2, self.log())
        self.assertTrue(any(l.strip().startswith("drive of " + str(self.root / "j")) for l in lines), lines)
        self.assertTrue((other / "a.mkv").is_file())


class PanelOriginals(Run):
    """Review finding 4: the panel reports each original where it was recorded, across backup folders."""

    def convert(self, *extra):
        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", *extra)

    def test_originals_in_two_backup_folders_both_count(self):
        self.write(self.root / "a.mp4", SRC_BYTES)
        self.convert("--limit", "1")
        self.write(self.root / "b.mp4", SRC_BYTES + b"b")
        self.convert("--backup-dir", self.tmp / "other_backup")
        t = status(self.root)["totals"]
        self.assertEqual((t["done"], t["kept_files"], t["unknown_files"]), (2, 2, 0))
        self.assertAlmostEqual(t["kept_gb"], (2 * len(SRC_BYTES) + 1) / GB)

    def test_unreachable_and_unrecorded_originals_are_unknown(self):
        self.write(self.root / "a.mp4", SRC_BYTES)
        self.convert()
        work = self.root / ".av1batch"
        free = [c for c in "QRSTUVWXYZ" if not os.path.exists(c + ":\\")] if os.name == "nt" else ["Q"]
        with (work / "state.tsv").open("a", encoding="utf-8") as f:
            f.write("old.mp4\tdone\t5000000\t1000000\t0.200\t1\tout_md5=x\n")  # a row from before originals.tsv
            f.write("far.mp4\tdone\t3000000\t1000000\t0.333\t1\t\n")
            f.write("gone.mp4\tdone\t2000000\t1000000\t0.500\t1\t\n")
        av1batch.record_original(work, "far.mp4", "archive", free[0] + ":\\Videos_orig\\far.mp4", 3000000)
        av1batch.record_original(work, "gone.mp4", "deleted", "", 2000000)
        t = status(self.root)["totals"]
        self.assertEqual(t["done"], 4)
        self.assertEqual(t["kept_files"], 1)  # a.mp4, at its recorded backup path
        self.assertEqual(t["unknown_files"], 2)  # old.mp4 found nowhere, far.mp4 on a drive not reachable
        self.assertEqual(t["archived_files"], 0)


class VrMoveRows(Run):
    """Review finding 5: a file moved by --collect-vr is not another conversion."""

    def test_collect_does_not_add_a_conversion(self):
        # outputs above the 1 MB floor, so the finished group is picked up for collecting
        self.write(self.root / "VR" / "ABC-123 part 1" / "ABC-123A.mkv", b"a" * 3_000_000)
        self.write(self.root / "VR" / "ABC-123 part 2" / "ABC-123B.mkv", b"b" * 3_000_001)

        def ffmpeg(cmd, logfile):
            Path(cmd[-1]).write_bytes(bytes(1_500_000))
            return 0
        conv = ("--encoder", "svt", "--no-estimate", "--min-free-gb", "0")
        self.main(self.root, *conv, ffmpeg=ffmpeg)
        before = status(self.root)["totals"]
        self.main(self.root, *conv, "--collect-vr", ffmpeg=ffmpeg)  # the group is complete: only moves now
        self.assertIn("collect:", self.log())
        self.assertTrue(any(r[-1].startswith(av1batch.MOVED) for r in state_rows(self.root)))
        after = status(self.root)
        self.assertEqual(after["totals"]["done"], before["done"])
        self.assertAlmostEqual(after["totals"]["video_saved_gb"], before["video_saved_gb"])
        self.assertNotIn("moved from", json.dumps(after["last_done"]))
        n = len(state_rows(self.root))
        self.main(self.root, *conv, ffmpeg=ffmpeg)  # resume: the moved files are not converted again
        self.assertIn("0 files to process", self.out)
        self.assertEqual(len(state_rows(self.root)), n)


ETA_PLAN = STATUS_PY.with_name("eta_plan.py")


class SvtEta(Tmp):
    """Review finding 6: SVT work is never timed with NVENC rates or an NVENC plan."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.work = self.root / ".av1batch"
        self.work.mkdir(parents=True)

    def clip(self, rel, codec="h264", size=2_000_000):
        p = self.write(self.root / rel, b"\0" * size)
        st = p.stat()
        return rel, [st.st_size, int(st.st_mtime), codec, 1280, 720, 30.0, 10.0]

    def log(self, *lines, encoder="encoder=svt crf=30 preset=6 max_ratio=0.85 skip_codec=hevc"):
        ts = "2026-12-07 10:00:00 "
        (self.work / "av1batch.log").write_text(
            "".join(ts + l + "\n" for l in ("=== run start: x", "    " + encoder, *lines)), encoding="utf-8")

    def plan(self):
        subprocess.run([sys.executable, str(ETA_PLAN), str(self.root)], check=True, timeout=60)
        return json.loads((self.work / "eta_plan.json").read_text(encoding="utf-8"))

    def prepare(self, svt_done=True):
        cache = dict([self.clip("pending.mp4"), self.clip("d.mkv", codec="av1")])
        (self.work / "probe_cache.json").write_text(json.dumps(cache), encoding="utf-8")
        if svt_done:
            (self.work / "state.tsv").write_text("d.mp4\tdone\t4000000\t2000000\t0.5\t20\tout_md5=x\n", encoding="utf-8")
            self.log("[1/2] d.mp4 (0.00 GB)", "    h264 1280x720, svt preset 6", "    done: 0.00 -> 0.00 GB (50%)")
        else:
            self.log()

    def test_svt_work_and_rate_are_kept_apart_from_nvenc(self):
        self.prepare()
        plan = self.plan()
        self.assertEqual(plan["encoder"], "svt")
        self.assertEqual(plan["work"]["pending.mp4"][1], "svt6")
        self.assertAlmostEqual(plan["rate"]["svt6"], 1280 * 720 * 30.0 * 10.0 / 20)
        eta = status(self.root)["eta"]
        self.assertIn("remaining_s", eta)
        self.assertAlmostEqual(eta["remaining_s"], 20 + 25 + 3.5 * 0.002, places=3)

    def test_svt_without_a_measured_rate_is_unknown(self):
        self.prepare(svt_done=False)
        self.plan()
        (self.work / "eta_plan.building").write_text("")  # no background rebuild during the check
        eta = status(self.root)["eta"]
        self.assertEqual(eta, {"unknown": True, "files": 1})

    def test_a_plan_for_another_encoder_is_not_reused(self):
        self.prepare(svt_done=False)
        (self.work / "eta_plan.json").write_text(json.dumps(
            {"updated": 4e9, "work": {"pending.mp4": [1, "p2", 0.002]}, "rate": {}, "encoder": "nvenc"}), encoding="utf-8")
        (self.work / "eta_plan.building").write_text("")
        self.assertEqual(status(self.root)["eta"], {"pending": True})

    def test_legacy_nvenc_plan_without_encoder_still_works(self):
        self.prepare(svt_done=False)
        self.log(encoder="encoder=nvenc cq=38 preset 4k=p1 fhd-and-below=p2 max_ratio=0.85 skip_codec=hevc")
        (self.work / "eta_plan.json").write_text(json.dumps(
            {"updated": 4e9, "work": {"pending.mp4": [1.55e9, "p1", 0.002]}, "rate": {}}), encoding="utf-8")
        self.assertAlmostEqual(status(self.root)["eta"]["remaining_s"], 1 + 25 + 3.5 * 0.002, places=3)


if __name__ == "__main__":
    unittest.main()
