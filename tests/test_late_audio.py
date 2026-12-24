"""#97: a source whose audio track appears only partway through (after what ffprobe reads to list the streams) is not
converted without that sound and called done. Only generated clips in new temporary folders."""
import gc, json, re, struct, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, Tmp, av1batch, fake_ffmpeg, fake_probe, state_rows
from test_public_review import CONV, FFMPEG, NEEDS_REAL, NEW_91, ONE_SIZE, REAL, SUMMARY, X264, run_script
from test_release_usability import Run

APPEARS = "an audio track appears partway"
UNCHECKED = "could not check for audio that appears partway"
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


def looked(streams, code=0):
    """What ffprobe gives for a look at the source (ts_streams_at) that lists these streams."""
    return subprocess.CompletedProcess([], code, json.dumps({"streams": streams}), "")


# the ways a look can fail: what subprocess.run gives, or raises
FAULTS = {"cannot start": OSError("no ffprobe"), "no end": subprocess.TimeoutExpired("ffprobe", 60),
          "exit code": looked([stream(0x100, "video")], 1), "no JSON": subprocess.CompletedProcess([], 0, '{"streams": [', ""),
          "nothing written": subprocess.CompletedProcess([], 0, "", ""), "a list": subprocess.CompletedProcess([], 0, "[]", ""),
          "no streams": looked([])}


class Reason(Tmp):
    """late_audio_check: what the report of the encode says, and a look at the source where the report cannot tell."""

    def problem(self, lines, info=None, look=None):
        """look: what ffprobe gives for a look at the source (FAULTS); None: no look allowed."""
        report, log = self.tmp / "ffreport.log", str(self.tmp / "x.log")
        report.write_bytes((ONE_SIZE + lines + SUMMARY).encode())
        av1batch.FRAME_SIZES[log] = av1batch.read_report(report)
        self.addCleanup(av1batch.FRAME_SIZES.pop, log, None)
        self.assertIsNone(av1batch.report_problem(log, 0))
        run = mock.Mock(side_effect=[look] if look is not None else AssertionError("looked at the source"))
        with mock.patch.object(av1batch.subprocess, "run", run):
            found = av1batch.late_audio_check(log, info or ts_info(), self.tmp / "src.ts")
        self.looks = [c.args[0][c.args[0].index("-skip_initial_bytes") + 1] for c in run.call_args_list]
        return found

    def test_a_new_audio_stream_in_each_version(self):
        for line in (AUDIO_51, AUDIO_61, AUDIO_91):
            for end in ("\n", "\r\n"):
                problem = self.problem(line.replace("\n", end))
                self.assertIn(f"{APPEARS} (ffmpeg: New audio stream, index 1, at byte 9,242,456)", problem)

    def test_beside_audio_listed_from_the_start(self):
        self.assertIn("index 2", self.problem(new("audio", 2), ts_info(("audio", "aac"))))

    def test_after_other_new_streams_and_in_any_container(self):
        self.assertIn("index 2", self.problem(new("subtitle", 1) + new("audio", 2)))
        for name in ("mpeg", "flv"):
            self.assertIn(APPEARS, self.problem(AUDIO_91, ts_info(format_name=name)))

    def test_a_line_without_a_place(self):
        for line in (AUDIO_91.replace("pos:9242456", "pos:-1"), AUDIO_91.partition(" at pos")[0] + "\n"):
            self.assertIn(f"{APPEARS} (ffmpeg: New audio stream, index 1):", self.problem(line))

    def test_no_new_audio_is_no_problem(self):
        text = "    COMMENT : " + AUDIO_91
        for lines in ("", new("subtitle", 1), new("data", 1), new("subtitle", 1) + new("data", 2), text):
            self.assertIsNone(self.problem(lines), lines)

    def test_a_stream_ffmpeg_passed_over(self):
        """ffmpeg tells of a new stream only when its index is above those told: audio at index 1 that speaks after the
        data stream at index 2 is never told. The streams of the source there say whether there is audio."""
        video, audio, data = stream(0x100, "video"), stream(0x101, "audio"), stream(0x102, "data")
        problem = self.problem(new("data", 2), look=looked([video, audio, data]))
        self.assertIn(f"{APPEARS} (PID 0x101, somewhere near byte 9,242,456)", problem)
        self.assertEqual(self.looks, [str(9242456 - av1batch.TS_LOOK_BEFORE)])
        self.assertIsNone(self.problem(new("data", 2), look=looked([video, stream(0x101, "subtitle"), data])))
        # audio listed from the start is no new audio
        self.assertIsNone(self.problem(new("data", 3), ts_info(("audio", "aac")), looked([video, audio, data])))
        # only an MPEG-TS lists streams before their first packet
        self.assertIsNone(self.problem(new("data", 2), ts_info(format_name="mpeg")))

    def test_streams_that_are_gone_are_not_asked_for(self):
        """PR #99 review, 2: data at index 2 came and went, then index 4 speaks before index 3. Both are there, and no
        audio: before, the one that had gone was counted as missing, and a sound file failed."""
        lines = new("data", 2) + new("data", 4)
        self.assertIsNone(self.problem(lines, ts_info(("audio", "aac")), looked(
            [stream(0x100, "video"), stream(0x101, "audio"), stream(0x104, "data"), stream(0x103, "data")])))
        self.assertEqual(len(self.looks), 1)

    def test_a_look_that_fails_is_no_pass(self):
        for label, fault in FAULTS.items():
            with self.subTest(label):
                problem = self.problem(new("data", 2), look=fault)
                self.assertTrue(problem and problem.startswith(UNCHECKED), problem)
                self.assertNotIn(APPEARS, problem)
        problem = self.problem(new("data", 2).replace("pos:9242456", "pos:-1"))  # no place to look at
        self.assertTrue(problem and problem.startswith(UNCHECKED), problem)


class FolderRun(Run):
    """The whole run with a stand-in ffmpeg whose report has the line."""

    def setUp(self):
        super().setUp()
        self.src = self.write(self.root / "tv.ts", SRC_BYTES)
        self.encodes = 0

    def late(self, cmd, logfile, line=AUDIO_91):
        self.encodes += 1
        report = self.write(self.tmp / "ffreport.log", (ONE_SIZE + line + SUMMARY).encode())
        av1batch.FRAME_SIZES[str(logfile)] = av1batch.read_report(report)
        return fake_ffmpeg(cmd, logfile)

    def left_alone(self):
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.assertFalse(self.src.with_suffix(".mkv").exists())
        self.assertFalse((self.tmp / "Videos_orig" / "tv.ts").exists())
        self.assertFalse(list(self.root.rglob("*.mkv")), "an output is left")

    def test_fails_with_the_reason_on_screen_in_the_summary_and_the_log(self):
        b = self.write(self.root / "b.mp4", SRC_BYTES)
        code = self.main(self.root, *CONV, ffmpeg=lambda cmd, log: (self.late if "tv.ts" in str(cmd) else fake_ffmpeg)(
            cmd, log))
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        b.with_suffix(".mkv").unlink()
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
        self.left_alone()

    def unchecked(self, fault, why):
        """A folder run and a --try whose check cannot be made: failed, with that said, and nothing left behind."""
        def probe(path):
            info = fake_probe(path)
            info["format"]["format_name"] = "matroska,webm" if str(path).endswith(av1batch.TMP_SUFFIX) else "mpegts"
            return info
        real = self.ff

        def run(cmd, *a, **kw):
            if "-skip_initial_bytes" not in cmd:
                return real(cmd, *a, **kw)
            if isinstance(fault, Exception):
                raise fault
            return fault
        with mock.patch.object(self, "ff", run):
            code = self.main(self.root, *CONV, "--retry-failed", probe=probe,
                             ffmpeg=lambda cmd, log: self.late(cmd, log, new("data", 2)))
            out = self.out
            self.assertEqual(code, av1batch.FAILED_EXIT, out)
            self.left_alone()
            self.assertEqual(state_rows(self.root)[-1][1], "fail")
            self.assertEqual(self.main("--try", self.src, *CONV, probe=probe,
                                       ffmpeg=lambda cmd, log: self.late(cmd, log, new("data", 2))),
                             av1batch.FAILED_EXIT, self.out)
            self.left_alone()
        self.assertIn("FAIL: " + UNCHECKED, self.out)
        for text in (out, self.log()):
            self.assertIn("FAIL verify: " + UNCHECKED, text)
            self.assertIn(why, text)
            summary = text.rpartition("Information changes")[2]
            self.assertIn("tv.ts: not converted: " + UNCHECKED, summary)
            self.assertIn("1 failed (1 not checked for audio that appears partway left as it is); exit code 3", summary)
            self.assertNotIn(APPEARS, text)

    def test_a_look_that_fails(self):
        for label, fault in FAULTS.items():
            with self.subTest(label):
                self.unchecked(fault, "")
                # the lock of a run that ended in SystemExit stays with its frames (test_file_loss.Tmp)
                if isinstance(fault, Exception):
                    fault.__traceback__ = None
                gc.collect()

    def test_an_error_nobody_expected(self):
        """PR #99 review, 4: an error in this check ended the run, with the temp output left and no state row."""
        with mock.patch.object(av1batch, "ts_streams_at", side_effect=RuntimeError("the drive\n\twent away")):
            self.unchecked(None, "the drive went away")
        self.assertEqual([len(r) for r in state_rows(self.root)], [7])  # one row, whatever the error says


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

    def part(self, at, secs, *extra, pids=(), rate="2M"):
        """One part of secs seconds from at: video, and for each of extra a stream: 'a' audio, 'A' audio that starts
        1 s later, 'd' data, 's' PGS subtitle, 'S' one that starts 1 s later. pids: their PIDs (from 0x101 on)."""
        inputs, maps, path = [], ["-map", "0"], self.tmp / "part.ts"
        for n, kind in enumerate(extra, 1):
            inputs += {"a": ["-f", "lavfi", "-i", f"sine=f={300 * n}:d={secs}"],
                       "A": ["-itsoffset", "1", "-f", "lavfi", "-i", f"sine=d={secs - 1}"],
                       "d": ["-f", "data", "-i", self.tmp / "data.bin"],
                       "s": ["-i", self.tmp / "s.sup"],
                       "S": ["-itsoffset", "1", "-i", self.tmp / "s.sup"]}[kind]
            maps += ["-map", n]
        make("-f", "lavfi", "-i", f"testsrc2=s=320x240:r=30:d={secs},noise=alls=20:allf=t", *inputs, *maps, *X264, "-b:v", rate, "-g", "30",
             *[a for n, pid in enumerate(pids, 1) for a in ("-streamid", f"{n}:{pid}")],
             "-c:a", "aac", "-c:d", "copy", "-c:s", "copy", "-output_ts_offset", at, "-f", "mpegts", path)
        return path.read_bytes()

    def join(self, name, *parts):
        path = self.root / name
        path.write_bytes(b"".join(parts))
        self.assertGreater(path.stat().st_size, av1batch.MIN_BYTES)
        return path

    def audio(self, path):
        return sum(s.get("codec_type") == "audio" for s in av1batch.probe(path)["streams"])

    def told(self, name):
        """The (type, index) of each new stream ffmpeg tells of as it reads the file."""
        r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-i", str(self.root / name), "-map", "0:v:0", "-c", "copy",
                            "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60)
        return [(kind, int(n)) for kind, n in re.findall(r"New (\w+) stream with index (\d+)", r.stderr)]

    def test_late_audio_fails_and_the_rest_converts(self):
        first, mid, last = self.part(0, 9), self.part(9, 2, "a"), self.part(11, 2)
        with_audio = self.part(0, 9, "a")
        quiet = self.part(11, 5, rate="7M")
        self.assertGreater(len(quiet), av1batch.TS_LOOK_BEFORE)
        late = {
            "late.ts": (first, mid, last),
            "second.ts": (with_audio, self.part(9, 2, "a", "a"), self.part(11, 2, "a")),
            # the stream after the audio speaks first: ffmpeg does not tell of the audio
            "behind-data.ts": (first, self.part(9, 3, "A", "d"), last),
            # the same, after data that came and went, out of sight of the look at the source
            "behind-data-again.ts": (first, self.part(9, 2, "d", pids=(0x105,)), quiet,
                                     self.part(16, 3, "A", "d", pids=(0x103, 0x104)), self.part(19, 2)),
        }
        fine = {
            "silent.ts": ((first, last), 0),
            "sound.ts": ((with_audio, self.part(9, 2, "a")), 1),
            "soon.ts": ((self.part(0, 2), self.part(2, 9, "a")), 1),  # within what ffprobe reads
            "data-late.ts": ((first, self.part(9, 2, "d"), last), 0),
            "sub-behind-data.ts": ((first, self.part(9, 2, "s", "d"), last), 0),
            "data.ts": ((self.part(0, 9, "d"), last), 0),
            # PR #99 review, 2: data that comes and goes, then a subtitle and data, the data speaking first
            "two-gaps-sound.ts": ((with_audio, self.part(9, 2, "a", "d"), self.part(11, 5, "a", rate="7M"),
                                   self.part(16, 3, "a", "S", "d", pids=(0x101, 0x103, 0x104)),
                                   self.part(19, 2, "a")), 1),
            "two-gaps.ts": ((first, self.part(9, 2, "d", pids=(0x102,)), quiet,
                             self.part(16, 3, "S", "d", pids=(0x103, 0x104)), self.part(19, 2)), 0),
        }
        for name, parts in late.items():
            self.assertEqual(self.audio(self.join(name, *parts)), int(name == "second.ts"), name)
        for name, (parts, n) in fine.items():
            self.assertEqual(self.audio(self.join(name, *parts)), n, name)
        self.assertEqual(self.told("two-gaps-sound.ts"), [("data", 2), ("data", 4)])
        self.assertEqual(self.told("two-gaps.ts"), [("data", 1), ("data", 3)])
        self.assertEqual(self.told("behind-data-again.ts"), [("data", 1), ("data", 3)])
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
        self.assertRegex(out, re.escape(f"FAIL: {APPEARS} (ffmpeg: New audio stream, index 1, at byte ") + r"[\d,]+\)")
        self.assertEqual((self.root / "late.ts").read_bytes(), before["late.ts"])

    def test_what_the_docs_offer(self):
        """docs/TROUBLESHOOTING.md: a copy made with a longer first look has the sound, and converts with it."""
        self.join("late.ts", self.part(0, 9), self.part(9, 2, "a"), self.part(11, 2))
        copy = self.tmp / "copy.mkv"
        make("-probesize", "50M", "-analyzeduration", "36000M", "-fflags", "+genpts", "-i", self.root / "late.ts",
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
