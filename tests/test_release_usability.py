"""Regression tests for the first-release usability changes, on synthetic files in a temp folder:
space accounting kept apart from the video reduction, a dry run that leaves no state folder, VR folder
regrouping only on request, and encoder diagnosis / automatic choice.

ffmpeg/ffprobe are replaced by stubs, so no real video, encoder or GPU is needed.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import io, json, os, re, shutil, subprocess, sys, threading, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import FAKE_FRAMES, SRC_BYTES, Tmp, as_ffmpeg, fake_ffmpeg, fake_probe, state_rows  # noqa: E402
import av1batch  # noqa: E402

GB = 10 ** 9
OUT_BYTES = 100_000  # what fake_ffmpeg writes
STATUS_PY = Path(__file__).resolve().parents[1] / "claude-plugin" / "av1-progress" / "hooks" / "status.py"


class FakeFFmpeg:
    """subprocess.run stand-in: lists the given encoders and answers test encodes as told. old: an ffmpeg before 6.1,
    which refuses -enc_time_base:v demux (every command that has it fails as ffmpeg 6.0 does), as version."""

    def __init__(self, listed=("av1_nvenc", "libsvtav1"), works=("av1_nvenc", "libsvtav1"), dav1d=True, old=False,
                 version="n9.1"):
        self.listed, self.works, self.dav1d, self.tests = set(listed), set(works), dav1d, []
        self.old, self.version = old, version

    def __call__(self, cmd, *a, **kw):
        if "-encoders" in cmd:
            out = "".join(f" V....D {e}  x\n" for e in sorted(self.listed))
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
        if "-decoders" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=" V....D libdav1d  x\n" if self.dav1d else "", stderr="")
        if "-version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"ffmpeg version {self.version} Copyright (c)\n", stderr="")
        if self.old and "-enc_time_base:v" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=(
                "[Eval @ 0x1] Undefined constant or missing '(' in 'demux'\n[vost#0:0 @ 0x2] Invalid time base: demux\n"))
        if "lavfi" in cmd and "-c:v" not in cmd:  # the check of what conversions need (ffmpeg_too_old)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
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

    def main(self, *argv, volumes=None, ffmpeg=fake_ffmpeg, probe=fake_probe, covers=lambda *a: [],
             packets=lambda *a: FAKE_FRAMES):
        out = io.StringIO()
        patches = [mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]),
                   mock.patch.object(sys, "stderr", sys.stderr),  # put back: a run --detach started tags its own
                   mock.patch.object(av1batch.subprocess, "run", self.ff),
                   mock.patch.object(av1batch, "probe", probe),
                   mock.patch.object(av1batch, "run_ffmpeg", as_ffmpeg(ffmpeg)),
                   mock.patch.object(av1batch, "extract_covers", covers),
                   mock.patch.object(av1batch, "packet_count", packets),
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
        self.assertIn("kept in " + str(BACKUP) + " (10.00 GB on another drive)", self.report(d, sp))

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


@unittest.skipUnless(os.name == "nt", "--archive-dir takes a Windows path; these runs give it a local folder")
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
                mock.patch.object(av1batch, "run_ffmpeg", as_ffmpeg(fake_ffmpeg)), \
                mock.patch.object(av1batch, "extract_covers", lambda *a: []), \
                mock.patch.object(av1batch, "packet_count", lambda *a: FAKE_FRAMES), \
                mock.patch.object(av1batch, "decode_errors", lambda *a: None), redirect_stdout(out):
            av1batch.main()
        self.out = out.getvalue()

    def test_archived_original_is_recorded_at_its_archive_path(self):
        self.convert()
        where, path, size = ledger(self.root)["sub/clip.mkv"][:3]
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
        where, path, size = ledger(self.root)["sub/clip.mkv"][:3]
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
        av1batch.Originals(work).record("far.mp4", "archive", free[0] + ":\\Videos_orig\\far.mp4", 3000000)
        av1batch.Originals(work).record("gone.mp4", "deleted", "", 2000000)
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


REPO = Path(__file__).resolve().parents[1]


RESTORE_DOC = "docs/ORIGINALS.md"  # the Korean restore section; it was in README.md


def doc_block(readme, lang):
    """The restore block of a document in the given fence language (the one that reads originals.tsv)."""
    text = (REPO / readme).read_text(encoding="utf-8")
    blocks = re.findall(r"```" + lang + r"\n(.*?)```", text, re.S)
    return next(b for b in blocks if "originals.tsv" in b and ("& {" in b or b.startswith("(")))


class RestoreDocs:
    """Review finding 4: the copyable restore picks the exact record and fails closed, run as written."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "My Videos 한글"
        self.work = self.root / ".av1batch"
        self.work.mkdir(parents=True)
        self.led = av1batch.Originals(self.work)

    def original(self, rel, data, where="backup"):
        p = self.write(self.tmp / "orig" / rel, data)
        self.led.record(rel, where, p, len(data), p.stat().st_mtime_ns)
        return p

    def restore(self, rel, readme=RESTORE_DOC):
        raise NotImplementedError


    def test_exact_path_is_chosen_over_a_longer_match(self):
        for readme in (RESTORE_DOC, "README.en.md"):
            with self.subTest(readme=readme):
                mine = self.original("sub/clip.mkv", b"mine" * 1000)
                self.original("other/sub/clip.mkv", b"other video" * 1000)
                out = self.write(self.root / "sub" / "clip.mkv", b"av1 output")
                r = self.restore("sub/clip.mkv", readme)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(out.read_bytes(), b"mine" * 1000)
                self.assertEqual((self.root / "sub" / "clip.av1.mkv").read_bytes(), b"av1 output")
                self.assertFalse(mine.exists())
                self.assertTrue((self.tmp / "orig" / "other" / "sub" / "clip.mkv").exists())
                for p in (self.root / "sub" / "clip.av1.mkv",):
                    p.unlink()
                (self.root / "sub" / "clip.mkv").unlink()
                (self.work / av1batch.ORIGINALS).unlink()
                self.led = av1batch.Originals(self.work)

    def test_mp4_original_next_to_its_output(self):
        self.original("a b/클립.mp4", b"x" * 500)
        self.write(self.root / "a b" / "클립.mkv", b"out")
        r = self.restore("a b/클립.mp4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.root / "a b" / "클립.mp4").read_bytes(), b"x" * 500)
        self.assertEqual((self.root / "a b" / "클립.av1.mkv").read_bytes(), b"out")

    def test_fails_closed_without_changing_anything(self):
        out = self.write(self.root / "sub" / "clip.mkv", b"av1 output")
        # source (PR #33 review 1, finding 8): the original stayed at its own path, here the very file at dst
        cases = {"no record": None, "deleted": "deleted", "size differs": "size", "source": "source"}
        for name, kind in cases.items():
            with self.subTest(name):
                if kind == "deleted":
                    self.led.record("sub/clip.mkv", "deleted", "", 10)
                elif kind == "source":
                    self.led.record("sub/clip.mkv", "source", out, out.stat().st_size)
                elif kind == "size":
                    p = self.original("sub/clip.mkv", b"orig" * 100)
                    p.write_bytes(b"replaced")  # another file now at the recorded place
                r = self.restore("sub/clip.mkv")
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(out.read_bytes(), b"av1 output")
                self.assertFalse((self.root / "sub" / "clip.av1.mkv").exists())

    def test_existing_aside_name_stops_before_moving_the_original(self):
        orig = self.original("sub/clip.mkv", b"orig" * 100)
        self.write(self.root / "sub" / "clip.mkv", b"av1 output")
        self.write(self.root / "sub" / "clip.av1.mkv", b"something else")
        r = self.restore("sub/clip.mkv")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(orig.read_bytes(), b"orig" * 100)
        self.assertEqual((self.root / "sub" / "clip.av1.mkv").read_bytes(), b"something else")


@unittest.skipUnless(os.name == "nt", "the PowerShell restore reads records a Windows run wrote, with Windows paths")
class RestoreDocsPowerShell(RestoreDocs, Tmp):
    def restore(self, rel, readme=RESTORE_DOC):
        block = doc_block(readme, "powershell")
        block = re.sub(r"\$root = '[^']*'", lambda m: "$root = '" + str(self.root).replace("'", "''") + "'", block)
        block = re.sub(r"\$rel  = '[^']*'", lambda m: "$rel  = '" + rel + "'", block)
        script = self.tmp / "restore.ps1"
        script.write_text("\ufeff" + block, encoding="utf-8")
        exe = shutil.which("powershell.exe") or shutil.which("pwsh")
        r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                           capture_output=True, timeout=120)
        # PowerShell encodes its piped output with the console's output code page (949, 65001, 437, ...); the
        # text only goes into failure messages, so read it as bytes and decode without ever failing
        r.stdout, r.stderr = (b.decode("utf-8", errors="replace") for b in (r.stdout, r.stderr))
        return r


@unittest.skipUnless(os.name != "nt" and shutil.which("awk"), "the shell restore runs on Linux, WSL and macOS")
class RestoreDocsShell(RestoreDocs, Tmp):
    def restore(self, rel, readme=RESTORE_DOC):
        block = doc_block(readme, "bash")
        block = re.sub(r"root=\S+", lambda m: "root='" + str(self.root) + "'", block, count=1)
        block = re.sub(r"rel='[^']*'", lambda m: "rel='" + rel + "'", block, count=1)
        return subprocess.run(["bash", "-c", block], capture_output=True, text=True, timeout=60)


class RecordIdentity(Tmp):
    """Review findings 1 and 3: only the backup file a record names advances that record."""

    def setUp(self):
        super().setUp()
        self.work = self.tmp / "A" / ".av1batch"
        self.work.mkdir(parents=True)
        self.led = av1batch.Originals(self.work)
        self.bak = self.write(self.tmp / "A_orig" / "clip.mkv", b"A original")
        st = self.bak.stat()
        self.led.record("clip.mkv", "backup", self.bak, st.st_size, st.st_mtime_ns)
        self.id = (st.st_size, st.st_mtime_ns)

    def rows(self):
        return ledger(self.tmp / "A")

    def test_another_roots_backup_of_the_same_name_does_not_advance(self):
        other = self.tmp / "B_orig" / "clip.mkv"
        self.assertIsNone(self.led.moved(other, "archive", "D:\\arch\\clip.mkv", *self.id))
        self.assertIsNone(av1batch.Originals(self.work).moved(other, "archive", "D:\\arch\\clip.mkv", *self.id))
        self.assertEqual(self.rows()["clip.mkv"][:2], ["backup", str(self.bak)])

    def test_replaced_bytes_at_the_path_do_not_advance(self):
        self.assertIsNone(self.led.moved(self.bak, "archive", "x", self.id[0] + 1, self.id[1]))
        self.assertIsNone(self.led.moved(self.bak, "archive", "x", self.id[0], self.id[1] + 1))
        self.assertEqual(self.rows()["clip.mkv"][0], "backup")

    def test_record_advances_once_and_survives_a_new_run(self):
        led = av1batch.Originals(self.work)  # a later run reads the record back
        self.assertEqual(led.moved(self.bak, "archive", "E:\\a\\clip.mkv", *self.id), "clip.mkv")
        self.assertEqual(self.rows()["clip.mkv"][:2], ["archive", "E:\\a\\clip.mkv"])
        self.assertIsNone(led.moved(self.bak, "archive", "E:\\a\\clip.mkv", *self.id))

    def test_set_aside_original_is_recorded_under_its_real_name(self):
        q = self.bak.with_name("clip.mkv.av1arch-1234abcd")
        self.assertEqual(self.led.moved(self.bak, "backup", q, *self.id), "clip.mkv")
        self.assertEqual(self.rows()["clip.mkv"][:2], ["backup", str(q)])


class ArchiveSchedules(ArchiveOutcome):
    """Review findings 1-3 through main(): shared backup folders, archive racing the record, set-aside names."""

    def test_shared_backup_scan_leaves_other_roots_record_alone(self):
        # root A converted earlier (original in A_orig); now A runs with B's backup folder, where B's clip waits
        self.convert()  # with OK: A's clip archived; start over with a backup record in A_orig instead
        (self.root / ".av1batch" / av1batch.ORIGINALS).unlink()
        led = av1batch.Originals(self.root / ".av1batch")
        a_orig = self.write(self.tmp / "Videos_orig" / "sub" / "clip.mkv", b"A's original")
        led.record("sub/clip.mkv", "backup", a_orig, a_orig.stat().st_size, a_orig.stat().st_mtime_ns)
        b_bak = self.tmp / "B_orig"
        self.write(b_bak / "sub" / "clip.mkv", b"B's different video")
        argv = [self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", "--archive-dir", str(self.arch),
                "--backup-dir", b_bak]
        with mock.patch.object(av1batch.shutil, "which", lambda n, **k: "powershell.exe"), \
                mock.patch.object(av1batch.subprocess, "run", self.powershell), \
                mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv)]), redirect_stdout(io.StringIO()):
            av1batch.main()
        self.assertIn("archive: sub/clip.mkv ->", self.log())  # B's clip was archived ...
        self.assertEqual(ledger(self.root)["sub/clip.mkv"][:2], ["backup", str(a_orig)])  # ... A's record stays
        self.assertEqual(status(self.root)["totals"]["archived_files"], 0)

    def test_archive_pass_running_during_the_move_records_after_it(self):
        # an archive pass already running takes the new backup the moment it appears: its record must follow
        real_move = av1batch.move_to_backup
        done = threading.Event()

        def move_then_archive(src, dst, *pending):
            ok = real_move(src, dst, *pending)
            if dst.parent.name == "sub":  # the conversion's own move into the backup
                t = threading.Thread(target=lambda: (av1batch.archive_backups(
                    self.tmp / "Videos_orig", str(self.arch), self.callback, self.guard), done.set()))
                t.start()
                t.join(0.5)  # it waits for the run's record before picking the file up
                self.assertFalse(done.is_set())
            return ok
        self.hook_main(move_then_archive)
        done.wait(10)
        rows = (self.root / ".av1batch" / av1batch.ORIGINALS).read_text(encoding="utf-8").splitlines()
        self.assertEqual([r.split("\t")[1] for r in rows], ["backup", "archive"])
        self.assertTrue((self.arch / "sub" / "clip.mkv").is_file())

    def test_archive_after_the_record(self):
        self.convert()
        rows = (self.root / ".av1batch" / av1batch.ORIGINALS).read_text(encoding="utf-8").splitlines()
        self.assertEqual([r.split("\t")[1] for r in rows], ["backup", "archive"])

    def hook_main(self, move):
        """Run main() with move_to_backup replaced, catching the archiver's callback and lock to reuse."""
        real_archiver = av1batch.Archiver

        def archiver(backup, archive, on_done=None, guard=None):
            self.callback, self.guard = on_done, guard
            a = real_archiver(backup, archive, on_done, guard)
            a.start = lambda: None  # the test runs the pass itself
            return a
        with mock.patch.object(av1batch, "move_to_backup", move), mock.patch.object(av1batch, "Archiver", archiver):
            self.convert()

    def set_aside(self):
        """A run where the archive refuses and, meanwhile, a new file takes the backup's name: the original
        stays set aside under a .av1arch- name. Returns that new file."""
        self.word = "CONFLICT"
        real = self.powershell

        replaced = []  # once: a later archive pass of the same run must not set the new file aside too

        def conflict_and_replace(cmd, *a, env=None, **kw):
            r = real(cmd, *a, env=env, **kw)
            if env and "AV1_SRC" in env and not replaced:
                replaced.append(True)
                src = Path(env["AV1_SRC"])
                Path(str(src).split(av1batch.QUARANTINE[1])[0]).write_bytes(b"new")
            return r
        self.powershell = conflict_and_replace
        self.convert()
        self.powershell = real
        return self.tmp / "Videos_orig" / "sub" / "clip.mkv"

    def test_restored_name_then_archive_is_followed(self):
        # PR #7 finding 4: once the name is free again, the next run gives the original its name back and
        # archives it; the record follows both steps and ends at the archived copy
        self.set_aside().unlink()
        self.word = "OK"
        self.convert()
        rows = [r.split("	") for r in (self.root / ".av1batch" / av1batch.ORIGINALS).read_text(
            encoding="utf-8").splitlines()]
        self.assertEqual([r[1] for r in rows], ["backup", "backup", "backup", "archive"])
        self.assertEqual(rows[2][2], str(self.tmp / "Videos_orig" / "sub" / "clip.mkv"))  # name given back
        where, path = ledger(self.root)["sub/clip.mkv"][:2]
        self.assertEqual(where, "archive")
        self.assertEqual(av1batch.local_path(path).read_bytes(), SRC_BYTES)
        self.assertEqual(status(self.root)["totals"]["archived_files"], 1)

    def test_restored_name_without_archive_is_followed(self):
        self.set_aside().unlink()
        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0")
        where, path = ledger(self.root)["sub/clip.mkv"][:2]
        self.assertEqual((where, path), ("backup", str(self.tmp / "Videos_orig" / "sub" / "clip.mkv")))
        self.assertEqual(Path(path).read_bytes(), SRC_BYTES)
        t = status(self.root)["totals"]
        self.assertEqual((t["kept_files"], t["missing_files"]), (1, 0))
        # the docs' restore, as written, now finds the original
        restore = RestoreDocsPowerShell.restore if os.name == "nt" else RestoreDocsShell.restore
        if (os.name == "nt" and shutil.which("powershell.exe")) or (os.name != "nt" and shutil.which("awk")):
            r = restore(self, "sub/clip.mkv")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual((self.root / "sub" / "clip.mkv").read_bytes(), SRC_BYTES)
            self.assertFalse(Path(path).exists())

    def test_set_aside_after_a_conflict_is_recorded(self):
        # the archive refuses and, meanwhile, a new file takes the backup's name: the original stays set aside
        self.set_aside()
        where, path = ledger(self.root)["sub/clip.mkv"][:2]
        self.assertEqual(where, "backup")
        self.assertIn(av1batch.QUARANTINE[1], path)
        self.assertEqual(Path(path).read_bytes(), SRC_BYTES)
        t = status(self.root)["totals"]
        self.assertEqual((t["kept_files"], t["missing_files"]), (1, 0))

    def overlapping_passes(self, more_runs):
        """#23: the archive pass the run starts with starts late, after the conversion has moved the original into the
        backup folder, so it and the pass after the conversion both take the backup's name. The archive refuses each
        time and, each time, a new file (new1, new2, ...) takes the name meanwhile: the original and new1 stay set
        aside under .av1arch- names. more_runs later runs with the archive add a conflict each (new2, ...)."""
        self.word = "CONFLICT"
        real_ps, real_archive, real_move = self.powershell, av1batch.archive_backups, av1batch.move_to_backup
        moved, passes, written = threading.Event(), [], []

        def conflict_and_replace(cmd, *a, env=None, **kw):
            r = real_ps(cmd, *a, env=env, **kw)
            if env and "AV1_SRC" in env:
                written.append(b"new%d" % (len(written) + 1))
                Path(env["AV1_SRC"].split(av1batch.QUARANTINE[1])[0]).write_bytes(written[-1])
            return r

        def late_first_pass(*a):
            passes.append(a)
            if len(passes) == 1:
                moved.wait(10)  # it lists the backup folder only once the conversion's original is there
            return real_archive(*a)

        def move(src, dst, *pending):
            ok = real_move(src, dst, *pending)
            if dst.parent.name == "sub":
                moved.set()
            return ok
        self.powershell = conflict_and_replace
        with mock.patch.object(av1batch, "archive_backups", late_first_pass), \
                mock.patch.object(av1batch, "move_to_backup", move):
            self.convert()
        self.assertEqual(len(passes), 2)
        for _ in range(more_runs):
            self.convert()  # nothing to convert: its one pass sets the file at the name aside, and a new one comes
        self.powershell = real_ps
        self.word = "OK"
        return self.root.with_name("Videos_orig") / "sub" / "clip.mkv", written

    def test_overlapping_archive_passes_then_the_original_gets_its_name_back(self):
        # whichever set-aside file is listed first, the next run gives the name to the one originals.tsv names
        for more_runs in (0, 1):
            for original_last in (True, False):
                with self.subTest(more_runs=more_runs, original_last=original_last):
                    self.root = self.tmp / f"{more_runs}-{original_last}" / "Videos"
                    self.write(self.root / "sub" / "clip.mkv", SRC_BYTES)
                    bak, written = self.overlapping_passes(more_runs)
                    aside = sorted(p for p in bak.parent.iterdir() if av1batch.QUARANTINE[1] in p.name)
                    self.assertEqual(len(aside), 2 + more_runs)  # the original and new1 (new2, ... from later runs)
                    where, path = ledger(self.root)["sub/clip.mkv"][:2]
                    self.assertEqual(where, "backup")
                    self.assertIn(Path(path), aside)
                    self.assertEqual(Path(path).read_bytes(), SRC_BYTES)
                    self.assertEqual(bak.read_bytes(), written[-1])
                    bak.unlink()  # the name is free again
                    kept = sorted(p.read_bytes() for p in bak.parent.iterdir())
                    self.assertEqual(kept, sorted([SRC_BYTES] + written[:-1]))
                    real_rglob = Path.rglob

                    def rglob(path, pattern, *a, **kw):  # the set-aside files, the original listed last or first
                        found = list(real_rglob(path, pattern, *a, **kw))
                        if pattern != "*.av1*-*":
                            return iter(found)
                        return iter(sorted(found, key=lambda q: (q.read_bytes() == SRC_BYTES) == original_last))
                    with mock.patch.object(Path, "rglob", rglob):
                        self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0")
                    self.assertEqual(bak.read_bytes(), SRC_BYTES)
                    self.assertEqual(ledger(self.root)["sub/clip.mkv"][:2], ["backup", str(bak)])
                    self.assertEqual(sorted(p.read_bytes() for p in bak.parent.iterdir()), kept)  # no bytes lost
                    self.assertEqual(sum(av1batch.QUARANTINE[1] in p.name for p in bak.parent.iterdir()),
                                     1 + more_runs)  # the new files stay set aside, their name being taken
                    t = status(self.root)["totals"]
                    self.assertEqual((t["kept_files"], t["missing_files"]), (1, 0))

    def test_panel_does_not_take_a_wrong_size_file_for_the_original(self):
        self.word = "CONFLICT"
        self.convert()
        path = Path(ledger(self.root)["sub/clip.mkv"][1])
        path.write_bytes(b"abc")  # replaced since
        t = status(self.root)["totals"]
        self.assertEqual((t["kept_files"], t["missing_files"]), (0, 1))


class RestoreUnderRoot(Run):
    """#43 review finding 2: a backup folder under the folder converted has its set-aside files given their names back
    as part of that folder, before the backup folder's own pass. There too, of files set aside from one name, the one
    originals.tsv names gets the name back, whichever the folder lists first."""

    ORIGINAL = b"the original, small enough that the run leaves it alone" * 100

    def test_recorded_set_aside_file_gets_the_name_first(self):
        tag = av1batch.QUARANTINE[1]
        for layout in ("BK", ".av1batch/BK"):  # --backup-dir V\BK and V\.av1batch\BK
            with self.subTest(layout=layout):
                self.root = self.tmp / layout.replace("/", "_") / "Videos"
                backup = self.root / layout
                bak = backup / "sub" / "clip.mkv"
                original = self.write(bak.with_name(f"clip.mkv{tag}1-0000000a"), self.ORIGINAL)
                new = self.write(bak.with_name(f"clip.mkv{tag}2-0000000b"), b"new1")
                st = original.stat()
                (self.root / ".av1batch").mkdir(exist_ok=True)
                av1batch.Originals(self.root / ".av1batch").record("sub/clip.mkv", "backup", original, st.st_size,
                                                                   st.st_mtime_ns)
                real_rglob = Path.rglob

                def rglob(path, pattern, *a, **kw):  # the set-aside files, the new one listed first
                    found = list(real_rglob(path, pattern, *a, **kw))
                    if pattern == "*.av1*-*":
                        found.sort(key=lambda q: q.read_bytes() == self.ORIGINAL)
                    return iter(found)
                with mock.patch.object(Path, "rglob", rglob):
                    self.main(self.root, "--encoder", "svt", "--no-estimate", "--min-free-gb", "0",
                              "--backup-dir", backup)
                self.assertEqual(bak.read_bytes(), self.ORIGINAL)
                self.assertEqual(ledger(self.root)["sub/clip.mkv"][:2], ["backup", str(bak)])
                self.assertEqual(new.read_bytes(), b"new1")  # still set aside: its name is taken
                self.assertEqual(sorted(p.read_bytes() for p in bak.parent.iterdir()), sorted([self.ORIGINAL, b"new1"]))


class SpaceFindings(SpaceReport):
    def test_nested_archive_folder_on_another_drive_is_charged_there(self):
        # review finding 5: <archive>\sub is mounted from drive 4
        arch = str(av1batch.local_path(ARCHIVE))
        d = FakeDrives({"/v": 1, arch: 3, os.path.join(arch, "sub"): 4}, {1: 100 * GB, 3: 900 * GB, 4: 50 * GB})
        sp = self.space(d, extra=[(None, Path(arch) / "sub")], archive=ARCHIVE)
        with d.patch():
            sp.converted("sub/a.mp4", ROOT / "sub" / "a.mkv", 10 * GB, 4 * GB, BACKUP / "sub" / "a.mp4")
            sp.archived_one("sub/a.mp4", "OK", ARCHIVE + "\\sub\\a.mp4")
        lines = drive_lines(self.report(d, sp))
        self.assertEqual(len(lines), 3, lines)
        by = {l.split(": expected", 1)[0]: l for l in lines}
        top, sub = by["drive of " + ARCHIVE], by["drive of " + os.path.join(arch, "sub")]
        self.assertIn("expected +0.00 GB", top)  # the archive's top folder got nothing
        self.assertIn("expected -10.00 GB", sub)
        self.assertIn("(was 50.0 GB", sub)  # sampled before the write

    def test_unidentified_backup_drive_is_not_called_another_drive(self):
        # review finding 7
        d = FakeDrives({"/v/Videos": 1, "/v/Videos_orig": None}, {1: 100 * GB})
        sp = self.space(d)
        with d.patch():
            sp.converted("a.mp4", ROOT / "a.mkv", 10 * GB, 4 * GB, BACKUP / "a.mp4")
        r = self.report(d, sp)
        self.assertIn("10.00 GB on a drive that could not be identified", r)
        self.assertNotIn("another drive", r)


class SvtEtaSettings(SvtEta):
    """Review finding 6: the SVT preset is read, plans hold only for their settings, no rate is unknown."""

    def test_preset_is_read_from_the_run(self):
        self.prepare(svt_done=False)
        self.log(encoder="encoder=svt crf=30 preset=10 max_ratio=0.85 skip_codec=hevc")
        plan = self.plan()
        self.assertEqual(plan["work"]["pending.mp4"][1], "svt10")
        self.assertEqual(plan["settings"], "svt10")

    def test_plan_for_another_preset_is_not_reused(self):
        self.prepare()  # finished at preset 6: a preset-6 rate
        self.plan()
        self.log(encoder="encoder=svt crf=30 preset=3 max_ratio=0.85 skip_codec=hevc")
        (self.work / "eta_plan.building").write_text("")
        self.assertEqual(status(self.root)["eta"], {"pending": True})

    def test_active_file_without_rate_or_speed_is_unknown(self):
        self.prepare(svt_done=False)
        self.log("[1/1] pending.mp4 (0.00 GB)", "    h264 1280x720, svt preset 6")
        self.plan()
        (self.work / "eta_plan.building").write_text("")
        with mock.patch.dict(os.environ):
            eta = status(self.root)["eta"]
        self.assertNotEqual(eta.get("remaining_s"), 0)
        self.assertTrue(eta.get("unknown") or eta.get("remaining_s") is None, eta)


# the classes above that extend a fixture run only their own tests, not the ones they inherit again
for _sub, _base in ((ArchiveSchedules, ArchiveOutcome), (SpaceFindings, SpaceReport), (SvtEtaSettings, SvtEta)):
    for _n in dir(_base):
        if _n.startswith("test_") and _n not in _sub.__dict__:
            setattr(_sub, _n, None)


if __name__ == "__main__":
    unittest.main()
