"""#72: interrupted backup copies. Only synthetic bytes, including the stand-in AV1 output."""
import hashlib
import itertools
import os
from pathlib import Path
from unittest import mock

from test_overlap import InProcess, av1batch, ledger, moving, no_fast_path

ORIGINAL = b"source bytes" * 120
OUTPUT = b"encoded AV1"
SHORT = ORIGINAL[:41]


class CopyRecovery(InProcess):
    def left(self, base, suffix, source, backup, drift):
        root = self.tmp / str(base) / "root"
        src = self.write(root / ("clip" + suffix), ORIGINAL)
        dst = root.parent / "bk" / src.name
        work = root / ".av1batch"
        work.mkdir()
        state = av1batch.file_state(src)
        m = dict(root=str(root), rel=src.name, key=av1batch.lock_key(root), state=state,
                 src=str(src), dst=str(dst), final=str(src.with_suffix(".mkv")),
                 sha256=hashlib.sha256(ORIGINAL).hexdigest(), out_md5=hashlib.md5(OUTPUT).hexdigest())
        if source is None:
            src.unlink()
        elif source != ORIGINAL:
            src.write_bytes(source)
        if backup is not None:
            self.write(dst, backup)
        for p in (src, dst):
            if p.exists():
                os.utime(p, ns=(state[3], state[3] + drift))
        av1batch.moving_write(work, m)
        return src, dst, work, m

    def test_recovery_matrix(self):
        cases = itertools.product((".mkv", ".mp4"), (ORIGINAL, None, OUTPUT),
                                  (None, ORIGINAL, SHORT, b"x" * len(ORIGINAL)), (0, 1500000000))
        for n, (suffix, source, backup, drift) in enumerate(cases):
            with self.subTest(case=n, suffix=suffix, drift=drift):
                src, dst, work, m = self.left(n, suffix, source, backup, drift)
                where = av1batch.settle_move(av1batch.Originals(work), work, m)
                if source == ORIGINAL and backup is None:
                    self.assertEqual(where, "src")
                elif source != ORIGINAL and backup == ORIGINAL:
                    self.assertEqual(where, "backup")
                    self.assertEqual(ledger(src.parent)[0][2], str(dst))
                else:
                    self.assertIn(where, ("unsure", "missing"))
                    self.assertIsNotNone(moving(src.parent))
                    self.assertFalse(ledger(src.parent))
                # Even if neither file was an original on entry, preserve all available bytes.
                self.assertEqual([p.read_bytes() if p.exists() else None for p in (src, dst)], [source, backup])

    def test_legacy_mkv_warning_does_not_send_the_only_original_away(self):
        src, dst, work, m = self.left("old", ".mkv", OUTPUT, ORIGINAL, 1500000000)
        del m["sha256"], m["out_md5"]
        av1batch.moving_write(work, m)
        info = {"streams": [{"codec_type": "video", "codec_name": "av1"}]}
        with mock.patch("test_file_loss.fake_probe", lambda p: info if Path(p) == src else None):
            code = self.convert(root=src.parent)
        self.assertIn("AV1", code)
        self.assertIn("no recorded hash", code)
        self.assertIn("Do not delete", code)
        self.assertNotIn("move it away", code)
        self.assertEqual(dst.read_bytes(), ORIGINAL)
        self.assertEqual(src.read_bytes(), OUTPUT)

    def test_copied_mkv_after_output_uses_saved_hash(self):
        self.src = self.src.rename(self.root / "a.mkv")
        original = self.src.read_bytes()
        dst = self.backup.with_suffix(".mkv")
        with no_fast_path(self.src), mock.patch.object(av1batch.Originals, "record", side_effect=KeyboardInterrupt), \
                mock.patch.object(av1batch, "settle_move", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.convert()
        stamp = dst.stat().st_mtime_ns + 1500000000
        os.utime(dst, ns=(stamp, stamp))
        self.assertIsNone(self.convert(), self.out)
        self.assertEqual(dst.read_bytes(), original)
        self.assertIsNone(moving(self.root))
        self.assertEqual(ledger(self.root)[0][2], str(dst))

    def test_interrupted_copy_can_retry_without_deleting_a_file(self):
        original = self.src.read_bytes()

        def cut(fi, fo, length):
            fo.write(fi.read(100))
            raise KeyboardInterrupt

        with no_fast_path(self.src), mock.patch("shutil.copyfileobj", cut), \
                mock.patch.object(av1batch, "remove_verified", return_value=False), \
                mock.patch.object(av1batch, "settle_move", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.convert()
        self.assertEqual(self.backup.read_bytes(), original[:100])
        self.assertIsNone(self.convert("--retry-failed"), self.out)
        self.assertEqual(self.backup.read_bytes(), original)
        self.assertIn(original[:100], [p.read_bytes() for p in self.backup.parent.iterdir()])
        self.assertIsNone(moving(self.root))


    def test_verified_backup_can_go_back_before_output_even_with_time_drift(self):
        src, dst, work, m = self.left("back", ".mp4", None, ORIGINAL, 1500000000)
        with no_fast_path(dst):
            where = av1batch.settle_move(av1batch.Originals(work), work, m, prefer_back=True)
        self.assertEqual(where, "src")
        self.assertEqual(src.read_bytes(), ORIGINAL)
        self.assertFalse(dst.exists())
        self.assertIsNone(moving(src.parent))

    def test_exfat_rename_needs_both_hashes_before_removing_the_source(self):
        # Change the file number by replacing the renamed file with a fresh one.
        # The source just set aside or the backup can also change with size and time unchanged.
        real = os.rename
        for fault in ("none", "source", "backup", "other filesystem"):
            with self.subTest(fault=fault):
                src = self.write(self.tmp / fault / "in" / "a.mp4", ORIGINAL)
                dst = self.tmp / fault / "out" / src.name
                work = src.parent
                m = dict(state=av1batch.file_state(src))
                other = b"x" * len(ORIGINAL)

                def rename(a, b, *args, **kw):
                    real(a, b, *args, **kw)
                    if Path(a) == src and ".av1del-" in Path(b).name:
                        replacement = self.write(work / "new", other if fault == "source" else ORIGINAL)
                        stamp = m["state"][3]
                        os.utime(replacement, ns=(stamp, stamp))
                        os.replace(replacement, b)
                        if fault == "backup":
                            dst.write_bytes(other)
                            os.utime(dst, ns=(stamp, stamp))

                with mock.patch.object(os, "rename", rename), no_fast_path(src), \
                        mock.patch.object(av1batch, "on_exfat", return_value=fault != "other filesystem"):
                    if fault == "none":
                        self.assertTrue(av1batch.move_to_backup(src, dst, (work, m)))
                        self.assertFalse(src.exists())
                    else:
                        with self.assertRaises(OSError):
                            av1batch.move_to_backup(src, dst, (work, m))
                        self.assertEqual(src.read_bytes(), other if fault == "source" else ORIGINAL)
                self.assertEqual(dst.read_bytes(), other if fault == "backup" else ORIGINAL)

    def test_unproven_partial_stays_put(self):
        for fault in ("different ID", "wrong bytes", "empty", "bad source", "unreadable"):
            with self.subTest(fault=fault):
                src, dst, work, m = self.left(fault, ".mp4", ORIGINAL, SHORT, 0)
                m["copy_id"] = av1batch.file_state(dst)[:2]
                if fault == "different ID":
                    m["copy_id"] = (0, 0)
                if fault == "wrong bytes":
                    dst.write_bytes(b"x" * len(SHORT))
                if fault == "empty":
                    dst.write_bytes(b"")
                if fault == "bad source":
                    src.write_bytes(b"x" * len(ORIGINAL))
                    os.utime(src, ns=(m["state"][3], m["state"][3]))
                av1batch.moving_write(work, m)
                before = src.read_bytes(), dst.read_bytes()
                with mock.patch.object(av1batch, "verified_digest",
                                       side_effect=None if fault == "unreadable" else av1batch.verified_digest,
                                       return_value=None):
                    self.assertEqual(av1batch.settle_move(av1batch.Originals(work), work, m), "unsure")
                self.assertEqual((src.read_bytes(), dst.read_bytes()), before)
                self.assertIsNotNone(moving(src.parent))

    def test_following_stop_advice_releases_the_original_for_retry(self):
        for source in (ORIGINAL, OUTPUT):
            src, dst, work, m = self.left(len(source), ".mkv", source, SHORT, 0)
            code = self.convert(root=src.parent)
            self.assertIn("Do not delete", code)
            self.assertIn("smaller", code)
            if source == OUTPUT:
                self.assertIn("recorded AV1 output", code)
                self.assertIn(m["sha256"], code)
            else:
                self.assertIn("Leave the source in place", code)
            saved = dst.rename(dst.parent.parent / "saved")
            if source == OUTPUT:
                dst.write_bytes(ORIGINAL)
            self.assertIsNone(self.convert("--retry-failed", root=src.parent), self.out)
            self.assertEqual(saved.read_bytes(), SHORT)
            self.assertEqual((src if source == ORIGINAL else dst).read_bytes(), ORIGINAL)
            self.assertIsNone(moving(src.parent))

    def test_bad_digest_or_copy_id_does_not_fall_back_to_metadata(self):
        src, dst, work, m = self.left("broken", ".mkv", OUTPUT, ORIGINAL, 0)
        for bad in ({"sha256": "short"}, {"copy_id": [1]}, {"out_md5": []}):
            av1batch.moving_write(work, dict(m, **bad))
            self.assertIn("not a whole record", self.convert(root=src.parent))
            self.assertEqual((src.read_bytes(), dst.read_bytes()), (OUTPUT, ORIGINAL))

    def test_legacy_record_compares_available_files_but_removes_neither(self):
        for data, fact in ((ORIGINAL, "same SHA-256"), (b"x" * len(ORIGINAL), "hashes differ")):
            src, dst, work, m = self.left(fact, ".mp4", ORIGINAL, data, 0)
            del m["sha256"], m["out_md5"]
            stamp = m["state"][3] + 1500000000
            os.utime(dst, ns=(stamp, stamp))
            av1batch.moving_write(work, m)
            self.assertIn(fact, self.convert(root=src.parent))
            self.assertEqual((src.read_bytes(), dst.read_bytes()), (ORIGINAL, data))
            self.assertIsNotNone(moving(src.parent))

    def test_unknown_source_does_not_displace_the_only_verified_backup(self):
        src, dst, work, m = self.left("other", ".mp4", b"unrelated", ORIGINAL, 1500000000)
        self.assertIn("Keep the verified backup in place", self.convert(root=src.parent))
        self.assertEqual((src.read_bytes(), dst.read_bytes()), (b"unrelated", ORIGINAL))
        self.assertIsNotNone(moving(src.parent))
        self.assertFalse(ledger(src.parent))

    def test_archive_ignores_a_set_aside_partial(self):
        partial = self.write(self.tmp / "backup" / (".av1partial-" + "0" * 24), SHORT)
        with mock.patch.object(av1batch.subprocess, "run", side_effect=AssertionError("archive step ran")):
            av1batch.archive_backups(partial.parent, av1batch.win_path(self.tmp / "archive"))
        self.assertEqual(partial.read_bytes(), SHORT)
