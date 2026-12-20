"""#74: run the folder CLI on synthetic trees with stand-ins and one real ffmpeg round trip."""
import contextlib, io, os, re, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import SRC_BYTES, Tmp, av1batch, fake_run, junction, remove_junction, share_of, share_reaches
from test_overlap import CONV
from test_public_review import REAL, NEEDS_REAL, X264, make, run_script


class NestedOriginals(Tmp):
    def cli(self, root, *options, run=fake_run):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.run_main(root, *CONV, *options, run=run)
        self.assertIn(code, (0, None), (code, out.getvalue()))
        return out.getvalue()

    def record(self, root, path, size=len(SRC_BYTES), child="Trip"):
        work = root / child / ".av1batch"
        work.mkdir(parents=True, exist_ok=True)
        av1batch.Originals(work).record(path.name, "backup", path, size)
        return work / "originals.tsv"

    def archive_pass(self, root, *args):
        """Simulate an archive conflict so we can inspect each attempted move without deleting a backup."""
        sent = []

        def archive(cmd, *args, env=None, **kwargs):
            if env and "AV1_SRC" in env:
                sent.append(Path(env["AV1_DST"].replace("\\", "/")).name)
                return mock.Mock(stdout=b"CONFLICT", stderr=b"")
            return fake_run(cmd)

        with mock.patch.object(av1batch.shutil, "which", return_value="powershell.exe"):
            self.cli(root, *args, "--archive-dir", self.tmp / "Archive", run=archive)
        return sent

    def test_camera_names_repeat_after_backup_removed_or_moved(self):
        for action in ("removed", "outside", "renamed", "disconnected"):
            with self.subTest(action=action):
                root = self.tmp / action / "Media"
                path = root / "Trip_orig/DJI_0001.mp4"
                self.record(root, path)
                if action != "disconnected":
                    self.write(path, SRC_BYTES)
                    if action == "removed":
                        path.unlink()
                        path.parent.rmdir()
                    elif action == "outside":
                        path.parent.rename(root.parent / "Outside")
                    else:
                        path.parent.rename(root / "Old")
                other = self.write(root / "Day2" / path.name, SRC_BYTES + b"day2")
                self.assertIn(" GB  " + str(Path("Day2") / path.name), self.cli(root, "--dry-run"))
                out = self.cli(root)
                self.assertIn("Result: 1 converted", out)
                self.assertTrue(other.with_suffix(".mkv").is_file())
                if action == "renamed":
                    self.assertEqual((root / "Old" / path.name).read_bytes(), SRC_BYTES)

    def test_mkv_output_allows_duplicate_deletion_and_vr_collection(self):
        for action in ("removed", "outside"):
            with self.subTest(action=action):
                root = self.tmp / action / "Media"
                self.write(root / "Trip/clip.mkv", SRC_BYTES)
                self.cli(root / "Trip")
                if action == "removed":
                    (root / "Trip_orig/clip.mkv").unlink()
                    (root / "Trip_orig").rmdir()
                else:
                    (root / "Trip_orig").rename(root.parent / "Outside")
                for name in ("a.mp4", "b.mp4"):
                    self.write(root / name, SRC_BYTES)
                for n, folder in enumerate(("A", "B"), 1):
                    self.write(root / f"VR/{folder}/ABC-123-p{n}.mp4", SRC_BYTES + bytes(n))
                out = self.cli(root, "--delete-dups", "--collect-vr", "--skip-codec", "h264")
                self.assertNotIn("left out as kept originals", out)
                self.assertEqual(len(list(root.glob("*.mp4"))), 1)
                self.assertEqual(len({p.parent for p in (root / "VR").rglob("*.mp4")}), 1)
                self.assertTrue((root / "Trip/clip.mkv").is_file())

    def test_parent_archive_with_repeated_name(self):
        root = self.tmp / "Media"
        self.record(root, root / "Trip_orig/clip.mp4")
        backup = self.write(self.tmp / "Media_orig/clip.mp4", b"another original")
        self.assertEqual(self.archive_pass(root), [backup.name])

    def test_parent_restore_with_repeated_name(self):
        root = self.tmp / "Media"
        self.record(root, root / "Trip_orig/clip.mp4")
        self.write(root / "Day2/clip.mp4.av1del-1234abcd", SRC_BYTES + b"x")
        self.cli(root, "--skip-codec", "h264")
        self.assertTrue((root / "Day2/clip.mp4").is_file())

    def test_unreadable_location_does_not_blame_the_ledger(self):
        for number in (5, 1326):
            with self.subTest(number=number):
                root = self.tmp / str(number) / "Media"
                unavailable = root.parent / "Offline/clip.mp4"
                self.record(root, unavailable)
                self.write(root / "Day2/clip.mp4", SRC_BYTES + b"new")
                other = self.write(root / "Old/clip.mp4", SRC_BYTES)
                stat = os.stat

                def denied(path, *a, **kw):
                    if isinstance(path, (str, Path)) and Path(path) in (unavailable, unavailable.parent):
                        error = PermissionError(13, "access denied", str(path))
                        error.winerror = number
                        raise error
                    return stat(path, *a, **kw)

                with mock.patch.object(os, "stat", denied):
                    for options in (("--dry-run",), ()):
                        out = self.cli(root, *options)
                        self.assertIn("Cannot check", out)
                        self.assertIn("Offline", out)
                        self.assertIn("1 files to process", out)
                    self.assertIn("Result: 1 converted", out)
                self.assertEqual(other.read_bytes(), SRC_BYTES)

    def test_log_names_each_exclusion_and_its_record(self):
        root = self.tmp / "Media"
        for n in range(5):
            p = self.write(root / f"Old/{n}.mp4", SRC_BYTES)
            self.record(root, root / "Missing" / p.name, child=f"Trip{n}")
        out = self.cli(root)
        self.assertIn("Trip0/.av1batch/originals.tsv", out)
        self.assertIn("directly", out)
        self.assertIn("5 files left out for safety", out.splitlines()[-1])
        log = (root / ".av1batch/av1batch.log").read_text(encoding="utf-8")
        for n in range(5):
            self.assertRegex(log, rf"Old/{n}\.mp4 .*Trip{n}/\.av1batch/originals\.tsv")

    def test_whole_and_cut_rows_still_protect_the_sibling(self):
        root = self.tmp / "Media"
        ledger = self.record(root, self.write(root / "Storage/a.mp4", SRC_BYTES))
        with ledger.open("ab") as f:
            f.write(b"b.mp4\tbackup\t")
        original = self.write(root / "Trip_orig/b.mp4", SRC_BYTES)
        self.assertIn("0 files to process", self.cli(root))
        self.assertEqual(original.read_bytes(), SRC_BYTES)

    def test_cleanup_leaves_recorded_temp_name_alone(self):
        root = self.tmp / "Media"
        kept = self.write(root / "Storage/a.av1tmp.mkv", b"original")
        self.record(root, kept, kept.stat().st_size)
        other = self.write(root / "b.av1tmp.mkv", b"leftover")
        self.cli(root)
        self.assertTrue(kept.exists())
        self.assertEqual(kept.read_bytes(), b"original")
        self.assertFalse(other.exists())

    def test_uncertain_folder_prevents_cleanup_and_archive(self):
        root = self.tmp / "Media"
        backup = self.tmp / "Media_orig"
        other = self.tmp / "Storage"
        aside = self.write(backup / "a.mp4.av1del-1234abcd", b"aside")
        plain = self.write(backup / "b.mp4", b"backup")
        for name in ("a.mp4", "b.mp4"):
            self.record(root, self.write(other / name, SRC_BYTES))
        folder_stat = av1batch.folder_stat

        def unavailable(d):
            return av1batch.UNREADABLE if Path(d) == other else folder_stat(d)

        with mock.patch.object(av1batch, "folder_stat", unavailable):
            sent = self.archive_pass(root)
        self.assertFalse(sent)
        self.assertTrue(aside.exists())
        self.assertEqual(aside.read_bytes(), b"aside")
        self.assertEqual(plain.read_bytes(), b"backup")

    def test_network_error_and_broken_link_are_not_empty_ledgers(self):
        for fault in ("network", "link"):
            with self.subTest(fault=fault):
                root = self.tmp / fault
                ledger = root / "Trip/.av1batch/originals.tsv"
                ledger.parent.mkdir(parents=True)
                original = self.write(root / "Storage/clip.mp4", SRC_BYTES)
                real_open, real_link = Path.open, Path.is_symlink

                def missing(p, *args, **kwargs):
                    if p == ledger:
                        error = FileNotFoundError(2, "unavailable", str(p))
                        if fault == "network":
                            error.winerror = 53
                        raise error
                    return real_open(p, *args, **kwargs)

                def link(p):
                    return fault == "link" if p == ledger else real_link(p)

                with mock.patch.object(Path, "open", missing), mock.patch.object(Path, "is_symlink", link), \
                        contextlib.redirect_stdout(io.StringIO()):
                    error = self.run_main(root, *CONV)
                self.assertIn("Cannot read", str(error))
                self.assertIn("UTF-8", str(error))
                self.assertEqual(original.read_bytes(), SRC_BYTES)

    def test_cleanup_restores_input_before_conversion(self):
        root = self.tmp / "Media"
        self.write(root / "Day2/clip.mp4.av1del-1234abcd", SRC_BYTES)
        self.assertIn("Result: 1 converted", self.cli(root))
        self.assertTrue((root / "Day2/clip.mkv").is_file())
        self.assertEqual((self.tmp / "Media_orig/Day2/clip.mp4").read_bytes(), SRC_BYTES)

    def test_child_then_parent_leaves_the_original_at_its_recorded_path(self):
        root = self.tmp / "Media"
        child = root / "Trip"
        self.write(child / "clip.mp4", SRC_BYTES)
        self.cli(child)
        ledger = child / ".av1batch" / "originals.tsv"
        before = ledger.read_bytes()
        out = self.cli(root)
        self.assertTrue((root / "Trip_orig/clip.mp4").is_file(), out)
        self.assertEqual((root / "Trip_orig/clip.mp4").read_bytes(), SRC_BYTES)
        self.assertEqual(ledger.read_bytes(), before)
        self.assertIn("1 video file left out as kept originals", out)
        self.assertFalse((self.tmp / "Media_orig/Trip_orig").exists())

    def test_missing_or_cut_record_requires_a_matching_sibling(self):
        for kind in ("missing", "empty", "cut"):
            with self.subTest(kind=kind):
                root = self.tmp / kind
                work = root / "Trip/.av1batch"
                work.mkdir(parents=True)
                if kind != "missing":
                    self.write(work / "originals.tsv", b"x\tbackup\t" if kind == "cut" else b"")
                self.write(root / "Trip_orig/sub/a.mp4", SRC_BYTES)
                self.write(root / "Other_orig/b.mp4", SRC_BYTES)
                out = self.cli(root, "--dry-run")
                self.assertIn("1 files to process", out)
                self.assertIn("Trip_orig/sub/a.mp4", out)
                self.assertIn("possible", out)
                self.assertIn("copy", out)

    def test_pending_move_or_unreadable_record_stops_before_cleanup(self):
        for record in ("moving.json", "originals.tsv"):
            for i, mode in enumerate(((), ("--dry-run",), ("--find-dups",), ("--delete-dups",))):
                with self.subTest(record=record, mode=mode):
                    root = self.tmp / record / str(i)
                    marker = self.write(root / "Trip/.av1batch" / record, b"\xff")
                    tmp = self.write(root / "Trip/a.av1tmp.mkv", b"temp")
                    backup = self.write(root / "Trip_orig/a.mp4", SRC_BYTES)
                    src = self.write(root / "a.mp4", SRC_BYTES)
                    with contextlib.redirect_stdout(io.StringIO()):
                        error = self.run_main(root, *CONV, *mode)
                    self.assertIn(record, str(error))
                    self.assertIn("Trip", str(error))
                    self.assertIn("restore the original path" if record == "moving.json" else "UTF-8", str(error))
                    for p, data in ((marker, b"\xff"), (tmp, b"temp"), (src, SRC_BYTES), (backup, SRC_BYTES)):
                        self.assertEqual(p.read_bytes(), data)

    def test_moved_tree_and_renamed_child(self):
        root = self.tmp / "Media"
        child = root / "Trip"
        for rel, where in (("Trip_orig/a.mp4", "backup"), ("Trip/BK/b.mp4", "backup"),
                           ("Storage/c.mp4", "archive")):
            p = self.write(root / rel, SRC_BYTES)
            (child / ".av1batch").mkdir(parents=True, exist_ok=True)
            av1batch.Originals(child / ".av1batch").record(p.name, where, p, len(SRC_BYTES))
        child.rename(root / "Journey")
        root.rename(self.tmp / "Moved")
        moved = self.tmp / "Moved"
        self.write(moved / "new.mp4", SRC_BYTES)
        out = self.cli(moved, "--dry-run")
        self.assertIn("1 files to process", out)
        self.assertIn("3 video files left out", out)
        self.assertIn("possible", out)

    def test_all_recorded_paths_are_protected_but_a_neighbour_remains_input(self):
        root = self.tmp / "Media"
        work = root / "Trip/.av1batch"
        work.mkdir(parents=True)
        ledger = av1batch.Originals(work)
        for folder, where in (("BK", "backup"), ("Archive", "archive")):
            p = self.write(root / folder / "clip.mp4", SRC_BYTES)
            ledger.record(p.name, where, p, 1)
        self.write(root / "New/clip.mp4", SRC_BYTES)
        out = self.cli(root, "--dry-run")
        self.assertIn("2 video files left out", out)
        self.assertIn("1 files to process", out)
        self.assertIn(" GB  " + str(Path("New/clip.mp4")), out)

    def test_archive_and_recovery_leave_child_records_and_originals_in_place(self):
        root = self.tmp / "Media"
        backup = root / "BK"
        work = backup / "Trip/.av1batch"
        work.mkdir(parents=True)
        kept = self.write(backup / "x.mp4", SRC_BYTES)
        aside = self.write(backup / "y.mp4.av1arch-1234abcd", SRC_BYTES)
        for p in (kept, aside):
            av1batch.Originals(work).record(p.name, "backup", p, len(SRC_BYTES))
        before = (work / "originals.tsv").read_bytes()
        self.write(backup / "other.mp4", SRC_BYTES)
        sent = self.archive_pass(root, "--backup-dir", backup)
        self.assertEqual(sent, ["other.mp4"])
        self.assertEqual((work / "originals.tsv").read_bytes(), before)
        self.assertEqual(kept.read_bytes(), SRC_BYTES)
        self.assertEqual(aside.read_bytes(), SRC_BYTES)

    def test_multiple_levels_duplicates_and_collection(self):
        modes = (("--dry-run", "--delete-dups"), ("--find-dups",), ("--delete-dups", "--collect-vr"))
        for i, mode in enumerate(modes):
            with self.subTest(mode=mode):
                root = self.tmp / str(i)
                self.write(root / "a.mp4", SRC_BYTES)
                for sub, where, name in (("Trip", "backup", "Trip_orig/a.mp4"),
                                         ("Trip/Day", "backup", "BK/a.mp4"),
                                         ("Other", "archive", "VR/B/ABC-123-p2.mp4")):
                    work = root / sub / ".av1batch"
                    work.mkdir(parents=True)
                    p = self.write(root / name, SRC_BYTES)
                    av1batch.Originals(work).record(p.name, where, p, len(SRC_BYTES))
                self.write(root / "VR/A/ABC-123-p1.mp4", SRC_BYTES)
                out = self.cli(root, *mode, "--skip-codec", "h264")
                self.assertIn("3 video files left out as kept originals", out)
                self.assertIn("3 files left out for safety", out)
                if "--collect-vr" in mode:
                    self.assertIn("collect: skipped", out)
                    self.assertIn("delete-dups: skipped", out)
                report = (root / ".av1batch/duplicates.tsv").read_text(encoding="utf-8")
                for name in ("Trip_orig/a.mp4", "BK/a.mp4", "VR/B/ABC-123-p2.mp4"):
                    self.assertNotIn(name, report)
                    self.assertEqual((root / name).read_bytes(), SRC_BYTES)
                self.assertTrue((root / "a.mp4").exists())

    def test_parent_first_does_not_hide_new_child_input(self):
        root = self.tmp / "Media"
        child = root / "Trip"
        self.write(child / "a.mp4", SRC_BYTES)
        self.cli(root)
        self.write(child / "b.mp4", SRC_BYTES)
        self.cli(child)
        self.assertEqual((self.tmp / "Media_orig/Trip/a.mp4").read_bytes(), SRC_BYTES)
        self.assertEqual((root / "Trip_orig/b.mp4").read_bytes(), SRC_BYTES)
        self.assertIn("0 files to process", self.cli(root, "--dry-run"))

    def test_alias_of_recorded_folder(self):
        root = self.tmp / "Media"
        original = self.write(root / "Storage/a.mp4", SRC_BYTES)
        work = root / "Trip/.av1batch"
        work.mkdir(parents=True)
        link = root / "alias"
        junction(link, original.parent)
        self.addCleanup(remove_junction, link)
        path = link / original.name
        if os.name == "nt":
            path = "\\\\?\\" + str(path).upper()
        av1batch.Originals(work).record(original.name, "backup", path, len(SRC_BYTES))
        out = self.cli(root, "--dry-run")
        self.assertIn("0 files to process", out)
        self.assertIn("Storage/a.mp4 (Trip/.av1batch/originals.tsv)", out)

    def test_recorded_share(self):
        if not share_reaches(self.tmp):
            self.skipTest("needs the local administrative share")
        root = self.tmp / "Media"
        original = self.write(root / "Storage/a.mp4", SRC_BYTES)
        work = root / "Trip/.av1batch"
        work.mkdir(parents=True)
        av1batch.Originals(work).record(original.name, "backup", share_of(original, "long"), len(SRC_BYTES))
        out = self.cli(root, "--dry-run")
        self.assertIn("0 files to process", out)
        self.assertIn("Storage/a.mp4 (Trip/.av1batch/originals.tsv)", out)

    def test_ordinary_inputs_match_main(self):
        # --dry-run lists captured on main (4023259). No git history needed in a shallow CI checkout.
        for i, (paths, expected) in enumerate((
            (["a.mp4", "Trip/b.mp4", "Trip_orig/a.mp4"], ["Trip_orig/a.mp4", "Trip/b.mp4", "a.mp4"]),
            (["old_orig/a.MKV", "other/deep/b.avi", "a.txt", "._b.mp4"], ["other/deep/b.avi", "old_orig/a.MKV"]),
            ([".av1batch/a.mp4", "av1batch-trial/b.mp4", "x/a.mp4", "BK/b.mp4"], ["x/a.mp4"]),
            (["a.av1tmp.mkv", "b.AV1TMP.MKV", "x.mp4"], ["x.mp4", "b.AV1TMP.MKV"]),
            (["Trip_orig/z.mp4", "Trip/Day/old_orig/a.ts", "Trip/Day/b.mov"],
             ["Trip/Day/b.mov", "Trip/Day/old_orig/a.ts", "Trip_orig/z.mp4"]),
        )):
            with self.subTest(paths=paths):
                root = self.tmp / str(i)
                for n, name in enumerate(paths):
                    self.write(root / name, SRC_BYTES + bytes(n))
                out = self.cli(root, "--dry-run", "--backup-dir", root / "BK")
                self.assertEqual([Path(p).as_posix() for p in re.findall(r" GB  (.*)", out)], expected)

    @unittest.skipUnless(REAL, NEEDS_REAL)
    def test_real_child_and_parent_conversions(self):
        root = self.tmp / "Media"
        child = root / "Trip"
        child.mkdir(parents=True)
        make("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3", *X264, "-qp", "0", child / "clip.mp4")
        data = (child / "clip.mp4").read_bytes()
        self.assertGreater(len(data), av1batch.MIN_BYTES)
        for folder in (child, root):
            if folder == root:
                self.write(root / "new.mp4", data)
            code, out = run_script(folder, *CONV, "--preset", "12")
            self.assertEqual(code, 0, out)
            self.assertIn("Result: 1 converted", out)
            self.assertEqual((root / "Trip_orig/clip.mp4").read_bytes(), data)
        self.assertTrue((root / "new.mkv").is_file())
        self.assertFalse((root / "Trip_orig/clip.mkv").exists())
        self.assertFalse((self.tmp / "Media_orig/Trip_orig").exists())
