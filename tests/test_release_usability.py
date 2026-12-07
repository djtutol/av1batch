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

    def main(self, *argv, volumes=None):
        out = io.StringIO()
        patches = [mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]),
                   mock.patch.object(av1batch.subprocess, "run", self.ff),
                   mock.patch.object(av1batch, "probe", fake_probe),
                   mock.patch.object(av1batch, "run_ffmpeg", fake_ffmpeg),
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


class SpaceReport(unittest.TestCase):
    """Issue 2: the video reduction, where the originals went and each drive's free-space change are apart."""

    def report(self, places, backed=(), deleted=(), archive=None, exists=lambda rel: True, start=None, end=None):
        """places: name -> volume id; start/end: name -> free bytes (None: lookup failed)."""
        root, backup = Path("/v/Videos"), Path("/v/Videos_orig")
        paths = {"root": root, "backup": backup}
        if archive:
            paths["archive"] = av1batch.local_path(archive)
        snap = lambda free: {paths[n]: (None if free.get(n, 0) is None or places[n] is None
                                        else (places[n], free.get(n, 0))) for n in paths}
        cur = snap(start or {})
        visible = lambda p: places.get("archive") is not None
        with mock.patch.object(av1batch, "volume_of", lambda p: None if p is None else cur[Path(p)]),                 mock.patch.object(av1batch, "drive_visible", visible):
            sp = av1batch.Space(root, backup, archive)
            for rel, size, out in backed:
                sp.converted(rel, size, out, False)
            for rel, size, out in deleted:
                sp.converted(rel, size, out, True)
            cur = snap(end or {})
            with mock.patch.object(Path, "exists", lambda p: exists(p.name)):
                return "\n".join(sp.report(backup))

    def test_default_backup_on_same_drive_is_not_counted_as_freed(self):
        # the issue's case: 10 GB original -> 4 GB output, original kept on the same drive
        r = self.report({"root": 1, "backup": 1}, backed=[("a.mp4", 10 * GB, 4 * GB)],
                        start={"root": 100 * GB, "backup": 100 * GB}, end={"root": 96 * GB, "backup": 96 * GB})
        self.assertIn("video size: 10.00 GB -> 4.00 GB (6.00 GB smaller", r)
        self.assertIn("10.00 GB kept in", r)
        self.assertIn("same drive as the folder", r)
        drive_lines = [l for l in r.splitlines() if l.strip().startswith("drive of")]
        self.assertEqual(len(drive_lines), 1)  # one drive, counted once
        self.assertIn("expected -4.00 GB free from file sizes", drive_lines[0])
        self.assertIn("observed 96.0 GB free (was 100.0 GB, -4.00 GB", drive_lines[0])

    def test_deleted_original_frees_the_reduction(self):
        r = self.report({"root": 1, "backup": 1}, deleted=[("a.mp4", 10 * GB, 4 * GB)],
                        start={"root": 100 * GB, "backup": 100 * GB}, end={"root": 106 * GB, "backup": 106 * GB})
        self.assertIn("originals: 10.00 GB deleted", r)
        self.assertIn("expected +6.00 GB free", r)
        self.assertIn("+6.00 GB; includes any other writes", r)

    def test_backup_on_another_drive(self):
        r = self.report({"root": 1, "backup": 2}, backed=[("a.mp4", 10 * GB, 4 * GB)],
                        start={"root": 100 * GB, "backup": 500 * GB}, end={"root": 106 * GB, "backup": 490 * GB})
        lines = [l for l in r.splitlines() if l.strip().startswith("drive of")]
        self.assertEqual(len(lines), 2)
        self.assertIn("expected +6.00 GB", lines[0])
        self.assertIn("expected -10.00 GB", lines[1])
        self.assertNotIn("same drive", r)

    def test_lookup_failure_is_qualified_not_guessed(self):
        r = self.report({"root": 1, "backup": None}, backed=[("a.mp4", 10 * GB, 4 * GB)],
                        start={"root": 100 * GB}, end={"root": None})
        self.assertIn("free space not available", r)
        self.assertIn("observed: not available", r)
        self.assertIn("a drive not reachable from here: expected -10.00 GB", r)

    def test_archived_original_counts_on_the_archive_drive(self):
        r = self.report({"root": 1, "backup": 1, "archive": 3}, backed=[("a.mp4", 10 * GB, 4 * GB)],
                        archive="E:\\Videos_orig", exists=lambda name: False,
                        start={"root": 100 * GB, "backup": 100 * GB, "archive": 900 * GB},
                        end={"root": 106 * GB, "backup": 106 * GB, "archive": 890 * GB})
        self.assertIn("10.00 GB moved on to E:\\Videos_orig", r)
        lines = [l for l in r.splitlines() if l.strip().startswith("drive of")]
        self.assertEqual(len(lines), 2)
        self.assertIn("expected +6.00 GB", lines[0])
        self.assertIn("expected -10.00 GB", lines[1])

    def test_unmounted_archive_drive_is_qualified(self):
        r = self.report({"root": 1, "backup": 1, "archive": None}, backed=[("a.mp4", 10 * GB, 4 * GB)],
                        archive="E:\\Videos_orig", exists=lambda name: False,
                        start={"root": 100 * GB, "backup": 100 * GB}, end={"root": 106 * GB, "backup": 106 * GB})
        self.assertIn("free space not available", r)
        self.assertIn("expected +6.00 GB", r)


class ArchiveDriveVisibility(unittest.TestCase):
    def test_unmounted_wsl_drive_is_not_measured_through_its_parent(self):
        sp_places = None
        with mock.patch.object(av1batch, "drive_visible", lambda p: False),                 mock.patch.object(av1batch, "volume_of", lambda p: None if p is None else (1, 5 * GB)):
            sp = av1batch.Space(Path("/v/Videos"), Path("/v/Videos_orig"), "E:\Videos_orig")
            sp_places = dict(sp.places)
            self.assertIsNone(sp.start["archive"])
        self.assertIsNone(sp_places["archive"])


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


if __name__ == "__main__":
    unittest.main()
