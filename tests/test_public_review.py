"""Regression tests for the review before going public: C1 (a source with more than one video track lost all but the
first, and its original was deleted), H1 (an output whose video stops early passed, its length taken from the container
that the audio makes longer; a source with no frame count in its header had no frame check), H2 (a source whose picture
size changes partway was saved at the first size throughout), H3 (the output and a backup copy were not synced to the
disk before the original was deleted), H4 (a file that took the output's name during the encode was written over) and
M6 (an ffmpeg before 6.1 passed the encoder check and then failed every file).

Most tests use the stand-ins of test_file_loss and test_release_usability. The classes that need real ffmpeg (ffmpeg and
ffprobe on PATH or in AV1BATCH_FFDIR, with libx264 and libsvtav1) make short synthetic videos (lavfi) in a temp folder
and are skipped without it. RealOldFFmpeg runs only when AV1BATCH_TEST_OLD_FFDIR names the folder of an ffmpeg before 6.1.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import contextlib, errno, os, shutil, subprocess, sys, unittest
from pathlib import Path
from stat import S_ISDIR
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SCRIPTS, SRC_BYTES, Tmp, fake_ffmpeg, fake_probe, no_fast_path, state_rows  # noqa: E402
from test_release_usability import FakeFFmpeg, Run  # noqa: E402
import av1batch  # noqa: E402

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
    """The script as a user runs it; (exit code, stdout + stderr)."""
    r = subprocess.run([sys.executable, str(SCRIPTS / "av1batch.py"), *map(str, argv)], capture_output=True,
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
    source and gives frames as its last progress line (FRAMES, as run_ffmpeg reads it from ffmpeg)."""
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
        with mock.patch.object(av1batch, "packet_count", lambda path, index: 150):
            code = self.main(self.root, *CONV, "--delete-original", ffmpeg=StrictCheckFrames(300), probe=frames_probe)
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse((self.root / "rec.mkv").exists())
        self.assertIn("FAIL verify: frame count mismatch strict check=300 out=150", self.out)
        with mock.patch.object(av1batch, "packet_count", lambda path, index: 299):  # within 1%: converted
            self.assertIsNone(self.main(self.root, *CONV, "--delete-original", "--retry-failed",
                                        ffmpeg=StrictCheckFrames(300), probe=frames_probe), self.out)
        self.assertFalse(self.src.exists())


@unittest.skipUnless(REAL, NEEDS_REAL)
class VideoEndRealFFmpeg(Tmp):
    """H1 with real ffmpeg: an MKV whose video stops after 2 s while its audio goes on to 6 s, as a source whose video
    moves to a stream ffprobe does not list looks once encoded. Before: converted and its original deleted. Now its
    output fails the check and the original stays, with --delete-original and in a default run."""

    def test_short_video_keeps_its_original(self):
        root = self.tmp / "Videos"
        root.mkdir()
        src = root / "short.mkv"
        make("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2", "-f", "lavfi", "-i", "sine=duration=6",
             *X264, "-qp", "0", "-c:a", "aac", src)
        data = src.read_bytes()
        self.assertGreater(len(data), av1batch.MIN_BYTES)
        for extra in (("--delete-original",), ("--retry-failed",)):
            code, out = run_script(root, *CONV, "--preset", "12", "--max-ratio", "2", *extra)
            self.assertEqual(src.read_bytes(), data, out)
            self.assertEqual(code, av1batch.FAILED_EXIT, out)
            self.assertRegex(out, r"FAIL verify: output video ends early: src=6\.0s, output video 2\.0s")
            self.assertFalse((self.tmp / "Videos_orig" / "short.mkv").exists())


# ---- H2: the picture size changes partway --------------------------------------------------------------------------

class ReportSizes(unittest.TestCase):
    """H2: the sizes the filter graph is set up for, from ffmpeg's report: ffmpeg 6.1 gives only the graph's input
    line (verbose), 7.0 and later also the reason (info)."""

    def test_report_lines_of_each_version(self):
        v61 = ("[graph 0 input from stream 0:0 @ 000001d364c48280] w:320 h:240 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1\n"
               "[graph 0 input from stream 0:0 @ 000001d364d97340] w:640 h:480 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1\n")
        v91 = ("[graph -1 input from stream 0:0 @ 000001b47928edc0] w:320 h:240 pixfmt:yuv420p tb:1/1000 fr:30/1 sar:1/1 "
               "csp:unknown range:unknown alpha:unspecified\n"
               "[vf#0:0 @ 000001b47919ce80] Reconfiguring filter graph because video parameters changed to "
               "yuv420p(unknown, unknown), 640x480, unspecified alpha, left chroma\n"
               "[graph -1 input from stream 0:0 @ 000001b479325980] w:640 h:480 pixfmt:yuv420p tb:1/1000\n")
        self.assertEqual(av1batch.report_sizes(v61), [(320, 240), (640, 480)])
        self.assertEqual(av1batch.report_sizes(v91), [(320, 240), (640, 480), (640, 480)])
        log = "x.log"
        try:
            av1batch.FRAME_SIZES[log] = av1batch.report_sizes(v91)
            self.assertEqual(av1batch.size_change(log), "picture size changes partway (320x240 -> 640x480): the output "
                                                        "would keep the first size throughout")
            av1batch.FRAME_SIZES[log] = av1batch.report_sizes(v61.splitlines()[0])
            self.assertIsNone(av1batch.size_change(log))
        finally:
            av1batch.FRAME_SIZES.pop(log, None)


class SizeChangeInStrictCheck(Run):
    """H2: a size change the strict check reports (the encode did not) fails the file before its original is deleted."""

    def test_strict_check_size_change_keeps_the_original(self):
        src = self.root / "rec.mkv"
        src.parent.mkdir(parents=True)
        src.write_bytes(SRC_BYTES)

        def ffmpeg(cmd, logfile):
            Path(logfile).write_text(" ".join(map(str, cmd)) + "\n\n", encoding="utf-8")
            if "-err_detect" in cmd:
                av1batch.FRAME_SIZES[str(logfile)] = [(720, 480), (1920, 1080)]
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
    """H4: rename_no_replace on each kind of system. Off Windows (tried here with os.name set so) a hard link is made,
    so a file at the name is never written over; without hard links on the file system, the name is looked at first."""

    def pair(self):
        a = self.write(self.tmp / "a.av1tmp.mkv", b"output")
        b = self.tmp / "a.mkv"
        return a, b

    def each_system(self):
        yield "this system", contextlib.nullcontext()
        yield "posix", mock.patch.object(av1batch.os, "name", "posix")
        no_links = mock.patch.object(av1batch.os, "link", mock.Mock(side_effect=OSError(errno.EPERM, "no links")))
        yield "posix without hard links", NamedPatches(mock.patch.object(av1batch.os, "name", "posix"), no_links)

    def test_never_over_a_file_and_renames_to_a_free_name(self):
        for label, patch in self.each_system():
            with self.subTest(label):
                a, b = self.pair()
                b.write_bytes(INTRUDER)
                with patch, self.assertRaises(FileExistsError):
                    av1batch.rename_no_replace(a, b)
                self.assertEqual((a.read_bytes(), b.read_bytes()), (b"output", INTRUDER))
                b.unlink()
                with patch:
                    av1batch.rename_no_replace(a, b)
                self.assertFalse(a.exists())
                self.assertEqual(b.read_bytes(), b"output")
                b.unlink()


class NamedPatches:
    """Several patches entered and left as one."""

    def __init__(self, *patches):
        self.patches = patches

    def __enter__(self):
        for p in self.patches:
            p.__enter__()

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.__exit__(*exc)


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
