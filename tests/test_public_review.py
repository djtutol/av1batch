"""Regression tests for the review before going public: C1 (a source with more than one video track lost all but the
first, and its original was deleted), H1 (an output whose video stops early passed, its length taken from the container
that the audio makes longer; a source with no frame count in its header had no frame check), H2 (a source whose picture
size changes partway was saved at the first size throughout), H3 (the output and a backup copy were not synced to the
disk before the original was deleted), H4 (a file that took the output's name during the encode was written over) and
M6 (an ffmpeg before 6.1 passed the encoder check and then failed every file).

PR #77 review 1 added: a check that cannot be made is a failed check (fail-closed): ffmpeg's report that cannot be read,
is cut short or gives no size; no final frame count from the strict check, or no end of the output's video, in a run that
deletes originals. Only real filter-graph lines of the report count (not a title or comment). Off Windows the output
never takes its name by looking first and renaming (a file put there in between was replaced), and a name left after the
hard link is never removed; a folder sync that fails with an I/O error stops before the original goes. The output is
synced before its last look; a file made for the output is never removed. An MKV or MP4 source whose own video ends before
its audio converts (its video end is compared).

PR #77 review 2: --delete-original is turned off in this version (#79): a run given it stops at once (DeleteOriginalOff);
its tests run with it on (test_file_loss.delete_on_script). A video stream found only partway through the file (a TS
whose video goes to another PID for a while) fails the file; in a default run an I/O error writing the output's folder
to the disk is told, in the Result line and the exit code.

Most tests use the stand-ins of test_file_loss and test_release_usability. The classes that need real ffmpeg (ffmpeg and
ffprobe on PATH or in AV1BATCH_FFDIR, with libx264 and libsvtav1) make short synthetic videos (lavfi) in a temp folder
and are skipped without it. RealOldFFmpeg runs only when AV1BATCH_TEST_OLD_FFDIR names the folder of an ffmpeg before 6.1.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import contextlib, errno, io, os, re, shutil, subprocess, sys, time, unittest
from pathlib import Path
from stat import S_ISDIR
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import (SCRIPTS, SRC_BYTES, Tmp, delete_on_script, fake_ffmpeg, fake_probe, no_fast_path,  # noqa
                            state_rows)
from test_release_usability import FakeFFmpeg, Run  # noqa: E402
import av1batch  # noqa: E402

REAL_RUN_FFMPEG = av1batch.run_ffmpeg  # before any test patches it
FFDIR = os.environ.get("AV1BATCH_FFDIR")
FFMPEG, FFPROBE = (shutil.which(n, path=FFDIR) for n in ("ffmpeg", "ffprobe"))
CONV = ("--encoder", "svt", "--no-estimate", "--min-free-gb", "0")
X264 = ("-c:v", "libx264", "-preset", "ultrafast", "-threads", "4", "-bf", "0", "-pix_fmt", "yuv420p")


def has_encoders(*names):
    if not FFMPEG:
        return False
    r = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True)
    listed = {line.split()[1] for line in r.stdout.splitlines() if len(line.split()) > 1}
    return all(n in listed for n in names)


REAL = bool(FFMPEG and FFPROBE and has_encoders("libx264", "libsvtav1", "aac"))
NEEDS_REAL = "needs ffmpeg and ffprobe with libx264, libsvtav1 and aac (PATH or AV1BATCH_FFDIR)"


def make(*args):
    """Run ffmpeg to make a test file (errors only)."""
    subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y", *map(str, args)], check=True)


def run_script(*argv, env=None):
    """The script as a user runs it; (exit code, stdout + stderr). With --delete-original, turned off in this version,
    a copy of it with that option on (delete_on_script)."""
    script = delete_on_script() if "--delete-original" in argv else SCRIPTS / "av1batch.py"
    r = subprocess.run([sys.executable, str(script), *map(str, argv)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=600, env=env)
    return r.returncode, r.stdout + r.stderr


def two_videos(path, seconds=3):
    """A file with two video tracks (a small one marked not default, then a bigger default one) and audio: the shape of
    a dashcam's front and rear cameras or a multi-angle MKV."""
    make("-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=15:duration={seconds}",
         "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=duration={seconds}",
         "-map", "0:v", "-map", "1:v", "-map", "2:a", *X264, "-qp", "0", "-c:a", "aac",
         "-disposition:v:0", "0", "-disposition:v:1", "default", path)


def pid_change_ts(path, tmp):
    """The review's H1 sample, shorter: a TS whose video moves from PID 256 to PID 300 after 2 s, audio throughout."""
    make("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2",
         "-itsoffset", "2", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=4",
         "-f", "lavfi", "-i", "sine=duration=6", "-map", "0", "-map", "1", "-map", "2", *X264, "-qp", "0",
         "-c:a", "aac", "-streamid", "0:256", "-streamid", "1:300", "-streamid", "2:257", path)


def pid_away_and_back_ts(path, tmp):
    """The review 2 sample (1): 12 s at 30 fps, its video on PID 256 for 7 s, on PID 300 (with a new PMT) for 2 s, then
    back on PID 256 for 3 s: three TS files put end to end. ffprobe lists PID 256 only, 300 of the 360 frames."""
    parts = []
    for start, secs, pid, version in ((0, 7, 256, 0), (7, 2, 300, 1), (9, 3, 256, 2)):
        part = tmp / f"part{version}.ts"
        make("-f", "lavfi", "-threads", "4", "-i", f"testsrc2=size=640x360:rate=30:duration={secs}", "-map", "0:v",
             *X264, "-qp", "0", "-streamid", f"0:{pid}", "-tables_version", str(version),
             "-mpegts_flags", "+initial_discontinuity", "-muxdelay", "0", "-muxpreload", "0",
             "-output_ts_offset", str(start), part)
        parts.append(part.read_bytes())
    path.write_bytes(b"".join(parts))


def size_change(path, tmp):
    """The review's H2 sample, shorter: 320x240 for 2 s, then 640x480 for 3 s, in one H.264 stream, with audio
    throughout; path's extension picks the container (.ts or .mkv)."""
    v = (*X264, "-qp", "0", "-muxdelay", "0", "-muxpreload", "0")
    make("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=2", *v, tmp / "a.ts")
    make("-f", "lavfi", "-i", "testsrc2=size=640x480:rate=30:duration=3", *v, "-output_ts_offset", "2", tmp / "b.ts")
    (tmp / "v.ts").write_bytes((tmp / "a.ts").read_bytes() + (tmp / "b.ts").read_bytes())
    make("-f", "lavfi", "-i", "sine=duration=5", "-c:a", "aac", tmp / "a.m4a")
    make("-i", tmp / "v.ts", "-i", tmp / "a.m4a", "-map", "0:v", "-map", "1:a", "-c", "copy", path)


# ---- C1: more than one video track ---------------------------------------------------------------------------------

def two_video_probe(path):
    """fake_probe, but a source (not a temp output) has a second video track and a cover picture."""
    info = fake_probe(path)
    if not str(path).endswith(av1batch.TMP_SUFFIX):
        info["streams"] += [{"index": 1, "codec_type": "video", "codec_name": "h264", "width": 320, "height": 180},
                            {"index": 2, "codec_type": "video", "codec_name": "mjpeg", "width": 300, "height": 300,
                             "disposition": {"attached_pic": 1}}]
    return info


class MultipleVideoTracks(Run):
    """C1: a source with more than one video track (covers not counted) is not converted and its original is not
    touched, in a run that deletes originals and in a default run; every run says so, also in the Result line."""

    def setUp(self):
        super().setUp()
        self.src = self.root / "cams.mp4"
        self.src.parent.mkdir(parents=True)
        self.src.write_bytes(SRC_BYTES)
        self.calls = []

    def ffmpeg(self, cmd, logfile):
        self.calls.append(cmd)
        return fake_ffmpeg(cmd, logfile)

    def test_left_as_it_is_and_said_on_every_run(self):
        for extra in (("--delete-original",), (), ("--delete-original",)):
            code = self.main(self.root, *CONV, *extra, ffmpeg=self.ffmpeg, probe=two_video_probe)
            self.assertIsNone(code, self.out)  # a skip is no failure: exit code 0
            self.assertEqual(self.src.read_bytes(), SRC_BYTES)
            self.assertFalse((self.root / "cams.mkv").exists())
            self.assertFalse((self.tmp / "Videos_orig" / "cams.mp4").exists())
            self.assertIn("skip: 2 video tracks: av1batch converts one video track only", self.out)
            self.assertIn("Result: 0 converted, 1 skipped, 0 failed (1 with more than one video track left as it is)",
                          self.out)
        self.assertEqual(self.calls, [])  # never encoded
        self.assertEqual(state_rows(self.root), [])  # no row: the next run says it again

    def test_try_says_so_and_writes_nothing(self):
        code = self.main("--try", self.src, ffmpeg=self.ffmpeg, probe=two_video_probe)
        self.assertEqual(code, 0, self.out)
        self.assertIn("not converted: 2 video tracks", self.out)
        self.assertFalse((self.root / av1batch.TRIAL_DIR).exists())
        self.assertEqual(self.calls, [])

    def test_output_check_counts_video_tracks(self):
        info = two_video_probe(self.src)
        out = self.tmp / ("x" + av1batch.TMP_SUFFIX)
        out.write_bytes(b"\0" * 1000)
        args = SimpleArgs()
        with mock.patch.object(av1batch, "probe", fake_probe), mock.patch.object(av1batch, "decode_errors", lambda *a: None):
            self.assertEqual(av1batch.check_output(args, info, av1batch.main_video(info), out),
                             "video stream count differs src=2 out=1")


class SimpleArgs:
    encoder, no_hwdec = "svt", False


@unittest.skipUnless(REAL, NEEDS_REAL)
class MultipleVideoTracksRealFFmpeg(Tmp):
    """C1 with real ffmpeg, the script as a user runs it with --delete-original: an MKV and an MP4 with two video tracks,
    and the review's TS whose video changes PID (ffprobe lists both PIDs), are left as they are; a sound file converts."""

    def test_originals_kept_and_sound_file_converted(self):
        root = self.tmp / "Videos"
        root.mkdir()
        two_videos(root / "angles.mkv")
        two_videos(root / "cams.mp4")
        pid_change_ts(root / "pid.ts", self.tmp)
        make("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2", "-f", "lavfi", "-i", "sine=duration=2",
             *X264, "-qp", "0", "-c:a", "aac", root / "sound.mp4")
        before = {p.name: p.read_bytes() for p in root.iterdir()}
        for name in before:
            self.assertGreater(len(before[name]), av1batch.MIN_BYTES, name)
        code, out = run_script(root, *CONV, "--preset", "12", "--delete-original", "--max-ratio", "2")
        for name in ("angles.mkv", "cams.mp4", "pid.ts"):  # before: replaced or deleted, one video track left
            self.assertEqual((root / name).read_bytes(), before[name], f"{name}\n{out}")
            self.assertIn(f"{name} (", out)
        self.assertFalse((root / "cams.mkv").exists())
        self.assertFalse((root / "pid.mkv").exists())
        self.assertEqual(out.count("skip: 2 video tracks"), 3, out)
        self.assertEqual(code, 0, out)
        self.assertIn("Result: 1 converted, 3 skipped, 0 failed (3 with more than one video track left as they are)", out)
        self.assertFalse((root / "sound.mp4").exists())
        self.assertEqual(av1batch.main_video(av1batch.probe(root / "sound.mkv"))["codec_name"], "av1")


# ---- H1: the output's video stops early ----------------------------------------------------------------------------

def frames_probe(path):
    """fake_probe; a temp output's video track says it lasts 10 s (as ffmpeg's MKV muxer writes it)."""
    info = fake_probe(path)
    if str(path).endswith(av1batch.TMP_SUFFIX):
        info["streams"][0]["tags"] = {"DURATION": "00:00:10.000000000"}
    return info


class StrictCheckFrames:
    """A stand-in ffmpeg: the encode writes the output; the strict check before an original is deleted decodes the
    source and gives frames in its final statistics line (FRAMES, as run_ffmpeg reads it from ffmpeg); None: it gave
    none."""
    strict_check = True

    def __init__(self, frames):
        self.frames = frames

    def __call__(self, cmd, logfile):
        Path(logfile).write_text(" ".join(map(str, cmd)) + "\n\n", encoding="utf-8")
        if "-err_detect" in cmd:
            av1batch.FRAMES[str(logfile)] = self.frames
            return 0
        return fake_ffmpeg(cmd, logfile)


class VideoEnd(Run):
    """H1: the output's video track is compared with the source's length, and in a run that deletes originals, the
    output's frames with the frames the strict check decoded when the source header gives no frame count (MKV, TS)."""

    def setUp(self):
        super().setUp()
        self.src = self.root / "rec.ts"
        self.src.parent.mkdir(parents=True)
        self.src.write_bytes(SRC_BYTES)

    def probe_ending_at(self, seconds):
        def probe(path):
            info = fake_probe(path)  # 10 s in the container, from its audio
            if str(path).endswith(av1batch.TMP_SUFFIX):
                info["streams"][0]["tags"] = {"DURATION": f"00:00:{seconds:012.9f}"}
            return info
        return probe

    def test_output_video_ending_early_fails_and_keeps_the_original(self):
        for extra in (("--delete-original",), ()):
            code = self.main(self.root, *CONV, *extra, "--retry-failed", probe=self.probe_ending_at(3.4))
            self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
            self.assertEqual(self.src.read_bytes(), SRC_BYTES)
            self.assertFalse((self.root / "rec.mkv").exists())
            self.assertIn("FAIL verify: output video ends early: src=10.0s, output video 3.4s", self.out)

    def test_output_video_to_the_end_converts(self):
        self.assertIsNone(self.main(self.root, *CONV, "--delete-original", probe=self.probe_ending_at(9.97)), self.out)
        self.assertFalse(self.src.exists())
        self.assertTrue((self.root / "rec.mkv").exists())

    def test_strict_check_frames_against_the_output(self):
        code = self.main(self.root, *CONV, "--delete-original", ffmpeg=StrictCheckFrames(300), probe=frames_probe,
                         packets=lambda path, index: 150)
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "rec.mkv").exists())
        self.assertIn("FAIL verify: frame count mismatch strict check=300 out=150", self.out)

    def test_strict_check_frames_within_one_percent_convert(self):
        self.assertIsNone(self.main(self.root, *CONV, "--delete-original", ffmpeg=StrictCheckFrames(300),
                                    probe=frames_probe, packets=lambda path, index: 299), self.out)
        self.assertFalse(self.src.exists())

    def test_no_final_frame_count_keeps_the_original(self):
        """Review 1, 7: the strict check gave no final frame count (none, or only progress lines on the way). Before:
        the frame comparison was left out and the original deleted."""
        code = self.main(self.root, *CONV, "--delete-original", ffmpeg=StrictCheckFrames(None), probe=frames_probe)
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertIn("FAIL verify: the strict check gave no final frame count", self.out)

    def test_progress_lines_are_no_final_frame_count(self):
        log = self.tmp / "x.log"
        child = ("import sys; sys.stderr.write('frame=  120 fps=0.0 q=-0.0 size=N/A time=00:00:04.00 bitrate=N/A "
                 "speed=9x    \\r'); sys.stderr.flush()")
        with contextlib.redirect_stdout(io.StringIO()):
            REAL_RUN_FFMPEG([sys.executable, "-c", child], log)
        self.assertNotIn(str(log), av1batch.FRAMES)
        child = child.replace("size=N/A", "Lsize=N/A").replace("\\r'", "\\r\\n'")
        with contextlib.redirect_stdout(io.StringIO()):
            REAL_RUN_FFMPEG([sys.executable, "-c", child], log)
        self.assertEqual(av1batch.FRAMES[str(log)], 120)

    def test_output_video_end_unknown(self):
        """Review 1, 7: an output whose video end cannot be read fails where the original would be deleted, and is
        noted in a default run (the original stays in the backup folder)."""
        def probe(path):
            info = fake_probe(path)
            info["streams"][0].pop("tags", None)
            return info
        self.assertEqual(self.main(self.root, *CONV, "--delete-original", probe=probe), av1batch.FAILED_EXIT, self.out)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertIn("FAIL verify: cannot tell where the output's video ends", self.out)
        self.assertIsNone(self.main(self.root, *CONV, "--retry-failed", probe=probe), self.out)
        self.assertIn("note: cannot tell where the output's video ends", self.out)
        self.assertEqual((self.tmp / "Videos_orig" / "rec.ts").read_bytes(), SRC_BYTES)

    def test_source_video_end_counts_where_the_source_gives_it(self):
        """Review 1, 6: an MKV or MP4 source whose video ends at 3 s and its audio at 5 s: its output's video, to 3 s,
        converts. A TS (its video end is ffprobe's estimate, and its video may move to another stream) is held to the
        file's length, and kept."""
        for fmt, tags, ok in (("matroska,webm", {"DURATION": "00:00:03.000000000"}, True),
                              ("mov,mp4,m4a,3gp,3g2,mj2", None, True), ("mpegts", None, False)):
            with self.subTest(fmt=fmt):
                def probe(path, fmt=fmt, tags=tags):
                    info = fake_probe(path)
                    info["format"]["duration"] = "5.0"
                    if str(path).endswith(av1batch.TMP_SUFFIX):
                        info["streams"][0]["tags"] = {"DURATION": "00:00:03.000000000"}
                    else:
                        info["format"]["format_name"] = fmt
                        info["streams"][0].update({"tags": tags} if tags else {"duration": "3.0", "start_time": "0.0"})
                    return info
                for p in self.root.iterdir():
                    if p.is_file():
                        p.unlink()
                src = self.root / f"{fmt[:3]}.ts"  # a name of its own: each run sees a new file
                src.write_bytes(SRC_BYTES)
                code = self.main(self.root, *CONV, "--delete-original", probe=probe)
                if ok:
                    self.assertIsNone(code, self.out)
                    self.assertFalse(src.exists())
                else:
                    self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
                    self.assertEqual(src.read_bytes(), SRC_BYTES)
                    self.assertIn("FAIL verify: output video ends early: src=5.0s, output video 3.0s (or the source's "
                                  "own video ends before its audio", self.out)


@unittest.skipUnless(REAL, NEEDS_REAL)
class VideoEndRealFFmpeg(Tmp):
    """H1 with real ffmpeg, a video of 3 s with audio to 5 s. In a TS (whose video ends where ffprobe estimates, and may
    move to a stream ffprobe does not list) the output's video is held to the file's length: it fails and the original
    stays, with --delete-original and in a default run. In an MKV, which says where its video ends, it converts (review
    1, 6: before, it failed as a TS does)."""

    def make(self, path):
        make("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3", "-f", "lavfi", "-i", "sine=duration=5",
             *X264, "-qp", "0", "-c:a", "aac", path)
        self.assertGreater(path.stat().st_size, av1batch.MIN_BYTES)
        return path.read_bytes()

    def test_ts_with_short_video_keeps_its_original(self):
        root = self.tmp / "Videos"
        root.mkdir()
        src = root / "short.ts"
        data = self.make(src)
        for extra in (("--delete-original",), ("--retry-failed",)):
            code, out = run_script(root, *CONV, "--preset", "12", "--max-ratio", "2", *extra)
            self.assertEqual(src.read_bytes(), data, out)
            self.assertEqual(code, av1batch.FAILED_EXIT, out)
            self.assertRegex(out, r"FAIL verify: output video ends early: src=\d\.\ds, output video 3\.\ds "
                                  r"\(or the source's own video ends before its audio")
            self.assertFalse((self.tmp / "Videos_orig" / "short.ts").exists())

    def test_mkv_with_audio_after_its_video_converts(self):
        root = self.tmp / "Videos"
        root.mkdir()
        src = root / "tail.mkv"
        data = self.make(src)
        code, out = run_script(root, *CONV, "--preset", "12", "--max-ratio", "2", "--delete-original")
        self.assertEqual(code, 0, out)
        self.assertNotEqual(src.read_bytes(), data)  # replaced by its output
        self.assertEqual(av1batch.main_video(av1batch.probe(src))["codec_name"], "av1")


# ---- H2: the picture size changes partway --------------------------------------------------------------------------

V61 = ("[graph 0 input from stream 0:0 @ 000001d364c48280] w:320 h:240 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1\n"
       "frame=    0 fps=0.0 q=-0.0 size=       0kB time=00:00:00.03 bitrate=   0.0kbits/s speed=41.7x    \r"
       "[graph 0 input from stream 0:0 @ 000001d364d97340] w:640 h:480 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1\n")
V91 = ("[graph -1 input from stream 0:0 @ 000001b47928edc0] w:320 h:240 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1 "
       "csp:unknown range:unknown alpha:unspecified\n"
       "[vf#0:0 @ 000001b47919ce80] Reconfiguring filter graph because video parameters changed to "
       "yuv420p(unknown, unknown), 640x480, unspecified alpha, left chroma\n"
       "[graph -1 input from stream 0:0 @ 000001b479325980] w:640 h:480 pixfmt:yuv420p tb:1/1000\n")
# what the source's own text (a comment) looks like in a report: indented after its name, a line break in it too
COMMENT = ("    COMMENT         : Reconfiguring filter graph because video parameters changed to yuv420p(test, test), "
           "1920x1080\n                    : [graph 0 input from stream 0:0 @ 0000] w:1920 h:1080 pixfmt:yuv420p\n")
SUMMARY = ("[in#0/matroska,webm @ 000002dcb1256140]   Input stream #0:0 (video): 210 packets read (1393113 bytes); "
           "210 frames decoded; 0 decode errors; \n")
ONE_SIZE = "[graph 0 input from stream 0:0 @ 000001d364c48280] w:640 h:360 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1\n"


class ReportSizes(Tmp):
    """H2: the sizes the filter graph is set up for, from ffmpeg's report, read line by line (a line also ends at \r).
    Review 1: a report that cannot be read, is cut short (no summary of the stream, written once ffmpeg is done) or gives
    no size is no check: the output is not taken. Only a filter-graph line counts, never the source's own text."""

    def report(self, text, name="ffreport.log"):
        p = self.tmp / name
        p.write_bytes(text.encode())
        return p

    def size_change(self, rec, vindex=0):
        log = str(self.tmp / "x.log")
        try:
            if rec is not None:
                av1batch.FRAME_SIZES[log] = rec
            return av1batch.report_problem(log, vindex)
        finally:
            av1batch.FRAME_SIZES.pop(log, None)

    def test_report_lines_of_each_version(self):
        for text in (V61, V91):
            rec = av1batch.read_report(self.report(text + SUMMARY))
            self.assertEqual(rec, {"sizes": {"0:0": [(320, 240), (640, 480)]}, "ended": {"0:0"}, "new": []})
            self.assertEqual(self.size_change(rec), "picture size changes partway (320x240 -> 640x480): the output "
                                                    "would keep the first size throughout")
        self.assertIsNone(self.size_change(av1batch.read_report(self.report(ONE_SIZE + SUMMARY))))

    def test_text_of_the_source_is_no_size(self):
        """Review 1, 9: a comment that reads like ffmpeg's lines. Before: 1920x1080 -> 640x360, and the file failed."""
        rec = av1batch.read_report(self.report(COMMENT + ONE_SIZE + COMMENT + SUMMARY))
        self.assertEqual(rec["sizes"], {"0:0": [(640, 360)]})
        self.assertIsNone(self.size_change(rec))

    def test_no_check_is_no_pass(self):
        whole = ONE_SIZE + SUMMARY
        cases = {
            "no report": (None, "ffmpeg wrote no report"),
            "unreadable": ("ffmpeg's report cannot be read ([Errno 13] Permission denied)", "cannot be read"),
            "cut short": (av1batch.read_report(self.report(whole[:200])), "ends before its summary of video stream 0"),
            "no size": (av1batch.read_report(self.report(SUMMARY)), "gives no picture size for video stream 0"),
            "another stream": (av1batch.read_report(self.report(whole.replace("0:0", "0:1"))), "summary of video stream 0"),
        }
        for label, (rec, why) in cases.items():
            with self.subTest(label):
                problem = self.size_change(rec)
                self.assertTrue(problem and problem.startswith("picture size could not be checked: "), problem)
                self.assertIn(why, problem)

    @unittest.skipUnless(os.name == "nt", "a byte-range lock that blocks reading (Windows)")
    def test_locked_report_cannot_be_read(self):
        import msvcrt
        p = self.report(ONE_SIZE + SUMMARY)
        with open(p, "r+b") as f:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1 << 20)
            try:
                with self.assertRaises(OSError):
                    av1batch.read_report(p)
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1 << 20)


NEW_91 = "[in#0/mpegts @ 000002092693c580] New video stream with index 1 at pos:4248236 and DTS:7s\n"  # 6.1 to 9.1
NEW_51 = "[mpegts @ 0000022570a9b9c0] New video stream 0:1 at pos:4248236 and DTS:7s\n"  # before 6.1


class NewVideoStream(Tmp):
    """Review 2, 1: a video stream ffmpeg's demuxer finds only partway through (a TS whose video goes to another PID
    for a while and comes back) fails the file: the output has only the stream ffprobe listed. Before: 60 of 360 frames
    left out, and the file done."""

    def problem(self, text):
        log = str(self.tmp / "x.log")
        p = self.tmp / "ffreport.log"
        p.write_bytes(text.encode())
        av1batch.FRAME_SIZES[log] = av1batch.read_report(p)
        try:
            return av1batch.report_problem(log, 0)
        finally:
            av1batch.FRAME_SIZES.pop(log, None)

    def test_new_video_stream_line_fails(self):
        for label, line in (("6.1 to 9.1", NEW_91), ("before 6.1", NEW_51)):
            with self.subTest(label):
                problem = self.problem(ONE_SIZE + line + SUMMARY)
                self.assertTrue(problem and problem.startswith("a video stream appears partway"), problem)
                self.assertIn("index 1", problem)

    def test_other_lines_are_no_new_video_stream(self):
        for label, line in (("audio", NEW_91.replace("video", "audio")), ("source's text", "    COMMENT : " + NEW_91),
                            ("subtitle", NEW_51.replace("video", "subtitle"))):
            with self.subTest(label):
                self.assertIsNone(self.problem(ONE_SIZE + line + SUMMARY))


# a child process that plays ffmpeg for the real run_ffmpeg: writes the output (argv 1), and a report in its working
# folder, as ffmpeg does when FFREPORT is set, of the kind argv 2 names; last, the final statistics line on stderr
PLAYS_FFMPEG_REPORT = r"""
import os, subprocess, sys, time
out, kind = sys.argv[1], sys.argv[2]
open(out, 'wb').write(bytes(100000))
one = '[graph 0 input from stream 0:0 @ 000001d364c48280] w:640 h:360 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1\n'
summary = ('[in#0/matroska,webm @ 000002dcb1256140]   Input stream #0:0 (video): 300 packets read (9 bytes); '
           '300 frames decoded; 0 decode errors; \n')
text = {'whole': one + summary, 'cut': (one + summary)[:200], 'nosize': summary, 'lock': one + summary,
        'unreadable': ''}[kind]
if kind == 'unreadable':
    os.mkdir('ffreport.log')  # a name that cannot be opened as a file
else:
    open('ffreport.log', 'w').write(text)
if kind == 'lock':  # held by another program, with no sharing, until after this process has ended (Windows)
    ready = os.path.abspath('locked')
    subprocess.Popen([sys.executable, '-c', sys.argv[3], os.path.abspath('ffreport.log'), ready],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + 20
    while not os.path.exists(ready) and time.monotonic() < end:
        time.sleep(0.02)
sys.stderr.write('frame=  300 fps=0.0 q=-0.0 Lsize=N/A time=00:00:10.00 bitrate=N/A speed=9x    \r\n')
"""
HOLD_NO_SHARE = r"""
import ctypes, sys, time
from ctypes import wintypes
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.CreateFileW.restype = wintypes.HANDLE
k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                          wintypes.DWORD, wintypes.HANDLE]
h = k.CreateFileW(sys.argv[1], 0x40000000, 0x2, None, 3, 0x80, None)  # write, share write only, open existing
open(sys.argv[2], 'w').close()
time.sleep(3)
k.CloseHandle(h)
"""


class ReportFailClosed(Run):
    """Review 1, 1: the encode's report through the real run_ffmpeg, from a child playing ffmpeg. A whole report with one
    size converts; one that cannot be read (held by another program with no read sharing, as the review did; or a name
    that is no file), is cut short, or gives no size fails the file in a run that deletes originals and in a default run,
    and the original stays. Before: each of these passed as one size, and the original was deleted or moved."""

    def setUp(self):
        super().setUp()
        self.src = self.root / "rec.mkv"
        self.src.parent.mkdir(parents=True)
        self.src.write_bytes(SRC_BYTES)

    def ffmpeg(self, kind):
        def run(cmd, logfile):
            return REAL_RUN_FFMPEG([sys.executable, "-c", PLAYS_FFMPEG_REPORT, cmd[-1], kind, HOLD_NO_SHARE], logfile)
        return run

    def test_whole_report_converts(self):
        self.assertIsNone(self.main(self.root, *CONV, "--delete-original", ffmpeg=self.ffmpeg("whole")), self.out)
        self.assertEqual(self.src.read_bytes(), b"\0" * 100_000)  # replaced by its output

    def test_no_check_keeps_the_original(self):
        kinds = {"unreadable": "cannot be read", "cut": "ends before its summary", "nosize": "gives no picture size"}
        if os.name == "nt":
            kinds["lock"] = "cannot be read"
        for kind, why in kinds.items():
            for extra in (("--delete-original",), ()):
                with self.subTest(kind=kind, extra=extra):
                    code = self.main(self.root, *CONV, "--retry-failed", *extra, ffmpeg=self.ffmpeg(kind))
                    self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
                    self.assertEqual(self.src.read_bytes(), SRC_BYTES)
                    self.assertFalse((self.tmp / "Videos_orig" / "rec.mkv").exists())
                    self.assertIn("FAIL verify: picture size could not be checked: ", self.out)
                    self.assertIn(why, self.out)
                    if kind == "lock":
                        self.left_behind()

    def left_behind(self):
        """The report folder the held report kept from being removed: said in the log, and removed here."""
        text = (self.root / ".av1batch" / "logs" / "rec.mkv.log").read_text(encoding="utf-8", errors="replace")
        m = re.search(r"av1batch: could not remove (.+); delete it by hand", text)
        self.assertTrue(m, text)
        end = time.monotonic() + 30
        while os.path.exists(m.group(1)) and time.monotonic() < end:
            shutil.rmtree(m.group(1), ignore_errors=True)
            time.sleep(0.2)
        self.assertFalse(os.path.exists(m.group(1)))


class SizeChangeInStrictCheck(Run):
    """H2: a size change the strict check reports (the encode did not) fails the file before its original is deleted."""

    def test_strict_check_size_change_keeps_the_original(self):
        src = self.root / "rec.mkv"
        src.parent.mkdir(parents=True)
        src.write_bytes(SRC_BYTES)

        def ffmpeg(cmd, logfile):
            Path(logfile).write_text(" ".join(map(str, cmd)) + "\n\n", encoding="utf-8")
            if "-err_detect" in cmd:
                av1batch.FRAME_SIZES[str(logfile)] = {"sizes": {"0:0": [(720, 480), (1920, 1080)]}, "ended": {"0:0"}}
                return 0
            return fake_ffmpeg(cmd, logfile)
        ffmpeg.strict_check = True
        code = self.main(self.root, *CONV, "--delete-original", ffmpeg=ffmpeg)
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertIn("FAIL verify: picture size changes partway (720x480 -> 1920x1080)", self.out)


@unittest.skipUnless(REAL, NEEDS_REAL)
class SizeChangeRealFFmpeg(Tmp):
    """H2 with real ffmpeg: a TS and an MKV going from 320x240 to 640x480 partway. Before: saved at 320x240 throughout,
    the original deleted (or moved to the backup folder, with nothing said). Now the file fails and stays in place, also
    for --try."""

    def test_size_change_fails_and_keeps_the_original(self):
        root = self.tmp / "Videos"
        root.mkdir()
        for name in ("sdhd_ts.ts", "sdhd_mkv.mkv"):
            size_change(root / name, self.tmp)
        before = {p.name: p.read_bytes() for p in root.iterdir()}
        for extra in (("--delete-original",), ("--retry-failed",)):
            code, out = run_script(root, *CONV, "--preset", "12", "--max-ratio", "2", *extra)
            for name, data in before.items():
                self.assertEqual((root / name).read_bytes(), data, f"{name}\n{out}")
            self.assertEqual(code, av1batch.FAILED_EXIT, out)
            self.assertEqual(out.count("FAIL verify: picture size changes partway (320x240 -> 640x480)"), 2, out)
            self.assertFalse((self.tmp / "Videos_orig").exists())
        code, out = run_script("--try", root / "sdhd_ts.ts", "--encoder", "svt", "--preset", "12")
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertIn("FAIL: picture size changes partway (320x240 -> 640x480)", out)
        self.assertEqual(list((root / av1batch.TRIAL_DIR).glob("*.mkv")), [])  # its .log stays, as for any failure
        logs = list((root / ".av1batch" / "logs").glob("*.log"))
        self.assertTrue(any("av1batch: picture size changes partway" in p.read_text(errors="replace") for p in logs))

    def test_comment_that_reads_like_a_size_change_converts(self):
        """Review 1, 9: one size throughout, and a comment that reads like ffmpeg's reconfiguring and graph lines.
        Before: failed as 1920x1080 -> 640x360."""
        root = self.tmp / "Videos"
        root.mkdir()
        src = root / "said.mkv"
        make("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3", *X264, "-qp", "0", "-metadata",
             "comment=Reconfiguring filter graph because video parameters changed to yuv420p(test, test), 1920x1080\n"
             "[graph 0 input from stream 0:0 @ 0000] w:1920 h:1080 pixfmt:yuv420p", src)
        self.assertGreater(src.stat().st_size, av1batch.MIN_BYTES)
        code, out = run_script(root, *CONV, "--preset", "12", "--max-ratio", "2", "--delete-original")
        self.assertEqual(code, 0, out)
        self.assertEqual(av1batch.main_video(av1batch.probe(src))["codec_name"], "av1")


@unittest.skipUnless(REAL, NEEDS_REAL)
class NewVideoStreamRealFFmpeg(Tmp):
    """Review 2, 1 with real ffmpeg, the review's own sample (pid_away_and_back_ts). The file fails and stays where it
    is: in a default run (before: converted with 300 of its 360 frames, the original moved to the backup folder, exit
    code 0), with --try, and with --delete-original (a copy of the script with it on: before, the TS was deleted)."""

    def test_video_on_another_pid_for_a_while_fails(self):
        root = self.tmp / "Videos"
        root.mkdir()
        src = root / "only.ts"
        pid_away_and_back_ts(src, self.tmp)
        self.assertGreater(src.stat().st_size, av1batch.MIN_BYTES)
        data = src.read_bytes()
        for extra in ((), ("--delete-original", "--retry-failed")):
            with self.subTest(extra=extra):
                code, out = run_script(root, *CONV, "--preset", "12", "--max-ratio", "2", *extra)
                self.assertEqual(src.read_bytes(), data, out)
                self.assertEqual(code, av1batch.FAILED_EXIT, out)
                self.assertIn("FAIL verify: a video stream appears partway", out)
                self.assertFalse((self.tmp / "Videos_orig").exists())
                self.assertFalse((root / "only.mkv").exists())
        code, out = run_script("--try", src, "--encoder", "svt", "--preset", "12")
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertIn("FAIL: a video stream appears partway", out)
        self.assertEqual(list((root / av1batch.TRIAL_DIR).glob("*.mkv")), [])


# ---- --delete-original turned off in this version -------------------------------------------------------------------

class DeleteOriginalOff(Tmp):
    """Review 2: --delete-original (and --delete-vr-original) is turned off in this version, until #79 is fixed. A run
    given it, in any form, says so and stops with exit code 2 before it reads or changes anything: no state folder, no
    backup folder, no ffmpeg (none is found here, which would stop the run with exit code 1 later)."""

    def test_the_script_has_it_off(self):
        from test_file_loss import DELETE_SWITCH
        self.assertEqual((SCRIPTS / "av1batch.py").read_text(encoding="utf-8").count(DELETE_SWITCH), 1)

    def test_a_run_given_it_stops_first(self):
        root = self.tmp / "Videos"
        src = self.write(root / "a.mp4", SRC_BYTES)
        env = {**os.environ, "AV1BATCH_FFDIR": str(self.tmp / "no ffmpeg here")}
        env.pop(av1batch.DETACHED_ENV, None)
        for argv in ((root, "--delete-original"), (root, "--delete-orig"), (root, "--delete-vr-original"),
                     (root, "--delete-original", "--delete-vr-original", "--encoder", "svt"),
                     (root, "--delete-original", "--dry-run"), (root, "--delete-original", "--detach"),
                     ("--try", src, "--delete-original"), ("--check-encoder", "--delete-original")):
            with self.subTest(argv=argv[1:] if argv[0] == root else argv):
                r = subprocess.run([sys.executable, str(SCRIPTS / "av1batch.py"), *map(str, argv)], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
                out = r.stdout + r.stderr
                self.assertEqual(r.returncode, 2, out)
                self.assertIn("turned off in this version. Nothing was read or changed.", out)
                self.assertIn("https://github.com/djtutol/av1batch/issues/79", out)
                self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["Videos"])
                self.assertEqual([p.name for p in root.iterdir()], ["a.mp4"])
                self.assertEqual(src.read_bytes(), SRC_BYTES)

    def test_main_stops_before_anything(self):
        root = self.tmp / "Videos"
        self.write(root / "a.mp4", SRC_BYTES)
        called = mock.Mock(side_effect=AssertionError("ran"))
        with mock.patch.object(av1batch, "DELETE_ORIGINAL_ON", False), \
                mock.patch.object(av1batch, "choose_encoder", called), mock.patch.object(av1batch, "probe", called), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.run_main(root, *CONV, "--delete-original"), 2)
        self.assertIn("--delete-original: turned off in this version", err.getvalue())
        self.assertEqual([p.name for p in root.iterdir()], ["a.mp4"])


# ---- H3: synced to the disk before the original goes ----------------------------------------------------------------

class SyncedFirst(Tmp):
    """H3: the output (and, on another volume, the backup copy) is synced to the disk before the original is deleted or
    removed after its copy; on Linux and macOS the folder of the new name too. Recorded: each sync_fd (by the file's
    volume and number) and each removal of the original's name."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.src = self.write(self.root / "sample.mp4", SRC_BYTES)
        self.events = []

    def recording(self):
        real_sync, real_unlink = getattr(av1batch, "sync_fd", None), Path.unlink
        events = self.events

        def sync(fd):
            st = os.fstat(fd)
            events.append(("sync-dir" if S_ISDIR(st.st_mode) else "sync", (st.st_dev, st.st_ino)))
            if real_sync:
                real_sync(fd)

        def unlink(p, *a, **kw):
            if p.name.startswith("sample.mp4"):  # the original, or its set-aside name (remove_verified)
                events.append(("remove", p.name))
            return real_unlink(p, *a, **kw)
        real_fsync = os.fsync

        def fsync(fd):  # a folder (sync_folder) goes through os.fsync
            if S_ISDIR(os.fstat(fd).st_mode):
                events.append(("sync-dir", None))
            return real_fsync(fd)
        return (mock.patch.object(av1batch, "sync_fd", sync, create=True), mock.patch.object(Path, "unlink", unlink),
                mock.patch.object(av1batch.os, "fsync", fsync))

    def first(self, kind):
        return next(i for i, e in enumerate(self.events) if e[0] == kind)

    def test_output_synced_before_the_original_is_deleted(self):
        a, b, c = self.recording()
        with a, b, c:
            self.assertIsNone(self.run_main(self.root, *CONV, "--delete-original"))
        self.assertFalse(self.src.exists())
        out = self.root / "sample.mkv"
        st = os.stat(out)
        synced = [i for i, e in enumerate(self.events) if e == ("sync", (st.st_dev, st.st_ino))]
        self.assertTrue(synced, self.events)
        self.assertLess(synced[0], self.first("remove"), self.events)
        if os.name != "nt":
            self.assertLess(self.first("sync-dir"), self.first("remove"), self.events)

    def test_backup_copy_synced_before_the_original_is_removed(self):
        a, b, c = self.recording()
        with a, b, c, no_fast_path(self.src):  # as across volumes: the backup is a copy
            self.assertIsNone(self.run_main(self.root, *CONV))
        backup = self.tmp / "Videos_orig" / "sample.mp4"
        self.assertEqual(backup.read_bytes(), SRC_BYTES)
        st = os.stat(backup)
        synced = [i for i, e in enumerate(self.events) if e == ("sync", (st.st_dev, st.st_ino))]
        self.assertTrue(synced, self.events)
        self.assertLess(synced[0], self.first("remove"), self.events)
        if os.name != "nt":
            self.assertLess(self.first("sync-dir"), self.first("remove"), self.events)

    def test_output_that_cannot_be_synced_keeps_the_original(self):
        def refuse(fd):
            raise OSError(errno.EIO, "Input/output error")
        for extra in (("--delete-original",), ()):
            with mock.patch.object(av1batch, "sync_fd", refuse, create=True):
                self.assertEqual(self.run_main(self.root, *CONV, "--retry-failed", *extra), av1batch.FAILED_EXIT)
            self.assertEqual(self.src.read_bytes(), SRC_BYTES)
            self.assertFalse((self.root / "sample.mkv").exists())
            self.assertFalse((self.tmp / "Videos_orig" / "sample.mp4").exists())
            self.assertIn("output not synced to disk", state_rows(self.root)[-1][-1])
            self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])


    def test_output_changed_while_it_is_synced_keeps_the_original(self):
        """Review 1, 4 (in part): the output emptied by another writer while it is synced. The sync now comes before
        the last look at the output, so the change is seen. Before: an MKV original was replaced by the empty file."""
        for name in ("sample.mp4", "own.mkv"):
            with self.subTest(name):
                src = self.write(self.root / name, SRC_BYTES)
                real_sync = av1batch.sync_fd

                def emptied(fd):
                    os.ftruncate(fd, 0)
                    real_sync(fd)
                with mock.patch.object(av1batch, "sync_fd", emptied):
                    code = self.run_main(self.root, *CONV, "--delete-original", "--retry-failed")
                self.assertEqual(code, av1batch.FAILED_EXIT)
                self.assertEqual(src.read_bytes(), SRC_BYTES)
                self.assertIn(av1batch.CHANGED, state_rows(self.root)[-1][-1])
                src.unlink()


class FolderSync(Tmp):
    """Review 1, 3: a folder whose names cannot be written to the disk. A system or file system that does not support
    it (EINVAL, ENOTSUP, a folder it cannot open) is passed over; an I/O error stops before the original goes, and the
    link or copy and the record of the move stay. Folders made for a backup are each written into the folder above,
    and moving.json's folder after it is renamed. Off Windows only: os.name is set so here, and the folder's open and
    fsync are played."""

    FD = 10 ** 6  # the folders' descriptors, as the played os.open gives them: FD and up

    def folder_ops(self, fsync_error=None, open_error=None, only=None):
        """os.open, os.fsync and os.close of sync_folder played for folders (Windows cannot open one), and passed on
        for files. The errors are for every folder, or the folder only."""
        real_open, real_fsync, real_close = os.open, os.fsync, os.close
        opened = {}
        # os.path, not Path: with os.name played as posix, Python 3.8's Path() makes a PosixPath, which Windows refuses
        key = lambda path: os.path.normcase(os.path.abspath(os.fspath(path)))
        hit = lambda path: only is None or key(path) == key(only)

        def open_(path, flags, *a):
            if os.path.isdir(path):
                if open_error and hit(path):
                    raise OSError(open_error, os.strerror(open_error))
                fd = self.FD + len(opened)
                opened[fd] = path
                return fd
            return real_open(path, flags, *a)

        def fsync(fd):
            if fd in opened:
                if fsync_error and hit(opened[fd]):
                    raise OSError(fsync_error, os.strerror(fsync_error))
                return None
            return real_fsync(fd)
        close = lambda fd: None if fd in opened else real_close(fd)
        return NamedPatches(mock.patch.object(av1batch.os, "name", "posix"),
                            mock.patch.object(av1batch.os, "open", open_), mock.patch.object(av1batch.os, "fsync", fsync),
                            mock.patch.object(av1batch.os, "close", close))

    def test_unsupported_is_passed_over_and_an_io_error_raised(self):
        for err in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EBADF):
            with self.subTest(fsync=err), self.folder_ops(fsync_error=err):
                av1batch.sync_folder(self.tmp)
        for err in (errno.EACCES, errno.EPERM):
            with self.subTest(open=err), self.folder_ops(open_error=err):
                av1batch.sync_folder(self.tmp)
        for err in (errno.EIO, errno.ENOSPC):
            with self.subTest(fsync=err), self.folder_ops(fsync_error=err), self.assertRaises(OSError):
                av1batch.sync_folder(self.tmp)
        with self.subTest(open=errno.EIO), self.folder_ops(open_error=errno.EIO), self.assertRaises(OSError):
            av1batch.sync_folder(self.tmp)

    def test_new_folders_are_each_written_into_the_one_above(self):
        synced = []
        with mock.patch.object(av1batch, "sync_folder", synced.append):
            av1batch.make_folder(self.tmp / "a" / "b" / "c")
            self.assertTrue((self.tmp / "a" / "b" / "c").is_dir())
            self.assertEqual([Path(p) for p in synced], [self.tmp, self.tmp / "a", self.tmp / "a" / "b"])
            synced.clear()
            av1batch.make_folder(self.tmp / "a" / "b" / "c")
        self.assertEqual(synced, [])

    def test_backup_link_or_copy_not_written_keeps_both(self):
        """move_to_backup off Windows: the hard link made (or, across volumes, the copy), then the folder's fsync fails
        with EIO. Before: the error was passed over and the original removed."""
        for how in ("link", "copy"):
            with self.subTest(how):
                src = self.write(self.tmp / how / "a.mp4", SRC_BYTES)
                dst = self.tmp / how / "BK" / "a.mp4"
                no_link = (mock.patch.object(av1batch.os, "link", mock.Mock(side_effect=OSError(errno.EXDEV, "x")))
                           if how == "copy" else contextlib.nullcontext())
                with self.folder_ops(fsync_error=errno.EIO, only=dst.parent), no_link, \
                        self.assertRaises(av1batch.FolderNotSynced):
                    av1batch.move_to_backup(src, dst)
                self.assertEqual((src.read_bytes(), dst.read_bytes()), (SRC_BYTES, SRC_BYTES))

    def test_default_run_stops_with_both_kept(self):
        """The review's case as a run: the backup's link made, its folder's fsync fails with EIO. The original and the
        link stay, moving.json keeps the move, and the run stops (the next run settles it). Before: exit code 0, the
        original's name gone."""
        root = self.tmp / "Videos"
        src = self.write(root / "a.mp4", SRC_BYTES)
        real_move = av1batch.move_to_backup

        def move(a, b, *pending):
            with self.folder_ops(fsync_error=errno.EIO, only=Path(b).parent):
                return real_move(a, b, *pending)
        with mock.patch.object(av1batch, "move_to_backup", move):
            code = self.run_main(root, *CONV)
        self.assertNotIn(code, (None, 0))
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertEqual((self.tmp / "Videos_orig" / "a.mp4").read_bytes(), SRC_BYTES)
        self.assertTrue((root / ".av1batch" / av1batch.MOVING).exists())
        self.assertFalse((root / "a.mkv").exists())
        self.assertIn("cannot write", state_rows(root)[-1][-1])

    def test_output_folder_not_written_is_told(self):
        """Review 2, 3: a default run, the output renamed to its name, then that folder's fsync fails. With an I/O error
        the file is done (the original is recorded in the backup folder, the output in place) but the run says so
        (WARNING and Result) and ends with exit code 3. Before: exit code 0, nothing said. A folder sync not supported
        (EINVAL) is passed over as before."""
        root = self.tmp / "Videos"
        real = av1batch.sync_folder
        for err, code in ((errno.EIO, av1batch.FAILED_EXIT), (errno.EINVAL, None)):
            name = errno.errorcode[err]
            with self.subTest(name):
                self.write(root / f"{name}.mp4", SRC_BYTES)

                def sync(path):
                    with self.folder_ops(fsync_error=err, only=root) if Path(path) == root else contextlib.nullcontext():
                        return real(path)
                with mock.patch.object(av1batch, "sync_folder", sync), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(self.run_main(root, *CONV), code, out.getvalue())
                out = out.getvalue()
                self.assertEqual((self.tmp / "Videos_orig" / f"{name}.mp4").read_bytes(), SRC_BYTES)
                self.assertTrue((root / f"{name}.mkv").exists())
                self.assertFalse((root / ".av1batch" / av1batch.MOVING).exists())
                self.assertEqual(state_rows(root)[-1][1], "done")
                if err == errno.EIO:
                    self.assertIn(f"WARNING: cannot write {root}'s names to the disk", out)
                    self.assertIn("Result: 1 converted, 0 skipped, 0 failed (1 converted whose folder could not be "
                                  "written to the disk); exit code 3 (see the WARNING lines above)", out)
                else:
                    self.assertNotIn("WARNING", out)
                    self.assertIn("; exit code 0", out)

    def test_moving_record_not_written_moves_nothing(self):
        """moving.json renamed into place, then its folder's fsync fails: the original does not move. Before: no fsync
        of that folder."""
        root = self.tmp / "Videos"
        src = self.write(root / "a.mp4", SRC_BYTES)
        work = root / ".av1batch"
        real = av1batch.sync_folder

        def sync(path):
            if Path(path) == work:
                raise OSError(errno.EIO, "Input/output error")
            return real(path)
        with mock.patch.object(av1batch, "sync_folder", sync):
            self.assertEqual(self.run_main(root, *CONV), av1batch.FAILED_EXIT)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.tmp / "Videos_orig" / "a.mp4").exists())
        self.assertIn("cannot write down the move", state_rows(root)[-1][-1])


# ---- H4: a file that took the output's name meanwhile ---------------------------------------------------------------

INTRUDER = b"a clip.mkv the user saved while the encode ran" * 100


class NameTakenMeanwhile(Tmp):
    """H4: a file put at the output's name while the encode runs (after the check before it) is never written over: the
    file fails, and the original and that file both stay. Before: --delete-original wrote over it on every system, and a
    default run on Linux and macOS."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.src = self.write(self.root / "clip.mp4", SRC_BYTES)
        self.final = self.root / "clip.mkv"

    def ffmpeg(self, cmd, logfile):
        self.final.write_bytes(INTRUDER)
        return fake_ffmpeg(cmd, logfile)

    def test_delete_original_keeps_both(self):
        self.assertEqual(self.run_main(self.root, *CONV, "--delete-original", ffmpeg=self.ffmpeg), av1batch.FAILED_EXIT)
        self.assertEqual(self.final.read_bytes(), INTRUDER)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertEqual(state_rows(self.root)[-1][:2], ["clip.mp4", "fail"])
        self.assertIn("clip.mkv appeared while converting; it and the original are kept", state_rows(self.root)[-1][-1])
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])

    def test_default_run_keeps_both(self):
        self.assertEqual(self.run_main(self.root, *CONV, ffmpeg=self.ffmpeg), av1batch.FAILED_EXIT)
        self.assertEqual(self.final.read_bytes(), INTRUDER)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)  # moved back from the backup folder
        self.assertFalse((self.tmp / "Videos_orig" / "clip.mp4").exists())
        self.assertIn("output rename failed", state_rows(self.root)[-1][-1])
        self.assertEqual(list(self.root.glob("*" + av1batch.TMP_SUFFIX)), [])

    def test_mkv_original_still_takes_its_own_name(self):
        src = self.write(self.root / "own.mkv", SRC_BYTES)
        self.src.unlink()
        self.assertIsNone(self.run_main(self.root, *CONV, "--delete-original"))
        self.assertEqual(src.read_bytes(), b"\0" * 100_000)  # replaced by its output, as before


class RenameNoReplace(Tmp):
    """H4: rename_no_replace on each kind of system. Off Windows (tried here with os.name set so) a rename that fails when
    the name is taken (Linux renameat2, macOS renamex_np) or else a hard link is used, so a file at the name is never
    written over. Review 1, 2: with neither, it fails and leaves both (before: it looked at the name, then renamed, and
    a file put there in between was replaced); a temp name that cannot be removed after the link is left and said, and
    the new name never removed (before: removed, whatever file it was by then)."""

    def pair(self):
        a = self.write(self.tmp / "a.av1tmp.mkv", b"output")
        b = self.tmp / "a.mkv"
        return a, b

    def posix(self, *more):
        return NamedPatches(mock.patch.object(av1batch.os, "name", "posix"),
                            mock.patch.object(av1batch, "_rename_excl", lambda a, b: False, create=True), *more)

    def test_never_over_a_file_and_renames_to_a_free_name(self):
        for label, patch in (("this system", contextlib.nullcontext()), ("posix, hard link", self.posix())):
            with self.subTest(label):
                a, b = self.pair()
                b.write_bytes(INTRUDER)
                with patch, self.assertRaises(FileExistsError):
                    av1batch.rename_no_replace(a, b)
                self.assertEqual((a.read_bytes(), b.read_bytes()), (b"output", INTRUDER))
                b.unlink()
                with patch:
                    self.assertIsNone(av1batch.rename_no_replace(a, b))
                self.assertFalse(a.exists())
                self.assertEqual(b.read_bytes(), b"output")
                b.unlink()

    def test_rename_that_refuses_a_taken_name_is_used_first(self):
        a, b = self.pair()
        link = mock.Mock(side_effect=AssertionError("no link needed"))
        for result, expect in ((True, None), (FileExistsError(errno.EEXIST, "File exists"), FileExistsError)):
            def excl(src, dst, result=result):
                if isinstance(result, Exception):
                    raise result
                return result
            with mock.patch.object(av1batch.os, "name", "posix"), \
                    mock.patch.object(av1batch, "_rename_excl", excl, create=True), \
                    mock.patch.object(av1batch.os, "link", link):
                if expect:
                    with self.assertRaises(expect):
                        av1batch.rename_no_replace(a, b)
                else:
                    self.assertIsNone(av1batch.rename_no_replace(a, b))
        link.assert_not_called()

    def test_no_hard_links_fails_and_keeps_both(self):
        """The review's case: no hard links here, and a file put at the name just after it was found free."""
        a, b = self.pair()

        def link(src, dst):
            b.write_bytes(INTRUDER)  # put there in between
            raise OSError(errno.EOPNOTSUPP, "Operation not supported")
        for err in (errno.EPERM, errno.EOPNOTSUPP, errno.EMLINK):
            with self.subTest(err=err), self.posix(mock.patch.object(av1batch.os, "link", link)):
                with self.assertRaises(OSError) as cm:
                    av1batch.rename_no_replace(a, b)
                self.assertNotIsInstance(cm.exception, FileExistsError)
                self.assertIn("cannot rename without risk of replacing", str(cm.exception))
                self.assertEqual((a.read_bytes(), b.read_bytes()), (b"output", INTRUDER))

    def test_temp_name_left_after_the_link_is_said_and_the_new_name_kept(self):
        a, b = self.pair()
        real_unlink = os.unlink

        def unlink(p, *x, **kw):
            if os.fspath(p) == os.fspath(a):  # (no Path here: os.name is set to posix)
                raise OSError(errno.EIO, "Input/output error")
            return real_unlink(p, *x, **kw)
        with self.posix(mock.patch.object(av1batch.os, "unlink", unlink)):
            left = av1batch.rename_no_replace(a, b)
        self.assertIsInstance(left, OSError)
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"output", b"output"))  # two names of one file

    def test_delete_original_with_no_hard_links_keeps_the_original(self):
        root = self.tmp / "Videos"
        src = self.write(root / "clip.mp4", SRC_BYTES)
        refuse = mock.Mock(side_effect=OSError(errno.EPERM, "Operation not permitted"))
        real = av1batch.rename_no_replace

        def rename(a, b):
            with self.posix(mock.patch.object(av1batch.os, "link", refuse)):
                return real(a, b)
        with mock.patch.object(av1batch, "rename_no_replace", rename):
            self.assertEqual(self.run_main(root, *CONV, "--delete-original"), av1batch.FAILED_EXIT)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertFalse((root / "clip.mkv").exists())
        self.assertIn("output rename failed", state_rows(root)[-1][-1])


class ReservedNameKept(Run):
    """Review 1, 5 (in part): a file made empty for the output beside an MKV original kept for errors reading it
    (<stem>.av1.mkv) is not removed when the output cannot take it: whether it is still that empty file is not known.
    Before: removed, with what another program had written to it meanwhile."""

    def test_reserved_file_is_left(self):
        src = self.root / "rec.mkv"
        src.parent.mkdir(parents=True)
        src.write_bytes(SRC_BYTES)
        reserved = self.root / "rec.av1.mkv"

        def ffmpeg(cmd, logfile):  # an encode that reported an error reading the source
            Path(logfile).write_text(" ".join(map(str, cmd)) + "\n\n[h264 @ 0x1] Invalid NAL unit size (0 > 33116).\n",
                                     encoding="utf-8")
            return fake_ffmpeg(cmd, logfile)
        real_replace = os.replace

        def replace(a, b):
            if Path(b) == reserved:
                reserved.write_bytes(INTRUDER)  # another program's, meanwhile
                raise OSError(errno.EIO, "Input/output error")
            return real_replace(a, b)
        with mock.patch.object(av1batch.os, "replace", replace):
            code = self.main(self.root, *CONV, "--delete-original", ffmpeg=ffmpeg)
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.assertEqual(src.read_bytes(), SRC_BYTES)
        self.assertEqual(reserved.read_bytes(), INTRUDER)
        self.assertIn("was made for the output and is left", self.out)


class NamedPatches:
    """Several patches entered and left as one; those entered are left again if a later one fails to enter."""

    def __init__(self, *patches):
        self.patches = patches

    def __enter__(self):
        self.stack = contextlib.ExitStack()
        with self.stack as stack:
            for p in self.patches:
                stack.enter_context(p)
            self.stack = stack.pop_all()

    def __exit__(self, *exc):
        return self.stack.__exit__(*exc)


# ---- M6: ffmpeg before 6.1 ------------------------------------------------------------------------------------------

class OldFFmpeg(Run):
    """M6: an ffmpeg before 6.1 encodes the test picture but refuses -enc_time_base:v demux, which every conversion uses.
    --check-encoder said OK and every file then failed; now it, a folder run and --try stop at once and say what to
    install."""

    def setUp(self):
        super().setUp()
        self.ff = FakeFFmpeg(old=True, version="6.0-essentials_build-www.gyan.dev")
        self.src = self.root / "a.mp4"
        self.src.parent.mkdir(parents=True)
        self.src.write_bytes(SRC_BYTES)

    def test_check_encoder_says_too_old(self):
        self.assertEqual(self.main("--check-encoder"), 1, self.out)
        self.assertIn("(version 6.0-essentials_build-www.gyan.dev) is too old: av1batch needs ffmpeg 6.1 or newer", self.out)
        self.assertIn("7.1 or newer for HDR sources", self.out)
        self.assertNotIn("test encode OK", self.out)

    def test_runs_stop_before_any_file(self):
        calls = []

        def ffmpeg(cmd, logfile):
            calls.append(cmd)
            return fake_ffmpeg(cmd, logfile)
        for argv in ((self.root, *CONV), (self.root, "--no-estimate", "--min-free-gb", "0"), ("--try", self.src),
                     (self.root, "--dry-run")):
            with self.subTest(argv=argv):
                code = self.main(*argv, ffmpeg=ffmpeg)
                self.assertIn("is too old: av1batch needs ffmpeg 6.1 or newer", str(code))
        self.assertEqual(calls, [])
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / ".av1batch" / "state.tsv").exists())

    def test_encoder_probe_has_the_conversion_option(self):
        for name, args in av1batch.PROBE_ARGS.items():
            self.assertIn("-enc_time_base:v", args, name)
            self.assertEqual(args[args.index("-enc_time_base:v") + 1], "demux", name)


@unittest.skipUnless(os.environ.get("AV1BATCH_TEST_OLD_FFDIR"), "set AV1BATCH_TEST_OLD_FFDIR to the folder of an ffmpeg "
                     "before 6.1 (with ffprobe)")
class RealOldFFmpeg(Tmp):
    """M6 with a real ffmpeg before 6.1 (checked with 6.0): --check-encoder exits 1 and names the version needed."""

    def test_check_encoder(self):
        env = {**os.environ, "AV1BATCH_FFDIR": os.environ["AV1BATCH_TEST_OLD_FFDIR"]}
        code, out = run_script("--check-encoder", env=env)
        self.assertEqual(code, 1, out)
        self.assertIn("is too old: av1batch needs ffmpeg 6.1 or newer", out)


if __name__ == "__main__":
    unittest.main()
