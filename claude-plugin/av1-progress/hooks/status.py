#!/usr/bin/env python3
"""Print av1batch progress as one JSON object (read by the av1-progress pane).

Usage: status.py ROOT [--stop | --cancel]
ROOT is the folder av1batch converts. --stop creates ROOT/.av1batch/STOP (av1batch finishes
the file it is on, then stops); --cancel removes it. Runs on Windows, WSL, Linux and macOS.
"""
import errno, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.realpath(sys.argv[1]) if len(sys.argv) > 1 else ""
WORK = os.path.join(ROOT, ".av1batch")
BACKUP = ROOT.rstrip("/\\") + "_orig"  # av1batch's default backup dir; a run's backup_dir= log line overrides it
LOG, STATE = os.path.join(WORK, "av1batch.log"), os.path.join(WORK, "state.tsv")
PLAN, BUILDING = os.path.join(WORK, "eta_plan.json"), os.path.join(WORK, "eta_plan.building")
CACHE = os.path.join(WORK, "probe_cache.json")
FINAL = {"done", "skip_av1", "skip_ratio", "skip_conflict", "skip_noprobe", "fail"}
TS = "%Y-%m-%d %H:%M:%S"
IS_WIN = os.name == "nt"
# no console window flashing up for each child process on Windows
NOWIN = {"creationflags": 0x08000000} if IS_WIN else {}  # CREATE_NO_WINDOW
# same ffprobe as av1batch.py: $AV1BATCH_FFDIR, else PATH
FFPROBE = shutil.which("ffprobe", path=os.environ.get("AV1BATCH_FFDIR")) or shutil.which("ffprobe")
# a run this script cannot see as a process (av1batch in WSL, seen from Windows) still counts as
# running while its last run has no end line and a log was written within this many seconds
ACTIVE_SECS = 600


def hms(s):
    """'01:02:03.45' or '0:33:12.00' -> seconds; None when cut off or N/A."""
    try:
        h, m, sec = s.split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)
    except (AttributeError, ValueError):
        return None


def lock_held(path):
    """av1batch on Windows holds a byte lock on its lock file. Reading that byte from another
    process fails: PermissionError on Windows, EIO from WSL. Reading does not take the lock."""
    try:
        with open(path, "rb") as f:
            f.read(1)
    except PermissionError:
        return IS_WIN
    except OSError as e:
        return e.errno == errno.EIO
    return False


def lock_name(root):
    return f"av1batch-{hashlib.md5(root.encode()).hexdigest()[:12]}.lock"  # as av1batch.py names it


def is_wsl():
    return not IS_WIN and "microsoft" in os.uname().release.lower()


def win_temp():
    """Windows %TEMP% as a WSL path, cached in a file (cmd.exe takes a moment to start)."""
    cache = os.path.join(tempfile.gettempdir(), "av1-progress-wintemp")
    try:
        return open(cache, encoding="utf-8").read().strip() or None
    except OSError:
        pass
    try:
        r = subprocess.run(["cmd.exe", "/c", "echo %TEMP%"], capture_output=True, text=True, cwd="/mnt/c", timeout=10)
        w = subprocess.run(["wslpath", "-u", r.stdout.strip()], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    path = w.stdout.strip()
    if w.returncode != 0 or not os.path.isdir(path):
        return None
    open(cache, "w", encoding="utf-8").write(path)
    return path


def posix_running():
    """An av1batch.py process on this machine (Linux/WSL /proc) whose folder argument is ROOT."""
    if not os.path.isdir("/proc"):
        return False
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        if not any(os.path.basename(a) == "av1batch.py" for a in args) or {"--dry-run", "--find-dups"} & set(args):
            continue
        if any(a and not a.startswith("-") and os.path.realpath(os.path.join(cwd, a)) == ROOT for a in args):
            return True
    return False


def running():
    """'here' (a run on this machine and OS), 'Windows' (a Windows run seen from WSL) or None."""
    if IS_WIN:
        return "here" if lock_held(os.path.join(tempfile.gettempdir(), lock_name(ROOT))) else None
    if posix_running():
        return "here"
    m = re.match(r"/mnt/([a-z])(/.*)?$", ROOT)
    temp = win_temp() if m and is_wsl() else None
    if temp:
        win_root = m.group(1).upper() + ":\\" + (m.group(2) or "").lstrip("/").replace("/", "\\")
        if lock_held(os.path.join(temp, lock_name(win_root))):
            return "Windows"
    return None


def here_path(p):
    """A path from the log as this system sees it: a run in Windows logs D:\\x, one in WSL /mnt/d/x."""
    m = re.match(r"([A-Za-z]):[\\/]*(.*)$", p)
    if m and not IS_WIN:
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
    m = re.match(r"/mnt/([a-z])(?:/(.*))?$", p)
    if m and IS_WIN:
        return m.group(1).upper() + ":\\" + (m.group(2) or "").replace("/", "\\")
    return p


def reachable(path):
    """True when the drive of path can be looked at from here: in WSL an unmounted E: has no /mnt/e mount."""
    if IS_WIN:
        drive = os.path.splitdrive(path)[0]
        return not drive or os.path.isdir(drive + "\\")
    m = re.match(r"(/mnt/[a-z])(/|$)", path)
    return os.path.ismount(m.group(1)) if m else True


def read_ledger():
    """originals.tsv from av1batch: rel -> (deleted|backup|archive|source, path, size); the last row per rel counts."""
    out = {}
    try:
        for line in open(os.path.join(WORK, "originals.tsv"), encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if len(p) >= 4:
                out[p[0]] = (p[1], p[2], int(p[3] or 0))
    except (OSError, ValueError):
        pass
    return out


def originals(converted, ledger, backups):
    """Where the originals of the converted files are, as far as can be checked now. converted: rel -> source
    bytes. A location recorded in originals.tsv is looked at; a row from before that file (no record) is
    looked for in the backup folders the log names. Not counted as kept: deleted, missing at the recorded
    place, or unknown (drive not reachable, or an old row found in no backup folder)."""
    t = {k: 0 for k in ("kept_files", "kept_gb", "kept_same_gb", "kept_same_files", "kept_other_files",
                        "archived_files", "archived_gb",
                        "missing_files", "unknown_files", "unknown_gb")}
    try:
        root_dev = os.stat(ROOT).st_dev
    except OSError:
        root_dev = None

    def add(kind, size, path=None):
        t[kind + "_files"] += 1
        if kind + "_gb" in t:
            t[kind + "_gb"] += size / 1e9
        if kind == "kept":  # same drive, another drive, or (neither counted) a drive that cannot be identified
            try:
                dev = os.stat(path).st_dev
            except OSError:
                return
            if root_dev is None:
                return
            if dev == root_dev:
                t["kept_same_files"] += 1
                t["kept_same_gb"] += size / 1e9
            else:
                t["kept_other_files"] += 1
    for rel, size in converted.items():
        rec = ledger.get(rel)
        if rec:
            where, path, rec_size = rec
            if where == "deleted":
                continue
            path = here_path(path)
            if not reachable(path):
                add("unknown", size)
            elif os.path.isfile(path) and os.path.getsize(path) == rec_size:  # another file there is not it
                add("kept" if where in ("backup", "source") else "archived", size, path)  # source: left in place
            else:
                add("missing", size)
            continue
        found = next((os.path.join(b, rel) for b in backups if os.path.isfile(os.path.join(b, rel))), None)
        if found:
            add("kept", size, found)
        else:
            add("unknown", size)
    return t


def run_encoder(log):
    """(encoder, svt preset) of the last run, from its 'encoder=' line; ('nvenc', None) before any run."""
    enc, preset = "nvenc", None
    for _, msg in log:
        m = re.match(r"\s*encoder=(\w+)", msg)
        if m:
            enc = m.group(1)
            pm = re.search(r"\bpreset=(\d+)", msg)
            preset = pm.group(1) if pm else None
    return enc, preset


def read_log():
    try:
        lines = open(LOG, encoding="utf-8").read().splitlines()
    except OSError:
        return []
    out = []
    for l in lines:
        try:
            out.append((time.mktime(time.strptime(l[:19], TS)), l[20:]))
        except ValueError:
            pass
    return out


def flog_path(rel):
    """av1batch's per-file ffmpeg log (names capped at 255 bytes; Korean takes 3 bytes per char)."""
    return os.path.join(WORK, "logs", rel.replace("/", "__")[-150:].encode()[-251:].decode(errors="ignore") + ".log")


def duration(rel):
    """Source duration: eta_plan.py's probe cache, else ffprobe."""
    try:
        c = json.load(open(CACHE, encoding="utf-8")).get(rel)
        if c and c[6]:
            return float(c[6])
    except (OSError, ValueError, IndexError, TypeError):
        pass
    if not FFPROBE:
        return None
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                        os.path.join(ROOT, rel)], capture_output=True, text=True, encoding="utf-8", errors="replace", **NOWIN)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def eta(now, last, cur, encoder="nvenc", settings=None):
    """Time left for the whole run: work list from eta_plan.py (rebuilt in the background every 10 min).
    A plan made for another encoder is rebuilt. Work with no rate measured for its encoder settings (SVT
    before any SVT file finished) leaves the total unknown rather than borrowing the GPU's speed."""
    try:
        plan = json.load(open(PLAN, encoding="utf-8"))
    except (OSError, ValueError):
        plan = None
    # a plan for other encoder settings (another encoder, or another SVT preset) is not used; older plans
    # without settings were NVENC
    settings = settings or encoder
    if plan and plan.get("settings", plan.get("encoder", "nvenc")) != settings:
        plan = None
    stale = not plan or now - plan["updated"] > 600
    if not os.path.isdir(WORK):  # no run yet (a dry run makes no state folder): nothing to plan
        return None
    if stale and (not os.path.exists(BUILDING) or now - os.path.getmtime(BUILDING) > 900):
        open(BUILDING, "w").close()
        detach = {"creationflags": 0x08000000 | 0x00000200} if IS_WIN else {"start_new_session": True}  # + NEW_PROCESS_GROUP
        subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "eta_plan.py"), ROOT],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach)
    if not plan:
        return {"pending": True}
    rate = dict(plan["rate"])
    if encoder == "nvenc":  # defaults for NVENC only; nothing is assumed for the CPU encoder
        rate.setdefault("p1", 1.55e9)  # measured 4K p1 on an RTX 40 series GPU
        rate.setdefault("p2", rate["p1"] * 0.89)  # p2 measured ~11% slower than p1
    # per-file time besides encoding (sample estimate, verify): ~60 s at 11 GB in the log
    cost = lambda px, pr, gb: px / rate[pr] + 25 + 3.5 * gb
    secs, files, unknown = 0.0, 0, False
    for rel, (px, pr, gb) in plan["work"].items():
        if (rel in last and last[rel][1] in FINAL) or (cur and rel == cur["rel"]):
            continue
        files += 1
        if pr not in rate:
            unknown = True
            continue
        secs += cost(px, pr, gb)
    if unknown:
        return {"unknown": True, "files": files + (1 if cur else 0)}
    if cur:
        w = plan["work"].get(cur["rel"])
        if w and w[1] in rate:
            secs += cost(w[0], w[1], w[2]) * (1 - (cur.get("pct") or 0) / 100)
        elif cur.get("eta_s") is not None:  # the current file's own speed, from its ffmpeg log
            secs += cur["eta_s"]
        else:  # neither a rate nor a live speed: not zero seconds, but unknown
            return {"unknown": True, "files": files + 1}
        files += 1
    return {"remaining_s": secs, "files": files, "end": time.strftime("%m/%d %H:%M", time.localtime(now + secs))}


def main():
    stop = os.path.join(WORK, "STOP")
    if "--stop" in sys.argv[2:]:
        open(stop, "w").close()
    elif "--cancel" in sys.argv[2:]:
        try:
            os.remove(stop)
        except FileNotFoundError:
            pass

    now = time.time()
    log = read_log()
    res = {"running": False, "where": None, "updated": time.strftime("%H:%M:%S"), "current": None,
           "stop_pending": os.path.exists(stop)}

    # totals: last status per file in state.tsv; VR-kept files and the backup folders from the log
    vr_kept, cur_rel, backup = set(), None, BACKUP
    backups = [BACKUP]
    for _, msg in log:
        m = re.match(r"\[\d+/\d+\] (.*) \([\d.]+ GB\)$", msg)
        if m:
            cur_rel = m.group(1)
        elif "(VR, kept)" in msg and cur_rel:
            vr_kept.add(cur_rel)
        elif msg.strip().startswith("backup_dir="):
            backup = here_path(msg.strip()[len("backup_dir="):])
            if backup not in backups:
                backups.append(backup)
    last, last_done = {}, None
    try:
        for line in open(STATE, encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if len(p) >= 4:
                last[p[0]] = p
                if p[1] == "done" and not (len(p) > 6 and p[6].startswith("moved from ")):
                    last_done = p
    except OSError:
        pass
    # kept apart: the video reduction (sizes in state.tsv, all runs), where the originals are (looked up
    # now), and free space (measured now). A row --collect-vr wrote for a moved file is not a conversion.
    cnt = {"done": 0, "vr_kept": 0, "skip_ratio": 0, "fail": 0}
    src_gb = out_gb = 0
    converted = {}
    for rel, p in last.items():
        st, s, o = p[1], int(p[2] or 0), int(p[3] or 0)
        if st == "done" and not (len(p) > 6 and p[6].startswith("moved from ")):
            cnt["done"] += 1
            src_gb += s
            out_gb += o
            converted[rel] = s
            if rel in vr_kept:
                cnt["vr_kept"] += 1
        elif st in cnt and st != "done":
            cnt[st] += 1
    res["totals"] = {**cnt, **originals(converted, read_ledger(), backups),
                     "video_saved_gb": (src_gb - out_gb) / 1e9, "src_gb": src_gb / 1e9, "out_gb": out_gb / 1e9}
    res["free_gb"] = shutil.disk_usage(ROOT).free / 1e9
    # the backup drive: True when it is the folder's drive, False with its own free space, None if unknown
    res["backup_same_drive"], res["backup_free_gb"] = None, None
    try:
        if os.path.isdir(backup):
            res["backup_same_drive"] = os.stat(backup).st_dev == os.stat(ROOT).st_dev
            if not res["backup_same_drive"]:
                res["backup_free_gb"] = shutil.disk_usage(backup).free / 1e9
    except OSError:
        pass
    res["last_done"] = ({"rel": last_done[0], "src_gb": int(last_done[2] or 0) / 1e9,
                         "out_gb": int(last_done[3] or 0) / 1e9} if last_done else None)

    # current run: from its last "run start"
    starts = [i for i, (_, m) in enumerate(log) if m.startswith("=== run start")]
    run = log[starts[-1]:] if starts else []
    res["run_start"] = time.strftime("%m-%d %H:%M", time.localtime(run[0][0])) if run else None
    res["recent"] = [time.strftime("%H:%M", time.localtime(t)) + " " + m.strip()
                     for t, m in run[-7:]]
    item, ended = None, False
    for t, msg in run:
        m = re.match(r"\[(\d+)/(\d+)\] (.*) \(([\d.]+) GB\)$", msg)
        if m:
            item = {"idx": int(m.group(1)), "total": int(m.group(2)), "rel": m.group(3),
                    "size_gb": float(m.group(4)), "phase": "검사", "started": t}
        elif msg.startswith(("Finished", "Interrupted")) or "Interrupted" in msg:
            ended = True
            if item:
                item["phase"] = "끝"
        elif item:
            if "sample estimate" in msg:
                item["estimate"] = msg.split()[-1]
            elif ", preset p" in msg or ", svt preset " in msg:
                item["phase"], item["preset"], item["enc_start"] = "인코딩", msg.split()[-1], t
            elif msg.lstrip().startswith(("done:", "skip:", "keep original", "FAIL")):
                item["phase"] = "끝"
            elif msg.startswith("Stopping"):
                item["phase"] = "끝"

    where = running()
    if not where and run and not ended:
        # a run elsewhere (WSL seen from Windows): its logs keep changing. The ffmpeg log's mtime
        # stays at the time it was opened while WSL writes it on an NTFS drive, so also count the
        # moment its last stats line stands for: encode start + elapsed.
        seen = [os.path.getmtime(p) for p in (LOG, flog_path(item["rel"]) if item else LOG) if os.path.exists(p)]
        if item and item.get("enc_start"):
            try:
                with open(flog_path(item["rel"]), "rb") as f:
                    f.seek(max(0, os.path.getsize(f.name) - 8192))
                    tail = f.read().decode(errors="replace")
                el = [hms(m) for m in re.findall(r"elapsed=\s*(\d+:\d\d:\d\d\.\d\d)", tail)]
                if el and el[-1] is not None:
                    seen.append(item["enc_start"] + el[-1])
            except OSError:
                pass
        if seen and now - max(seen) < ACTIVE_SECS:
            where = "other"
    res["running"], res["where"] = where is not None, where

    if item and item["phase"] != "끝" and res["running"]:
        if item["phase"] == "인코딩":
            # the per-file ffmpeg log holds full stats lines
            flog = flog_path(item["rel"])
            try:
                with open(flog, "rb") as f:
                    f.seek(max(0, os.path.getsize(flog) - 8192))
                    tail = f.read().decode(errors="replace")
            except OSError:
                tail = ""
            g = lambda s, k: (re.search(k + r"=\s*([^\s]+)", s) or [None, None])[1]
            # last stats line with both time= and speed= complete (the newest may be cut mid-write)
            stats = [s for s in re.split(r"[\r\n]", tail)
                     if hms(g(s, "time")) is not None and re.search(r"speed=\s*[\d.]+x", s)]
            if stats:
                s = stats[-1]
                g = lambda k, s=s: (re.search(k + r"=\s*([^\s]+)", s) or [None, None])[1]
                pos = hms(g("time"))
                item.update(pos_s=pos, fps=g("fps"), speed=g("speed"), bitrate=g("bitrate"))
                dur = duration(item["rel"])
                if dur:
                    item["dur_s"] = dur
                    item["pct"] = min(100.0, pos / dur * 100)
                    sp = float((g("speed") or "0x").rstrip("x") or 0)
                    if sp > 0:
                        item["eta_s"] = (dur - pos) / sp
                        # verify + finalize after encoding: ~4 s/GB in the log
                        item["file_left_s"] = item["eta_s"] + 4 * item["size_gb"]
                        item["file_end"] = time.strftime("%H:%M", time.localtime(now + item["file_left_s"]))
                    if item["pct"] >= 99.5:
                        item["phase"] = "검증"
        item["phase_s"] = now - item.get("enc_start", item["started"])
        res["current"] = item
    enc, preset = run_encoder(log)
    res["eta"] = eta(now, last, res["current"], enc, enc if enc == "nvenc" else f"svt{preset or 6}")
    print(json.dumps(res))  # ASCII escapes: a Windows console code page cannot print every file name


if __name__ == "__main__":
    if not ROOT or not os.path.isdir(ROOT):
        sys.exit(f"folder not found: {sys.argv[1] if len(sys.argv) > 1 else '(none given)'}")
    main()
