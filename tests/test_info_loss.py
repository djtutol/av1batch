"""#73. Only generated clips in new temporary folders. No HDR-capable display or GPU needed."""
import json, re, struct, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, Tmp, av1batch, fake_probe, state_rows
from test_public_review import CONV, FFMPEG, FFPROBE, NEEDS_REAL, REAL, has_encoders, make, run_script
from test_release_usability import Run, status


class Notices(Run):
    def setUp(self):
        super().setUp()
        self.src = self.write(self.root / "clip.mp4", SRC_BYTES)

    def test_already_av1_precedes_hdr_and_stays_out_of_the_queue(self):
        info = fake_probe(self.src)
        info["streams"][0].update(codec_name="av1", side_data_list=[{"side_data_type": "HDR10+"}])
        for args in (("--try", self.src), (self.root, *CONV)):
            self.main(*args, probe=lambda path: info)
            self.assertIn("already AV1", self.out)
            self.assertNotIn("dynamic metadata", self.out)
        self.assertEqual(av1batch.load_state(self.root / ".av1batch" / "state.tsv"), {"clip.mp4": "skip_av1"})
        self.main(self.root, *CONV, probe=lambda path: self.fail("probed again"))
        self.assertIn("0 files to process", self.out)

    def test_skip_codec_and_av1_need_no_frame_probe(self):
        def headers(path):
            reply = subprocess.CompletedProcess([], 0, json.dumps(info))
            with mock.patch.object(subprocess, "run", return_value=reply):
                return real_probe(path)

        real_probe = av1batch.probe
        for codec in ("hevc", "av1"):
            info = fake_probe(self.src)
            info["streams"][0]["codec_name"] = codec
            info.pop("frames", None)
            with mock.patch.object(av1batch, "probe_frames", side_effect=AssertionError("unnecessary decode")):
                for extra in (("--dry-run",), ()):
                    self.assertIsNone(self.main(self.root, *CONV, *extra, probe=headers))
                    self.assertNotIn("could not check frames", self.out)

    def test_frame_timeout_is_inconclusive(self):
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("ffprobe", 60)) as run:
            self.assertIsNone(av1batch.probe_frames(self.src, 0))
        self.assertEqual(run.call_count, 1)

    def test_empty_sample_retries_once_with_more_packets(self):
        replies = [subprocess.CompletedProcess([], 0, reply) for reply in
                   ('{"frames":[]}', '{"frames":[{"interlaced_frame":1}]}')]
        with mock.patch.object(subprocess, "run", side_effect=replies) as run:
            self.assertEqual(av1batch.probe_frames(self.src, 1), [{"interlaced_frame": 1}])
        cmds = [call.args[0] for call in run.call_args_list]
        self.assertEqual([cmd[cmd.index("-read_intervals") + 1] for cmd in cmds], ["%+#16", "%+#300"])

    def test_cover_before_video_and_frame_only_interlacing(self):
        info = fake_probe(self.src)
        info.pop("frames", None)
        info["streams"][0]["index"] = 1
        info["streams"].insert(0, {"index": 0, "codec_type": "video", "disposition": {"attached_pic": 1}})
        real = av1batch.probe_frames
        def frames(*args, **kwargs):
            reply = subprocess.CompletedProcess([], 0, '{"frames":[{"interlaced_frame":1}]}')
            with mock.patch.object(subprocess, "run", return_value=reply) as run:
                result = real(*args, **kwargs)
                cmd = run.call_args.args[0]
                self.assertEqual(cmd[cmd.index("-select_streams") + 1], "1")
                return result
        with mock.patch.object(av1batch, "probe_frames", frames):
            self.main("--try", self.src, "--dry-run", probe=lambda path: info)
        self.assertIn("interlaced video", self.out)

    def test_missing_rgb_matrix_tag_fails_verification(self):
        def probe(path):
            info = fake_probe(path)
            if path == self.src:
                info["streams"][0]["pix_fmt"] = "rgb24"
            return info
        self.assertEqual(self.main(self.root, *CONV, probe=probe), av1batch.FAILED_EXIT)
        self.assertIn("no BT.709 matrix tag", self.out)
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)

    def test_dynamic_hdr_is_independent_of_codec_and_retryable(self):
        def probe(path):
            info = fake_probe(path)
            if path == self.src:
                info["streams"][0]["side_data_list"] = [{"side_data_type": "DOVI configuration record"}]
                info["frames"] = [{"side_data_list": [{"side_data_type": "HDR Dynamic Metadata SMPTE2094-40"}]}]
            return info

        for extra in (("--dry-run",), (), ("--skip-codec", "none")):
            self.assertIsNone(self.main(self.root, *CONV, *extra, probe=probe))
            self.assertIn("skip: Dolby Vision", self.out)
            self.assertIn("HDR10+", self.out)
            self.assertEqual(self.src.read_bytes(), SRC_BYTES)
            self.assertEqual(state_rows(self.root), [])
        self.assertIn("clip.mp4", self.out.partition("Information changes")[2])
        self.assertIn("--allow-hdr-loss", self.log())
        self.assertIsNone(self.main(self.root, *CONV, "--allow-hdr-loss", probe=probe))
        self.assertIn("dynamic metadata will be lost", self.out)
        self.assertEqual((self.tmp / "Videos_orig" / self.src.name).read_bytes(), SRC_BYTES)

    def test_notices_before_encode_and_in_summary_and_log(self):
        def probe(path):
            info = fake_probe(path)
            info["frames"] = [{}]
            vs = info["streams"][0]
            if path == self.src:
                vs.update(pix_fmt="yuva444p12le", field_order="tt", closed_captions=1, width=641,
                          side_data_list=[{"side_data_type": "Mastering display metadata", "red_x": "17/25"},
                                          {"side_data_type": "Content light level metadata", "max_content": 500}])
                info["streams"].append({"codec_type": "data"})
            else:
                vs.update(pix_fmt="yuv420p10le")
            return info

        self.main(self.root, *CONV, "--dry-run", probe=probe)
        dry = self.out
        self.assertFalse((self.root / ".av1batch").exists())
        self.assertIsNone(self.main(self.root, *CONV, probe=probe), self.out)
        before, _, summary = self.out.partition("Information changes")
        for text in (dry, before.split("svt preset")[0], summary, self.log()):
            for warning in ("clip.mp4", "alpha", "interlaced", "closed captions", "data track", "12-bit",
                            "odd size", "HDR10 mastering", "MaxCLL"):
                self.assertIn(warning, text)
        for warning in ("641x360 -> 640x360", "HDR10 mastering metadata missing", "MaxCLL/MaxFALL missing"):
            self.assertIn(warning, summary)
            self.assertIn(warning, self.log())
            self.assertNotIn(warning, dry)
        self.assertIn("Result: 1 converted", summary)
        self.assertNotIn("may be lost)", summary)
        self.assertNotIn("may change", summary)
        self.assertEqual((self.tmp / "Videos_orig" / self.src.name).read_bytes(), SRC_BYTES)
        self.assertEqual(av1batch.load_state(self.root / ".av1batch" / "state.tsv"), {"clip.mp4": "done"})

    def test_partial_hdr_loss(self):
        def probe(path):
            info = fake_probe(path)
            side = [{"side_data_type": "Content light level metadata", "max_average": 100}]
            if path == self.src:
                side[0]["max_content"] = 500
                info["frames"] = [{"side_data_list": side}]
            else:
                info["streams"][0]["side_data_list"] = side
                info["frames"] = [{}]
            return info

        self.assertIsNone(self.main(self.root, *CONV, probe=probe))
        self.assertIn("MaxCLL/MaxFALL missing", self.out)

    def test_hdr_and_odd_size_results_replace_estimates(self):
        def probe(path):
            info = fake_probe(path)
            info["frames"] = [{}]
            vs = info["streams"][0]
            vs.update(width=641, side_data_list=[{"side_data_type": "Content light level metadata",
                                                "max_content": 600, "max_average": 0 if path == self.src else None}])
            return info
        self.assertIsNone(self.main(self.root, *CONV, probe=probe))
        summary = self.out.partition("Information changes")[2]
        self.assertIn("MaxCLL/MaxFALL present in output", summary)
        self.assertIn("odd size 641x360 unchanged", summary)
        self.assertNotIn("may ", summary)

    def test_zero_light_levels_are_unknown_and_output_must_have_real_values(self):
        def levels(max_cll, max_fall):
            return {"side_data_list": [{"side_data_type": "Content light level metadata",
                                        "max_content": max_cll, "max_average": max_fall}]}
        self.assertFalse(av1batch.static_hdr({}, levels(0, 0)))
        notes = av1batch.output_changes({}, levels(500, 0), {"frames": [{}]}, levels(0, 0))
        self.assertIn("missing in output", " ".join(notes))

    def test_unchecked_output_is_not_reported_as_missing(self):
        def probe(path):
            info = fake_probe(path)
            if path == self.src:
                info["streams"][0].update(width=641, side_data_list=[{"side_data_type": "Mastering display metadata"}])
            else:
                info["streams"][0].pop("width")
                info["frames"] = None
            return info
        self.assertIsNone(self.main(self.root, *CONV, probe=probe))
        summary = self.out.partition("Information changes")[2]
        self.assertIn("could not check HDR10 mastering metadata", summary)
        self.assertIn("could not check output size", summary)
        self.assertNotIn("missing", summary)
        self.assertNotIn("may ", summary)

    def test_only_chapter_text_is_exempt_from_data_track_warning(self):
        info = fake_probe(self.src)
        vs = info["streams"][0]
        info["streams"].append({"codec_type": "data", "codec_name": "bin_data", "codec_tag_string": "text"})
        self.assertIn("data tracks", " ".join(av1batch.source_changes(info, vs, "")))
        info["chapters"] = [{"id": 0}]
        self.assertNotIn("data tracks", " ".join(av1batch.source_changes(info, vs, "")))
        info["streams"].append({"codec_type": "data", "codec_name": "bin_data", "codec_tag_string": "gpmd"})
        self.assertIn("data tracks", " ".join(av1batch.source_changes(info, vs, "")))

    def test_unreadable_frames(self):
        for reply in ("{}", "{", '{"frames": []}'):
            with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, reply)):
                self.assertIsNone(av1batch.probe_frames(self.src, 0))
                if reply == '{"frames": []}':
                    self.assertEqual(subprocess.run.call_count, 2)

        def unchecked(path):
            info = fake_probe(path)
            info["frames"] = None
            return info
        self.main("--try", self.src, "--dry-run", probe=unchecked)
        self.assertIn("could not check", self.out)

    def test_rgb_sample_and_nvenc_use_software_matrix_even_for_gpu_codecs(self):
        info = fake_probe(self.src)
        vs = info["streams"][0]
        vs.update(pix_fmt="gbrp10le")
        args = mock.Mock(encoder="nvenc", no_hwdec=False)
        for at in (None, 10):
            cmd = av1batch.build_cmd(args, self.src, self.tmp / "out.mkv", info, vs, sample_at=at)
            self.assertNotIn("-hwaccel", cmd)
            self.assertIn("out_color_matrix=bt709", cmd[cmd.index("-vf") + 1])
            self.assertIn("p010le", cmd[cmd.index("-vf") + 1])
            self.assertEqual(cmd[cmd.index("-colorspace") + 1], "bt709")


def insert_sei(source, target, payload, hevc, repeat=False):
    """A registered ITU-T T.35 SEI before the first slice, or each HEVC picture, in an Annex B stream."""
    data = source.read_bytes()
    starts = (m.start() for m in re.finditer(b"\0\0\1", data)
              if (data[m.end()] >> 1 < 32 and data[m.end() + 2] & 128 if hevc else data[m.end()] & 31 == 5))
    sei = bytearray(b"\0\0\1" + (b"\x4e\1" if hevc else b"\6"))
    for b in bytes([4, len(payload)]) + payload + b"\x80":
        if sei.endswith(b"\0\0") and b < 4:
            sei.append(3)
        sei.append(b)
    cuts = [0, *(list(starts) if repeat else [next(starts)]), len(data)]
    target.write_bytes(sei.join(data[a:b] for a, b in zip(cuts, cuts[1:])))


@unittest.skipUnless(REAL, NEEDS_REAL)
class RealNotices(Tmp):
    def clip(self, name, source, *args):
        path = self.tmp / name
        make("-f", "lavfi", "-i", source, *args, "-threads", "4", path)
        return path

    def trial(self, path, *args):
        code, text = run_script("--try", path, *CONV, "--preset", "10", *args)
        self.assertEqual(code, 0, text)
        return text

    def output(self, path):
        return self.tmp / av1batch.TRIAL_DIR / (path.stem + ".av1.mkv")

    def hevc(self, name, params=""):
        if not has_encoders("libx265"):
            self.skipTest("needs libx265")
        return self.clip(name, "testsrc2=s=160x120:d=0.5,format=yuv420p10le", "-c:v", "libx265", "-preset",
                         "ultrafast", "-x265-params", "pools=2:bframes=0:log-level=error" + params)

    def test_hdr10_compare_actual_side_data(self):
        path = self.hevc("hdr.mkv", ":master-display=G(13250,34500)B(7500,3000)R(34000,16000)"
                         "WP(15635,16450)L(10000000,1):max-cll=1000,400")
        text = self.trial(path)
        # 6.1.1 loses both, newer builds can carry both. Check the result independently of the version.
        side = subprocess.check_output([FFPROBE, "-v", "error", "-show_streams", "-show_frames", str(self.output(path))])
        for field, label in ((b"Mastering display metadata", "HDR10 mastering metadata"),
                             (b"Content light level metadata", "MaxCLL/MaxFALL")):
            self.assertIn(label, text)
            self.assertEqual(label + " missing" in text, field not in side, text)
            self.assertIn(label + (" present in output" if field in side else " missing"), text)
        self.assertNotIn("may be lost", text.partition("output:   ")[2])

    def test_dovi_configuration_even_with_no_codec_exclusion(self):
        path = self.hevc("vision.mp4")
        # Append a synthetic configuration record to the HEVC sample entry. moov follows mdat.
        data = bytearray(path.read_bytes())
        i = 0
        for box in (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"stsd", b"hev1"):
            i = data.index(box, i + 4)
            size = struct.unpack_from(">I", data, i - 4)[0]
            struct.pack_into(">I", data, i - 4, size + 32)
        end = i + size - 4
        data[end:end] = struct.pack(">I", 32) + b"dvcC" + bytes([1, 0, 16, 53, 16]) + bytes(19)
        path.write_bytes(data)
        self.assertIn("skip: Dolby Vision", self.trial(path, "--skip-codec", "none"))
        self.assertFalse(self.output(path).parent.exists())
        self.assertEqual(path.read_bytes(), data)

    def test_hdr10_plus_and_opt_in(self):
        src = self.hevc("original.hevc")
        path = self.tmp / "plus.hevc"
        insert_sei(src, path, bytes.fromhex("b5 003c 0001 04 01 40") + bytes(60), True)
        self.assertIn("skip: HDR10+", self.trial(path, "--dry-run"))
        self.assertIn("skip: HDR10+", self.trial(path))
        self.assertFalse(self.output(path).parent.exists())
        mp4 = self.tmp / "plus.mp4"
        make("-i", path, "-c", "copy", mp4)
        text = self.trial(mp4, "--allow-hdr-loss")
        self.assertIn("HDR10+ dynamic metadata will be lost", text)
        self.assertTrue(self.output(mp4).is_file())
        self.assertIn("HDR10+", self.output(mp4).with_suffix(".mkv.log").read_text(encoding="utf-8"))

    def test_hdr10_plus_ts_starting_between_keyframes(self):
        if not has_encoders("libx265"):
            self.skipTest("needs libx265")
        src = self.clip("gop.hevc", "testsrc2=s=320x240:r=24:d=4,format=yuv420p10le", "-c:v", "libx265",
                        "-preset", "ultrafast", "-x265-params",
                        "pools=2:bframes=0:keyint=48:min-keyint=48:scenecut=0:repeat-headers=1:log-level=error")
        raw, whole = self.tmp / "plus.hevc", self.tmp / "whole.ts"
        insert_sei(src, raw, bytes.fromhex("b5 003c 0001 04 01 40") + bytes(60), True, repeat=True)
        make("-i", raw, "-c", "copy", "-streamid", "0:256", whole)
        data = whole.read_bytes()
        # Start at the 12th video PES packet. The next keyframe is beyond the initial 16-packet sample.
        offsets = [i for i in range(0, len(data), 188) if data[i+1] & 0x5f == 0x41 and data[i+2] == 0]
        path = self.tmp / "mid.ts"
        path.write_bytes(data[offsets[11]:])
        head = subprocess.run([FFPROBE, "-v", "error", "-threads", "4", "-read_intervals", "%+#16",
                               "-select_streams", "0", "-show_entries", "frame=pts:frame_side_data", "-of", "json", str(path)],
                              capture_output=True, check=True)
        # 6.1 can already decode these P frames. Newer decoders wait for the next keyframe.
        if json.loads(head.stdout).get("frames"):
            self.assertIn(b"HDR10+", head.stdout)
        self.assertIn("skip: HDR10+", self.trial(path, "--dry-run"))
        self.assertIn("skip: HDR10+", self.trial(path))
        self.assertFalse(self.output(path).parent.exists())

    def test_chapters_are_copied_but_a_separate_timecode_track_is_not(self):
        chapters = self.tmp / "chapters.txt"
        chapters.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=500\ntitle=A\n"
                            "[CHAPTER]\nTIMEBASE=1/1000\nSTART=500\nEND=1000\ntitle=B\n", encoding="ascii")
        for name, extra in (("plain.mp4", ()), ("time.mp4", ("-timecode", "01:00:00:00"))):
            path = self.clip(name, "testsrc2=s=320x240:d=1", "-i", chapters, "-map_chapters", "1",
                             "-c:v", "libx264", *extra)
            info = av1batch.probe(path)
            self.assertTrue(any(s.get("codec_tag_string") == "text" for s in info["streams"]))
            for args in (("--dry-run",), ()):
                text = self.trial(path, *args)
                self.assertEqual("data tracks" in text, bool(extra), text)
            copied = av1batch.probe(self.output(path))["chapters"]
            self.assertEqual([c["tags"]["title"] for c in copied], ["A", "B"])

    def test_copy_keeps_audio_and_subtitle_defaults_unset(self):
        def flags(path):
            return [(s["codec_type"], {k for k, v in s["disposition"].items() if v})
                    for s in av1batch.probe(path)["streams"] if s["codec_type"] in ("audio", "subtitle")]

        sub = self.write(self.tmp / "line.srt", b"1\n00:00:00,000 --> 00:00:00,800\nLine\n\n")
        for second in ("0", "default"):
            with self.subTest(second=second):
                path = self.clip(f"tracks-{second}.mkv", "testsrc2=s=160x96:r=12:d=1",
                                 "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1", "-i", sub,
                                 "-map", "0:v", "-map", "1:a", "-map", "1:a", "-map", "2:s", "-map", "2:s",
                                 "-c:v", "libx264", "-c:a", "aac", "-c:s", "srt",
                                 "-disposition:a:0", "comment", "-disposition:a:1", second,
                                 "-disposition:s:0", "forced", "-disposition:s:1", "0")
                before = flags(path)
                self.assertEqual([i for i, (_, f) in enumerate(before) if "default" in f],
                                 [] if second == "0" else [1])
                self.trial(path)
                self.assertEqual(flags(self.output(path)), before)

    def test_copy_keeps_defaults_unset_with_one_kind_of_track(self):
        """One -disposition option stops ffmpeg from marking any track, so with audio and subtitles together either hides
        that the other is missing. Here each kind is alone."""
        def flags(path):
            return [(s["codec_type"], s["disposition"]["default"]) for s in av1batch.probe(path)["streams"]
                    if s["codec_type"] in ("audio", "subtitle")]

        sub = self.write(self.tmp / "line.srt", b"1\n00:00:00,000 --> 00:00:00,800\nLine\n\n")
        for kind, source in (("audio", ("-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1")), ("subtitle", ("-i", sub))):
            with self.subTest(kind=kind):
                path = self.clip(f"only-{kind}.mkv", "testsrc2=s=160x96:r=12:d=1", *source,
                                 "-map", "0:v", "-map", "1", "-map", "1", "-c:v", "libx264", "-c:a", "aac", "-c:s", "srt",
                                 f"-disposition:{kind[0]}", "0")
                self.assertEqual(flags(path), [(kind, 0)] * 2)
                self.trial(path)
                self.assertEqual(flags(self.output(path)), [(kind, 0)] * 2)

    def test_captions_in_video_frames(self):
        src = self.clip("video.h264", "testsrc2=s=320x240:d=0.5", "-c:v", "libx264")
        path = self.tmp / "cc.h264"
        insert_sei(src, path, bytes.fromhex("b5 0031 47413934 03 41 ff fc 94 20 ff"), False)
        self.assertIn("closed captions", self.trial(path, "--dry-run"))

    def test_interlaced_and_timecode(self):
        path = self.clip("fields.mov", "testsrc2=s=320x240:d=0.5", "-c:v", "libx264", "-flags", "+ilme+ildct",
                         "-x264-params", "tff=1", "-timecode", "01:00:00:00")
        text = self.trial(path)
        self.assertIn("interlaced", text)
        self.assertIn("data track", text)

    def test_webm_alpha_mode(self):
        if not has_encoders("libvpx"):
            self.skipTest("needs libvpx")
        path = self.clip("alpha.webm", "color=red@0.5:s=160x120:d=0.5,format=yuva420p", "-c:v", "libvpx",
                         "-auto-alt-ref", "0")
        self.assertIn("alpha channel", self.trial(path))

    def test_folder_dry_run_backup_log_and_panel(self):
        root = self.tmp / "batch"
        root.mkdir()
        path = self.clip("batch/title.mov", "testsrc2=s=640x360:d=1,format=argb", "-c:v", "qtrle")
        original = path.read_bytes()
        self.assertGreater(len(original), av1batch.MIN_BYTES)
        args = (root, *CONV, "--preset", "10")
        code, dry = run_script(*args, "--dry-run")
        self.assertEqual(code, 0, dry)
        self.assertIn("alpha channel", dry)
        self.assertFalse((root / ".av1batch").exists())
        code, text = run_script(*args)
        self.assertEqual(code, 0, text)
        self.assertEqual((self.tmp / "batch_orig" / path.name).read_bytes(), original)
        log = (root / ".av1batch" / "av1batch.log").read_text(encoding="utf-8")
        for report in (text, log):
            self.assertIn("alpha channel", report.partition("Information changes")[2])
            self.assertIn("title.mov", report.partition("Information changes")[2])
        self.assertEqual(status(root)["last_done"]["rel"], path.name)

    def test_odd_argb_and_deep_video(self):
        path = self.clip("odd.mov", "testsrc=s=161x121:d=0.5", "-pix_fmt", "argb", "-c:v", "qtrle")
        text = self.trial(path, "--dry-run")
        self.assertIn("odd size 161x121", text)
        self.assertIn("alpha channel", text)
        for depth in (12, 16):
            with self.subTest(depth=depth):
                path = self.clip(f"deep{depth}.mkv", f"testsrc2=s=160x120:d=0.5,format=yuv420p{depth}le", "-c:v", "ffv1")
                self.assertIn(f"{depth}-bit", self.trial(path))
                self.assertEqual(av1batch.main_video(av1batch.probe(self.output(path)))["pix_fmt"], "yuv420p10le")

    def test_hd_rgb_pixels_and_tag(self):
        # Pure red in limited range YUV is (63,102,240) with 709, (81,90,240) with 601.
        path = self.clip("red.mov", "color=red:s=1280x720:r=2:d=1,format=rgb24", "-c:v", "qtrle")
        self.trial(path)
        out = self.output(path)
        frame = subprocess.check_output([FFMPEG, "-v", "error", "-threads", "4", "-i", str(out), "-frames:v", "1",
                                         "-pix_fmt", "yuv420p", "-threads", "4", "-f", "rawvideo", "-"])
        area = 1280 * 720
        pixels = [frame[i] for i in (0, area, area + area // 4)]
        for actual, expected in zip(pixels, [63, 102, 240]):
            self.assertAlmostEqual(actual, expected, delta=3, msg=pixels)
        self.assertEqual(av1batch.main_video(av1batch.probe(out))["color_space"], "bt709")
