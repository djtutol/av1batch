#!/usr/bin/env python3
"""Work left for av1batch, written to <root>/.av1batch/eta_plan.json (read by status.py).

Work is counted in pixels (width x height x fps x duration), since NVENC time tracks that.
The encode rate per preset comes from finished files (pixels over encode seconds in state.tsv);
status.py adds a per-file overhead for sample estimate and verify. Probes are cached in probe_cache.json.
Rates are kept per encoder setting: NVENC presets p1..p7, SVT as svt<preset>. Pending work is classed with
the encoder of the last run, so SVT work is never timed with an NVENC rate; the plan records that encoder.
"""
import json, os, re, shutil, subprocess, sys, time

ROOT = os.path.realpath(sys.argv[1])
# same ffprobe as av1batch.py: $AV1BATCH_FFDIR, else PATH
FFPROBE = shutil.which("ffprobe", path=os.environ.get("AV1BATCH_FFDIR")) or shutil.which("ffprobe") or "ffprobe"
NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}  # no console window on Windows
WORK = os.path.join(ROOT, ".av1batch")
CACHE, PLAN = os.path.join(WORK, "probe_cache.json"), os.path.join(WORK, "eta_plan.json")
LOG, STATE = os.path.join(WORK, "av1batch.log"), os.path.join(WORK, "state.tsv")
# same file selection and skips as av1batch.py with default options
VIDEO_EXT = {".mp4", ".m4v", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg", ".webm",
             ".mts", ".m2t", ".trp", ".tp", ".3gp", ".3g2", ".asf", ".ogv", ".f4v"}
FINAL = {"done", "skip_av1", "skip_ratio", "skip_conflict", "skip_noprobe", "fail"}
SKIP_CODECS = {"hevc", "av1"}


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=codec_name,width,height,avg_frame_rate:format=duration", "-of", "json", path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **NOWIN)
    try:
        j = json.loads(r.stdout)
        s = j["streams"][0]
        n, d = (s.get("avg_frame_rate") or "0/1").split("/")
        fps = float(n) / float(d) if float(d) else 0
        return [s.get("codec_name"), int(s.get("width") or 0), int(s.get("height") or 0),
                fps if 0 < fps < 300 else 30.0, float(j["format"].get("duration") or 0)]
    except (ValueError, KeyError, IndexError):
        return None


def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def run_encoder(lines):
    """(encoder, svt preset) of the last run, from its 'encoder=' line; NVENC before any run (the old default)."""
    enc, preset = "nvenc", "6"
    for l in lines:
        m = re.match(r"\s*encoder=(\w+)", l[20:])
        if m:
            enc = m.group(1)
            pm = re.search(r"\bpreset=(\d+)", l)
            preset = pm.group(1) if pm else "6"
    return enc, preset


def main():
    try:
        cache = json.load(open(CACHE, encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    state, enc_secs = {}, {}
    try:
        for line in open(STATE, encoding="utf-8"):
            p = line.rstrip("\n").split("\t")
            if len(p) >= 2:
                state[p[0]] = p[1]
            if len(p) >= 6 and p[1] == "done":
                enc_secs[p[0]] = float(p[5] or 0)
    except OSError:
        pass

    files = []
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d != ".av1batch"]
        for f in fn:
            if os.path.splitext(f)[1].lower() in VIDEO_EXT and not f.startswith("._") and not f.endswith(".av1tmp.mkv"):
                files.append(os.path.join(dp, f))

    def info(path):
        """Cached probe, keyed by path relative to root; redone when size or mtime change."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")  # keys as in state.tsv, on every OS
        c = cache.get(rel)
        if not c or c[0] != st.st_size or c[1] != int(st.st_mtime):
            pr = probe(path)
            c = cache[rel] = [st.st_size, int(st.st_mtime), *(pr or [None, 0, 0, 0, 0])]
        return c

    try:
        lines = open(LOG, encoding="utf-8").read().splitlines()
    except OSError:
        lines = []
    encoder, svt_preset = run_encoder(lines)
    work = {}  # rel -> [pixels, preset, size in GB]
    for i, path in enumerate(files):
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        if state.get(rel) in FINAL:
            continue
        c = info(path)
        if not c or c[0] <= 1_000_000 or c[2] in SKIP_CODECS or c[2] is None:
            continue
        w, h, fps, dur = c[3:7]
        key = ("p1" if max(w, h) >= 2560 else "p2") if encoder == "nvenc" else "svt" + svt_preset
        work[rel] = [w * h * fps * dur, key, c[0] / 1e9]
        if i % 50 == 0:
            save(CACHE, cache)

    # rate per preset: preset from the log, pixels from the output .mkv, encode seconds from state.tsv
    px, secs, cur = {}, {}, None
    for l in lines:
        try:
            t = time.mktime(time.strptime(l[:19], "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            continue
        msg = l[20:]
        m = re.match(r"\[\d+/\d+\] (.*) \([\d.]+ GB\)$", msg)
        if m:
            cur = {"rel": m.group(1)}
        elif cur and ", preset p" in msg:
            cur["preset"] = msg.split()[-1]
        elif cur and ", svt preset " in msg:
            cur["preset"] = "svt" + msg.split()[-1]
        elif cur and msg.strip().startswith("done:") and "preset" in cur:
            out = os.path.join(ROOT, os.path.splitext(cur["rel"])[0] + ".mkv")
            c = info(out) if os.path.exists(out) else None
            if c and c[6] and enc_secs.get(cur["rel"]):
                pr = cur["preset"]
                px[pr] = px.get(pr, 0) + c[3] * c[4] * c[5] * c[6]
                secs[pr] = secs.get(pr, 0) + enc_secs[cur["rel"]]
            cur = None
    rate = {p: px[p] / secs[p] for p in px if secs[p] > 0}
    save(CACHE, cache)
    # the plan holds only for these encoder settings: status.py rebuilds it when the run's settings change
    save(PLAN, {"updated": time.time(), "work": work, "rate": rate, "encoder": encoder,
                "settings": encoder if encoder == "nvenc" else f"svt{svt_preset}"})


if __name__ == "__main__":
    try:
        main()
    finally:  # status.py starts a new build only when this marker is gone or stale
        try:
            os.remove(os.path.join(WORK, "eta_plan.building"))
        except OSError:
            pass
