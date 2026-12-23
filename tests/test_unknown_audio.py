"""#93: a source with an audio track whose codec ffmpeg does not know is skipped before the encode, with the reason.
Only generated clips in new temporary folders."""
import struct, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, Tmp, av1batch, fake_probe, state_rows
from test_public_review import CONV, FFMPEG, NEEDS_REAL, REAL, X264, run_script
from test_release_usability import Run

UNKNOWN = {"index": 1, "codec_type": "audio", "codec_tag_string": "qg[0][0]", "codec_tag": "0x6771"}
MP3 = {"index": 2, "codec_type": "audio", "codec_name": "mp3", "codec_tag_string": "U[0][0][0]", "codec_tag": "0x0055"}
REASON = "skip: ffmpeg does not know the codec of audio track 1 (stream 1, tag 0x6771)"


def with_audio(*audio, **video):
    """A probe whose streams are fake_probe's video and these audio tracks, for a source and its output alike."""
    def probe(path):
        info = fake_probe(path)
        info["streams"][0].update(video)
        info["streams"] += [dict(s) for s in audio]
        return info
    return probe


class Reason(unittest.TestCase):
    def reason(self, *streams):
        return av1batch.unknown_audio_skip({"streams": list(streams)})

    def test_only_audio_without_a_codec_name(self):
        self.assertIn(REASON, self.reason(UNKNOWN))
        self.assertIn(REASON, self.reason({**UNKNOWN, "codec_name": "unknown"}))
        self.assertIsNone(self.reason())
        self.assertIsNone(self.reason(MP3))
        # known by name: no decoder in ffmpeg (ac4), or refused by the MKV muxer (sipr)
        for name in ("ac4", "sipr"):
            self.assertIsNone(self.reason({**UNKNOWN, "codec_name": name}))
        for kind in ("video", "subtitle", "data", "attachment"):
            self.assertIsNone(self.reason({**UNKNOWN, "codec_type": kind}))

    def test_every_unknown_track_is_named(self):
        text = self.reason({"index": 0, "codec_type": "video"}, {**MP3, "index": 1}, {**UNKNOWN, "index": 2},
                           {**UNKNOWN, "index": 3, "codec_tag": "0x0000", "codec_tag_string": "[0][0][0][0]"},
                           {**UNKNOWN, "index": 4, "codec_tag": "0x3161686d", "codec_tag_string": "mha1"})
        self.assertIn("audio track 2 (stream 2, tag 0x6771), audio track 3 (stream 3, no tag), "
                      "audio track 4 (stream 4, tag 0x3161686d mha1)", text)


class Skip(Run):
    def setUp(self):
        super().setUp()
        self.src = self.write(self.root / "clip.avi", SRC_BYTES)
        self.no_encode = mock.Mock(side_effect=AssertionError("encoded"))

    def skipped(self, *args, probe=with_audio(UNKNOWN)):
        self.assertIn(self.main(*args, probe=probe, ffmpeg=self.no_encode), (None, 0), self.out)
        self.assertIn(REASON, self.out)
        self.assertNotIn("retrying", self.out)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.no_encode.assert_not_called()

    def test_folder_run_skips_with_no_row_and_converts_once_the_codec_is_known(self):
        for _ in range(2):  # said again by every run
            self.skipped(self.root, *CONV)
            self.assertEqual(state_rows(self.root), [])
            summary = self.out.partition("Information changes")[2]
            for text in (summary, self.log().rpartition("Information changes")[2]):
                self.assertIn("clip.avi: " + REASON, text)
                self.assertIn("Result: 0 converted, 1 skipped, 0 failed (1 with an audio codec unknown to ffmpeg left "
                              "as it is); exit code 0", text)
        self.assertIsNone(self.main(self.root, *CONV, probe=with_audio({**UNKNOWN, "codec_name": "vorbis"})), self.out)
        self.assertEqual(av1batch.load_state(self.root / ".av1batch" / "state.tsv"), {"clip.avi": "done"})

    def test_before_the_size_estimate_which_would_record_the_file(self):
        with mock.patch.object(av1batch, "estimate_ratio", side_effect=AssertionError("estimated")):
            self.skipped(self.root, "--encoder", "svt", "--min-free-gb", "0")
        self.assertEqual(state_rows(self.root), [])

    def test_dry_run_and_try(self):
        self.skipped(self.root, *CONV, "--dry-run")
        self.assertFalse((self.root / ".av1batch").exists())
        for extra in ((), ("--dry-run",)):
            self.skipped("--try", self.src, *CONV, *extra)
        self.assertEqual([p.name for p in self.root.iterdir()], ["clip.avi"])

    def test_failed_in_an_earlier_version(self):
        state = self.root / ".av1batch" / "state.tsv"
        state.parent.mkdir()
        av1batch.append_state(state, "clip.avi", "fail", len(SRC_BYTES), 0, 1, "rc=1")
        rows = state_rows(self.root)
        self.skipped(self.root, *CONV, "--retry-failed")
        self.assertEqual(state_rows(self.root), rows)

    def test_a_known_track_beside_it_does_not_change_the_skip(self):
        self.skipped(self.root, *CONV, probe=with_audio(UNKNOWN, MP3))

    def test_the_other_reasons_come_first(self):
        for codec, text in (("hevc", "excluded by --skip-codec"), ("av1", "already AV1")):  # av1 is recorded: last
            self.main(self.root, *CONV, probe=with_audio(UNKNOWN, codec_name=codec), ffmpeg=self.no_encode)
            self.assertIn(text, self.out)
            self.assertNotIn("does not know", self.out)

    def test_known_audio_and_no_audio_convert(self):
        for name, audio in (("clip.avi", (MP3,)), ("silent.avi", ())):
            self.write(self.root / name, SRC_BYTES)
            self.assertIsNone(self.main(self.root, *CONV, probe=with_audio(*audio)), self.out)
            self.assertEqual(av1batch.load_state(self.root / ".av1batch" / "state.tsv")[name], "done")


def ffmpeg(*args):
    """Run ffmpeg to its end within a minute (a hang is an error, not a wait)."""
    return subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-y", *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)


def make(*args):
    r = ffmpeg(*args)
    assert r.returncode == 0, r.stderr


def retag(src, dst, which, tag=0x6771):
    """src with the format tag (strf's wFormatTag) of its audio track number which (from 0) set to tag."""
    data = bytearray(src.read_bytes())
    at, found = data.find(b"strh"), []
    while at >= 0:
        size = struct.unpack_from("<I", data, at + 4)[0]
        if data[at + 8:at + 12] == b"auds":
            assert data[at + 8 + size:at + 12 + size] == b"strf"
            found.append(at + 16 + size)
        at = data.find(b"strh", at + 4)
    struct.pack_into("<H", data, found[which], tag)
    dst.write_bytes(data)


@unittest.skipUnless(REAL, NEEDS_REAL)
class RealFiles(Tmp):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Videos"
        self.root.mkdir()

    def clip(self, path, tracks=1, *codec):
        """A clip above MIN_BYTES with this many PCM audio tracks."""
        tones = [a for n in range(tracks) for a in ("-f", "lavfi", "-i", f"sine=f={440 * (n + 1)}:d=2")]
        maps = [a for n in range(tracks + 1) for a in ("-map", n)]
        make("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2", *tones, *maps, *X264, "-qp", "0",
             *(codec or ("-c:a", "pcm_s16le")), path)
        self.assertGreater(path.stat().st_size, av1batch.MIN_BYTES)
        return path

    def refused(self, *args):
        r = ffmpeg(*args)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Could not write header", r.stderr)

    def run_folder(self, *extra):
        code, out = run_script(self.root, *CONV, "--preset", "12", "--max-ratio", "2", *extra)
        self.assertEqual(code, 0, out)
        return out

    def test_unknown_skipped_and_known_converted_in_one_folder(self):
        plain = self.clip(self.tmp / "plain.avi")
        two = self.clip(self.tmp / "two.avi", 2)
        retag(plain, self.root / "unknown.avi", 0)
        retag(two, self.root / "second.avi", 1)
        retag(two, self.root / "first.avi", 0)
        (self.root / "known.avi").write_bytes(plain.read_bytes())
        (self.root / "both.avi").write_bytes(two.read_bytes())
        self.clip(self.root / "silent.avi", 0)
        skipped = {"unknown.avi": 1, "first.avi": 1, "second.avi": 2}
        before = {name: (self.root / name).read_bytes() for name in skipped}
        dry = self.run_folder("--dry-run")
        self.assertEqual(dry.count("skip: ffmpeg does not know"), 3, dry)
        out = self.run_folder()
        for name, n in skipped.items():
            self.assertIn(f"{name}: skip: ffmpeg does not know the codec of audio track {n} (stream {n}, tag 0x6771)",
                          out)
            self.assertEqual((self.root / name).read_bytes(), before[name])
            self.assertFalse(list((self.root / ".av1batch" / "logs").glob(name + "*")), "encoded")
        self.assertIn("Result: 3 converted, 3 skipped, 0 failed (3 with an audio codec unknown to ffmpeg", out)
        self.assertEqual(av1batch.load_state(self.root / ".av1batch" / "state.tsv"),
                         {"known.avi": "done", "both.avi": "done", "silent.avi": "done"})
        for name, n in (("known", 1), ("both", 2), ("silent", 0)):
            streams = av1batch.probe(self.root / (name + ".mkv"))["streams"]
            self.assertEqual([s["codec_name"] for s in streams if s["codec_type"] == "audio"], ["pcm_s16le"] * n)

    def test_mkv_refuses_to_copy_such_audio(self):
        """What the skip rests on: no MKV header is written, whichever track is the unknown one. The video is copied:
        the refusal does not depend on an encoder, and some ffmpeg builds hang after it when one is running."""
        two = self.clip(self.tmp / "two.avi", 2)
        for which in (0, 1):
            path = self.tmp / f"mixed{which}.avi"
            retag(two, path, which)
            self.refused("-i", path, "-map", "0:v", "-map", "0:a", "-c", "copy", self.tmp / "out.mkv")

    def test_another_container(self):
        known = self.clip(self.tmp / "known.mkv", 1, "-c:a", "aac")
        data = known.read_bytes()
        self.assertIn(b"A_AAC", data)
        path = self.tmp / "unknown.mkv"
        path.write_bytes(data.replace(b"A_AAC", b"A_XYZ"))
        for src, expected in ((known, False), (path, True)):
            code, out = run_script("--try", src, *CONV, "--preset", "12")
            self.assertEqual(code, 0, out)
            self.assertEqual("audio track 1 (stream 1, no tag)" in out, expected, out)
            self.assertEqual((self.tmp / av1batch.TRIAL_DIR / (src.stem + ".av1.mkv")).exists(), not expected)

    def test_what_the_docs_offer(self):
        """docs/TROUBLESHOOTING.md: a copy with the audio replaced, or without the unknown track, converts."""
        plain, path = self.clip(self.tmp / "plain.avi"), self.tmp / "unknown.avi"
        retag(plain, path, 0)
        make("-f", "lavfi", "-i", "sine=d=2", self.tmp / "sound.wav")
        make("-fflags", "+genpts", "-i", path, "-i", self.tmp / "sound.wav", "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", "-c:a", "aac", self.tmp / "replaced.mkv")
        make("-fflags", "+genpts", "-i", path, "-map", "0", "-map", "-0:1", "-c", "copy", self.tmp / "without.mkv")
        # two unknown tracks: each one is left out by its own -map
        retag(self.clip(self.tmp / "two.avi", 2), self.tmp / "one-left.avi", 0)
        retag(self.tmp / "one-left.avi", self.tmp / "unknown2.avi", 1)
        two = ("-fflags", "+genpts", "-i", self.tmp / "unknown2.avi", "-map", "0", "-map", "-0:1")
        self.refused(*two, "-c", "copy", self.tmp / "refused.mkv")
        make(*two, "-map", "-0:2", "-c", "copy", self.tmp / "without2.mkv")
        for name, n in (("replaced", 1), ("without", 0), ("without2", 0)):
            code, out = run_script("--try", self.tmp / (name + ".mkv"), *CONV, "--preset", "12")
            self.assertEqual(code, 0, out)
            streams = av1batch.probe(self.tmp / av1batch.TRIAL_DIR / (name + ".av1.mkv"))["streams"]
            self.assertEqual(sum(s["codec_type"] == "audio" for s in streams), n)
