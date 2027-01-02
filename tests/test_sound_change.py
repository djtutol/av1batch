"""#107: AAC whose sample rate or channels change partway. A TS has them in every frame (ADTS), an MKV once for the whole
track: the output played the wrong pitch or nothing from the change on, and was called done. A header with other settings
only makes a file worth a look: the sound decoded from the source and from a copy as in the output decides. Only
generated clips in new temporary folders."""
import gc, io, itertools, os, queue, random, re, subprocess, sys, unittest
from contextlib import redirect_stdout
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


def frame(hz=44100, channels=2, n=200, profile=LC, crc=False):
    """An ADTS frame of n bytes that has no other byte that could begin a header."""
    head = (0xFFF0 | (not crc)) << 40 | profile << 38 | RATES.index(hz) << 34 | channels << 30 | n << 13 | 0x1FFC
    return head.to_bytes(7, "big") + b"s" * (n - 7)


STEREO, OTHER, MONO = frame(), frame(48000), frame(channels=1)


def doubtful(*pieces):
    track = av1batch.AacTrack()
    for piece in pieces:
        track.add(piece)
    return track.doubtful


class Frames(unittest.TestCase):
    """AacTrack: which sound is worth a look."""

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
        for one in (STEREO, MONO, frame(channels=6), frame(profile=MAIN), frame(crc=True)):
            self.assertFalse(doubtful(one * 50))
        self.assertFalse(doubtful(b""))
        self.assertFalse(doubtful(b"no sound " * 99))

    def test_any_other_header(self):
        """One is enough, wherever it is: the first frame, one in the middle, the last."""
        for other in (OTHER, MONO, frame(channels=6), frame(channels=0), frame(24000), frame(48000, 6), frame(profile=MAIN)):
            for sound in (other + STEREO * 9, STEREO * 9 + other + STEREO * 9, STEREO * 9 + other, STEREO * 9 + b"junk" + other):
                self.assertTrue(doubtful(sound))

    def test_channels_told_by_the_sound_itself(self):
        """Configuration 0: no header says when they change."""
        self.assertTrue(doubtful(frame(channels=0)))

    def test_pieces_that_end_anywhere(self):
        for size in (1, 2, 6, 7, 8, 199, 200, 201, 207, 1000):
            for data, found in ((STEREO * 20, False), (STEREO * 9 + OTHER + STEREO * 9, True)):
                self.assertIs(doubtful(*(data[i:i + size] for i in range(0, len(data), size))), found, size)

    def test_a_header_that_is_cut_off(self):
        for n in range(7):
            self.assertFalse(doubtful(STEREO * 9 + OTHER[:n]), n)
            self.assertFalse(doubtful(OTHER[:n]), n)
        self.assertTrue(doubtful(STEREO * 9 + OTHER[:7]))

    def test_sound_that_is_cut_or_has_gaps(self):
        for gap in (b"\0" * 500, b"\xff" * 500, STEREO[:90], STEREO[50:], OTHER[3:] + OTHER[:2]):
            self.assertFalse(doubtful(STEREO * 9 + gap + STEREO * 9), gap[:9])
            self.assertTrue(doubtful(STEREO * 9 + gap + OTHER * 9), gap[:9])
        self.assertFalse(doubtful(STEREO[77:] + STEREO * 9 + STEREO[:77]))  # a file cut anywhere
        # headers that the sound itself seems to have
        odd = STEREO[:60] + OTHER[:7] + STEREO[67:130] + OTHER[:7] + STEREO[137:]
        self.assertFalse(doubtful(odd * 20))

    def test_random_damage_hides_no_change(self):
        rng = random.Random(107)
        sound = b"".join(frame(n=rng.randrange(100, 400)) for _ in range(300))
        for _ in range(60):
            data = bytearray(sound)
            for _ in range(rng.randrange(1, 15)):
                at = rng.randrange(len(data))
                data[at:at + rng.randrange(300)] = rng.choice((b"", rng.getrandbits(800).to_bytes(100, "big"), bytes(188)))
            self.assertTrue(doubtful(bytes(data) + OTHER * 20))


def heard(n, rate=48000, layout="stereo", levels=(), crossings=()):
    """A decoded frame, with n for its checksum."""
    return (rate, layout, 1024, b"%08X" % n), list(levels), list(crossings)


class Differences(unittest.TestCase):
    """first_difference: from where the source and the output sound otherwise."""

    SOUND = [heard(n) for n in range(40)]

    def differ(self, a, b):
        return av1batch.first_difference(iter(a), iter(b))

    def test_the_same(self):
        for n in range(6):
            self.assertIsNone(self.differ(self.SOUND[:n], self.SOUND[:n]), n)
        self.assertIsNone(self.differ(self.SOUND, self.SOUND))

    def test_what_one_damaged_header_does(self):
        """Up to two frames of the source and three of the output, and the same sound goes on. Any number of times."""
        for x in range(3):
            for y in range(4):
                for at in (0, 1, 9, 39, 40):
                    a = self.SOUND[:at] + [heard(100 + n, 8000, "mono") for n in range(x)] + self.SOUND[at:]
                    b = self.SOUND[:at] + [heard(200 + n) for n in range(y)] + self.SOUND[at:]
                    self.assertIsNone(self.differ(a, b), (x, y, at))
        a, b = list(self.SOUND), list(self.SOUND)
        for at in (30, 20, 10):
            a[at:at + 1], b[at:at + 2] = [heard(100, 8000)], [heard(200)] * 3
        self.assertIsNone(self.differ(a, b))

    def test_three_frames(self):
        other = [heard(100 + n, 44100) for n in range(3)]
        found = self.differ(self.SOUND[:9] + other + self.SOUND[12:], self.SOUND)
        self.assertAlmostEqual(found[0], 9 * 1024 / 48000)
        self.assertEqual(found[1:], (other[2][0], self.SOUND[11][0]))

    def test_to_the_end(self):
        for other in (heard(99), heard(99, 44100), heard(99, layout="mono")):  # the last: silence has one checksum
            secs, a, b = self.differ(self.SOUND, self.SOUND[:20] + [other] * 20)
            self.assertEqual((round(secs * 48000 / 1024), b), (20, other[0]))
        self.assertIsNotNone(self.differ(self.SOUND, [heard(99)] * 40))

    def test_one_that_ends(self):
        for short in (0, 9, 30):
            secs, a, b = self.differ(self.SOUND, self.SOUND[:short])
            self.assertAlmostEqual(secs, short * 1024 / 48000)
            self.assertEqual((a, b), (self.SOUND[short + 2][0], None))
            self.assertEqual(self.differ(self.SOUND[:short], self.SOUND)[1], None)

    def test_steady_sound_that_lost_frames(self):
        """Every frame is equal to the next: that one lost some shows at the end only."""
        same = [heard(7)] * 40
        self.assertIsNone(self.differ(same[:38], same))
        self.assertIsNotNone(self.differ(same[:30], same))
        self.assertIsNotNone(self.differ(same, same[:30]))
        # many damaged headers in a long recording: the output has the frames that the source lost, 1% at most
        self.assertIsNone(self.differ(same * 50, same * 50 + same[:20]))
        self.assertIsNotNone(self.differ(same * 50, same * 51))
        self.assertIsNotNone(self.differ(same * 50 + same[:20], same * 50))  # sound of the source is never missing
        # the source has some left, as frames of the output were passed over in between, and the output is no shorter
        gap = self.SOUND[30:33]
        self.assertIsNone(self.differ(same * 9 + same[:9], sum((same + gap for _ in range(3)), []) + same * 6))
        # what the output has more must be that sound, also where other sound follows to the end
        end = self.SOUND[:12]
        self.assertIsNone(self.differ(same * 50 + end, same * 50 + same[:20] + end))
        self.assertIsNotNone(self.differ(same * 50, same * 50 + self.SOUND[:20]))
        self.assertIsNotNone(self.differ(same * 50 + end, same * 50 + same[:20] + self.SOUND[20:32]))

    def test_what_was_passed_over_before_allows_nothing_at_the_end(self):
        """PR #113 review 2, 1: each difference that was passed over let the last one be a frame longer."""
        for n in (0, 10, 21, 50):
            a, b = [heard(n) for n in range(4300)], [heard(n) for n in range(4300)]
            for at in range(100, 100 + 80 * n, 80):
                a[at] = heard(9000 + at, 48000)
            self.assertIsNone(self.differ(a, b), n)
            for more in (3, 22):
                secs = self.differ(a + [heard(8000 + k, 48000) for k in range(more)], b + [heard(7000 + k) for k in range(more)])[0]
                self.assertEqual(round(secs * 48000 / 1024), 4300, (n, more))
            self.assertIsNotNone(self.differ(a + [heard(8000 + k) for k in range(3)], b), n)  # the output lacks the end
            self.assertIsNotNone(self.differ(a, b + [heard(8000 + k) for k in range(4)]), n)

    def test_random_damage_and_ends(self):
        """However much damage came before, more than SLIP_SRC or SLIP_OUT frames in a row that are not alike are found at
        the end, and damage of no more than that, anywhere, is none."""
        rng = random.Random(113)

        def other(n, first):
            return [heard(first + rng.randrange(10 ** 6), rng.choice((44100, 48000)), rng.choice(("mono", "stereo"))) for _ in range(n)]
        for kind in ("all others", "steady", "noise"):
            for _ in range(150):
                a, b, count = [], [], rng.choice((0, 1, 5, 20, 60))
                for k in range(count + 1):
                    if k:  # one damaged place
                        a += other(rng.randrange(av1batch.SLIP_SRC + 1), 2 * 10 ** 6)
                        b += other(rng.randrange(av1batch.SLIP_OUT + 1), 4 * 10 ** 6)
                    for _ in range(rng.randrange(4, 40)):
                        n = len(b) if kind == "all others" else 7
                        a.append(heard(n))
                        b.append(heard(n))
                        if kind == "noise":
                            a[-1], b[-1] = ((f[0][:3] + (b"%d" % rng.randrange(10 ** 6),), [-20.0 + rng.random() / 2] * 2, [0.3] * 2)
                                            for f in (a[-1], b[-1]))
                    if k and kind != "all others" and k % 4 == 0 and len(b) > 300:
                        a.pop()  # the source lost one, which does not show here
                label = kind, count, len(a), len(b)
                if kind == "all others":
                    self.assertIsNone(self.differ(a + other(rng.randrange(3), 2 * 10 ** 6), b + other(rng.randrange(4), 4 * 10 ** 6)), label)
                else:
                    self.assertIsNone(self.differ(a, b), label)
                x, y = rng.choice(((rng.randrange(3, 80), rng.randrange(80)), (rng.randrange(80), rng.randrange(4, 80))))
                self.assertIsNotNone(self.differ(a + other(x, 2 * 10 ** 6), b + other(y, 4 * 10 ** 6)), (label, x, y))

    def test_levels_that_are_not_all_there(self):
        """PR #113 review 2, 2: a channel that only one side has a level of was not looked at."""
        whole = heard(1, levels=(-20, -20), crossings=(0.1, 0.1))
        self.assertTrue(av1batch.alike(whole, heard(2, levels=(-20, -20), crossings=(0.1, 0.1))))
        for levels, crossings in (((-20,), (0.1, 0.1)), ((-20, -20), (0.1,)), ((), ()), ((-20, -20), ()), ((-20, float("nan")), (0.1, 0.1)),
                                  ((-20, -20), (0.1, float("nan")))):
            part = heard(2, levels=levels, crossings=crossings)
            self.assertFalse(av1batch.alike(whole, part), part)
            self.assertFalse(av1batch.alike(part, whole), part)

    def test_noise_made_up_by_the_decoder(self):
        """As loud and as bright in every channel, with other checksums."""
        def sound(first, db, crossings, **more):
            return [heard(first + n, levels=(-20, -30 + db), crossings=(0.2, 0.3 + crossings), **more) for n in range(40)]
        a = sound(0, 0, 0)
        for db, crossings in ((0.6, 0), (-0.6, 0), (0, 0.044), (0, -0.044)):
            self.assertIsNone(self.differ(a, sound(100, db, crossings)))
        for db, crossings in ((3, 0), (-3, 0), (0, 0.1), (0, -0.1), (float("-inf"), 0)):
            self.assertIsNotNone(self.differ(a, sound(100, db, crossings)))
        self.assertIsNotNone(self.differ(a, sound(100, 0, 0, rate=44100)))
        quiet = [[heard(first + n, levels=(db, db), crossings=(0, 0)) for n in range(40)] for first, db in ((0, -90), (100, float("-inf")))]
        self.assertIsNone(self.differ(*quiet))


class LateQueue(queue.Queue):
    """A queue that seems empty for `empty` seconds before each thing that comes, without the wait."""
    empty = passed = 0

    def get(self, block=True, timeout=None):
        if self.passed < self.empty:
            self.passed += 1
            raise queue.Empty
        self.passed = 0
        return super().get()


class Children(Tmp):
    """from_child, copied_sound, sound_differs: the ffmpeg that they start."""

    def setUp(self):
        super().setUp()
        self.src = self.tmp / "x.ts"
        self.src.write_bytes(b"x")
        self.made, self.popen = [], subprocess.Popen

    def child(self, code):
        return self.popen([sys.executable, "-c", code])

    def take(self, pieces=(1, 2, 3), codes=(0,), size=1, empty=0):
        children = [self.child(f"import sys; sys.exit({code})") for code in codes]
        with mock.patch.object(LateQueue, "empty", empty), mock.patch.object(av1batch.queue, "Queue", LateQueue), \
                mock.patch.object(av1batch.os.path, "getsize", return_value=size):
            try:
                return list(av1batch.from_child(children[0], iter(pieces), self.src, children[1:]))
            finally:
                for p in children:
                    p.wait()

    def test_only_standing_still_ends_it(self):
        """No limit on the whole: a big file on a slow drive takes its time."""
        self.assertEqual(self.take(range(50), empty=av1batch.STALL_SECS - 1), list(range(50)))
        with self.assertRaisesRegex(ValueError, "gave nothing for 10 min"):
            self.take(empty=av1batch.STALL_SECS)
        # the sound may be over long before the file is
        self.assertEqual(self.take(size=12e9, empty=av1batch.STALL_SECS + 599), [1, 2, 3])
        with self.assertRaisesRegex(ValueError, "gave nothing for 20 min"):
            self.take(size=12e9, empty=av1batch.STALL_SECS + 600)

    def test_an_error_at_the_end(self):
        for codes in ((1,), (0, 1), (1, 0)):
            with self.assertRaisesRegex(ValueError, "exit code 1"):
                self.take(codes=codes)
        self.assertEqual(self.take(codes=(0, 0)), [1, 2, 3])

        def broken():
            yield 1
            raise OSError("the pipe is gone")
        with self.assertRaisesRegex(ValueError, "the pipe is gone"):
            self.take(broken())

    def test_one_that_does_not_end(self):
        """PR #113 review 2: a child that closed its output and lives on was waited for without a limit."""
        for feeds in ((), (self.child("pass"),)):
            child = mock.Mock()
            child.wait.side_effect = lambda timeout: (_ for _ in ()).throw(subprocess.TimeoutExpired("ffmpeg", timeout))
            order = (child, feeds) if not feeds else (feeds[0], (child,))
            with self.assertRaisesRegex(ValueError, "did not end for 10 min"):
                list(av1batch.from_child(order[0], iter([1]), self.src, order[1]))
            self.assertEqual(child.wait.call_count, av1batch.STALL_SECS)
            for p in feeds:
                p.wait()
        # a real one, as sound_differs and copied_sound have it
        code = "import os, time; os.close(1); os.close(2); time.sleep(600)"
        with mock.patch.object(av1batch, "STALL_SECS", 1), self.started(code=code):
            with self.assertRaises(ValueError):
                av1batch.sound_differs(self.src, 1, "flv")
            with self.assertRaises(ValueError):
                list(av1batch.copied_sound(self.src, 1, "data"))
        self.assertTrue(len(self.made) == 3 and all(p.poll() is not None for p in self.made))

    def test_no_frame_that_could_be_read(self):
        """PR #113 review 2, 2: two sides that nothing is known of were taken for the same."""
        none, one, color = "x", self.LINE, "\33[32m" + self.LINE
        for source, output, side in ((none, none, "source"), (one, none, "output"), (none, one, "source"), (color, color, "source")):
            codes = iter(f"import sys; sys.stderr.write({text!r} + chr(10))" for text in (source, output))
            with self.started(code=codes), self.assertRaisesRegex(ValueError, f"no sound of the {side}"):
                av1batch.sound_differs(self.src, 1, "flv")
        with self.started(code=f"import sys; sys.stderr.write({one!r} + chr(10))"):
            self.assertIsNone(av1batch.sound_differs(self.src, 1, "flv"))

    LINE = "[Parsed_ashowinfo_0 @ 00] n:   0 pts:  0 pts_time:0 fmt:fltp chlayout:stereo rate:48000 nb_samples:1024 checksum:1"
    ENDLESS = f"import sys, time; print({LINE!r}, file=sys.stderr, flush=True); time.sleep(600)"

    def started(self, *faults, code=ENDLESS):
        """Popen that starts a child without end that tells of one frame (or one with the code given, or the next of
        them), or raises what faults has for it."""
        faults, codes = iter(faults), itertools.repeat(code) if isinstance(code, str) else code

        def popen(cmd, **more):
            fault = next(faults, None)
            if fault:
                raise fault
            self.made.append(self.popen([sys.executable, "-c", next(codes)], **more))
            return self.made[-1]
        return mock.patch.object(av1batch.subprocess, "Popen", popen)

    def test_no_child_is_left(self):
        def ended(n):
            self.assertEqual(len(self.made), n)
            self.assertTrue(all(p.poll() is not None for p in self.made))
            for p in self.made:
                for pipe in (p.stdout, p.stderr):
                    if pipe and not pipe.closed:
                        pipe.close()
            self.made.clear()
        for fault in (OSError("no such program"), KeyboardInterrupt()):
            with self.started(None, fault), self.assertRaises(type(fault)):
                av1batch.sound_differs(self.src, 1, "flv")
            ended(1)
        for fault in (ValueError("x"), KeyboardInterrupt()):
            with self.started(), mock.patch.object(av1batch, "first_difference", side_effect=fault), self.assertRaises(type(fault)):
                av1batch.sound_differs(self.src, 1, "flv")
            ended(2)
            with self.started(), mock.patch.object(av1batch, "from_child", side_effect=fault), self.assertRaises(type(fault)):
                list(av1batch.copied_sound(self.src, 1, "data"))
            ended(1)
        with self.started(), mock.patch.object(av1batch.os.path, "getsize", side_effect=OSError("the drive")), self.assertRaises(OSError):
            list(av1batch.copied_sound(self.src, 1, "data"))
        ended(1)


class Packets(Tmp):
    """TsAac in ts_lost_audio, and sound_change: the sound of a whole TS."""

    SAME = (44100, "stereo", 1024, b"1")

    def problem(self, ts, *streams, found=(9.5, SAME, (48000, "stereo", 1024, b"2")), **fmt):
        """What sound_change says of ts with the tracks ffprobe lists, when sound_differs says found; the source is as it
        was. self.compared: the tracks that were compared."""
        path = self.tmp / "src.ts"
        data = ts if isinstance(ts, bytes) else ts.bytes()
        path.write_bytes(data)
        with mock.patch.object(av1batch, "say") as self.said, \
                mock.patch.object(av1batch, "sound_differs", side_effect=found if isinstance(found, Exception) else [found] * 9) as compare:
            problem, self.seen = av1batch.sound_change(path, ts_info(*(streams or (("audio", "aac"),)), **fmt))
        self.compared = [c[0][1:] for c in compare.call_args_list]
        self.assertEqual(path.read_bytes(), data)
        return problem

    def sound(self, *frames, size=188, per=3, pid=0x101, **more):
        """A TS with these frames, per of them in a PES packet, among video."""
        ts = Ts(size).lists((0x0F, pid))
        for i in range(0, len(frames), per):
            ts.video(1).add(pid, pes(b"".join(frames[i:i + per]), 0xC0), **more)
        return ts

    def test_says_what_changes_where(self):
        ts = self.sound(*[STEREO] * 9, OTHER)
        for source, output, said in (
                (self.SAME, (48000, "mono", 1024, b"2"), "44100 Hz stereo, and 48000 Hz mono in the output"),
                (self.SAME, (44100, "stereo", 1024, b"2"), "44100 Hz stereo, and other sound or silence in the output"),
                (self.SAME, None, "44100 Hz stereo, and no more sound in the output"),
                (None, self.SAME, "no more sound, and 44100 Hz stereo in the output")):
            problem = self.problem(ts, found=(3725.9, source, output))
            self.assertTrue(problem.startswith(f"{CHANGE} (PID 0x101, 1:02:05 into the sound: {said}): "), problem)
            self.assertNotIn("\n", problem)
            self.assertEqual(self.compared, [(1, "flv")])

    def test_the_sound_decides(self):
        """Headers that change nothing that is heard; and no comparison where no header is another."""
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 9, OTHER), found=None))
        self.assertEqual((self.compared, self.said.call_count), ([(1, "flv")], 2))
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 9)))
        self.assertEqual((self.compared, self.said.call_count), ([], 1))
        for fault in FAULTS.values():
            problem = self.problem(self.sound(*[STEREO] * 9, OTHER), found=fault)
            self.assertTrue(problem.startswith(UNCHECKED), problem)
            self.assertIsNone(self.seen)

    def test_packet_sizes_and_reads_that_end_anywhere(self):
        for size in av1batch.TS_SIZES:
            for step in (av1batch.TS_READ, 1000):
                with mock.patch.object(av1batch, "TS_READ", step):
                    self.assertIn(CHANGE, self.problem(self.sound(*[STEREO] * 30, OTHER, *[STEREO] * 9, size=size)))
                    self.assertIsNone(self.problem(self.sound(*[STEREO] * 39, size=size)))

    def test_frames_that_go_on_in_the_next_pes_packet(self):
        data = STEREO * 30 + OTHER + STEREO * 30
        for per in (50, 170, 333, 1000):
            ts = Ts().lists((0x0F, 0x101))
            for i in range(0, len(data), per):
                ts.add(0x101, pes(data[i:i + per], 0xC0), first=7).video(1)  # and a PES header over two packets
            self.assertIn(CHANGE, self.problem(ts) or "", per)
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 30, first=7)))

    def test_joined_recordings(self):
        """Each part starts with its own track list and may begin and end inside a frame."""
        a, b = self.sound(*[STEREO] * 30).bytes(), self.sound(*[OTHER] * 30).bytes()
        for cut in (0, 188 * 5, 188 * 7 + 50):
            self.assertIsNone(self.problem(a[:len(a) - cut] + a[cut:]), cut)
            self.assertIn(CHANGE, self.problem(a[:len(a) - cut] + b[cut:] + a) or "", cut)

    def test_lost_packets_are_no_change(self):
        ts = self.sound(*[STEREO] * 60)
        for n in range(4, len(ts.packets), 7):
            self.assertIsNone(self.problem(b"".join(ts.packets[:n] + ts.packets[n + 1:])), n)
            self.assertIsNone(self.problem(b"".join(ts.packets[:n] + [ts.packets[n]] + ts.packets[n:])), n)
        self.assertIsNone(self.problem(ts.bytes()[:-100]))

    def test_packets_that_ffmpeg_takes_too(self):
        """Marked by the receiver as faulty, or as scrambled: their sound is in the output."""
        for more in ({"hurt": 1}, {"scrambled": 2}):
            ts = self.sound(*[STEREO] * 30).sound(0x101, 1, OTHER, **more).sound(0x101, 9, STEREO * 3)
            self.assertIn(CHANGE, self.problem(ts) or "", more)
            ts = Ts().lists((0x0F, 0x101)).sound(0x101, 1, OTHER, **more).sound(0x101, 9, STEREO * 3)  # the first
            self.assertIn(CHANGE, self.problem(ts) or "", more)

    def test_packets_that_say_nothing(self):
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 30).sound(0x101, 9, OTHER * 3, 0xBE)))  # padding
        self.assertIsNone(self.problem(self.sound(*[STEREO] * 30).sound(0x102, 9, OTHER * 3)))  # another PID

    def test_a_file_that_ends_in_a_header(self):
        for n in range(1, 7):
            self.assertIsNone(self.problem(self.sound(*[STEREO] * 30).sound(0x101, 1, OTHER[:n])), n)

    def test_every_track(self):
        ts = Ts().lists((0x0F, 0x101), (0x0F, 0x102))
        for n in range(40):
            ts.video(1).sound(0x101, 1, STEREO * 3).sound(0x102, 1, (OTHER if n < 30 else frame(48000, 6)) * 3)
        self.assertIn("(PID 0x102, 0:00:09 into the sound: ", self.problem(ts, ("audio", "aac"), ("audio", "aac")))
        self.assertEqual(self.compared, [(2, "flv")])
        ts.sound(0x101, 1, OTHER)
        self.assertIsNone(self.problem(ts, ("audio", "aac"), ("audio", "aac"), found=None))
        self.assertEqual(self.compared, [(1, "flv"), (2, "flv")])

    def test_only_what_can_change_is_read(self):
        """Other codecs, and AAC whose settings the container holds: the source is not read and nothing is said."""
        ts = self.sound(*[STEREO] * 9, *[OTHER] * 9)
        with mock.patch.object(av1batch, "ts_lost_audio", side_effect=AssertionError("read")), \
                mock.patch.object(av1batch, "copied_sound", side_effect=AssertionError("read")):
            for codec in ("aac_latm", "ac3", "eac3", "mp2", "mp3", "dts", "truehd", "opus", "pcm_bluray"):
                self.assertIsNone(self.problem(ts, ("audio", codec)), codec)
                self.assertEqual((self.said.call_count, self.seen), (0, None))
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
            args = "no.log", ts_info(*streams), self.tmp / "src.ts", self.seen[1]
            self.assertIsNone(av1batch.late_audio_check(*args))
        ts.lists((0x0F, 0x101), (6, 0x102, KLV), (0x0F, 0x103)).sound(0x103)
        self.assertIsNone(self.problem(ts, *streams))
        self.assertIn("an audio track appears partway (PID 0x103, AAC",
                      av1batch.late_audio_check("no.log", ts_info(*streams), self.tmp / "src.ts", self.seen[1]))

    def test_the_read_is_used_only_while_the_source_is_the_same(self):
        ts = self.sound(*[STEREO] * 30)
        self.assertIsNone(self.problem(ts))
        path, info, seen = self.tmp / "src.ts", ts_info(("audio", "aac")), self.seen
        with mock.patch.object(av1batch, "say"), mock.patch.object(av1batch, "sound_change", return_value=("new", None)) as again:
            self.assertEqual(av1batch.read_again(path, info, None), (None, None))  # nothing had to be read
            self.assertEqual(av1batch.read_again(path, info, seen), (None, seen))
            again.assert_not_called()
            with open(path, "ab") as f:
                f.write(bytes(188))
            self.assertEqual(av1batch.read_again(path, info, seen), ("new", None))
            path.write_bytes(ts.bytes())
            os.utime(path, ns=(1, 1))  # as long as before
            self.assertEqual(av1batch.read_again(path, info, seen), ("new", None))
            path.unlink()
            self.assertEqual(av1batch.read_again(path, info, seen), ("new", None))
            self.assertEqual(av1batch.read_again(path, info, (None, None)), ("new", None))  # its state is not known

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
        with mock.patch.object(av1batch, "say"):
            self.assertTrue(av1batch.sound_change(self.tmp / "src.ts", info)[0].startswith(UNCHECKED))

    def test_other_containers_through_ffmpeg(self):
        """MPG and others with ADTS in them: the sound as ffmpeg takes it out of the file."""
        for data, found in ((STEREO * 99, None), (STEREO * 50 + OTHER * 9, f"{CHANGE} (stream 1, 0:00:09 into")):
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
        """The lines of ffmpeg 6.1.1 and 9.1. At any time: 20 ms into an FLV's PCM too."""
        start = "#tb 0: 1/1000\n#codec_id 0: aac\n0, 0, 0, 23, 371, 0x1, {}\n0, 23, 23, 23, 9, 0x2\n"
        for first, again in (("S=1, 10", "5"), ("S=1, Skip Samples, 10, 0x1", "New Extradata, 5, 0x027300f2")):
            for more, found in (("", None), (f"0, 12005, 12005, 21, 9, 0x3, S=1, {again}\n", 12.005),
                                ("0, 20, 20, 21, 9, 0x3, S=1, Param Change, 8, 0x1\n", 0.02),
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
            return video + self.sound(*sound)
        self.bad = tv(STEREO, OTHER, STEREO)
        # what the comparison of b.ts says: ffmpeg is a stand-in here. create: so that these run on the version before it
        found = (1.4, (48000, "stereo", 1024, b"1"), (44100, "stereo", 1024, b"2"))
        compare = mock.patch.object(av1batch, "sound_differs", return_value=found, create=True)
        self.compare = compare.start()
        self.addCleanup(compare.stop)
        self.src = self.write(self.root / "b.ts", self.bad)
        self.good = [self.write(self.root / "a.ts", tv(STEREO)), self.write(self.root / "c.ts", tv(OTHER) + b"c"),
                     self.write(self.root / "d.mp4", SRC_BYTES)]
        self.args = {"probe": self.probe, "ffmpeg": self.encode}

    @staticmethod
    def sound(*sound, pid=0x101, lists=((0x0F, 0x101),)):
        ts = Ts().lists(*lists)
        for data in sound:
            ts.sound(pid, 20, data * 3)
        return ts.bytes()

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
            self.assertIn(f"b.ts: not converted: {CHANGE} (PID 0x101, 0:00:01 into the sound: 48000 Hz "
                          "stereo, and 44100 Hz stereo in the output)", summary)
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

    def test_a_file_whose_sound_stays_the_same_converts(self):
        self.compare.return_value = None
        self.assertIsNone(self.main(self.root, *CONV, **self.args), self.out)
        self.assertEqual(sorted(self.encoded), ["a.ts", "b.ts", "c.ts", "d.mp4"])
        self.assertEqual(self.compare.call_count, 1)
        self.assertEqual({r[1] for r in state_rows(self.root)}, {"done"})

    def test_a_source_that_changes_after_it_was_read(self):
        """What was read before the encode says nothing of it then: it is read again. One that only grew is no failure."""
        data = self.good[0].read_bytes()
        other, more = self.sound(OTHER), self.sound(STEREO)
        late = self.sound(STEREO, pid=0x102, lists=((0x0F, 0x101), (0x0F, 0x102)))
        appears = "an audio track appears partway (PID 0x102"

        def probe(path):  # with data, for which the source is read for late audio too
            info = self.probe(path)
            info["streams"].append({"index": 2, "codec_type": "data", "codec_name": "klv", "id": "0x103"})
            return info
        cases = [(label, before, after, found, one) for label, before, after, found in (
            ("another rate at the end", data, data + other, CHANGE), ("another track at the end", data, data + late, appears),
            ("another rate written over", data + more, data + other, CHANGE),
            ("another track written over", data + self.sound(STEREO, STEREO)[:len(late)], data + late, appears),
            ("more of the same", data, data + more, None)) for one in (False, True)]
        for n, (label, before, after, found, one) in enumerate(cases):
            src = self.write(self.tmp / f"case{n}" / "x.ts", before)

            def encode(cmd, logfile):
                src.write_bytes(after)
                return fake_ffmpeg(cmd, logfile)
            with self.subTest(label, one=one):
                code = self.main(*(["--try", src] if one else [src.parent]), *CONV, probe=probe, ffmpeg=encode)
                if found:
                    self.assertEqual(code, av1batch.FAILED_EXIT, self.out)
                    self.assertRegex(self.out, "FAIL( verify)?: " + re.escape(found))
                    self.assertEqual(src.read_bytes(), after)
                    self.assertEqual(list(src.parent.rglob("*.mkv")), [])
                else:
                    self.assertFalse(code, self.out)
                    self.assertEqual(len(list(src.parent.rglob("*.mkv"))), 1)
                self.assertIn("the source changed since it was read", self.out)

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

    def frames(self, channels, *more, rate=44100, wave="0.2*sin({}*2*PI*t)", secs=9):
        """Some seconds of sound as a list of ADTS frames."""
        waves = "|".join(wave.format(377 + 110 * c) for c in range(channels))
        make("-f", "lavfi", "-i", f"aevalsrc={waves}:c={LAYOUTS[channels]}:s={rate}:d={secs}", "-c:a", "aac", *more, "-f", "adts", self.tmp / "s.aac")
        data, at, found = (self.tmp / "s.aac").read_bytes(), 0, []
        while at < len(data):
            n = av1batch.adts_header(data, at)[1]
            found.append(data[at:at + n])
            at += n
        return found

    def with_sound(self, name, frames, *more):
        """A TS with these frames as they are."""
        (self.tmp / "s.aac").write_bytes(b"".join(frames))
        self.part(0, 9, [], "mpegts", ())
        make("-i", self.videos[0, 9], "-f", "aac", "-i", self.tmp / "s.aac", "-map", "0", "-map", "1", "-c", "copy", *more, "-f", "mpegts",
             self.root / name)
        return self.root / name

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
        self.assertRegex(out, r"b-rate\.ts: not converted: .*\(PID 0x101, 0:00:0[89] into the sound: 48000 Hz stereo, and 44100 Hz stereo in the output\)")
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

    def test_what_the_first_review_of_this_check_found(self):
        """PR #113: headers that change nothing that is heard made the file fail, and changes were missed (one frame that
        is not as the others, in packets with the receiver's error sign, 20 ms into an FLV)."""
        stereo, mono, other = self.frames(2), self.frames(1), self.frames(2, rate=48000)
        listed = self.frames(2, "-aac_pce", "1")  # its channels are listed in the sound: configuration 0
        noise = "0.1*sin({}*2*PI*t)+0.15*(random(0)-0.5)"  # some of it is for the decoder to make up, each time anew
        noise = self.frames(2, "-aac_coder", "twoloop", "-b:a", "48k", rate=48000, wave=noise)
        noise[90] = noise[90][:2] + bytes([noise[90][2] & 0xC3 | 6 << 2]) + noise[90][3:]
        main = [f[:2] + bytes([f[2] & 0x3F]) + f[3:] for f in stereo]
        good = [self.with_sound("front.ts", mono[:3] + stereo[3:]), self.with_sound("listed.ts", stereo[:120] + listed[120:]),
                self.with_sound("main.ts", stereo[:120] + main[120:]), self.with_sound("noise.ts", noise)]
        bad = [self.with_sound("single.ts", mono[:120] + stereo[:1] + mono[120:]),
               self.with_sound("sign.ts", other[:1] + stereo[1:], "-pes_payload_size", "0"), self.root / "start.flv"]
        data, starts = bytearray(bad[1].read_bytes()), 0
        for i in range(0, len(data), 188):
            if (data[i + 1] & 0x1F, data[i + 2]) == (1, 1):
                starts += data[i + 1] >> 6 & 1
                if starts > 1:
                    break
                data[i + 1] |= 0x80
        self.assertEqual(starts, 2)
        bad[1].write_bytes(data)
        bad[2].write_bytes(self.part(0, 0.02, [("pcm_s16le", 44100, 2)], "flv", ())
                           + self.part(0.02, 8, [("pcm_s16le", 22050, 2)], "flv", ())[13:])
        before, heard = {p: p.read_bytes() for p in bad}, {p: self.heard(p) for p in good}
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "9")
        state = av1batch.load_state(self.root / ".av1batch" / "state.tsv")
        self.assertEqual(state, {**{p.name: "done" for p in good}, **{p.name: "fail" for p in bad}}, out)
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        for path, data in before.items():
            self.assertIn(f"{path.name}: not converted: {CHANGE} (", out)
            self.assertEqual(path.read_bytes(), data)
        for path, frames in heard.items():
            made = self.heard(path.with_suffix(".mkv"))
            self.assertGreater(len(frames), 380, path.name)
            if path.name != "noise.ts":
                self.assertEqual(made, frames, path.name)

    def judged(self, name, frames):
        """What sound_change says of a TS with these frames alone."""
        (self.tmp / "s.aac").write_bytes(b"".join(frames))
        make("-f", "aac", "-i", self.tmp / "s.aac", "-c", "copy", "-f", "mpegts", self.root / name)
        with mock.patch.object(av1batch, "say"):
            return av1batch.sound_change(self.root / name, av1batch.probe(self.root / name))[0] or ""

    def test_damage_allows_no_change_at_the_end(self):
        """PR #113 review 2, 1: half a second at the end that plays at the wrong pitch, after 21 damaged headers. And the
        damage alone is no change, in a steady tone or in noise, of which the decoder makes up some."""
        noise = "0.1*sin({}*2*PI*t)+0.15*(random(0)-0.5)"
        sounds = {"tone": self.frames(2, secs=100), "noise": self.frames(2, "-aac_coder", "twoloop", "-b:a", "48k", secs=100, wave=noise)}
        other = self.frames(2, rate=48000)[100:122]
        for kind, sound in sounds.items():
            self.assertGreater(len(sound), 4300)
            for n in (0, 21, 50):
                hurt = list(sound)
                for at in range(100, 100 + 80 * n, 80):  # 48 kHz in the header only
                    hurt[at] = hurt[at][:2] + bytes([hurt[at][2] & 0xC3 | 3 << 2]) + hurt[at][3:]
                with self.subTest(kind, n=n):
                    self.assertEqual(self.judged("hurt.ts", hurt), "")
                    self.assertRegex(self.judged("end.ts", hurt[:-22] + other),
                                     re.escape(CHANGE) + r" \(PID 0x100, 0:01:3\d into the sound: 48000 Hz stereo, and 44100 Hz stereo")

    def test_colored_messages(self):
        """PR #113 review 2, 2: a shell that has ffmpeg color its messages hid every frame, and nothing seemed to differ."""
        stereo, mono = self.frames(2), self.frames(1)
        with mock.patch.dict(os.environ, AV_LOG_FORCE_COLOR="1"):
            self.assertTrue(self.judged("single.ts", mono[:120] + stereo[:1] + mono[120:]).startswith(CHANGE + " ("))
            self.assertEqual(self.judged("front.ts", mono[:3] + stereo[3:]), "")

    def test_a_source_that_grows_while_it_is_converted(self):
        src = self.join("x.ts", *[[("aac", 44100, 2)]] * 3)
        more, run = self.part(13, 2, [("aac", 48000, 2)], "mpegts", ()), av1batch.run_ffmpeg

        def grow(cmd, log):
            with open(src, "ab") as f:
                f.write(more)
            return run(cmd, log)
        data, out = src.read_bytes() + more, io.StringIO()
        with mock.patch.object(av1batch, "run_ffmpeg", grow), redirect_stdout(out), self.assertRaises(SystemExit) as end, \
                mock.patch.object(sys, "argv", ["av1batch.py", "--try", str(src), *CONV, "--preset", "12"]):
            av1batch.main()
        self.assertEqual(end.exception.code, av1batch.FAILED_EXIT, out.getvalue())
        self.assertIn("FAIL: " + CHANGE, out.getvalue())
        self.assertEqual(src.read_bytes(), data)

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
