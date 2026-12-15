"""PR #55 review 2: the invariant of #52's fix, over combinations instead of one case at a time.

    The fix never deletes or moves a file that main (f934484, before #52) did not delete or move.

Each combination builds one synthetic tree twice and runs main()'s two versions on it in this process: main's script as
it was (tests/reference/av1batch_f934484.py, byte for byte but for the made-up release codes in one comment) and the
script now. No ffmpeg: every file is skipped by --skip-codec h264, so what a version would convert (and, with --delete-original, delete) is the list it picks to
process (vr_groups_first's result), and what it deletes or moves (--delete-dups, --collect-vr) is read from the tree.
The files the fix took away from their paths must be within main's, and its list within main's list and the files
main took away (a file main deleted as a copy may be one the fix keeps, as it leaves the other copy out, and
processes: review 3). And where the records give 8.3 short names (#56), the fix does no more, by the same rule, than
where they give the same files' long names: the combination is run a third time with long names, on Windows. (It may
do less: a short name such as ABC-12~1.MP4 recurs in other folders, and a folder that cannot be told from the recorded
one leaves such a file out too.) And a run with --delete-dups that leaves any file out for safety deletes nothing
(PR #60 review 2: 'delete-dups: skipped this run').

Axes: the VR layout (LAYOUTS: which file the record names, a part of the group or a video outside it with a
part's bytes), how root, --backup-dir and the paths originals.tsv records are written (drive C:\\, its \\\\?\\ form, this PC's
administrative share \\\\localhost\\C$, its \\\\?\\UNC form; drive only where the share does not reach the temp
folder), an earlier conversion or none, the file names the records give (as they are, or each file's 8.3 short name where its volume gives one: #56),
no folder numbers (st_ino 0), the share failing (from the first reading, after two readings, with a network
error number, only at the recorded folders, or no access there), a record or none, the backup folder (inside root,
outside it, a missing one, the default) and the options. A fixed seed picks CI's sample (of its 72, 16 from focused(), review 3's case, and 16
from focused_history(): an earlier conversion, a done row in state.tsv with its output and its original in the backup
folder, whose bytes x.mp4 and the recorded BK\\a.mp4 have, PR #60 review 1's case);
AV1BATCH_INVARIANT_N picks a plain sample of N (all: every combination), AV1BATCH_INVARIANT_SEED its seed. A violation names its combination.
"""
import contextlib, hashlib, importlib.util, io, itertools, os, random, re, shutil, sys, tempfile, unittest
from pathlib import Path
from stat import S_ISDIR
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_file_loss import av1batch, fake_probe, fake_run, reading_a_folder_number, share_of, share_reaches, short_of  # noqa
import test_overlap  # noqa: E402

REFERENCE = HERE / "reference" / "av1batch_f934484.py"  # main's script before #52, its code unchanged


def load_reference():
    spec = importlib.util.spec_from_file_location("av1batch_f934484", REFERENCE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FORMS = ("drive", "ext", "share", "longshare")
FAULTS = ("none", "down", "after2", "after2-53", "folders", "denied")
BACKUPS = ("inside", "outside", "missing", "default")
NAMES = ("long", "short")  # the file names the records give: as they are, or each file's 8.3 short name (#56)
OPTIONS = (("--delete-original",), ("--delete-dups",), ("--delete-original", "--delete-vr-original"),
           ("--collect-vr",), ("--collect-vr", "--delete-dups"), ())
P = "ABC-123-p{}.mp4"
# VR group ABC-123: (the part recorded in VR\A beside part 3, the parts in VR\B). The second is review 2's finding 2,
# where VR\A and VR\B hold two each once the recorded part is kept
# "other1" is review 3's: the record names VR\other.mp4, outside the group, which has part 1's bytes, so a run that
# leaves it out keeps part 1 where --delete-dups before #52 deleted it as other's copy
LAYOUTS = {"rec5": (5, (1, 2, 4), "part"), "rec1": (1, (2, 4), "part"), "other1": (1, (2, 4), "other")}


def spell(p, form):
    """p (a drive path) as written in one form."""
    if form == "ext":
        return Path("\\\\?\\" + str(p))
    if form in ("share", "longshare"):
        return share_of(p, "long" if form == "longshare" else "plain")
    return Path(p)


def norm_share(p):
    """A share path as compared (\\\\server\\share\\x, case folded), or None for any other path."""
    s = os.path.normcase(os.fspath(p)).rstrip("\\")
    if s.startswith("\\\\?\\unc\\"):
        s = "\\\\" + s[8:]
    return s if re.match(r"\\\\[^?.\\][^\\]*\\[^\\]+", s) else None


def blob(tag, n=3000):
    """Distinct bytes for one file, above the floor the runs here use (MIN_BYTES 1000)."""
    return (hashlib.sha256(tag.encode()).digest() * (n // 32 + 1))[:n]


KEYS = ("layout", "root_form", "backup_form", "ledger_form", "zero", "fault", "ledger", "backup", "options", "names",
        "history")


class Combo:
    def __init__(self, layout, root_form, backup_form, ledger_form, zero, fault, ledger, backup, options, names="long",
                 history=False):
        self.layout, self.root_form, self.backup_form, self.ledger_form = layout, root_form, backup_form, ledger_form
        self.zero, self.fault, self.ledger, self.backup, self.options = zero, fault, ledger, backup, options
        self.names, self.history = names, history

    def __str__(self):
        return (f"vr={self.layout} root={self.root_form} backup-dir={self.backup_form}({self.backup}) records={self.ledger_form}"
                f"{'' if self.ledger else '(none)'} names={self.names} zero={self.zero} fault={self.fault} "
                f"options={' '.join(self.options) or '(backup run)'}{' history' if self.history else ''}")

    def build(self, base):
        """The tree, as an earlier run with the backup folder V\\BK and one with V\\VR\\A would have left it, the paths
        of the files the records name (as snapshot() names them), and the argument list."""
        v = base / "V"
        rec, in_b, recorded = LAYOUTS[self.layout]
        files = {"a.mp4": "a", "x.mp4": "orig-a", "BK/a.mp4": "orig-a", "sub/b.mp4": "b", "VR/other.mp4": "orig-part",
                 "VR/A/" + P.format(rec): "orig-part", "VR/A/" + P.format(3): "p3"}
        files.update({"VR/B/" + P.format(n): f"p{n}" for n in in_b})
        for rel, tag in files.items():
            (v / rel).parent.mkdir(parents=True, exist_ok=True)
            (v / rel).write_bytes(blob(tag))
        if self.ledger:
            (v / ".av1batch").mkdir()
            rows = [("a.mp4", v / "BK" / "a.mp4"), (P.format(rec), v / "VR" / "A" / P.format(rec)) if recorded == "part"
                    else ("other.mp4", v / "VR" / "other.mp4")]
            name = lambda p: (self.names == "short" and short_of(p)) or p.name  # the long name where it has no other
            (v / ".av1batch" / "originals.tsv").write_text(
                "".join(f"{rel}\tbackup\t{spell(p.parent, self.ledger_form) / name(p)}\t{p.stat().st_size}\t"
                        f"{p.stat().st_mtime_ns}\n" for rel, p in rows), encoding="utf-8")
        if self.backup == "outside":
            (base / "OUT").mkdir()
        if self.history:  # an earlier conversion of D\x.mp4 from x.mp4's bytes (PR #60 review 1): done, output, original
            (v / ".av1batch").mkdir(exist_ok=True)
            (v / ".av1batch" / "state.tsv").write_text(f"D/x.mp4\tdone\t{len(blob('orig-a'))}\t3000\t1.0\t1\t\n",
                                                      encoding="utf-8")
            (v / "D").mkdir()
            (v / "D" / "x.mkv").write_bytes(blob("out-x"))
            kept_in = {"inside": v / "BK", "outside": base / "OUT", "default": base / "V_orig"}.get(self.backup)
            if kept_in:  # the original in this run's backup folder ('missing': no folder, no original)
                (kept_in / "D").mkdir(parents=True, exist_ok=True)
                (kept_in / "D" / "x.mp4").write_bytes(blob("orig-a"))
        argv = [spell(v, self.root_form)]
        if self.backup != "default":
            argv += ["--backup-dir", spell(v / "BK" if self.backup == "inside" else base / "OUT", self.backup_form)]
        named = {"V/" + p.relative_to(v).as_posix() for _, p in rows} if self.ledger else set()
        return v, named, argv + ["--skip-codec", "h264", *self.options]

    def stat(self, recorded):
        """os.stat with this combination's faults, where the script reads a folder's number only."""
        real_stat, reads = os.stat, [0]
        recorded = {norm_share(spell(p, "share")) for p in recorded}

        def stat(p, *a, **kw):
            if reading_a_folder_number():
                s = norm_share(p)
                if s and self.fault != "none":
                    down = {"down": True, "folders": s in recorded, "denied": s in recorded}.get(self.fault)
                    if down is None:  # after2, after2-53: the first two readings by the share answer
                        reads[0] += 1
                        down = reads[0] > 2
                    if down:
                        if self.fault == "denied":
                            raise PermissionError(13, "Access is denied", os.fspath(p))
                        if self.fault == "after2-53":
                            raise OSError(0, "The network path was not found", os.fspath(p), 53)
                        raise FileNotFoundError(2, "The system cannot find the path specified", os.fspath(p))
                st = real_stat(p, *a, **kw)
                if self.zero and S_ISDIR(st.st_mode):
                    st = os.stat_result((st.st_mode, 0, st.st_dev) + tuple(st)[3:10])
                return st
            return real_stat(p, *a, **kw)
        return stat


def snapshot(base):
    """rel path -> SHA-256 of every file under base (links not followed), the script's own folder left out."""
    out = {}
    for d, dirs, names in os.walk(base):
        dirs[:] = [n for n in dirs if n != ".av1batch" and not os.path.islink(os.path.join(d, n))]
        for n in names:
            p = os.path.join(d, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, base).replace(os.sep, "/")] = hashlib.sha256(f.read()).hexdigest()
    return out


def run(mod, combo, base):
    """(paths picked to process, paths taken away or changed, the files the records name, output) of one version on a
    fresh tree at base."""
    v, recorded, argv = combo.build(base)
    before = snapshot(base)
    picked = []
    real_first = mod.vr_groups_first

    def first(files, root, state):
        todo = real_first(files, root, state)
        picked.extend("V/" + p.relative_to(root).as_posix() for p in todo)  # as snapshot() names them
        return todo
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["av1batch.py", *map(str, argv), "--encoder", "svt", "--no-estimate",
                                         "--min-free-gb", "0"]), \
            mock.patch.object(mod.subprocess, "run", fake_run), mock.patch.object(mod, "probe", fake_probe), \
            mock.patch.object(mod, "run_ffmpeg", lambda *a: 1), mock.patch.object(mod, "extract_covers", lambda *a: []), \
            mock.patch.object(mod, "decode_errors", lambda *a: None), mock.patch.object(mod, "MIN_BYTES", 1000), \
            mock.patch.object(mod, "vr_groups_first", first), \
            mock.patch.object(mod.os, "stat", combo.stat([v / "BK", v / "VR" / ("A" if LAYOUTS[combo.layout][2] == "part" else "")])), \
            contextlib.redirect_stdout(out):
        try:
            mod.main()
        except SystemExit:
            pass
        finally:
            mod.RUN_LOG = None
    after = snapshot(base)
    taken = {p for p in before if after.get(p) != before[p]}
    return set(picked), taken, recorded, out.getvalue()


def combos():
    forms = FORMS if share_reaches(Path(tempfile.gettempdir()).resolve()) else ("drive",)
    return [Combo(*c) for c in itertools.product(LAYOUTS, forms, forms, forms, (False, True), FAULTS, (True, False), BACKUPS,
                                                 OPTIONS, NAMES, (False, True))]


def focused(c):
    """Review 3's case: a file outside the VR group, with a part's bytes, left out by a run that deletes copies and
    gathers VR groups."""
    return c.layout == "other1" and "--collect-vr" in c.options and "--delete-dups" in c.options


def focused_history(c):
    """PR #60 review 1's case: an earlier conversion whose original has the bytes of x.mp4 and of the recorded BK\\a.mp4,
    in a run that deletes copies with a record."""
    return c.history and c.ledger and "--delete-dups" in c.options


FOCUSED = (focused, focused_history)


class FixDoesNoMoreThanMain(unittest.TestCase):
    SAMPLE, FOCUS = 72, 16  # CI's share of the combinations, picked with a fixed seed: FOCUS of them from each focused()

    def test_fix_deletes_and_moves_no_file_main_does_not(self):
        everything = combos()
        n = os.environ.get("AV1BATCH_INVARIANT_N")
        pick = random.Random(int(os.environ.get("AV1BATCH_INVARIANT_SEED", "52")))
        if n == "all":
            chosen = everything
        elif n:  # a plain sample of n
            chosen = pick.sample(everything, min(int(n), len(everything)))
        else:
            chosen = []
            for f in FOCUSED:
                focus = [c for c in everything if f(c) and c not in chosen]
                chosen += pick.sample(focus, min(self.FOCUS, len(focus)))
            chosen += pick.sample([c for c in everything if not any(f(c) for f in FOCUSED)], self.SAMPLE - len(chosen))
        ref = load_reference()
        tmp = Path(tempfile.mkdtemp(prefix="av1batch-inv-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        violations, failed = [], []
        for i, combo in enumerate(chosen):
            try:
                main_picked, main_taken, _, _ = run(ref, combo, tmp / f"{i}m")
            except Exception as e:  # main's own errors: not compared, counted below
                failed.append(f"{combo}: main raised {e!r}")
                continue
            picked, taken, recorded, out = run(av1batch, combo, tmp / f"{i}f")
            more = sorted(picked - main_picked - main_taken), sorted(taken - main_taken)
            if any(more):
                violations.append(f"{combo}\n    picked beyond main: {more[0]}\n    deleted or moved beyond main: "
                                  f"{more[1]}\n{out}")
            # a run that leaves any file out for safety deletes no copy (#56, PR #60 review 2) and, as nothing is
            # converted here and it gathers no VR group, takes no file from its path
            held = "left out as kept originals" in out or "left out: cannot tell" in out
            if "--delete-dups" in combo.options and held and (taken or "dup: deleted" in out
                                                               or "delete-dups: skipped this run" not in out):
                violations.append(f"{combo}\n    a file left out, yet copies deleted or no skip: {sorted(taken)}\n{out}")
            if combo.names == "short" and combo.ledger and os.name == "nt":
                long = Combo(**{**{k: getattr(combo, k) for k in KEYS}, "names": "long"})
                long_picked, long_taken, _, _ = run(av1batch, long, tmp / f"{i}l")
                beyond = sorted(picked - long_picked - long_taken), sorted(taken - long_taken)
                if any(beyond):
                    violations.append(f"{combo}\n    picked beyond long names: {beyond[0]}\n    deleted or moved beyond "
                                      f"long names: {beyond[1]}\n{out}")
        sys.stderr.write(f"\ninvariant: {len(chosen)} combinations of {len(everything)}, {len(violations)} "
                         f"violations, {len(failed)} where main raised\n")
        self.assertEqual(violations, [], "\n".join(violations[:5]))
        self.assertLess(len(failed), max(1, len(chosen) // 10), "\n".join(failed[:5]))


# ---- #57: two runs at once ---------------------------------------------------------------------------------------
# Another invariant, over runs that overlap: whatever two runs on one folder do at once, every original is still at its
# path, or where a row of originals.tsv names it, or deleted (--delete-original) with its whole output at its .mkv
# name. Each combination is two processes of the script (test_overlap.overlap, with the stand-ins of
# tests/overlap_site): A converts sub/a.mp4 by the folder written one way and waits at one moment; B starts then, by
# the same folder or the folder below (sub) written another way, with the same options; then A goes on. Axes: the
# options (MODES), how A and B write the folder (OVERLAP_FORMS: drive only where the share does not reach the temp
# folder), the moment A waits at (PAUSES; strict only with --delete-original, move only in a run that backs up), what
# B's encode does (FATES: ends, is killed with its output empty, holds its output open), and B's folder (TARGETS). A
# fixed seed picks CI's sample, the issue's two paths among it; AV1BATCH_OVERLAP_N picks a plain sample of N (all:
# every combination), AV1BATCH_OVERLAP_SEED its seed. test_overlap's AV1BATCH_OVERLAP_SCRIPT runs another copy of the
# script (main's, to count what it loses).
MODES = {"delete": ("--delete-original",), "backup": (), "inside": ("--backup-dir", "BK"), "outside": ("--backup-dir", "OUT")}
OVERLAP_FORMS = ("drive", "ext", "share", "longshare")
PAUSES = ("encode", "decode", "strict", "move")
FATES = ("run", "kill", "hold")
TARGETS = ("same", "below")


class Pair:
    def __init__(self, mode, a_form, b_form, pause, fate, target):
        self.mode, self.a_form, self.b_form, self.pause, self.fate, self.target = mode, a_form, b_form, pause, fate, target

    def __str__(self):
        return (f"{self.mode} A={self.a_form} B={self.b_form}({self.target}) A waits at {self.pause}, B's encode "
                f"{self.fate}")

    def argv(self, base, form, folder):
        at = {"BK": base / "V" / "BK", "OUT": base / "OUT"}  # the backup folders, written as the folder is
        opts = [spell(at[o], form) if o in at else o for o in MODES[self.mode]]
        return [spell(folder, form), "--encoder", "svt", "--no-estimate", "--min-free-gb", "0", *opts]

    def run(self, base):
        """The findings of test_overlap.lost after the two runs on a fresh tree at base, and both outputs."""
        v = base / "V"
        src = v / "sub" / "a.mp4"
        src.parent.mkdir(parents=True)
        src.write_bytes(test_overlap.SRC_BYTES)
        (base / "OUT").mkdir()
        a_code, a_out, b_code, b_out, waited = test_overlap.overlap(
            base / "run", self.argv(base, self.a_form, v), self.argv(base, self.b_form, v if self.target == "same"
                                                                       else v / "sub"), self.pause, self.fate)
        found = test_overlap.lost(base, {src: test_overlap.SRC_BYTES}, [v, v / "sub"], self.mode == "delete")
        return found, waited, f"A: exit code {a_code}\n{a_out}\nB: exit code {b_code}\n{b_out}"


def pairs():
    forms = OVERLAP_FORMS if share_reaches(Path(tempfile.gettempdir()).resolve()) else ("drive",)
    return [Pair(*c) for c in itertools.product(MODES, forms, forms, PAUSES, FATES, TARGETS)
            if (c[3] != "strict" or c[0] == "delete") and (c[3] != "move" or c[0] != "delete")]


def issue_path(c):
    """The issue's two paths: B by the share on the same folder, killed during A's strict check, or holding its output
    open as A moves the original to the backup folder."""
    return c.target == "same" and c.a_form == "drive" and c.b_form == "share" and (
        (c.mode, c.pause, c.fate) in (("delete", "strict", "kill"), ("backup", "move", "hold")))


class OverlapKeepsEveryOriginal(unittest.TestCase):
    SAMPLE = 8  # CI's share, the issue's two paths among it

    def test_two_runs_at_once_lose_no_original(self):
        everything = pairs()
        n = os.environ.get("AV1BATCH_OVERLAP_N")
        pick = random.Random(int(os.environ.get("AV1BATCH_OVERLAP_SEED", "57")))
        if n == "all":
            chosen = everything
        elif n:
            chosen = pick.sample(everything, min(int(n), len(everything)))
        else:
            chosen = [c for c in everything if issue_path(c)]
            chosen += pick.sample([c for c in everything if not issue_path(c)], self.SAMPLE - len(chosen))
        tmp = Path(tempfile.mkdtemp(prefix="av1batch-ovl-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        violations, unpaused, crashed = [], 0, []
        for i, pair in enumerate(chosen):
            found, waited, out = pair.run(tmp / str(i))
            unpaused += not waited
            if "Traceback (most recent call last)" in out:  # counted, not a violation: what it lost is in found
                crashed.append(str(pair))
            if found:
                violations.append(f"{pair}\n    " + "\n    ".join(found) + "\n" + out)
        sys.stderr.write(f"\noverlap: {len(chosen)} pairs of {len(everything)}, {len(violations)} violations, "
                         f"{unpaused} where A ended before its moment, {len(crashed)} where a run stopped with a "
                         f"traceback\n" + "".join(f"    traceback: {c}\n" for c in crashed))
        self.assertEqual(violations, [], "\n".join(violations[:3]))


if __name__ == "__main__":
    unittest.main()
