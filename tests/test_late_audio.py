"""#97, #100, #101: a source whose audio track appears only partway through (after what ffprobe reads to list the
streams) is not converted without that sound and called done, also when ffmpeg does not tell of it, and audio that is
only in the track list of a TS, with no sound, fails nothing. Only generated clips in new temporary folders."""
import gc, re, struct, subprocess, sys, unittest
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


def section(table, number, body, part=0, last=0, version=0, current=1):
    """A section of a TS table with its CRC."""
    data = struct.pack(">BHHBBB", table, 0xB000 | len(body) + 9, number, 0xC0 | version << 1 | current, part, last) + body
    return data + struct.pack(">I", av1batch.mpeg_crc(data))


def pat(programs, **more):
    return section(0, 1, b"".join(struct.pack(">HH", n, 0xE000 | pid) for n, pid in programs.items()), **more)


def pmt(*tracks, program=1, registered=b"", **more):
    """A track list; each track is (stream type, PID) or (stream type, PID, descriptors)."""
    about = b"\x05\x04" + registered if registered else b""
    return section(2, program, struct.pack(">HH", 0xE100, 0xF000 | len(about)) + about + b"".join(
        struct.pack(">BHH", kind, 0xE000 | pid, 0xF000 | len(d[0]) if d else 0xF000) + (d[0] if d else b"")
        for kind, pid, *d in tracks), **more)


def pes(data, stream_id=0xBD, length=None):
    """A PES packet with a time stamp; length: what it says it is long."""
    return b"\0\0\1" + struct.pack(">BHBBB", stream_id, len(data) + 8 if length is None else length, 0x80, 0x80, 5) \
        + b"\x21\0\1\0\1" + data


class Ts:
    """A TS packet by packet. A section or PES packet that does not fit goes on in further packets of its PID."""

    def __init__(self, size=188):
        self.size, self.packets, self.counts = size, [], {}

    def add(self, pid, data, start=True, scrambled=0):
        while data:
            room = 184 - len(data)
            field = b"" if room <= 0 else b"\0" if room == 1 else bytes([room - 1, 0]) + b"\xff" * (room - 2)
            part, data = data[:184 - len(field)], data[184 - len(field):]
            n = self.counts[pid] = (self.counts.get(pid, -1) + 1) % 16
            head = struct.pack(">BHB", 0x47, start << 14 | pid, scrambled << 6 | (0x30 if field else 0x10) | n)
            before, after = {188: (b"", b""), 192: (b"\x47\0\0\0", b""), 204: (b"", bytes(16))}[self.size]
            self.packets.append(before + head + field + part + after)
            start = False
        return self

    def table(self, pid, *sections):
        return self.add(pid, b"\0" + b"".join(sections))

    def lists(self, *tracks, **more):
        """The PAT and the track list of its one program, on PID 0x1000."""
        return self.table(0, pat({1: 0x1000})).table(0x1000, pmt((0x1B, 0x100), *tracks, **more))

    def video(self, n=20):
        for _ in range(n):
            self.add(0x100, pes(b"\0\0\0\1\x09" + b"v" * 700, 0xE0, 0))
        return self

    def sound(self, pid, n=1, data=b"\xff\xf1\x50\x80" + b"a" * 300, stream_id=0xC0, **more):
        for _ in range(n):
            self.add(pid, pes(data, stream_id), **more)
        return self

    def data(self, pid, n=5):
        """Data as KLV, which no frame of audio begins like."""
        return self.sound(pid, n, b"\x06\x0e\x2b\x34" + b"\1" * 60, 0xBD)

    def bytes(self):
        return b"".join(self.packets)


KLV = b"\x05\x04KLVA"


class WholeTs(Tmp):
    """ts_lost_audio: the audio a TS has on PIDs that are not known, by its track lists and packets."""

    def lost(self, ts, known=(), name="src.ts"):
        """{PID: codec}; with position checked to be that of a packet of that PID."""
        path = self.tmp / name
        path.write_bytes(ts if isinstance(ts, (bytes, bytearray)) else ts.bytes())
        audio = av1batch.ts_lost_audio(path, set(known))
        for pid, (_, pos) in {**audio.found, **audio.scrambled}.items():
            with open(path, "rb") as f:
                f.seek(pos)
                head = f.read(3)
            self.assertEqual((head[0], struct.unpack(">H", head[1:])[0] & 0x1FFF), (0x47, pid))
        self.scrambled = {pid: kind for pid, (kind, _) in audio.scrambled.items()}
        return {pid: kind for pid, (kind, _) in audio.found.items()}

    def test_a_pid_that_changes_from_data_to_audio(self):
        ts = Ts().lists((6, 0x101, KLV)).video().data(0x101).lists((0x0F, 0x101)).video().sound(0x101)
        self.assertEqual(self.lost(ts), {0x101: "AAC"})
        self.assertEqual(self.lost(ts, {0x101}), {})  # listed from the start: in the output

    def test_a_list_entry_without_sound_is_nothing_to_lose(self):
        """#101"""
        for more in ((), (6, 0x102)), ((6, 0x102), ()):
            ts = Ts().lists((0x0F, 0x101)).video().lists(*[t for t in more if t], (0x0F, 0x105)).video().data(0x102)
            self.assertEqual(self.lost(ts, {0x101}), {})
        # the entry leaves, and the sound comes when the list has it again
        ts = Ts().lists((0x0F, 0x101)).video().lists().video().lists((6, 0x102)).data(0x102)
        self.assertEqual(self.lost(ts), {})
        self.assertEqual(self.lost(ts.lists((0x0F, 0x101)).sound(0x101)), {0x101: "AAC"})

    def test_packets_that_hold_no_sound(self):
        ts = Ts().lists((0x0F, 0x101)).video()
        ts.sound(0x101, stream_id=0xBE)  # padding
        ts.sound(0x101, data=b"")
        ts.add(0x101, b"a" * 100, start=False).add(0x101, b"not a PES packet")
        self.assertEqual(self.lost(ts), {})
        self.assertEqual(self.lost(ts.sound(0x101)), {0x101: "AAC"})

    def test_what_the_list_calls_audio(self):
        ac4 = b"\x7f\x01\x15"
        for entry, codec in {(0x03,): "MPEG audio", (0x04,): "MPEG audio", (0x0F,): "AAC", (0x11,): "AAC",
                             (0x81,): "AC-3", (0x87,): "E-AC-3", (6, b"\x6a\1\0"): "AC-3", (6, b"\x7a\1\0"): "E-AC-3",
                             (6, b"\x0a\x04eng\0\x7b\1\0"): "DTS", (6, b"\x05\x04Opus\x7f\x02\x80\x02"): "Opus",
                             (6, b"\x05\x04BSSD"): "PCM", (6, ac4): "AC-4", (0x82, b"\x05\x04DTS1"): "DTS"}.items():
            ts = Ts().lists((entry[0], 0x101, *entry[1:])).sound(0x101, data=b"x" * 50)
            self.assertEqual(self.lost(ts), {0x101: codec}, entry)
        for entry in ((6,), (6, KLV), (6, b"\x59\x08eng\x10\0\1\0\1"), (6, b"\x56\x05eng\x09\0"), (0x15, KLV), (0x86,),
                      (0x05,), (0x0D,), (0x24,), (0x82,), (0x90,), (0x82, b"\x6a\1\0")):
            ts = Ts().lists((entry[0], 0x101, *entry[1:])).sound(0x101, 5, data=b"x" * 50)
            self.assertEqual(self.lost(ts), {}, entry)
        # Blu-ray gives the numbers above 0x80 a meaning of its own
        for kind, codec in {0x80: "PCM", 0x82: "DTS", 0x83: "TrueHD", 0x86: "DTS", 0xA1: "E-AC-3"}.items():
            ts = Ts().lists((kind, 0x101), registered=b"HDMV").sound(0x101, data=b"x" * 50)
            self.assertEqual(self.lost(ts), {0x101: codec}, kind)
        self.assertEqual(self.lost(Ts().lists((0x90, 0x101), registered=b"HDMV").sound(0x101, 5, b"x")), {})

    def test_a_track_whose_entry_does_not_say(self):
        """Told by its data, as ffmpeg does, and only when three packets in a row begin with a frame."""
        frames = {"AC-3": b"\x0b\x77\1\2\x50\x40", "AAC": b"\xff\xf1\x50\x80", "MPEG audio": b"\xff\xfd\x84\0",
                  "DTS": b"\x7f\xfe\x80\1"}
        for codec, head in frames.items():
            self.assertEqual(self.lost(Ts().lists((6, 0x101)).data(0x101).sound(0x101, 3, head * 20)), {0x101: codec})
            self.assertEqual(self.lost(Ts().lists().video().sound(0x101, 3, head * 20)), {0x101: codec})  # in no list
            ts = Ts().lists((6, 0x101))
            for _ in range(4):
                ts.sound(0x101, 2, head * 20).data(0x101, 1)
            self.assertEqual(self.lost(ts), {})
        for other in (b"\xff\xfe<\0?\0", b"\xff" * 9, bytes(9), b"ID3\4\0\0", b"\x20\0\x0f\x10", b"\xff\xd8\xff\xe0"):
            self.assertEqual(self.lost(Ts().lists((6, 0x101)).sound(0x101, 9, other * 9)), {}, other)

    def test_scrambled_sound_is_told_apart(self):
        ts = Ts().lists((0x0F, 0x101), (6, 0x102)).sound(0x101, 3, scrambled=2).sound(0x102, 3, scrambled=2)
        self.assertEqual((self.lost(ts), self.scrambled), ({}, {0x101: "AAC"}))
        self.lost(ts, {0x101})
        self.assertEqual(self.scrambled, {})

    def test_packet_sizes_and_what_comes_before_them(self):
        for size in av1batch.TS_SIZES:
            data = Ts(size).lists((6, 0x101, KLV)).video().lists((0x0F, 0x101)).sound(0x101).bytes()
            for before in (b"", b"G", b"junk" * 100, data[77:size]):
                self.assertEqual(self.lost(before + data), {0x101: "AAC"}, (size, before[:4]))
            self.assertEqual(self.lost(data[:-100]), {0x101: "AAC"}, size)  # the last packet is cut

    def test_damage_and_reads_that_end_anywhere(self):
        ts = Ts().lists((6, 0x101, KLV)).video().data(0x101)
        first = ts.bytes()
        rest = ts.video().lists((0x0F, 0x101)).video().sound(0x101).video().bytes()[len(first):]
        for hurt in (b"", b"\0" * 1000, b"\x47" * 500, first[:100], rest[50:188]):
            for step in (av1batch.TS_READ, 1000, 187):
                with mock.patch.object(av1batch, "TS_READ", step):
                    self.assertEqual(self.lost(first + hurt + rest), {0x101: "AAC"}, (len(hurt), step))

    def test_lists_over_several_packets(self):
        more = b"\xc0\xf0" + bytes(240)
        tracks = (6, 0x102, more), (6, 0x103, more), (0x0F, 0x101)
        ts = Ts().lists((6, 0x101, KLV)).lists(*tracks)
        self.assertGreater(len(pmt(*tracks)), 2 * 184)
        self.assertEqual(self.lost(ts.sound(0x101)), {0x101: "AAC"})
        # other packets between, a packet of the list twice; one that is missing: then the list before stays in force
        before = Ts().lists((6, 0x101, KLV))
        n = len(before.packets)
        a, b, c = before.table(0x1000, pmt((0x1B, 0x100), *tracks)).packets[n:]
        v, sound = Ts().video(1).packets[0], Ts().sound(0x101).packets
        for parts, found in (((a, v, b, v, c), {0x101: "AAC"}), ((a, b, b, c), {0x101: "AAC"}),
                             ((a, c), {}), ((a, b), {}), ((b, c), {})):
            for step in (av1batch.TS_READ, 400):
                with mock.patch.object(av1batch, "TS_READ", step):
                    self.assertEqual(self.lost(b"".join([*before.packets[:n], *parts, *sound])), found)

    def test_lists_that_do_not_count(self):
        good = pmt((0x1B, 0x100), (0x0F, 0x101))
        broken = good[:-6] + bytes([good[-6] ^ 1]) + good[-5:]
        for label, late in {"CRC": broken, "not yet in force": pmt((0x1B, 0x100), (0x0F, 0x101), current=0),
                            "another table": b"\x42" + good[1:],
                            "another program's PID": pmt((0x0F, 0x101), program=2)}.items():
            ts = Ts().table(0, pat({1: 0x1000, 2: 0x1010})).table(0x1000, pmt((0x1B, 0x100), (6, 0x101, KLV)))
            self.assertEqual(self.lost(ts.table(0x1000, late).data(0x101)), {}, label)
        ts = Ts().lists((6, 0x101, KLV)).table(0x1000, broken + good)  # two sections in one packet
        self.assertEqual(self.lost(ts.sound(0x101)), {0x101: "AAC"})

    def test_several_programs(self):
        ts = Ts().table(0, pat({0: 0x10, 1: 0x1000, 2: 0x1010})).table(0x1000, pmt((0x1B, 0x100), (0x0F, 0x101)))
        ts.table(0x1010, pmt((6, 0x101, KLV), (0x81, 0x202), program=2)).video().data(0x201)
        self.assertEqual(self.lost(ts, {0x101}), {})
        self.assertEqual(self.lost(ts.sound(0x202, 1), {0x101}), {0x202: "AC-3"})
        # a program that is gone says nothing of its PIDs any more, until it is back with the same list
        both, one = pat({1: 0x1000, 2: 0x1010}), pat({1: 0x1000}, version=1)
        ts = Ts().table(0, both).table(0x1010, pmt((0x0F, 0x201), program=2)).table(0, one).data(0x201)
        self.assertEqual(self.lost(ts), {})
        ts.table(0, both).table(0x1010, pmt((0x0F, 0x201), program=2)).sound(0x201)
        self.assertEqual(self.lost(ts), {0x201: "AAC"})
        # a PAT in two sections
        half = [pat({n: 0x1000 + n}, part=n - 1, last=1) for n in (1, 2)]
        ts = Ts().table(0, half[0]).table(0, half[1]).table(0x1002, pmt((0x0F, 0x201), program=2)).sound(0x201)
        self.assertEqual(self.lost(ts), {0x201: "AAC"})

    def test_a_file_that_cannot_be_read_to_its_end(self):
        data = Ts().lists((6, 0x101)).video(50).bytes()
        for bad in (b"", b"no TS at all" * 1000):
            with self.assertRaisesRegex(ValueError, "no TS packets"):
                self.lost(bad)
        path = self.write(self.tmp / "src.ts", data)
        real = open

        def opened(fault):
            f = mock.MagicMock(wraps=real(path, "rb", buffering=0))
            f.__enter__.return_value = f
            f.__exit__.side_effect = lambda *a: f.close()
            f.read.side_effect = [data[:4000], fault]
            return mock.patch.object(av1batch, "open", mock.Mock(return_value=f), create=True)
        for fault, error in ((OSError("the drive went away"), OSError), (b"", ValueError),
                             (KeyboardInterrupt(), KeyboardInterrupt)):
            with opened(fault), self.assertRaises(error):
                av1batch.ts_lost_audio(path, set())


# the ways the source cannot be read to its end: what ts_lost_audio raises
FAULTS = {"the drive": OSError("the drive went away"), "cut short": ValueError("the file ended at byte 5 of 9"),
          "nobody expected": RuntimeError("the drive\n\twent away")}


class Reason(Tmp):
    """late_audio_check: what the report of the encode says, and the source itself where the report cannot tell."""

    def problem(self, lines, info=None, src=None):
        """src: the source, a Ts or what reading it raises (FAULTS); None: it is not to be read."""
        report, log = self.tmp / "ffreport.log", str(self.tmp / "x.log")
        report.write_bytes((ONE_SIZE + lines + SUMMARY).encode())
        av1batch.FRAME_SIZES[log] = av1batch.read_report(report)
        self.addCleanup(av1batch.FRAME_SIZES.pop, log, None)
        self.assertIsNone(av1batch.report_problem(log, 0))
        path = self.tmp / "src.ts"
        path.write_bytes(src.bytes() if isinstance(src, Ts) else b"")
        read = mock.Mock(wraps=av1batch.ts_lost_audio) if isinstance(src, Ts) \
            else mock.Mock(side_effect=src or AssertionError("read the source"))
        with mock.patch.object(av1batch, "ts_lost_audio", read), \
                mock.patch.object(av1batch.subprocess, "run", side_effect=AssertionError("ran ffprobe")), \
                mock.patch.object(av1batch, "say") as said:
            found = av1batch.late_audio_check(log, info or ts_info(), path)
        self.assertEqual(said.call_count, read.call_count)  # what takes a while is told
        self.reads = read.call_count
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
        ts = Ts().lists((0x0F, 0x101)).video().data(0x102)
        for lines in ("", new("subtitle", 1), new("data", 1), new("subtitle", 1) + new("data", 2), text):
            self.assertIsNone(self.problem(lines, src=ts), lines)

    def test_only_a_ts_with_other_tracks_is_read(self):
        """Video and audio only, from the start to the end: nothing can hide audio, and the source is not read again."""
        ts = Ts().lists((0x0F, 0x101)).video()
        for info in (ts_info(), ts_info(("audio", "aac")), ts_info(("audio", "aac"), ("audio", "ac3"))):
            self.assertIsNone(self.problem("", info))
        for other in (("data", "klv"), ("data", None), ("subtitle", "dvb_subtitle"), (None, None)):
            self.assertIsNone(self.problem("", ts_info(("audio", "aac"), other), ts))
            self.assertEqual(self.reads, 1)
            for name in ("mpeg", "matroska,webm", "mov,mp4,m4a,3gp,3g2,mj2"):
                self.assertIsNone(self.problem("", ts_info(("audio", "aac"), other, format_name=name)))
        self.assertIsNone(self.problem(new("data", 1), ts_info(format_name="mpeg")))

    def test_audio_ffmpeg_does_not_tell_of(self):
        """ffmpeg tells of a new stream only when its index is above those told, and never of a PID it has as another
        kind (#100)."""
        ts = Ts().lists().video().lists((0x0F, 0x101), (6, 0x102)).data(0x102)
        self.assertIsNone(self.problem(new("data", 2), src=ts))  # in the track list only (#101)
        at = len(ts.bytes())
        ts.sound(0x101)
        self.assertIn(f"{APPEARS} (PID 0x101, AAC, from byte {at:,}):", self.problem(new("data", 2), src=ts))
        self.assertIsNone(self.problem(new("data", 2), ts_info(("audio", "aac")), ts))  # listed from the start
        ts = Ts().lists((6, 0x101, KLV)).data(0x101).lists((0x0F, 0x101), (3, 0x103)).sound(0x101).sound(0x103)
        for lines, info in (("", ts_info(("data", "klv"))), (new("data", 1), ts_info())):
            self.assertRegex(self.problem(lines, info, ts),
                             r"\(PID 0x101, AAC, from byte [\d,]+; PID 0x103, MPEG audio, from")

    def test_a_source_that_cannot_be_checked_is_no_pass(self):
        scrambled = Ts().lists((6, 0x102), (0x0F, 0x101)).data(0x102).sound(0x101, scrambled=2)
        for label, fault in {**FAULTS, "scrambled": scrambled}.items():
            with self.subTest(label):
                problem = self.problem(new("data", 2), src=fault)
                self.assertTrue(problem and problem.startswith(UNCHECKED), problem)
                self.assertNotIn(APPEARS, problem)
                self.assertNotIn("\n", problem)

    def test_a_probe_with_nothing_in_it_is_no_pass(self):
        """#101: streams that ffprobe says nothing of. Without its PID, listed audio cannot be told from lost audio."""
        ts = Ts().lists((0x0F, 0x101), (6, 0x102)).sound(0x101).data(0x102)
        info = ts_info(("data", "klv"))
        info["streams"][1] = {}
        self.assertIn(APPEARS, self.problem("", info, ts))
        info["streams"][1] = {"codec_type": "audio"}
        problem = self.problem(new("data", 2), info)
        self.assertTrue(problem.startswith(UNCHECKED), problem)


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
        with mock.patch.object(av1batch, "ts_lost_audio", side_effect=fault):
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

    def test_a_source_that_cannot_be_read_again(self):
        """Also an error nobody expected (PR #99 review, 4): it ended the run, with the temp output left and no
        state row."""
        for label, fault in FAULTS.items():
            with self.subTest(label):
                self.unchecked(fault, " ".join(str(fault).split()))
                # the lock of a run that ended in SystemExit stays with its frames (test_file_loss.Tmp)
                fault.__traceback__ = None
                gc.collect()
        self.assertEqual([len(r) for r in state_rows(self.root)], [7] * len(FAULTS))  # one row a run, whatever it says

    def test_ctrl_c_while_the_source_is_read_again(self):
        def probe(path):
            info = fake_probe(path)
            info["format"]["format_name"] = "matroska,webm" if str(path).endswith(av1batch.TMP_SUFFIX) else "mpegts"
            return info
        late = {"probe": probe, "ffmpeg": lambda cmd, log: self.late(cmd, log, new("data", 1))}
        for argv in ((self.root,), ("--try", self.src)):
            with mock.patch.object(av1batch, "ts_lost_audio", side_effect=KeyboardInterrupt):
                self.assertEqual(self.main(*argv, *CONV, **late), 130, self.out)
            self.assertIn("reading the source once more", self.out)
            self.assertIn("Interrupted. Partial output removed", self.out)
            self.left_alone()
            gc.collect()
        self.assertEqual(state_rows(self.root), [])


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

    def part(self, at, secs, *extra, pids=(), rate="2M", tracks=None):
        """One part of secs seconds from at: video, and for each of extra a stream: 'a' audio, 'A' audio that starts
        1 s later, 'd' data, 's' PGS subtitle, 'S' one that starts 1 s later. pids: their PIDs (from 0x101 on).
        tracks: what the track list says there is besides the video (pmt), whatever there is."""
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
        data = bytearray(path.read_bytes())
        for i in range(0, len(data) if tracks is not None else 0, 188):
            if (data[i + 1] & 31, data[i + 2]) == (0x10, 0):  # ffmpeg's track list, on PID 0x1000
                data[i + 4:i + 188] = (b"\0" + pmt((0x1B, 0x100), *tracks)).ljust(184, b"\xff")
        return bytes(data)

    def join(self, name, *parts):
        path = self.root / name
        path.write_bytes(b"".join(parts))
        self.assertGreater(path.stat().st_size, av1batch.MIN_BYTES)
        return path

    def audio(self, path):
        return sum(s.get("codec_type") == "audio" for s in av1batch.probe(path)["streams"])

    def sounds(self, path):
        """The number of packets of the first audio track."""
        r = subprocess.run([av1batch.FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=size", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60)
        return len(r.stdout.split())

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
        late = {
            "late.ts": (first, mid, last),
            "second.ts": (with_audio, self.part(9, 2, "a", "a"), self.part(11, 2, "a")),
            # the stream after the audio speaks first: ffmpeg does not tell of the audio
            "behind-data.ts": (first, self.part(9, 3, "A", "d"), last),
            # the same, after data that came and went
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

    def test_audio_ffmpeg_does_not_tell_of_and_audio_that_is_not_there(self):
        """#100: audio on a PID that was a data track's, or that was in the track list before, without sound. #101:
        audio that is in the track list only."""
        first, last, aac, klv = self.part(0, 9), self.part(13, 2), (0x0F, 0x101), (6, 0x101, KLV)
        with_audio, sound = self.part(0, 9, "a"), self.part(11, 2, "a")
        quiet = self.part(10, 5, rate="7M")
        late = {
            "klv-first.ts": (self.part(0, 9, "d", rate="7M", tracks=[klv]), sound),
            "data-first.ts": (self.part(0, 9, "d", rate="7M"), sound, last),
            "klv-late.ts": (first, self.part(9, 2, "d", tracks=[klv]), sound, last),
            "back.ts": (first, self.part(9, 1, tracks=[aac]), quiet, self.part(15, 2, "d", pids=(0x102,)),
                        self.part(17, 2), self.part(19, 2, "a"), self.part(21, 2)),
        }
        fine = {
            "listed-only.ts": ((first, self.part(9, 2, "d", pids=(0x102,), tracks=[(0x0F, 0x105), (6, 0x102)]), last), 0),
            "listed-only-sound.ts": ((with_audio, self.part(9, 2, "a", "d", tracks=[aac, (0x0F, 0x105), (6, 0x102)]),
                                      self.part(11, 2, "a")), 1),
            "klv.ts": ((self.part(0, 9, "a", "d", tracks=[aac, (6, 0x102, KLV)]), self.part(9, 2, "a")), 1),
        }
        for name, parts in late.items():
            self.assertEqual(self.audio(self.join(name, *parts)), 0, name)
            self.assertNotIn("audio", dict(self.told(name)), name)
        for name, (parts, n) in fine.items():
            self.assertEqual(self.audio(self.join(name, *parts)), n, name)
        before = {name: (self.root / name).read_bytes() for name in late}
        code, out = run_script("--try", self.root / "klv-first.ts", *CONV, "--preset", "12")
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        self.assertRegex(out, re.escape(f"FAIL: {APPEARS} (PID 0x101, AAC, from byte ") + r"[\d,]+\)")
        code, out = run_script("--try", self.root / "listed-only-sound.ts", *CONV, "--preset", "12")
        self.assertEqual(code, 0, out)
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "9")
        state = av1batch.load_state(self.root / ".av1batch" / "state.tsv")
        self.assertEqual(state, {**dict.fromkeys(late, "fail"), **dict.fromkeys(fine, "done")}, out)
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        for name, data in before.items():
            self.assertRegex(out, re.escape(f"{name}: not converted: {APPEARS} (PID 0x101, AAC, from byte "))
            self.assertEqual((self.root / name).read_bytes(), data)
            self.assertFalse((self.root / name).with_suffix(".mkv").exists())
        for name, (_, n) in fine.items():
            made = (self.root / name).with_suffix(".mkv")
            self.assertEqual(self.audio(made), n, name)
            if n:
                self.assertEqual(self.sounds(made), self.sounds(self.tmp / "Videos_orig" / name), name)

    def test_what_the_docs_offer(self):
        """docs/TROUBLESHOOTING.md: a copy made with a longer first look has the sound, and converts with it."""
        self.join("late.ts", self.part(0, 9), self.part(9, 2, "a"), self.part(11, 2))
        copy = self.tmp / "copy.mkv"
        make("-probesize", "50M", "-analyzeduration", "36000M", "-fflags", "+genpts", "-i", self.root / "late.ts",
             "-map", "0:v", "-map", "0:a", "-c", "copy", copy)
        code, out = run_script("--try", copy, *CONV, "--preset", "12")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.audio(self.tmp / av1batch.TRIAL_DIR / "copy.av1.mkv"), 1)

    def test_what_the_docs_offer_for_audio_on_the_pid_of_a_data_track(self):
        """docs/TROUBLESHOOTING.md: a copy with the audio read from the byte the message gives, where a longer first look
        does not help. It is where it was: 9 s in."""
        src = self.join("klv.ts", self.part(0, 9, "d", rate="7M", tracks=[(6, 0x101, KLV)]), self.part(9, 3, "a"))
        code, out = run_script("--try", src, *CONV, "--preset", "12")
        self.assertEqual(code, av1batch.FAILED_EXIT, out)
        at = re.search(r"\(PID 0x101, AAC, from byte ([\d,]+)\)", out).group(1).replace(",", "")
        copy = self.tmp / "copy.mkv"
        make("-copyts", "-fflags", "+genpts", "-i", src, "-f", "mpegts", "-skip_initial_bytes", at, "-i", src, "-map", "0:v",
             "-map", "0:a?", "-map", "1:a", "-c", "copy", "-avoid_negative_ts", "make_zero", copy)
        code, out = run_script("--try", copy, *CONV, "--preset", "12")
        self.assertEqual(code, 0, out)
        made = self.tmp / av1batch.TRIAL_DIR / "copy.av1.mkv"
        r = subprocess.run([av1batch.FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts_time",
                            "-of", "csv=p=0", str(made)], capture_output=True, text=True, timeout=60)
        times = [float(t.strip(",")) for t in r.stdout.split()]
        self.assertAlmostEqual(times[0], 9, delta=0.1)
        self.assertAlmostEqual(len(times), 3 * 44100 / 1024, delta=3)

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
