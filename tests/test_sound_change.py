"""#107: AAC whose sample rate or channels change partway. A TS has them in every frame (ADTS), an MKV once for the whole
track: the output played the wrong pitch or nothing from the change on, and was called done. Sound that an MKV keeps
right when it changes, and sound that does not change, converts as before. Only generated clips in new temporary folders."""
import gc, random, re, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, Tmp, av1batch, fake_ffmpeg, fake_probe, state_rows
from test_late_audio import FAULTS, KLV, Ts, pes, ts_info
from test_public_review import CONV, FFMPEG, NEEDS_REAL, REAL, X264, run_script
from test_release_usability import Run

CHANGE = "the sound's settings change partway"
UNCHECKED = "could not check whether the sound's settings change partway"
RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)
LC, MAIN = 1, 0


def frame(hz=44100, channels=2, n=200, profile=LC, crc=False, element=None):
    """An ADTS frame of n bytes whose sound begins as that many channels do (element: the number of its first element),
    and has no other byte that could begin a header."""
    element = {1: 0, 2: 1, 0: 5}.get(channels, 0) if element is None else element
    head = (0xFFF0 | (not crc)) << 40 | profile << 38 | RATES.index(hz) << 34 | channels << 30 | n << 13 | 0x1FFC
    return head.to_bytes(7, "big") + (b"\1\2" if crc else b"") + bytes([element << 5]) + b"s" * (n - 8 - 2 * crc)


STEREO, OTHER, MONO = frame(), frame(48000), frame(channels=1)


def first_change(*pieces):
    """(rate, channels, frames of 44.1 kHz before it) of the change in this sound, or None."""
    track = av1batch.AacTrack()
    for piece in pieces:
        track.add(piece)
    track.add(b"", last=True)
    if not track.changed:
        return None
    (_, rate, channels), secs = track.changed
    return RATES[rate], channels, round(secs * 44100 / 1024)


class Frames(unittest.TestCase):
    """AacTrack: what counts as a change, and what is damage."""

    def test_header(self):
        for hz in RATES:
            for channels in range(8):
                for crc in (False, True):
                    for n in (20, 255, 2048, 8191):
                        data = b"x" + frame(hz, channels, n, MAIN, crc)
                        self.assertEqual(av1batch.adts_header(data, 1), ((MAIN, RATES.index(hz), channels), n))
        for data in (b"", STEREO[:6], b"\xff\xfb\x90\0" + bytes(9), b"\xff\xf1\x7c\x80\x19\x1f\xfc", b"\xff\xf1\x50\x80\0\x1f\xfc"):
            self.assertIsNone(av1batch.adts_header(data, 0), data)

    def test_one_setting_to_the_end(self):
        for one in (STEREO, MONO, frame(channels=6), frame(channels=0), frame(profile=MAIN), frame(crc=True)):
            self.assertIsNone(first_change(one * 50))
        self.assertIsNone(first_change(b""))
        self.assertIsNone(first_change(b"no sound " * 99))

    def test_rate_and_channels(self):
        for other in (OTHER, MONO, frame(channels=6), frame(channels=0), frame(24000), frame(48000, 6)):
            _, rate, channels = av1batch.adts_header(other, 0)[0]
            for after in (STEREO * 9, b""):  # back again, and to the end
                self.assertEqual(first_change(STEREO * 20 + other * 9 + after), (RATES[rate], channels, 20))

    def test_pieces_that_end_anywhere(self):
        data = STEREO * 9 + OTHER * 3 + STEREO * 9
        for size in (1, 2, 6, 7, 8, 199, 200, 201, 207, 1000):
            self.assertEqual(first_change(*(data[i:i + size] for i in range(0, len(data), size))), (48000, 2, 9), size)

    def test_a_change_of_two_frames(self):
        self.assertEqual(first_change(STEREO * 9 + OTHER * 2 + STEREO * 9), (48000, 2, 9))

    def test_one_frame_counts_when_its_sound_fits_it(self):
        """After a single mono frame in stereo ffmpeg plays the rest of the output as silence."""
        for a, b in ((STEREO, MONO), (MONO, STEREO), (STEREO, frame(channels=6)), (frame(channels=6), STEREO)):
            self.assertIsNotNone(first_change(a * 9 + b + a * 9))
        self.assertIsNone(first_change(STEREO * 9 + b"junk" + MONO + STEREO * 9))  # not in line with the one before

    def test_one_damaged_header_is_no_change(self):
        """The same sound goes on under a header that says another rate or other channels."""
        for hurt in (OTHER, frame(channels=1, element=1), frame(channels=6, element=1), frame(8000, 7, element=1),
                     frame(channels=0, element=1), frame(profile=MAIN)):
            self.assertIsNone(first_change(STEREO * 9 + hurt + STEREO * 9))
            self.assertIsNone(first_change((STEREO * 9 + hurt) * 9 + STEREO))
            self.assertIsNone(first_change(STEREO * 9 + hurt))
        # two that are hurt in different ways
        self.assertIsNone(first_change(STEREO * 9 + OTHER + frame(8000) + STEREO * 9))

    def test_sound_that_is_cut_or_has_gaps(self):
        for gap in (b"\0" * 500, b"\xff" * 500, STEREO[:90], STEREO[50:], OTHER[:90], OTHER[3:] + OTHER[:7]):
            self.assertIsNone(first_change(STEREO * 9 + gap + STEREO * 9), gap[:9])
            self.assertEqual(first_change(STEREO * 9 + gap + OTHER * 9)[:2], (48000, 2), gap[:9])
        self.assertIsNone(first_change(STEREO[77:] + STEREO * 9 + STEREO[:77]))  # a file cut anywhere
        # headers that the sound itself seems to have
        odd = STEREO[:60] + OTHER[:7] + STEREO[67:130] + OTHER[:7] + STEREO[137:]
        self.assertIsNone(first_change(odd * 20))

    def test_random_damage_is_no_change(self):
        rng = random.Random(107)
        sound = b"".join(frame(n=rng.randrange(100, 400)) for _ in range(300))
        for _ in range(60):
            data = bytearray(sound)
            for _ in range(rng.randrange(1, 15)):
                at = rng.randrange(len(data))
                data[at:at + rng.randrange(300)] = rng.choice((b"", rng.getrandbits(800).to_bytes(100, "big"), bytes(188)))
            self.assertIsNone(first_change(bytes(data)))
            self.assertEqual(first_change(bytes(data) + OTHER * 20)[:2], (48000, 2))

    def test_profile(self):
        """Main has data that an LC description does not allow, and the other way round nothing is lost."""
        main = frame(profile=MAIN)
        self.assertEqual(first_change(STEREO * 9 + main * 9), (44100, 2, 9))
        self.assertIsNone(first_change(main * 9 + STEREO * 9))


class Packets(Tmp):
    """TsAac in ts_lost_audio, and sound_change: the sound of a whole TS."""

    def problem(self, ts, *streams, **fmt):
        """What sound_change says of ts with the tracks ffprobe lists; the source is as it was."""
        path = self.tmp / "src.ts"
        data = ts if isinstance(ts, bytes) else ts.bytes()
        path.write_bytes(data)
        with mock.patch.object(av1batch, "say") as self.said:
            found, self.hidden = av1batch.sound_change(path, ts_info(*(streams or (("audio", "aac"),)), **fmt))
        self.assertEqual(path.read_bytes(), data)
        return found

    def sound(self, *frames, size=188, per=3, pid=0x101, **more):
        """A TS with these frames, per of them in a PES packet, among video."""
        ts = Ts(size).lists((0x0F, pid))
        for i in range(0, len(frames), per):
            ts.video(1).add(pid, pes(b"".join(frames[i:i + per]), 0xC0), **more)
        return ts

    def test_says_what_changes_where(self):
        problem = self.problem(self.sound(*[STEREO] * 3000, *[frame(48000, 1)] * 20))
        self.assertTrue(problem.startswith(f"{CHANGE} (PID 0x101: 44100 Hz, 2 channels -> 48000 Hz, 1 channel, 0:01:09 into the "
                                           "sound): "), problem)
        self.assertNotIn("\n", problem)
        for other, said in ((frame(channels=7), "44100 Hz, 8 channels"), (frame(profile=MAIN), "44100 Hz, 2 channels, AAC Main"),
                            (frame(channels=0), "44100 Hz, channels listed in the sound itself or dual mono")):
            self.assertIn(f" -> {said}, 0:00:", self.problem(self.sound(*[STEREO] * 9, *[other] * 9)))

    def test_packet_sizes_and_reads_that_end_anywhere(self):
        for size in av1batch.TS_SIZES:
            for step in (av1batch.TS_READ, 1000):
                with mock.patch.object(av1batch, "TS_READ", step):
                    self.assertIn(CHANGE, self.problem(self.sound(*[STEREO] * 30, *[OTHER] * 9, size=size)))
                    self.assertIsNone(self.problem(self.sound(*[STEREO] * 39, size=size)))

    def test_frames_that_go_on_in_the_next_pes_packet(self):
        data = STEREO * 30 + OTHER * 2 + STEREO * 30
        for per in (50, 170, 333, 1000):
            ts = Ts().lists((0x0F, 0x101))
            for i in range(0, len(data), per):
                ts.add(0x101, pes(data[i:i + per], 0xC0), first=7).video(1)  # and a PES header over two packets
            self.assertIn("48000 Hz", self.problem(ts), per)
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 30, first=7)))

    def test_joined_recordings(self):
        """Each part starts with its own track list and may begin and end inside a frame."""
        a, b = self.sound(*[STEREO] * 30).bytes(), self.sound(*[OTHER] * 30).bytes()
        for cut in (0, 188 * 5, 188 * 7 + 50):
            self.assertIsNone(self.problem(a[:len(a) - cut] + a[cut:]), cut)
            self.assertIn(CHANGE, self.problem(a[:len(a) - cut] + b[cut:] + a), cut)

    def test_lost_packets_are_no_change(self):
        ts = self.sound(*[STEREO] * 60)
        for n in range(4, len(ts.packets), 7):
            self.assertIsNone(self.problem(b"".join(ts.packets[:n] + ts.packets[n + 1:])), n)
            self.assertIsNone(self.problem(b"".join(ts.packets[:n] + [ts.packets[n]] + ts.packets[n:])), n)
        self.assertIsNone(self.problem(ts.bytes()[:-100]))

    def test_packets_that_say_nothing(self):
        for more in ({"hurt": 1}, {"scrambled": 2}):
            ts = self.sound(*[STEREO] * 30).sound(0x101, 9, OTHER * 3, **more).sound(0x101, 9, STEREO * 3)
            self.assertIsNone(self.problem(ts), more)
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 30).sound(0x101, 9, OTHER * 3, 0xBE)))  # padding
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 30).sound(0x102, 9, OTHER * 3)))  # another PID

    def test_every_track(self):
        ts = Ts().lists((0x0F, 0x101), (0x0F, 0x102))
        for n in range(40):
            ts.video(1).sound(0x101, 1, STEREO * 3).sound(0x102, 1, (OTHER if n < 30 else frame(48000, 6)) * 3)
        self.assertIn("PID 0x102: 48000 Hz, 2 channels -> 48000 Hz, 6 channels", self.problem(ts, ("audio", "aac"), ("audio", "aac")))

    def test_only_what_can_change_is_read(self):
        """Other codecs, and AAC whose settings the container holds: the source is not read and nothing is said."""
        ts = self.sound(*[STEREO] * 9, *[OTHER] * 9)
        with mock.patch.object(av1batch, "ts_lost_audio", side_effect=AssertionError("read")), \
                mock.patch.object(av1batch, "copied_sound", side_effect=AssertionError("read")):
            for codec in ("aac_latm", "ac3", "eac3", "mp2", "mp3", "dts", "truehd", "opus", "pcm_bluray"):
                self.assertIsNone(self.problem(ts, ("audio", codec)), codec)
                self.assertEqual((self.said.call_count, self.hidden), (0, None))
            info = ts_info(("audio", "aac"), format_name="mov,mp4,m4a,3gp,3g2,mj2")
            info["streams"][1]["extradata_size"] = 5
            self.assertEqual(av1batch.sound_change(self.tmp / "src.ts", info), (None, None))
            self.assertEqual(av1batch.sound_change(self.tmp / "src.ts", fake_probe("a.mp4")), (None, None))

    def test_the_read_is_used_for_late_audio(self):
        """A TS with data is read once, not before and after the encode."""
        ts = self.sound(*[STEREO] * 30).lists((0x0F, 0x101), (6, 0x102, KLV)).data(0x102)
        streams = ("audio", "aac"), ("data", "klv")
        self.assertIsNone(self.problem(ts, *streams))
        with mock.patch.object(av1batch, "ts_lost_audio", side_effect=AssertionError("read again")), \
                mock.patch.object(av1batch, "say", side_effect=AssertionError("said")):
            args = "no.log", ts_info(*streams), self.tmp / "src.ts", self.hidden
            self.assertIsNone(av1batch.late_audio_check(*args))
        ts.lists((0x0F, 0x101), (6, 0x102, KLV), (0x0F, 0x103)).sound(0x103)
        self.assertIsNone(self.problem(ts, *streams))
        self.assertIn("an audio track appears partway (PID 0x103, AAC",
                      av1batch.late_audio_check("no.log", ts_info(*streams), self.tmp / "src.ts", self.hidden))

    def test_what_cannot_be_checked_is_no_pass(self):
        ts = self.sound(*[STEREO] * 9)
        for label, fault in FAULTS.items():
            with self.subTest(label), mock.patch.object(av1batch, "ts_lost_audio", side_effect=fault):
                problem = self.problem(ts)
                self.assertTrue(problem.startswith(UNCHECKED), problem)
                self.assertNotIn("\n", problem)
        self.assertTrue(self.problem(b"no packets " * 99).startswith(UNCHECKED))
        info = ts_info(("audio", "aac"))
        del info["streams"][1]["id"]
        self.assertTrue(av1batch.sound_change(self.tmp / "src.ts", info)[0].startswith(UNCHECKED))

    def test_other_containers_through_ffmpeg(self):
        """MPG and others with ADTS in them: the sound as ffmpeg takes it out of the file."""
        for data, found in ((STEREO * 99, None), (STEREO * 50 + OTHER * 9, f"{CHANGE} (stream 1: 44100 Hz, 2 channels -> 48000")):
            with mock.patch.object(av1batch, "copied_sound", return_value=iter([data[:777], data[777:]])) as copied:
                problem = self.problem(b"x", format_name="mpeg")
            self.assertEqual(copied.call_args[0][1:], (1, "data"))
            self.assertTrue(problem is None if found is None else problem.startswith(found), problem)
        popen = subprocess.Popen
        for code, found in ((1, UNCHECKED), (0, None)):  # an ffmpeg that ends with an error, and one that does not
            child = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({STEREO!r} * 30); sys.exit({code})"]
            with mock.patch.object(av1batch.subprocess, "Popen", lambda cmd, **more: popen(child, **more)):
                problem = self.problem(b"x", format_name="mpeg")
            self.assertEqual(problem and problem[:len(UNCHECKED)], found)

    def test_settings_given_again(self):
        """The lines of ffmpeg 6.1.1 and 9.1."""
        start = "#tb 0: 1/1000\n#codec_id 0: aac\n0, 0, 0, 23, 371, 0x1, S=1, {}\n0, 23, 23, 23, 9, 0x2\n"
        for first, again in (("5", "5"), ("New Extradata, 5, 0x027300f2", "New Extradata, 5, 0x027300f2")):
            for more, found in (("", None), (f"0, 12005, 12005, 21, 9, 0x3, S=1, {again}\n", 12.005),
                                ("0, 12005, 12005, 21, 9, 0x3, F=0x0, S=1, Skip Samples, 10, 0x1\n", None),
                                ("0, 12005, 12005, 21, 9, 0x3, S=1, 10\n", None)):
                with mock.patch.object(av1batch, "copied_sound", return_value=[(start.format(first) + more).encode()]):
                    self.assertEqual(av1batch.settings_again("x", 1), found, more)


class FolderRun(Run):
    """Whole runs with a stand-in ffmpeg."""

    def setUp(self):
        super().setUp()
        self.encoded = []
        video = Ts().video(1400).bytes()
        self.assertGreater(len(video), av1batch.MIN_BYTES)

        def tv(*sound):
            ts = Ts().lists((0x0F, 0x101))
            for data in sound:
                ts.sound(0x101, 20, data * 3)
            return video + ts.bytes()
        self.bad = tv(STEREO, OTHER, STEREO)
        self.src = self.write(self.root / "b.ts", self.bad)
        self.good = [self.write(self.root / "a.ts", tv(STEREO)), self.write(self.root / "c.ts", tv(OTHER) + b"c"),
                     self.write(self.root / "d.mp4", SRC_BYTES)]
        self.args = {"probe": self.probe, "ffmpeg": self.encode}

    @staticmethod
    def probe(path):
        info = fake_probe(path)
        sound = {"index": 1, "codec_type": "audio", "codec_name": "aac"}
        if str(path).endswith(".ts"):
            info["format"]["format_name"] = "mpegts"
            sound["id"] = "0x101"
        else:
            sound["extradata_size"] = 5
        info["streams"].append(sound)
        return info

    def encode(self, cmd, logfile):
        self.encoded.append(Path(cmd[cmd.index("-i") + 1]).name)
        return fake_ffmpeg(cmd, logfile)

    def left_alone(self):
        self.assertEqual(self.src.read_bytes(), self.bad)
        self.assertFalse((self.tmp / "Videos_orig" / "b.ts").exists())
        self.assertEqual([p.name for p in self.root.rglob("b*") if p != self.src], [])

    def test_the_file_fails_before_its_encode_and_the_rest_converts(self):
        code = self.main(self.root, *CONV, **self.args)
        self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
        self.left_alone()
        self.assertEqual(sorted(self.encoded), ["a.ts", "c.ts", "d.mp4"])
        order = [r[0] for r in state_rows(self.root)]
        self.assertTrue(0 < order.index("b.ts") < 3, order)
        self.assertEqual({r[0]: r[1] for r in state_rows(self.root)}, {"a.ts": "done", "b.ts": "fail", "c.ts": "done", "d.mp4": "done"})
        self.assertEqual(self.out.count("reading the source first"), 3)
        for text in (self.out, self.log()):
            self.assertIn("FAIL: " + CHANGE, text)
            summary = text.rpartition("Information changes")[2]
            self.assertIn(f"b.ts: not converted: {CHANGE} (PID 0x101: 44100 Hz, 2 channels -> 48000 Hz, 2 channels, 0:00:01", summary)
            self.assertIn("Result: 3 converted, 0 skipped, 1 failed (1 with sound whose settings change partway left as it is); "
                          "exit code 3", summary)
        self.assertIn(CHANGE, {r[0]: r for r in state_rows(self.root)}["b.ts"][-1])

    def test_run_again_and_retry_failed(self):
        self.main(self.root, *CONV, **self.args)
        self.assertIsNone(self.main(self.root, *CONV, **self.args), self.out)
        self.assertNotIn("reading the source first", self.out)
        self.assertEqual(self.main(self.root, *CONV, "--retry-failed", **self.args), av1batch.FAILED_EXIT)
        self.assertIn("FAIL: " + CHANGE, self.out)
        self.assertEqual(len(self.encoded), 3)
        self.left_alone()

    def test_try(self):
        self.assertEqual(self.main("--try", self.src, *CONV, **self.args), av1batch.FAILED_EXIT, self.out)
        self.assertRegex(self.out, "FAIL: " + re.escape(CHANGE) + r".*The original was not touched\.")
        self.left_alone()
        self.assertEqual((self.encoded, list(self.tmp.rglob(av1batch.TRIAL_DIR))), ([], []))
        self.assertFalse(self.main("--try", self.good[0], *CONV, **self.args), self.out)
        self.assertEqual(self.encoded, ["a.ts"])

    def test_a_source_that_cannot_be_read(self):
        for path in self.good:
            path.unlink()
        for label, fault in FAULTS.items():
            with self.subTest(label), mock.patch.object(av1batch, "ts_lost_audio", side_effect=fault):
                code = self.main(self.root, *CONV, "--retry-failed", **self.args)
                self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
                self.assertIn("b.ts: not converted: " + UNCHECKED, self.out)
                self.assertIn("1 failed (1 not checked for sound whose settings change partway left as it is); exit code 3", self.out)
                self.assertEqual(state_rows(self.root)[-1][1], "fail")
                self.assertEqual(self.main("--try", self.src, *CONV, **self.args), av1batch.FAILED_EXIT, self.out)
                self.assertIn("FAIL: " + UNCHECKED, self.out)
                self.left_alone()
            fault.__traceback__ = None
            gc.collect()
        self.assertEqual(self.encoded, [])

    def test_ctrl_c_while_the_source_is_read(self):
        with mock.patch.object(av1batch, "ts_lost_audio", side_effect=KeyboardInterrupt):
            self.assertEqual(self.main("--try", self.src, *CONV, **self.args), 130, self.out)
            self.assertIn("Interrupted. No output was written", self.out)
            with self.assertRaises(KeyboardInterrupt):  # exit code 130 where the script starts main()
                self.main(self.root, *CONV, **self.args)
        self.left_alone()
        self.assertEqual({r[0] for r in state_rows(self.root)} - {"d.mp4"}, set())


def make(*args):
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y", *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0, r.stderr


LAYOUTS = {1: "mono", 2: "stereo", 6: "5.1"}
DECODED = re.compile(r"Parsed_ashowinfo.* n:\d+ .*chlayout:(.+?) rate:(\d+) nb_samples:(\d+) checksum:(\w+)")


@unittest.skipUnless(REAL, NEEDS_REAL)
class RealFiles(Tmp):
    """Parts of 9, 2 and 2 seconds put end to end, as a recording whose sound changes."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.root.mkdir()
        self.videos = {}

    def part(self, at, secs, tracks, form, more):
        """One part from second at: video, and for each (codec, rate, channels) of tracks a sound of its own pitches."""
        if (at, secs) not in self.videos:
            self.videos[at, secs] = video = self.tmp / f"v{at}.nut"
            make("-f", "lavfi", "-i", f"testsrc2=s=320x240:r=30:d={secs},noise=alls=20:allf=t", *X264, "-b:v", "2M", "-g", "30", video)
        sounds, maps, codecs, path = [], ["-map", "0"], [], self.tmp / "part"
        for n, (codec, rate, channels) in enumerate(tracks, 1):
            waves = "|".join(f"0.2*sin({300 * n + 110 * c}*2*PI*t)" for c in range(channels))
            sounds += ["-f", "lavfi", "-i", f"aevalsrc={waves}:c={LAYOUTS[channels]}:s={rate}:d={secs}"]
            maps += ["-map", n]
            codecs += [f"-c:a:{n - 1}", codec]
        make("-i", self.videos[at, secs], *sounds, *maps, "-c:v", "copy", *codecs, *more, "-strict", "-2", "-output_ts_offset", at,
             "-f", form, path)
        return path.read_bytes()

    def join(self, name, *tracks, form="mpegts", more=()):
        """A file whose three parts have the sound tracks[n], each a list of tracks."""
        path, at = self.root / name, 0
        with open(path, "wb") as f:
            for secs, listed in zip((9, 2, 2), tracks):
                data = self.part(at, secs, listed, form, more)
                f.write(data[13:] if at and form == "flv" else data)  # one FLV header
                at += secs
        self.assertGreater(path.stat().st_size, av1batch.MIN_BYTES)
        return path

    def heard(self, path, n=0):
        """Every frame of the audio track n as it is decoded: layout, rate, samples, checksum."""
        r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-i", str(path), "-map", f"0:a:{n}", "-af", "ashowinfo", "-f", "null",
                            "-"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return DECODED.findall(r.stderr)

    def packets(self, path):
        r = subprocess.run([av1batch.FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "packet=stream_index", "-of",
                            "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
        return len(r.stdout.split())

    def test_changes_that_an_mkv_cannot_hold(self):
        a44, a48 = ("aac", 44100, 2), ("aac", 48000, 2)
        bad = {
            "b-rate.ts": self.join("b-rate.ts", [a44], [a48], [a44]),
            "c-mono.ts": self.join("c-mono.ts", [a48], [("aac", 48000, 1)], [a48]),
            "d-six.ts": self.join("d-six.ts", [a48], [("aac", 48000, 6)], [a48]),
            "e-tail.ts": self.join("e-tail.ts", [a44], [a44], [a48]),
            "f-second.ts": self.join("f-second.ts", [("ac3", 48000, 2), a44], [("ac3", 48000, 2), a48], [("ac3", 48000, 2), a44]),
            "g-rate.m2ts": self.join("g-rate.m2ts", [a44], [a48], [a44], more=("-mpegts_m2ts_mode", "1")),
            "h-pcm.flv": self.join("h-pcm.flv", *[[("pcm_s16le", r, 2)] for r in (44100, 22050, 44100)], form="flv"),
        }
        good = [self.join("a.ts", [a48], [a48], [a48]), self.join("z.ts", [a44], [a44], [a44])]
        before = {p: p.read_bytes() for p in bad.values()}
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "9")
        state = av1batch.load_state(self.root / ".av1batch" / "state.tsv")
        self.assertEqual(state, {**dict.fromkeys(bad, "fail"), "a.ts": "done", "z.ts": "done"}, out)
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertIn("(7 with sound whose settings change partway left as they are)", out)
        for path, data in before.items():
            self.assertIn(f"{path.name}: not converted: {CHANGE} (", out)
            self.assertEqual(path.read_bytes(), data)
            self.assertFalse(path.with_suffix(".mkv").exists())
        self.assertRegex(out, r"b-rate\.ts: not converted: .*\(PID 0x101: 44100 Hz, 2 channels -> 48000 Hz, 2 channels, 0:00:0[89] into")
        self.assertTrue(all(p.with_suffix(".mkv").exists() for p in good))

        src = bad["b-rate.ts"]
        code, out = run_script("--try", src, *CONV, "--preset", "12")
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertIn("FAIL: " + CHANGE, out)
        self.assertEqual(src.read_bytes(), before[src])
        self.assertFalse((self.root / av1batch.TRIAL_DIR).exists())

    def test_what_an_mkv_keeps_right_converts_as_before(self):
        def two(codec, *settings):
            return [[(codec, rate, channels)] for rate, channels in settings]
        rate, channels = ((44100, 2), (48000, 2), (44100, 2)), ((48000, 2), (48000, 1), (48000, 2))
        files = [self.join("none.ts", *two("aac", *[(48000, 2)] * 3)),
                 self.join("none.m2ts", *two("aac", *[(44100, 6)] * 3), more=("-mpegts_m2ts_mode", "1")),
                 self.join("latm.ts", *two("aac", *rate), more=("-mpegts_flags", "latm")),
                 self.join("latm-ch.ts", *two("aac", *channels), more=("-mpegts_flags", "latm"))]
        for codec in ("ac3", "eac3", "mp2", "dca"):
            files += [self.join(f"{codec}-rate.ts", *two(codec, *rate)), self.join(f"{codec}-ch.ts", *two(codec, *channels))]
        # one damaged header in the middle: another rate and other channels for a frame that is as the others
        data = bytearray(files[0].read_bytes())
        heads = [m.start() for m in re.finditer(b"\xff\xf1\x4c\x80", data)]
        self.assertGreater(len(heads), 90)
        data[heads[300] + 2:heads[300] + 4] = bytes([0x50, data[heads[300] + 3] & 0x3F | 0x40])
        files.append(self.root / "hurt.ts")
        files[-1].write_bytes(data)
        files = [p.rename(p.with_name(p.name.replace(".", "-") + p.suffix)) for p in files]  # one output each
        heard = {p: (self.heard(p), self.packets(p)) for p in files}
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "9")
        self.assertIsNotNone(re.search(rf"Result: {len(files)} converted, 0 skipped, 0 failed; exit code 0", out), out)
        self.assertEqual(code, 0)
        for path, (frames, packets) in heard.items():
            made = path.with_suffix(".mkv")
            self.assertGreater(len(frames), 200, path.name)
            if path.name != "hurt-ts.ts":  # there the frame itself is decoded another way
                self.assertEqual(self.heard(made), frames, path.name)
            self.assertEqual(self.packets(made), packets, path.name)

    def test_adts_in_other_containers(self):
        """Taken out by the real ffmpeg, as for an MPG: what is in the container otherwise does not matter here."""
        for rate, found in ((44100, None), (48000, CHANGE)):
            src = self.join("x.ts", [("aac", 44100, 2)], [("aac", rate, 2)], [("aac", 44100, 2)])
            info = av1batch.probe(src)
            info["format"]["format_name"] = "mpeg"
            for s in info["streams"]:
                s.pop("extradata_size", None)
            with mock.patch.object(av1batch, "say"), mock.patch.object(av1batch, "ts_lost_audio", side_effect=AssertionError):
                problem = av1batch.sound_change(src, info)[0]
            self.assertEqual(problem and problem[:len(CHANGE)], found, problem)

    def test_sound_that_is_described_again(self):
        """FLV gives the settings anew: never done, and the reason is said."""
        src = self.join("x.flv", [("aac", 44100, 2)], [("aac", 48000, 2)], [("aac", 44100, 2)], form="flv")
        data = src.read_bytes()
        code, out = run_script("--try", src, *CONV, "--preset", "12")
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertRegex(out, "FAIL: " + re.escape(CHANGE) + r", or are given again \(stream 1: at 0:00:0[89]\)")
        self.assertEqual(src.read_bytes(), data)

    def test_what_the_docs_offer(self):
        """docs/TROUBLESHOOTING.md: a copy with the sound in one setting plays right, as long as before, and converts."""
        text = (Path(__file__).resolve().parents[1] / "docs" / "TROUBLESHOOTING.md").read_text(encoding="utf-8")
        line = re.search(r"^ffmpeg (-fflags .* -ar 48000 .*) 사본\.mkv$", text, re.M).group(1)
        for name, form in (("x.ts", "mpegts"), ("x.flv", "flv")):
            src, copy = self.join(name, *[[("aac", r, 2)] for r in (44100, 48000, 44100)], form=form), self.tmp / f"{form}.mkv"
            make(*(src if a == "원본.ts" else a.strip('"') for a in line.split()), copy)
            code, out = run_script("--try", copy, *CONV, "--preset", "12")
            self.assertEqual(code, 0, out)
            heard = self.heard(self.tmp / av1batch.TRIAL_DIR / f"{form}.av1.mkv")
            self.assertEqual({f[:2] for f in heard}, {("stereo", "48000")})
            self.assertAlmostEqual(sum(int(f[2]) for f in heard) / 48000, 13, delta=0.2)
            # the pitch in the middle: how often the left channel passes zero in a second from 9.5 s
            r = subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-ss", "9.5", "-i", str(copy), "-t", "1", "-map", "0:a", "-af",
                                "pan=mono|c0=c0", "-f", "s16le", "-"], stdout=subprocess.PIPE, timeout=60)
            wave = memoryview(r.stdout).cast("h")
            ups = sum(a < 0 <= b for a, b in zip(wave, wave[1:]))
            self.assertAlmostEqual(ups, 300, delta=4)


if __name__ == "__main__":
    unittest.main()
