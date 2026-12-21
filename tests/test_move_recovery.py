"""#72: interrupted backup copies. Only synthetic bytes, including the stand-in AV1 output."""
import contextlib
import hashlib
import itertools
import os
import shutil
import tempfile
import unittest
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
        for fault in ("different ID", "wrong bytes", "unidentified empty", "bad source", "unreadable"):
            with self.subTest(fault=fault):
                src, dst, work, m = self.left(fault, ".mp4", ORIGINAL, SHORT, 0)
                m["copy_id"] = av1batch.file_state(dst)[:2]
                if fault == "different ID":
                    m["copy_id"] = (0, 0)
                if fault == "wrong bytes":
                    dst.write_bytes(b"x" * len(SHORT))
                if fault == "unidentified empty":
                    del m["copy_id"]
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

    def test_complete_failed_copy_reads_and_checks_both_files_again_after_rename(self):
        src, dst, work, m = self.left("reads", ".mp4", ORIGINAL, ORIGINAL, 0)
        m["copy_id"] = av1batch.file_state(dst)[:2]
        reads = []

        @contextlib.contextmanager
        def track(path, mode):
            with open(path, mode) as f:
                yield f
                if mode == "rb" and f.tell():
                    reads.append((path, f.tell()))

        with mock.patch.object(av1batch, "open", track, create=True):
            self.assertEqual(av1batch.settle_move(av1batch.Originals(work), work, m, live_copy=True), "src")
        self.assertEqual([n for p, n in reads if p == src], [len(ORIGINAL)] * 3)
        self.assertEqual([n for p, n in reads if p != src], [len(ORIGINAL)] * 2)
        self.assertEqual(reads[-1][0], src)
        self.assertTrue(reads[-2][0].name.startswith(".av1partial-"))
        self.assertEqual(src.read_bytes(), ORIGINAL)
        self.assertFalse(dst.exists())

    def test_complete_copy_matching_a_changed_source_stays_put(self):
        src, dst, work, m = self.left("changed", ".mp4", ORIGINAL, ORIGINAL, 0)
        m["copy_id"] = av1batch.file_state(dst)[:2]
        digest = av1batch.verified_digest
        changed = b"!" * len(ORIGINAL)

        def swap(path, *args, **kwargs):
            result = digest(path, *args, **kwargs)
            for p in (src, dst):
                p.write_bytes(changed)
                os.utime(p, ns=(m["state"][3], m["state"][3]))
            return result

        with mock.patch.object(av1batch, "verified_digest", swap), \
                mock.patch.object(av1batch, "rename_no_replace", side_effect=AssertionError("moved unverified copy")):
            self.assertEqual(av1batch.settle_move(av1batch.Originals(work), work, m, live_copy=True), "unsure")
        self.assertEqual((src.read_bytes(), dst.read_bytes()), (changed, changed))
        self.assertIsNotNone(moving(src.parent))

    def test_interrupted_check_announces_the_paths_before_reading_and_leaves_retry_advice(self):
        for error in (OSError, KeyboardInterrupt):
            with self.subTest(error=error):
                root = self.tmp / error.__name__ / "root"
                src = self.write(root / "a.mp4", self.src.read_bytes())
                dst = root.with_name("root_orig") / src.name
                log = root / ".av1batch" / "av1batch.log"
                digest = av1batch.verified_digest
                sync = av1batch.sync_fd
                checks = []

                def fail(fd):
                    sync(fd)
                    if dst.exists() and os.fstat(fd).st_size == src.stat().st_size:
                        raise error

                def interrupt(path, *args, **kwargs):
                    if dst.exists() or path.name.startswith(".av1partial-"):
                        lines = [s for s in log.read_text(encoding="utf-8").splitlines()
                                 if "Checking interrupted backup" in s]
                        self.assertEqual(len(lines), 1)
                        self.assertIn(str(src), lines[0])
                        self.assertIn(str(dst), lines[0])
                        checks.append(path)
                        if path != src:
                            self.assertNotIn(str(path), lines[0])
                            raise KeyboardInterrupt
                    return digest(path, *args, **kwargs)

                with no_fast_path(src), mock.patch.object(av1batch, "sync_fd", fail), \
                        mock.patch.object(av1batch, "verified_digest", interrupt), self.assertRaises(KeyboardInterrupt):
                    self.convert(root=root)
                partial, = dst.parent.glob(".av1partial-*")
                self.assertEqual(checks, [src, partial])
                advice, = [s for s in log.read_text(encoding="utf-8").splitlines() if str(partial) in s]
                self.assertIn("Re-run", advice)
                self.assertIn("only after verifying a complete backup", advice)
                self.assertEqual(src.read_bytes(), self.src.read_bytes())
                self.assertEqual(partial.read_bytes(), src.read_bytes())
                self.assertIsNotNone(moving(root))
                self.assertIsNone(self.convert("--retry-failed", root=root), self.out)
                self.assertEqual(dst.read_bytes(), partial.read_bytes())

    def test_read_only_original_keeps_its_mode_and_failed_copy_is_removed(self):
        original = self.src.read_bytes()
        self.src.chmod(0o444)
        self.addCleanup(self.src.chmod, 0o666)
        before = self.src.stat()
        sync = av1batch.sync_fd

        def fail(fd):
            sync(fd)
            if self.backup.exists() and os.fstat(fd).st_size == before.st_size:
                self.assertFalse(self.backup.stat().st_mode & 0o200)
                raise OSError("sync failed")

        with no_fast_path(self.src), mock.patch.object(av1batch, "sync_fd", fail):
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT, self.out)
        self.assertIn("sync failed", self.out)
        self.assertEqual(self.src.read_bytes(), original)
        self.assertEqual(self.src.stat().st_mode, before.st_mode)
        self.assertEqual(av1batch.file_state(self.src), av1batch.file_id(before))
        self.assertFalse(self.backup.exists())
        self.assertFalse(list(self.backup.parent.glob(".av1partial-*")))

    def test_read_only_replacement_or_new_link_is_never_made_writable_or_removed(self):
        for fault in ("replace", "link"):
            with self.subTest(fault=fault):
                src, dst, work, m = self.left(fault, ".mp4", ORIGINAL, ORIGINAL, 0)
                m["copy_id"] = av1batch.file_state(dst)[:2]
                unlink = av1batch.unlink_live_copy

                def change(aside, now):
                    other = aside.with_name("other")
                    if fault == "replace":
                        self.write(other, ORIGINAL)
                        os.utime(other, ns=(now[3], now[3]))
                        os.replace(other, aside)
                    else:
                        os.link(aside, other)
                    aside.chmod(0o444)
                    self.addCleanup(aside.chmod, 0o666)
                    return unlink(aside, now)

                with mock.patch.object(av1batch, "unlink_live_copy", change):
                    self.assertEqual(av1batch.settle_move(av1batch.Originals(work), work, m, live_copy=True), "unsure")
                self.assertIsNotNone(moving(src.parent))
                partial, = dst.parent.glob(".av1partial-*")
                self.assertFalse(partial.stat().st_mode & 0o200)
                self.assertEqual(partial.read_bytes(), ORIGINAL)
                self.assertEqual(src.read_bytes(), ORIGINAL)

    def test_live_copy_failure_only_fails_that_file_and_frees_space(self):
        for fault in ("locked", "empty", "partial", "sync", "record", "attributes"):
            with self.subTest(fault=fault), contextlib.ExitStack() as stack:
                root = self.tmp / fault / "root"
                src = self.write(root / "a.mp4", self.src.read_bytes())
                other = self.write(root / "b.mp4", src.read_bytes()[:-1])  # smaller, runs second
                backup = root.with_name("root_orig")
                a, b = backup / src.name, backup / other.name
                copy, replace, rename = shutil.copyfileobj, os.replace, os.rename
                sync, copystat = av1batch.sync_fd, shutil.copystat

                def fail_copy(fi, fo, length):
                    if Path(fi.name) == src:
                        if fault == "partial":
                            fo.write(fi.read(42))
                        raise OSError(28, "disk full")
                    copy(fi, fo, length)

                def fail_replace(old, new):
                    if Path(new).name == av1batch.MOVING and a.exists():
                        raise PermissionError("record busy")
                    replace(old, new)

                def fail_attributes(old, new, *args, **kw):
                    if Path(old) == src:
                        raise PermissionError("attributes denied")
                    copystat(old, new, *args, **kw)

                def interrupt(fd):
                    sync(fd)
                    if a.exists() and os.fstat(fd).st_size == src.stat().st_size:
                        raise KeyboardInterrupt

                def locked(old, new, *args, **kw):
                    if Path(old) == src:
                        raise PermissionError("source held open")
                    rename(old, new, *args, **kw)

                stack.enter_context(no_fast_path(src))
                if fault == "locked":
                    if os.name == "nt":
                        stack.enter_context(src.open("rb"))  # disallows rename
                    else:
                        stack.enter_context(mock.patch.object(os, "rename", locked))
                elif fault in ("empty", "partial"):
                    stack.enter_context(mock.patch.object(shutil, "copyfileobj", fail_copy))
                elif fault == "record":
                    stack.enter_context(mock.patch.object(os, "replace", fail_replace))
                elif fault == "attributes":
                    stack.enter_context(mock.patch.object(shutil, "copystat", fail_attributes))
                else:
                    stack.enter_context(mock.patch.object(av1batch, "sync_fd", interrupt))
                if fault == "sync":
                    with self.assertRaises(KeyboardInterrupt):
                        self.convert(root=root)
                else:
                    self.assertEqual(self.convert(root=root), av1batch.FAILED_EXIT, self.out)
                    self.assertEqual(b.read_bytes(), self.src.read_bytes()[:-1], self.out)
                stack.close()
                self.assertEqual(src.read_bytes(), self.src.read_bytes())
                self.assertFalse(a.exists())
                self.assertFalse(list(backup.glob(".av1partial-*")))
                self.assertIsNone(moving(root))
                self.assertIsNone(self.convert("--retry-failed", root=root), self.out)
                self.assertEqual(a.read_bytes(), self.src.read_bytes())
                self.assertEqual(b.read_bytes(), self.src.read_bytes()[:-1])

    def test_crash_copy_needs_identity_even_if_empty_or_complete(self):
        for data, identified in itertools.product((b"", SHORT, ORIGINAL), (True, False)):
            with self.subTest(size=len(data), identified=identified):
                src, dst, work, m = self.left(f"{len(data)}-{identified}", ".mp4", ORIGINAL, data, 1500000000)
                if identified:
                    m["copy_id"] = av1batch.file_state(dst)[:2]
                av1batch.moving_write(work, m)
                code = self.convert(root=src.parent)
                self.assertEqual(src.read_bytes(), ORIGINAL)
                if identified:
                    self.assertIsNone(code, self.out)
                    self.assertIsNone(moving(src.parent))
                    self.assertFalse(dst.exists())
                    self.assertEqual([p.read_bytes() for p in dst.parent.glob(".av1partial-*")], [data])
                    self.assertIn("only after", self.out)
                else:
                    self.assertIn("Do not delete", code)
                    self.assertEqual(dst.read_bytes(), data)
                    self.assertIsNotNone(moving(src.parent))

    def test_missing_same_volume_move_can_be_returned_and_retried(self):
        src, dst, work, m = self.left("away", ".mp4", ORIGINAL, None, 0)
        del m["sha256"]
        av1batch.moving_write(work, m)
        away = src.rename(self.tmp / "away.mp4")
        code = self.convert(root=src.parent)
        self.assertIn("put it back", code)
        self.assertNotIn("new input folder", code)
        dst.parent.mkdir()
        away.rename(dst)
        self.assertIsNone(self.convert(root=src.parent), self.out)
        self.assertIsNone(moving(src.parent))
        self.assertEqual(src.read_bytes(), ORIGINAL)

    @unittest.skipIf(os.name == "nt", "file symlink creation can require privileges on Windows")
    def test_real_source_symlink_copy(self):
        target = self.src.rename(self.tmp / "target")
        self.src.symlink_to(target)
        with no_fast_path(self.src):
            self.assertIsNone(self.convert(), self.out)
        self.assertIsNone(moving(self.root))
        self.assertFalse(os.path.lexists(self.src))
        self.assertEqual(self.backup.read_bytes(), target.read_bytes())

    def test_source_changed_between_hash_and_copy(self):
        real = av1batch.verified_digest
        work = self.root
        m = dict(state=av1batch.file_state(self.src))

        def swap(path, *args, **kw):
            result = real(path, *args, **kw)
            os.replace(self.write(self.tmp / "swap", b"other"), self.src)
            return result

        with no_fast_path(self.src), mock.patch.object(av1batch, "verified_digest", swap), \
                self.assertRaisesRegex(OSError, "changed before copying"):
            av1batch.move_to_backup(self.src, self.backup, (work, m))
        self.assertEqual(self.src.read_bytes(), b"other")

    def test_restore_from_exfat_keeps_backup_if_copy_back_differs(self):
        src, dst, work, m = self.left("restore", ".mp4", None, ORIGINAL, 1500000000)
        real = av1batch.sync_fd

        def damage(fd):
            real(fd)
            with src.open("r+b") as f:
                f.write(b"X")

        with no_fast_path(dst), mock.patch.object(av1batch, "on_exfat", return_value=True), \
                mock.patch.object(av1batch, "sync_fd", damage), self.assertRaises(OSError):
            av1batch.move_to_backup(dst, src)
        self.assertEqual(dst.read_bytes(), ORIGINAL)

    def test_unreadable_source_prevents_settling_even_on_a_legacy_move(self):
        src, dst, work, m = self.left("unreadable", ".mkv", OUTPUT, ORIGINAL, 0)
        del m["sha256"]
        real = Path.lstat

        def deny(p, *args, **kw):
            if p == src:
                raise PermissionError("unknown file")
            return real(p, *args, **kw)

        with mock.patch.object(Path, "lstat", deny):
            self.assertEqual(av1batch.settle_move(av1batch.Originals(work), work, m), "unsure")
        self.assertEqual((src.read_bytes(), dst.read_bytes()), (OUTPUT, ORIGINAL))
        self.assertIsNotNone(moving(src.parent))
        self.assertFalse(ledger(src.parent))

    def test_wrong_quarantined_file_is_not_restored(self):
        src, dst, work, m = self.left("quarantine", ".mp4", None, None, 0)
        q = self.write(src.with_name(src.name + ".av1del-12345678"), b"x" * len(ORIGINAL))
        os.utime(q, ns=(m["state"][3], m["state"][3]))
        self.assertEqual(av1batch.settle_move(av1batch.Originals(work), work, m), "missing")
        self.assertFalse(src.exists())
        self.assertEqual(q.read_bytes(), b"x" * len(ORIGINAL))

    def test_hard_link_to_copy_stays_put(self):
        src, dst, work, m = self.left("hardlink", ".mp4", ORIGINAL, SHORT, 0)
        m["copy_id"] = av1batch.file_state(dst)[:2]
        os.link(dst, self.tmp / "linked")
        self.assertEqual(av1batch.settle_move(av1batch.Originals(work), work, m), "unsure")
        self.assertEqual((src.read_bytes(), dst.read_bytes()), (ORIGINAL, SHORT))

    def test_on_exfat_matches_the_volume_of_a_real_file(self):
        if os.name != "nt":
            self.assertFalse(av1batch.on_exfat(self.src))
            return
        import ctypes
        for folder in (self.tmp, os.environ.get("AV1BATCH_TEST_OTHER_VOLUME")):
            if not folder:
                continue
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                path = self.write(Path(tmp).resolve() / "file", ORIGINAL)
                volume = ctypes.create_unicode_buffer(1024)
                filesystem = ctypes.create_unicode_buffer(64)
                kernel = ctypes.windll.kernel32
                self.assertTrue(kernel.GetVolumePathNameW(str(path), volume, len(volume)))
                self.assertTrue(kernel.GetVolumeInformationW(volume.value, None, 0, None, None, None,
                                                             filesystem, len(filesystem)))
                self.assertEqual(av1batch.on_exfat(path), filesystem.value.lower() == "exfat")

    def test_live_cleanup_never_deletes_a_file_swapped_under_the_private_name(self):
        rename = av1batch.rename_no_replace
        for fault in ("source", "copy"):
            with self.subTest(fault=fault):
                src, dst, work, m = self.left(fault, ".mp4", ORIGINAL, SHORT, 0)
                m["copy_id"] = av1batch.file_state(dst)[:2]

                def changed(old, new):
                    result = rename(old, new)
                    if old != dst:
                        return result
                    target = src if fault == "source" else new
                    stamp = target.stat().st_mtime_ns
                    target.write_bytes(b"!" * target.stat().st_size)
                    os.utime(target, ns=(stamp, stamp))
                    return result

                with mock.patch.object(av1batch, "rename_no_replace", changed):
                    result = av1batch.settle_move(av1batch.Originals(work), work, m, live_copy=True)
                self.assertEqual(result, "unsure")
                self.assertIsNotNone(moving(src.parent))
                self.assertEqual(dst.read_bytes(), SHORT if fault == "source" else b"!" * len(SHORT))
                self.assertEqual(src.read_bytes(), ORIGINAL if fault == "copy" else b"!" * len(ORIGINAL))

    def test_unverified_source_stops_a_live_copy_failure_before_the_next_file(self):
        original = self.src.read_bytes()
        other = self.write(self.root / "b.mp4", original[:-1])

        def cut(fi, fo, length):
            fo.write(fi.read(100))
            with self.src.open("r+b") as f:
                f.write(b"changed")
            raise OSError("interrupted")

        with no_fast_path(self.src), mock.patch.object(shutil, "copyfileobj", cut):
            self.assertEqual(self.convert(), av1batch.FAILED_EXIT)
        self.assertIsNotNone(moving(self.root))
        self.assertEqual(self.backup.read_bytes(), original[:100])
        self.assertEqual(other.read_bytes(), original[:-1])
        self.assertFalse(other.with_suffix(".mkv").exists())

    def test_short_read_does_not_remove_a_source(self):
        original = self.src.read_bytes()

        def short(fi, fo, length):
            fo.write(fi.read(42))

        with no_fast_path(self.src), mock.patch.object(shutil, "copyfileobj", short), \
                self.assertRaisesRegex(OSError, "incomplete"):
            av1batch.move_to_backup(self.src, self.backup)
        self.assertEqual(self.src.read_bytes(), original)

    def test_same_volume_source_link_after_interrupted_move(self):
        src, dst, work, m = self.left("link", ".mp4", ORIGINAL, None, 0)
        del m["sha256"]
        av1batch.moving_write(work, m)
        dst.parent.mkdir()
        if os.name == "nt":
            src.rename(dst)
            link = mock.patch.object(Path, "is_symlink", lambda path: path == dst)
        else:
            target = src.rename(self.tmp / "target")
            src.symlink_to(target)
            self.assertTrue(av1batch.move_to_backup(src, dst))
            link = contextlib.nullcontext()
        with link:
            where = av1batch.settle_move(av1batch.Originals(work), work, m, prefer_back=True)
        self.assertEqual(where, "src")
        self.assertEqual(src.read_bytes(), ORIGINAL)
        self.assertIsNone(moving(src.parent))
