"""#97: a source whose audio track appears only partway through (after what ffprobe reads to list the streams) is not
converted without that sound and called done. Only generated clips in new temporary folders."""
import re, struct, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, Tmp, av1batch, fake_ffmpeg, fake_probe, state_rows
from test_public_review import CONV, FFMPEG, NEEDS_REAL, NEW_91, ONE_SIZE, REAL, SUMMARY, X264, run_script
from test_release_usability import Run

APPEARS = "an audio track appears partway"
MAY = "an audio track may appear partway"
# the lines ffmpeg 6.1.1 and n9.1 write to the report for the same file
AUDIO_61 = "[in#0/mpegts @ 0000018009b8ad40] New audio stream with index 1 at pos:9242456 and DTS:13.3768s\n"
AUDIO_91 = "[in#0/mpegts @ 000001af895a80c0] New audio stream with index 1 at pos:9242456 and DTS:13.376778s\n"
AUDIO_51 = "[mpegts @ 0000022570a9b9c0] New audio stream 0:1 at pos:9242456 and DTS:13.3768s\n"  # before 6.1


def new(kind, index, line=AUDIO_91):
    return line.replace("audio", kind).replace("index 1", f"index {index}")


def ts_info(*streams, **fmt):
    """The probe of a TS: H.264 on PID 0x100 and these streams, as (codec_type, codec_name) from PID 0x101 on."""
    listed = [("video", "h264"), *streams]
    return {"format": {"format_name": "mpegts", "start_time": "1.4", "duration": "20", **fmt},
            "streams": [{"index": n, "id": hex(0x100 + n), "codec_type": t, "codec_name": c}
                        for n, (t, c) in enumerate(listed)]}


def stream(pid, kind, **more):
    return {"id": hex(pid), "codec_type": kind, **more}


SOUND = {"sample_rate": "48000", "channels": 2}


class Reason(Tmp):
    """late_audio_problem: what the report of the encode says, and a look at the source where the report cannot tell."""

    def problem(self, lines, info=None, windows=None):
        """windows: what ts_streams_at gives for each look (a list, or one answer for all); None: no look allowed."""
        report, log = self.tmp / "ffreport.log", str(self.tmp / "x.log")
        report.write_bytes((ONE_SIZE + lines + SUMMARY).encode())
        av1batch.FRAME_SIZES[log] = av1batch.read_report(report)
        self.addCleanup(av1batch.FRAME_SIZES.pop, log, None)
        self.assertIsNone(av1batch.report_problem(log, 0))
        src = self.write(self.tmp / "src.ts", bytes(1000))
        self.looks = []

        def look(path, start):
            self.assertIsNotNone(windows, "looked at the source")
            self.looks.append(start)
            return windows
        with mock.patch.object(av1batch, "ts_streams_at", look):
            return av1batch.late_audio_problem(log, info or ts_info(), src)

    def test_a_new_audio_stream_in_each_version(self):
        for line in (AUDIO_51, AUDIO_61, AUDIO_91):
            for end in ("\n", "\r\n"):
                problem = self.problem(line.replace("\n", end))
                self.assertIn(f"{APPEARS} (ffmpeg: New audio stream, index 1, about 9.2 MB and 12 s in)", problem)

    def test_beside_audio_listed_from_the_start(self):
        self.assertIn("index 2", self.problem(new("audio", 2), ts_info(("audio", "aac"))))

    def test_after_other_new_streams_and_in_any_container(self):
        self.assertIn("index 2", self.problem(new("subtitle", 1) + new("audio", 2)))
        for name in ("mpeg", "flv"):
            self.assertIn(APPEARS, self.problem(AUDIO_91, ts_info(format_name=name)))

    def test_a_time_that_makes_no_sense_is_left_out(self):
        for dts in ("DTS:NOPTSs", "DTS:95443.7s", "DTS:-3s"):
            problem = self.problem(AUDIO_91.replace("DTS:13.376778s", dts))
            self.assertIn("(ffmpeg: New audio stream, index 1, about 9.2 MB in)", problem)

    def test_no_new_audio_is_no_problem(self):
        text = "    COMMENT : " + AUDIO_91
        for lines in ("", new("subtitle", 1), new("data", 1), new("subtitle", 1) + new("data", 2), text):
            self.assertIsNone(self.problem(lines), lines)

    def test_a_stream_ffmpeg_passed_over(self):
        """ffmpeg tells of a new stream only when its index is above those told: audio at index 1 that speaks after the
        data stream at index 2 is never told. The streams of the source there say what was passed over."""
        data, audio = stream(0x102, "data"), stream(0x101, "audio")
        video = stream(0x100, "video")
        for windows, expected in (([video, audio, data], APPEARS), ([video, stream(0x101, "subtitle"), data], None),
                                  ([video, data], MAY), ([], MAY)):
            problem = self.problem(new("data", 2), windows=windows)
            self.assertEqual(self.looks, [9242456 - av1batch.TS_LOOK_BEFORE])
            if expected:
                self.assertIn(expected, problem)
            else:
                self.assertIsNone(problem)

    def test_a_data_stream_that_becomes_audio(self):
        """A PID listed as data of no known codec that carries audio later: it has an index, so ffmpeg says nothing."""
        for kind in (("data", "bin_data"), ("data", None), (None, None)):
            info = ts_info(kind)
            self.assertIn(f"{APPEARS} (PID 0x101", self.problem("", info, [stream(0x101, "audio", **SOUND)]))
            self.assertIsNone(self.problem("", info, [stream(0x101, "data")]))
            self.assertIsNone(self.problem("", info, [stream(0x101, "audio", sample_rate="0", channels=0)]))
            self.assertIsNone(self.problem("", info, []))  # nothing read there: converted as before
        for known in (("data", "scte_35"), ("data", "klv"), ("audio", "aac"), ("subtitle", "dvb_subtitle")):
            self.assertIsNone(self.problem("", ts_info(known)))  # not looked at
        self.assertIsNone(self.problem("", ts_info(("data", "bin_data"), format_name="mov,mp4")))


class FolderRun(Run):
    """The whole run with a stand-in ffmpeg whose report has the line."""

    def setUp(self):
        super().setUp()
        self.src = self.write(self.root / "tv.ts", SRC_BYTES)
        self.encodes = 0

    def late(self, cmd, logfile):
        self.encodes += 1
        report = self.write(self.tmp / "ffreport.log", (ONE_SIZE + AUDIO_91 + SUMMARY).encode())
        av1batch.FRAME_SIZES[str(logfile)] = av1batch.read_report(report)
        return fake_ffmpeg(cmd, logfile)

    def left_alone(self):
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse(self.src.with_suffix(".mkv").exists())
        self.assertFalse((self.tmp / "Videos_orig" / "tv.ts").exists())
        self.assertFalse(list(self.root.rglob("*" + av1batch.TMP_SUFFIX)))

    def test_fails_with_the_reason_on_screen_in_the_summary_and_the_log(self):
        self.write(self.root / "b.mp4", SRC_BYTES)
        code = self.main(self.root, *CONV, ffmpeg=lambda cmd, log: (self.late if "tv.ts" in str(cmd) else fake_ffmpeg)(
            cmd, log))
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.left_alone()
        self.assertEqual(self.encodes, 1)  # no other encoder is tried
        for text in (self.out, self.log()):
            self.assertIn("FAIL verify: " + APPEARS, text)
            summary = text.rpartition("Information changes")[2]
            self.assertIn("tv.ts: not converted: " + APPEARS, summary)
            self.assertIn("Result: 1 converted, 0 skipped, 1 failed (1 with audio that appears partway left as it is); "
                          "exit code 3", summary)
        rows = {r[0]: r for r in state_rows(self.root)}
        self.assertEqual((rows["b.mp4"][1], rows["tv.ts"][1]), ("done", "fail"))
        self.assertIn(APPEARS, rows["tv.ts"][-1])

    def test_run_again_and_retry_failed(self):
        self.main(self.root, *CONV, ffmpeg=self.late)
        self.assertIsNone(self.main(self.root, *CONV, ffmpeg=self.late), self.out)
        self.assertEqual(self.encodes, 1)
        self.assertIn("1 failed in earlier runs, not retried: add --retry-failed", self.out)
        self.assertEqual(self.main(self.root, *CONV, "--retry-failed", ffmpeg=self.late), av1batch.FAILED_EXIT)
        self.assertEqual(self.encodes, 2)
        self.left_alone()

    def test_try(self):
        self.assertEqual(self.main("--try", self.src, *CONV, ffmpeg=self.late), av1batch.FAILED_EXIT, self.out)
        self.assertIn("FAIL: " + APPEARS, self.out)
        self.assertFalse(list((self.root / av1batch.TRIAL_DIR).glob("*.mkv")))
        self.left_alone()


def make(*args):
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y", *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0, r.stderr


@unittest.skipUnless(REAL, NEEDS_REAL)
class RealFiles(Tmp):
    """TS parts put end to end, as a recording whose streams change. To list them ffprobe reads up to 7 s, or 5 MB when a
    data stream keeps it looking, and the end of the file."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.root.mkdir()
        (self.tmp / "data.bin").write_bytes(b"\x06\x0e\x2b\x34" + b"\x01" * 60)
        # a Blu-ray subtitle with nothing on it: one presentation segment and one end segment
        (self.tmp / "s.sup").write_bytes(b"".join(
            b"PG" + struct.pack(">IIBH", 9000, 0, kind, len(data)) + data
            for kind, data in ((0x16, struct.pack(">HHBHBBBB", 320, 240, 0x10, 0, 0x80, 0, 0, 0)), (0x80, b""))))

    def part(self, at, secs, *extra, rate="2M"):
        """One part of secs seconds from at: video, and for each of extra a stream: 'a' audio, 'A' audio that starts
        1 s later, 'd' data, 's' PGS subtitle."""
        inputs, maps, path = [], ["-map", "0"], self.tmp / "part.ts"
        for n, kind in enumerate(extra, 1):
            inputs += {"a": ["-f", "lavfi", "-i", f"sine=f={300 * n}:d={secs}"],
                       "A": ["-itsoffset", "1", "-f", "lavfi", "-i", f"sine=d={secs - 1}"],
                       "d": ["-f", "data", "-i", self.tmp / "data.bin"],
                       "s": ["-i", self.tmp / "s.sup"]}[kind]
            maps += ["-map", n]
        make("-f", "lavfi", "-i", f"testsrc2=s=320x240:r=30:d={secs},noise=alls=20:allf=t", *inputs, *maps, *X264, "-b:v", rate, "-g", "30",
             "-c:a", "aac", "-c:d", "copy", "-c:s", "copy", "-output_ts_offset", at, "-f", "mpegts", path)
        return path.read_bytes()

    def join(self, name, *parts):
        path = self.root / name
        path.write_bytes(b"".join(parts))
        if name == "was-data.ts":
            self.assertGreater(len(parts[0]), 5_500_000)
        self.assertGreater(path.stat().st_size, av1batch.MIN_BYTES)
        return path

    def audio(self, path):
        return sum(s.get("codec_type") == "audio" for s in av1batch.probe(path)["streams"])

    def test_late_audio_fails_and_the_rest_converts(self):
        first, mid, last = self.part(0, 9), self.part(9, 2, "a"), self.part(11, 2)
        with_audio = self.part(0, 9, "a")
        late = {
            "late.ts": (first, mid, last),
            "second.ts": (with_audio, self.part(9, 2, "a", "a"), self.part(11, 2, "a")),
            # the stream after the audio speaks first: ffmpeg does not tell of the audio
            "behind-data.ts": (first, self.part(9, 3, "A", "d"), last),
            # the audio's PID was data before
            "was-data.ts": (self.part(0, 9, "d", rate="7M"), mid, last),
        }
        fine = {
            "silent.ts": ((first, last), 0),
            "sound.ts": ((with_audio, self.part(9, 2, "a")), 1),
            "soon.ts": ((self.part(0, 2), self.part(2, 9, "a")), 1),  # within what ffprobe reads
            "data-late.ts": ((first, self.part(9, 2, "d"), last), 0),
            "sub-behind-data.ts": ((first, self.part(9, 2, "s", "d"), last), 0),
            "data.ts": ((self.part(0, 9, "d"), last), 0),
        }
        for name, parts in late.items():
            self.assertEqual(self.audio(self.join(name, *parts)), int(name == "second.ts"), name)
        for name, (parts, n) in fine.items():
            self.assertEqual(self.audio(self.join(name, *parts)), n, name)
        before = {name: (self.root / name).read_bytes() for name in late}
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "9")
        state = av1batch.load_state(self.root / ".av1batch" / "state.tsv")
        self.assertEqual(state, {**dict.fromkeys(late, "fail"), **dict.fromkeys(fine, "done")}, out)
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertIn("(4 with audio that appears partway left as they are)", out)
        summary = out.rpartition("Information changes")[2]
        for name, data in before.items():
            self.assertRegex(summary, re.escape(name) + ": not converted: " + APPEARS)
            self.assertEqual((self.root / name).read_bytes(), data)
            self.assertFalse((self.root / name).with_suffix(".mkv").exists())
        for name, (_, n) in fine.items():
            self.assertEqual(self.audio((self.root / name).with_suffix(".mkv")), n, name)

        code, out = run_script("--try", self.root / "late.ts", *CONV, "--preset", "12")
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertRegex(out, re.escape(f"FAIL: {APPEARS} (ffmpeg: New audio stream, index 1, about ")
                         + r"\d+\.\d MB and 9 s in\)")
        self.assertEqual((self.root / "late.ts").read_bytes(), before["late.ts"])

    def test_what_the_docs_offer(self):
        """docs/TROUBLESHOOTING.md: a copy made with a longer first look has the sound, and converts with it."""
        self.join("late.ts", self.part(0, 9), self.part(9, 2, "a"), self.part(11, 2))
        copy = self.tmp / "copy.mkv"
        make("-probesize", "50M", "-analyzeduration", "60M", "-fflags", "+genpts", "-i", self.root / "late.ts",
             "-map", "0:v", "-map", "0:a", "-c", "copy", copy)
        code, out = run_script("--try", copy, *CONV, "--preset", "12")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.audio(self.tmp / av1batch.TRIAL_DIR / "copy.av1.mkv"), 1)

    def test_other_containers_that_add_streams_as_they_go(self):
        for name, video, audio in (("x.mpg", ("mpeg2video",), "mp2"),
                                   ("x.flv", ("libx264", "-preset", "ultrafast"), "aac")):
            parts = []
            for at, secs in ((0, 12), (12, 2), (14, 2)):
                path = self.tmp / ("part" + name)
                tone = ("-f", "lavfi", "-i", f"sine=d={secs}") if at == 12 else ()
                make("-f", "lavfi", "-i", f"testsrc2=s=640x360:r=30:d={secs},noise=alls=20:allf=t", *tone, "-c:v",
                     *video, "-threads", "4", "-b:v", "6M", "-maxrate", "6M", "-bufsize", "1M", "-g", "15",
                     "-c:a", audio, "-output_ts_offset", at, *(("-f", "vob") if name == "x.mpg" else ()), path)
                data = path.read_bytes()
                parts.append(data[13:] if parts and name == "x.flv" else data)  # one FLV header
            src = self.join(name, *parts)
            with self.subTest(name):
                self.assertEqual(self.audio(src), 0)
                code, out = run_script("--try", src, *CONV, "--preset", "12")
                self.assertEqual(code, av1batch.FAILED_EXIT, out)
                self.assertIn("FAIL: " + APPEARS, out)


if __name__ == "__main__":
    unittest.main()
