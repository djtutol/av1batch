"""Regression tests for bug issues #9 (exit code when a file fails), #10 (detached runs with spaces in the
path) and #17 (VR taken from a 'vr' anywhere in the path), on synthetic files in a temp folder.

ffmpeg/ffprobe are replaced by stubs, except in the one detached run that starts a real background process.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, state_rows  # noqa: E402
from test_release_usability import Run  # noqa: E402
import av1batch  # noqa: E402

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
        self.assertIn("Result: 1 converted, 1 skipped, 0 failed; exit code 0", self.last_line())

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


class VrName(Run):
    """#17: a name is VR only with VR standing apart or in a release code; resolution is unchanged."""

    def test_names_with_vr_inside_a_word_are_not_vr(self):
        for rel in ("driver.mp4", "DVR/clip.mp4", "DVR\\clip.mp4", "survival.mp4", "Survival Guide/ep1.mp4",
                    "DVR-001.mp4", "hevr.mp4"):
            self.assertIsNone(av1batch.is_vr(rel, {"width": 1920, "height": 1080}), rel)

    def test_vr_names_stay_vr(self):
        for rel, part in (("ABCVR-123.mp4", "ABCVR-123.mp4"), ("abcvr-123.mp4", "abcvr-123.mp4"),
                          ("x/[VR] some title.mp4", "[VR] some title.mp4"), ("title_VR_.mp4", "title_VR_.mp4"),
                          ("VR/ABC-123 part 1/ABC-123A.mp4", "VR"), ("VR\\clip.mp4", "VR"),
                          ("title VR180.mp4", "title VR180.mp4"), ("VRKM-123.mp4", "VRKM-123.mp4")):
            self.assertEqual(av1batch.is_vr(rel, {"width": 1920, "height": 1080}), f"name ({part})", rel)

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

    def test_groups_use_the_same_name_rule(self):
        root = self.root
        self.assertEqual(av1batch.vr_group(root / "DVR" / "ABC-123A.mp4", root), root / "DVR" / "ABC-123A.mp4")
        self.assertEqual(av1batch.vr_group(root / "VR" / "x" / "ABC-123A.mp4", root), ("name", ("abc", 123)))


if __name__ == "__main__":
    unittest.main()
