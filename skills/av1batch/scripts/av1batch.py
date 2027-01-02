#!/usr/bin/env python3
"""Batch-convert a directory tree of videos to AV1 (MKV), in place.

Per file: encode to <name>.<lock key>-<run>.av1tmp.mkv next to the source -> verify (AV1,
duration, audio count, size ratio) -> move original to backup dir -> rename
result to <name>.mkv (mtime preserved). --delete-original is turned off in this version.
Progress is recorded in <root>/.av1batch/state.tsv, so re-running resumes.
"""
import argparse, atexit, base64, collections, errno, hashlib, itertools, json, ntpath, os, queue, re, secrets, shlex, shutil, signal, subprocess, sys, tempfile, threading, time
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt
try:
    import _winapi  # Windows: end_child waits for a process handle itself
except ImportError:
    _winapi = None
from pathlib import Path
from stat import S_ISDIR, S_ISREG

# ffmpeg/ffprobe from the folder in $AV1BATCH_FFDIR, else from PATH
FFDIR = os.environ.get("AV1BATCH_FFDIR")
FFMPEG, FFPROBE = (shutil.which(n, path=FFDIR) or n for n in ("ffmpeg", "ffprobe"))
VIDEO_EXT = {".mp4", ".m4v", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg", ".webm"}
# other video types: not converted, deleted or moved, but counted and said (#75). A type is not added to VIDEO_EXT alone:
# --delete-dups and --collect-vr would then take its files and their outputs into account, and delete or move others. And
# one film is often several files of some of these, so a file converted alone would take its part out of them: the .vob
# of a DVD (VIDEO_TS), the .mxf of a camera card (whose sound can be in files of its own)
OTHER_EXT = {".mts", ".m2t", ".trp", ".tp", ".3gp", ".3g2", ".asf", ".ogv", ".f4v", ".vob", ".mxf", ".rm", ".rmvb",
             ".divx", ".ogm", ".m1v", ".m2v", ".mpe", ".m2p", ".mpv", ".mod", ".tod", ".dv", ".qt", ".wtv", ".dvr-ms",
             ".mk3d", ".evo", ".amv", ".ivf"}
HWDEC_CODECS = {"h264", "hevc", "vp9", "av1", "mpeg2video"}
TMP_SUFFIX = ".av1tmp.mkv"
TRIAL_DIR = "av1batch-trial"  # --try outputs; a folder run leaves these folders out
# an ffmpeg whose frame count stops moving this long (a hung read or GPU driver) is killed;
# the sample-encode, test-decode and frame-count runs get it as a plain timeout
STALL_SECS = 600
# transfer/primaries of HDR and wide-gamut video; losing them makes the picture look flat
HDR_TAGS = {"smpte2084", "arib-std-b67", "bt2020"}
# ffmpeg and ffprobe write UTF-8 (JSON, file names in messages) whatever the console code page, e.g. CP949
TEXT = {"text": True, "encoding": "utf-8", "errors": "replace"}
FINAL_STATES = {"done", "skip_av1", "skip_ratio", "skip_conflict", "skip_noprobe"}
# tried again with --retry-failed. skip_noprobe: a file with sound and no video, and up to 0.5.3 also one that could not
# be read, such as a file locked or half downloaded then (now "fail": #75)
RETRY_STATES = {"fail", "skip_noprobe"}
# a folder run leaves out video files of this many bytes or less, and says how many (--try takes any size)
MIN_BYTES = 1_000_000
# exit codes: 0 finished with no failed file; 1 cannot start (setup: ffmpeg, encoder, another run, ...);
# 2 wrong arguments (argparse, or --delete-original, turned off); FAILED_EXIT finished, but a file failed (or a converted
# file's folder could not be written to the disk: an I/O error; or results could not be written to state.tsv);
# SOURCE_ERRORS_EXIT finished with no failed file, but a file was converted from a source that gave errors while it was
# read (source_errors): its original is kept, even with --delete-original; LOW_SPACE_EXIT stopped before the end, with no
# failed file, for want of free space; 130 interrupted (Ctrl+C). The first of 3, 5, 4 that holds
FAILED_EXIT = 3
SOURCE_ERRORS_EXIT = 4
LOW_SPACE_EXIT = 5
# a state.tsv another program holds open is tried this many times, this many seconds apart, before its rows are kept
# beside it (append_state)
STATE_TRIES = 10
STATE_WAIT = 0.5
# set in the background copy of a run that --detach starts: a token, never a path. Once it holds the root's lock,
# that run creates <root>/.av1batch/detach-<token>.ready (a new file only). A value of another form is ignored,
# and a run without --detach ignores it whatever it is
DETACHED_ENV = "AV1BATCH_DETACHED"
# --delete-original (with --delete-vr-original) is turned off in this version: a run given either stops before it reads
# or changes anything, and says why (delete_original_off). The code of that path stays, to be turned back on once the
# cases of #79 are fixed. Only this line turns it on: no other option or environment variable does (the tests of that
# path run a copy of this script with it set to True)
DELETE_ORIGINAL_ON = False
DELETE_ORIGINAL_ISSUE = "https://github.com/djtutol/av1batch/issues/79"
DETACH_TOKEN = re.compile(r"[0-9a-f]{12}")
# --detach waits this long for that file (the encoder test before the lock takes up to a minute per encoder)
DETACH_START_SECS = 300
DETACH_POLL_SECS = 0.2
METADATA_PACKETS = 16
RETRY_PACKETS = 300
METADATA_SCOPE = (f"Metadata checks cover stream information and the first {METADATA_PACKETS} video packets "
                  f"({RETRY_PACKETS} if no frame decodes). Later changes can be missed. "
                  "Keep originals if unsure.")


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                        "-show_chapters", str(path)], capture_output=True, **TEXT)
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout or "")
    except json.JSONDecodeError:
        return None


def read_frames(path, info, vs):
    """Only after codec exclusions. In MP4 the video sample entry already identifies the decoder, so avoid
    analysing the same packets twice. Keep stream discovery for TS, where streams appear as packets are read."""
    if "frames" not in info:
        mp4 = "mp4" in info.get("format", {}).get("format_name", "").split(",")
        info["frames"] = probe_frames(path, vs["index"], mp4 and vs.get("codec_name") in ("h264", "hevc"))


def probe_frames(path, index, known_stream=False):
    """Some HDR and caption data is only on decoded frames. Bound the work even on a dry run. Select by
    absolute index (the first video may be a cover), separately from the complete stream list above."""
    cmd = [FFPROBE, "-v", "error", "-threads", "4", "-select_streams", str(index),
           "-show_entries", "frame=interlaced_frame:frame_side_data", "-of", "json"]
    try:
        # A recording can start between keyframes. Retry once, with normal stream discovery, only on an empty sample.
        for limit in (METADATA_PACKETS, RETRY_PACKETS):
            fast = ["-nofind_stream_info"] if known_stream and limit == METADATA_PACKETS else []
            r = subprocess.run(cmd + fast + ["-read_intervals", f"%+#{limit}", str(path)],
                               capture_output=True, timeout=PROBE_TIMEOUT, **TEXT)
            if r.returncode:
                return None
            frames = json.loads(r.stdout).get("frames")
            if frames:
                return frames
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        pass
    return None


def side_data(info, vs):
    for item in [vs] + (info.get("frames") or []):
        for side in item.get("side_data_list") or []:
            yield side.get("side_data_type", "").lower(), side


def dynamic_hdr(info, vs):
    types = {name for name, _ in side_data(info, vs)}
    names = []
    if any("dovi" in t or "dolby vision" in t for t in types):
        names.append("Dolby Vision")
    if any("hdr10+" in t or "2094-40" in t for t in types):
        names.append("HDR10+")
    return " and ".join(names)


def static_hdr(info, vs):
    """Compare fields, not whole records: the AV1 bitstream uses different rational units and rounding."""
    fields = collections.defaultdict(set)
    for name, side in side_data(info, vs):
        if name == "mastering display metadata":
            fields["HDR10 mastering metadata"].update(k for k, v in side.items() if v is not None)
        elif name == "content light level metadata":
            for key in ("max_content", "max_average"):
                if side.get(key) not in (None, 0, "0"):  # zero denotes an unspecified light level
                    fields["MaxCLL/MaxFALL"].add(key)
    return fields


def rgb(vs):
    pix = vs.get("pix_fmt") or ""
    return pix.startswith(("rgb", "bgr", "gbr", "argb", "abgr", "0rgb", "0bgr", "x2rgb", "x2bgr"))


def bit_depth(vs):
    """Bits per component, including packed RGB where the number describes the whole pixel."""
    pix = vs.get("pix_fmt") or ""
    if pix.startswith(("rgba64", "bgra64", "rgb48", "bgr48", "ayuv64", "xv48")):
        return 16
    match = re.search(r"(9|10|12|14|16|32)(?:msb)?(?:le|be)$", pix)
    if match:
        return int(match[1])
    raw = str(vs.get("bits_per_raw_sample"))
    return int(raw) if raw.isdigit() else None


def source_changes(info, vs, hdr):
    """Possible changes, known before encoding. The absence of a warning is no guarantee of preservation."""
    notes = []
    if hdr:
        notes.append(f"{hdr} dynamic metadata will be lost")
    if info.get("frames") is None:
        notes.append("could not check frames for HDR metadata, interlacing or closed captions")
    pix = vs.get("pix_fmt") or ""
    tags = vs.get("tags") or {}
    if pix.startswith(("yuva", "ya", "argb", "rgba", "abgr", "bgra", "gbrap", "ayuv", "vuya", "uyva", "pal8")) \
            or any(k.lower() == "alpha_mode" and str(v) == "1" for k, v in tags.items()):
        notes.append("alpha channel (transparency) will be lost")
    if vs.get("field_order") in ("tt", "bb", "tb", "bt") or any(
            f.get("interlaced_frame") == 1 for f in info.get("frames") or []):
        notes.append("interlaced video, no deinterlacing (moving edges may show combing)")
    # MP4 chapters appear twice in ffprobe: the chapters copied by -map_chapters, and a text data stream.
    if any(s.get("codec_type") == "data" and not (info.get("chapters") and s.get("codec_name") == "bin_data"
                                                   and s.get("codec_tag_string") == "text") for s in info["streams"]):
        notes.append("data tracks (such as timecode or GPS) will be lost")
    if vs.get("closed_captions") in (1, "1") or any("closed captions" in t for t, _ in side_data(info, vs)):
        notes.append("closed captions may be lost")
    if rgb(vs):
        notes.append("RGB converted to YUV with the BT.709 matrix")
    depth = bit_depth(vs)
    if depth and depth > 10:
        notes.append(f"{depth}-bit source reduced to at most 10-bit")
    return notes


def expected_changes(info, vs):
    """Estimates to replace with the actual comparison once an output is available."""
    notes = [f"{label} present in source (may be lost)" for label in static_hdr(info, vs)]
    w, h = vs.get("width"), vs.get("height")
    if w and h and (w % 2 or h % 2):
        notes.append(f"odd size {w}x{h} may change by one pixel")
    return notes


def output_changes(info, vs, oinfo, ovs):
    notes = []
    out = static_hdr(oinfo, ovs)
    for label, fields in static_hdr(info, vs).items():
        if fields <= out[label]:
            notes.append(f"{label} present in output")
        elif not oinfo.get("frames"):
            notes.append(f"could not check {label} in output")
        else:
            notes.append(f"{label} missing in output (all or part)")
    w, h = vs.get("width"), vs.get("height")
    ow, oh = ovs.get("width"), ovs.get("height")
    if w and h and (w % 2 or h % 2):
        if not ow or not oh:
            notes.append(f"odd size {w}x{h}, could not check output size")
        elif (w, h) == (ow, oh):
            notes.append(f"odd size {w}x{h} unchanged")
        else:
            notes.append(f"odd size changed from {w}x{h} -> {ow}x{oh}")
    return notes


def source_hdr(path, info, vs, skip_codecs=()):
    """Keep stream-level HDR notices for excluded codecs without doing an extra frame probe."""
    if vs.get("codec_name") not in skip_codecs:
        read_frames(path, info, vs)
    return dynamic_hdr(info, vs)


def hdr_skip(hdr, vs, skip_codecs=()):
    reason = f"skip: {hdr} dynamic metadata would be lost."
    options = "--allow-hdr-loss" + (" --skip-codec none" if vs.get("codec_name") in skip_codecs else "")
    return f"{reason} To convert anyway use {options}"


def unknown_audio_skip(info):
    """Why a source is not converted when ffmpeg cannot name the codec of an audio track (#93), or None. ffprobe then
    leaves codec_name out of its JSON (it prints "unknown" in other formats). The MKV muxer has no ID for such a codec
    and fails to write the header, whatever the container, the tag, the video encoder or the other audio tracks. A
    codec with a name is not judged here, even one ffmpeg has no decoder for: copying needs none."""
    tracks = []
    audio = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    for n, s in enumerate(audio, 1):
        if s.get("codec_name", "unknown") == "unknown":
            tag, text = s.get("codec_tag"), s.get("codec_tag_string") or ""
            tag = "no tag" if tag in (None, "0x0000") else f"tag {tag}" + (f" {text}" if text.isalnum() else "")
            tracks.append(f"audio track {n} (stream {s.get('index', '?')}, {tag})")
    if not tracks:
        return None
    return (f"skip: ffmpeg does not know the codec of {', '.join(tracks)}, so it cannot be copied to MKV. "
            "The original is left as it is")


def show_changes(rel, notes):
    if notes:
        say(f"    Keep the original: {rel}: " + "; ".join(notes))


def video_streams(info):
    """The video streams of a probe that are not cover pictures (attached_pic)."""
    return [s for s in info.get("streams", [])
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]


def main_video(info):
    """The first video stream that is not a cover picture: the one a conversion encodes; None when there is none."""
    videos = video_streams(info)
    return videos[0] if videos else None


def multi_video_note(n):
    """Why a source with n video streams (covers not counted) is not converted: a conversion keeps one video stream,
    and the others would be lost with the original (a dashcam's front and rear cameras, multi-angle MKVs, a TS with
    several programmes)."""
    return (f"{n} video tracks: av1batch converts one video track only, so the others would be lost; the file is left "
            "as it is (not converted, original untouched)")


def seconds(v):
    """v as a number of seconds (a float), or None."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def video_end(info, vs, trusted_only=False):
    """Where video stream vs of probe info ends, in seconds from the start of the file, by the stream itself (not the
    container, which an audio track that goes on longer makes longer): the DURATION tag an MKV muxer writes for each
    track, else the stream's start and duration. None when neither is given. trusted_only: only from what the file
    itself says of the stream, in an MKV/WebM (the DURATION tag) or an MP4/MOV (the track's duration); not an estimate
    ffprobe makes (a TS, whose video may also move to another stream partway)."""
    fmt = str((info.get("format") or {}).get("format_name", ""))
    start = seconds((info.get("format") or {}).get("start_time")) or 0.0
    tag = next((v for k, v in (vs.get("tags") or {}).items() if k.upper() == "DURATION"), None)
    m = re.fullmatch(r"(\d+):(\d\d):(\d\d(?:\.\d+)?)", str(tag or "").strip())
    if m and (not trusted_only or "matroska" in fmt or "webm" in fmt):
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) - start
    if trusted_only and "mov" not in fmt and "mp4" not in fmt:
        return None
    d = seconds(vs.get("duration"))
    if not d or d <= 0:
        return None
    return (seconds(vs.get("start_time")) or 0.0) + d - start


def duration(info, vs):
    for v in (info.get("format", {}).get("duration"), vs.get("duration") if vs else None):
        try:
            if v is not None and float(v) > 0:
                return float(v)
        except ValueError:
            pass
    return None


def fps(vs):
    try:
        n, d = vs.get("avg_frame_rate", "0/0").split("/")
        f = float(n) / float(d)
        return f if 1 <= f <= 240 else 30.0
    except (ValueError, ZeroDivisionError):
        return 30.0


def state_lines(path):
    """The lines of state.tsv, split at LF, CRLF and a lone CR, as a text-mode read splits them: a file name may hold
    another line break, such as U+2028, and str.splitlines() would cut its row there (#47). [] when there is no file.
    A write that failed may have left a part of a row (append_rows), cut in the middle of a character too: a line that
    ends so is left out whole, as no result. Any other text that is not UTF-8 raises UnicodeDecodeError.
    The rows kept beside it (unsaved_rows) that it lacks follow, as they are newer; they are read first, so that rows a
    run moves into state.tsv meanwhile are not missed."""
    rows, _ = unsaved_rows(path)
    lines = []
    if path.exists():
        for line in path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n"):
            try:
                lines.append(line.decode("utf-8"))
            except UnicodeDecodeError as e:
                if e.reason != "unexpected end of data":
                    raise
    return lines + "\n".join(rows_lacking(lines, rows)).replace("\r", "\n").split("\n") if rows else lines


def unsaved_path(state_path):
    """Where rows are kept while another program holds state.tsv (append_state)."""
    return state_path.with_name("state.unsaved.tsv")


STATUSES = FINAL_STATES | RETRY_STATES | {"dup_deleted"}


def whole_row(row):
    """True for a row as append_state writes it: seven fields, each of its own form, a conversion with the MD5 of its
    output. A row cut short anywhere is not one."""
    f = row.split("\t")
    return (len(f) == 7 and bool(f[0]) and f[1] in STATUSES and all(re.fullmatch(r"\d+", f[i], re.A) for i in (2, 3, 5))
            and bool(re.fullmatch(r"(\d+\.\d{3})?", f[4], re.A)) and "\n" not in row
            and (f[1] != "done" or f[6].startswith(MOVED) or bool(re.search(r"\bout_md5=[0-9a-f]{32}\b", f[6]))))


def unsaved_rows(state_path):
    """(the whole rows kept beside state.tsv, how many lines there are not whole rows). A line with no line break after
    it, one cut short or one that is not UTF-8 is no result: it is ground for nothing, and stops nothing."""
    try:
        *lines, last = unsaved_path(state_path).read_bytes().split(b"\n")
    except FileNotFoundError:
        return [], 0
    rows, bad = [], int(bool(last))
    for line in lines:
        try:
            row = line.decode("utf-8")
        except UnicodeDecodeError:
            bad += 1
            continue
        row = row[:-1] if row.endswith("\r") else row
        if whole_row(row):
            rows.append(row)
        else:
            bad += bool(row)
    return rows, bad


def rows_lacking(lines, rows):
    """Those of rows, kept beside state.tsv, that its lines lack. A row is there when the last row of its file is the
    same, or when it is there at all and rows has a later one of its file. So rows moved in by a run that could not
    remove the file beside it, or was cut short, do not go in again."""
    there, last, final = set(lines), {}, {}
    for line in lines:
        last[line.partition("\t")[0]] = line
    for n, row in enumerate(rows):
        final[row.partition("\t")[0]] = n
    return [row for n, row in enumerate(rows) for rel in [row.partition("\t")[0]]
            if not (row in there and (last.get(rel) == row or final[rel] > n))]


def load_state(path):
    st = {}
    for line in state_lines(path):
        parts = line.split("\t")
        if len(parts) >= 2:
            st[parts[0]] = parts[1]
    return st


class StateLost(OSError):
    """A row could be written neither to state.tsv nor beside it: the run stops before its next file."""


class UnsavedLeft(OSError):
    """The rows kept beside state.tsv are in it, but the file they were in could not be removed."""


def append_rows(path, text, sync=False):
    """Add text, whole rows, to the end of state.tsv. What is in the file stays as it is, whatever fails: another program
    may have written there too. So a failed write can leave a part of a row at the end: the next one starts on a new
    line (state_unended), and the last row of a file counts. sync: on the disk itself when this returns."""
    lead = "\n" * state_unended(path)
    with path.open("a", encoding="utf-8") as f:
        f.write(lead + text)
        if sync:
            f.flush()
            sync_fd(f.fileno())


def keep_beside(path, row):
    """Write row to the file beside state.tsv: a new copy of it takes its place, so it holds whole rows only."""
    aside = unsaved_path(path)
    if not whole_row(row):  # a tab or line break in the file's name
        raise OSError("the row would not be read back whole")
    new = aside.with_name(aside.name + ".new")
    try:
        with new.open("wb") as f:
            f.write("".join(r + "\n" for r in [*unsaved_rows(path)[0], row]).encode("utf-8"))
            f.flush()
            sync_fd(f.fileno())
        os.replace(new, aside)
    except BaseException:
        try:
            new.unlink()
        except OSError:
            pass
        raise


def append_state(path, rel, status, src_size=0, out_size=0, secs=0.0, note=""):
    """Append a row to state.tsv. While another program holds the file (Excel), the row is tried for a few seconds, then
    kept in a file beside it, which every reader reads too (state_lines), and goes into state.tsv with the next row it
    takes, at the end of the run or at the start of the next one (save_rows). So the run goes on, and no later run takes
    a file handled now for a new one (#75). Raises StateLost when the row can be kept nowhere."""
    ratio = f"{out_size / src_size:.3f}" if src_size and out_size else ""
    note = re.sub(r"[\t\r\n]+", " ", note)
    row = f"{rel}\t{status}\t{src_size}\t{out_size}\t{ratio}\t{secs:.0f}\t{note}"
    aside = unsaved_path(path)
    waiting = os.path.lexists(aside)

    def keep(e):
        try:
            keep_beside(path, row)
        except OSError as e2:
            raise StateLost(f"cannot write {path} ({e}), nor {aside} ({e2}); the result of {rel} ({status}) is not "
                            "recorded") from e2
    try:
        if waiting:  # one try for each row then: the run does not wait for it again and again
            save_rows(path, row, tries=1)
        else:
            retry_state(lambda: append_rows(path, row + "\n"))
    except OSError as e:
        keep(e)
        if not waiting:
            say(f"    WARNING: cannot write {path} ({e}). Results are kept in {aside.name} beside it and the run goes "
                "on; close the program that holds it")
    except KeyboardInterrupt as e:  # while it waited
        keep(e)
        raise


def retry_state(fn, tries=None):
    """fn(), tried again while it raises OSError: another program may hold state.tsv for a moment."""
    for left in range((tries or STATE_TRIES) - 1, -1, -1):
        try:
            return fn()
        except OSError:
            if not left:
                raise
        time.sleep(STATE_WAIT)


def save_rows(path, row=None, tries=None):
    """Move the rows kept beside state.tsv (append_state) that it lacks into it, then row. Without any, only see that
    state.tsv can be written. The file beside it goes only once the disk has confirmed state.tsv with its rows, also
    those an earlier try wrote. Returns how many lines beside it were not whole rows: those are dropped. Raises OSError,
    UnsavedLeft when all is in state.tsv and only the file beside it is left (not raised with a row: it is tried again
    with the next one)."""
    aside, bad = unsaved_path(path), 0

    def write():
        nonlocal bad
        rows, bad = unsaved_rows(path)
        new = rows + ([row] if row else [])
        if rows:  # row too: an earlier try may have written it all, and failed only to sync it
            lines = path.read_text(encoding="utf-8", errors="surrogateescape").split("\n") if path.exists() else []
            new = rows_lacking(lines, new)
        if new or rows:
            append_rows(path, "".join(r + "\n" for r in new), sync=bool(rows))
        elif path.exists():
            path.open("a").close()
    retry_state(write, tries)
    try:
        aside.unlink(missing_ok=True)
    except OSError as e:
        if not row:
            raise UnsavedLeft(f"cannot remove {aside} ({e.strerror or e})") from e
    return bad


def state_unended(path):
    """True when state.tsv ends in a row cut short (no LF or CR last): a new row then starts on a new line (#47), as
    in originals.tsv. Also True when its end cannot be read (another program holds it without read sharing or locks
    its last byte, or even its size cannot be read): the row may follow a name cut short, and an empty line after a
    whole row is skipped by every reader. False when there is no file or it is empty: the row is written as before."""
    try:
        if not path.stat().st_size:
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        with path.open("rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) not in (b"\n", b"\r")
    except OSError:
        return True


# VR in a file or folder name, either
# - VR on its own ([VR] ..., _VR_, VR/, VR180): no Latin letter or digit before it and no Latin letter after it
#   (so 한글VR영상 is VR: Korean names often run VR into the word), or
# - a release code: two Latin letters or more, VR, up to two more letters, then a hyphen and a digit, or two digits
#   with no hyphen (ABCVR-123, ABCVR123, xyzvr00123, 13xyvr00123, ABCVRA-123); or VR, one to four letters, then
#   the same (VRXY-123, VRXY00123).
# DVR, driver, survival, DVR-123 or DVR2023 are not VR. Taking a file for VR only keeps its original; missing one
# deletes it under --delete-original, so a code-like name counts.
VR_NAME = re.compile(r"(?<![a-z0-9])vr(?![a-z])"
                     r"|(?<![a-z])(?:[a-z]{2,}vr[a-z]{0,2}|vr[a-z]{1,4})(?:-\d|\d{2})", re.IGNORECASE)


def is_vr(rel, vs):
    """Why a file is taken for VR, or None: a file or folder name in its path (VR_NAME), or its picture
    (2:1 side-by-side 3840 or more wide, or square 2160 or more)."""
    for part in re.split(r"[\\/]", rel):
        if VR_NAME.search(part):
            return f"name ({part})"
    w, h = int(vs.get("width") or 0), int(vs.get("height") or 0)
    if (w >= 3840 and w == 2 * h) or (w >= 2160 and w == h):
        return f"resolution ({w}x{h})"
    return None


MOVED = "moved from "  # note of a state.tsv row written for a file collect_group moved; it is not a conversion

# where each converted file's original went: rel, deleted|backup|archive|source (left at its own path), path, size,
# mtime_ns (may be empty)
ORIGINALS = "originals.tsv"


ROW_WHERE = ("deleted", "backup", "archive", "source")


def ledger_rows(text):
    """originals.tsv's text read as rows. Returns (rows, loose, unended): rows, the fields of each whole row (ended by
    a line break; 4 or 5 fields; a where of ROW_WHERE; a size, and a mtime_ns or nothing, in digits); loose, the fields
    of every other line that holds anything (cut short, or two rows run together: #57 review 2). A loose line is never
    taken as a row, and every path it may hold is kept out of the input (Originals). unended: the text does not end
    with a line break."""
    lines = text.split("\n")
    rows, loose = [], []
    for i, line in enumerate(lines):
        f = (line[:-1] if line.endswith("\r") else line).split("\t")
        if f == [""]:
            continue
        whole = (i < len(lines) - 1 and len(f) in (4, 5) and f[1] in ROW_WHERE and f[3].isdigit()
                 and (len(f) == 4 or f[4] == "" or f[4].isdigit()))
        (rows if whole else loose).append(f)
    return rows, loose, bool(text) and not text.endswith("\n")


class LedgerCut(OSError):
    """A row of originals.tsv written in part: the run stops (#57 review 2)."""


class Originals:
    """originals.tsv of one root: the last row for a rel says where its original is. A later step (the archive
    step, or setting a backup aside) advances a record only for the very backup file the record names: same
    path, size and modification time. A backup of another root sharing the backup folder, or a file that
    replaced it, is never taken for this root's original. Hold .lock from moving an original into the backup
    until its record is written, so an archive pass already running cannot record its move first."""

    def __init__(self, work=None):
        self.path = work / ORIGINALS if work else None
        self.lock = threading.RLock()
        self.held = {}  # normalised backup path -> (rel, size, mtime_ns) of originals recorded there
        # normalised path of every 'backup' row (#44) and 'archive' row (#47), any row, whatever its size and mtime
        self.kept = set()
        self.raw = collections.defaultdict(set)  # normalised path in kept -> the paths as recorded (#52)
        self.sources = {}  # recorded path -> subfolder ledger for the exclusion notice
        self.unavailable = set()  # missing child locations with a separate name and size check
        self.cut = None  # set when a row this run wrote was written in part: the run stops
        if work is None:  # read-only index of nested records
            return
        last, self.loose, self.unended = self.read(self.path)
        for rel, f in last.items():
            if f[1] == "backup" and len(f) >= 5 and f[3].isdigit() and f[4].isdigit():
                self.held[self.norm(f[2])] = (rel, int(f[3]), int(f[4]))

    def read(self, ledger):
        """Add exclusions only. Never adopt another root's backups for moving or recording (#74)."""
        last = {}
        try:  # rows end at LF (CRLF) only: a file name may hold other line breaks, such as U+2028 (#44)
            with ledger.open(encoding="utf-8", newline="") as f:
                text = f.read()
        except FileNotFoundError as e:  # a missing target of a link is not evidence of an empty subfolder record
            if self.path is None and (getattr(e, "winerror", None) in NET_ERRORS or ledger.is_symlink()):
                raise
            text = ""
        rows, loose, unended = ledger_rows(text)  # unended: the next row starts on a new line
        for f in loose:  # a row cut short or run into another: whatever path it may name stays out of the input
            for field in f:
                try:
                    if field:
                        self.keep(field, ledger)
                        self.keep(self.local("archive", field), ledger)
                except ValueError:  # not a path (a NUL in it)
                    pass
        for f in rows:
            if f[1] in ("backup", "archive") and f[2]:
                path = self.local(f[1], f[2])
                self.keep(path, ledger)
                for tag in QUARANTINE:  # a set-aside name: the name it gets back is kept out too
                    head, sep, token = path.rpartition(tag)
                    if sep and re.fullmatch(r"(\d+-)?[0-9a-f]{8}", token) and not head.endswith(("\\", "/")):
                        self.keep(head, ledger)
            last[f[0]] = f
        return last, loose, unended

    @staticmethod
    def norm(path):
        """path as compared, never as opened. Windows: \\\\?\\C:\\x, \\\\.\\C:\\x and \\\\?\\UNC\\srv\\x are compared
        as C:\\x and \\\\srv\\x (#44). The rest is read as a plain path (os.path.abspath): a trailing dot or space of
        the last name is dropped, and of a folder name inside the path a single trailing dot ('BK.' is read as 'BK'),
        while a trailing space or two dots there are kept ('BK ', 'BK..'). So a folder given as the last name must be
        compared as main() does (folder_keys), not by this alone. Not the same place as a share of the same disk
        (\\\\localhost\\C$\\x for C:\\x): main() finds that by the folder's file number (folder_id, named_in: #48)."""
        p = os.path.normcase(os.path.abspath(str(path)))
        m = os.name == "nt" and p.startswith("\\\\") and re.match(r"\\\\\?\\unc\\|\\\\[?.]\\(?=[a-z]:)", p)
        return os.path.normcase(os.path.abspath("\\\\" * m.group().endswith("unc\\") + p[m.end():])) if m else p

    def record(self, rel, where, path, size, mtime_ns=""):
        """Append a row: one unbuffered write, so nothing is left to be written later (when the file is closed, after
        a failure was already handled: #57 review). Raises OSError when it fails; the row may then be there in part or
        whole (last_row)."""
        with self.lock:
            row = "\n" * self.unended + "\t".join((rel, where, str(path), str(size), str(mtime_ns))) + "\n"
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
                try:
                    data = row.encode("utf-8")
                    n = os.write(fd, data)
                finally:
                    os.close(fd)
            except BaseException:
                self.unended = True  # what got written may end without a line break: the next row starts a new line
                raise
            if n != len(data):  # the rest is not written after it: the row stays cut short, and the run stops
                self.unended = True
                self.cut = f"{self.path}: a row was written in part ({n} of {len(data)} bytes)"
                raise LedgerCut(self.cut)
            self.unended = False
            self.noted(rel, where, path, size, mtime_ns)

    def last_row(self, rel):
        """The fields of rel's last whole row as originals.tsv holds them now, read again as a run reads it at its start
        (ledger_rows; UTF-8, strict); None when it has no row; raises OSError when the file cannot be read so."""
        try:
            with self.path.open(encoding="utf-8", newline="") as f:
                text = f.read()
        except FileNotFoundError:
            return None
        except UnicodeDecodeError as e:
            raise OSError(f"{self.path} is not UTF-8 text ({e})") from e
        rows, _, unended = ledger_rows(text)
        with self.lock:
            self.unended = unended
        last = None
        for fields in rows:
            if fields[0] == rel:
                last = fields
        return last

    def noted(self, rel, where, path, size, mtime_ns=""):
        """What this run knows of a row it has written (record), or found written (settle_move)."""
        with self.lock:
            if where == "backup":
                self.held[self.norm(path)] = (rel, size, mtime_ns)
            if where in ("backup", "archive"):
                self.keep(self.local(where, path))

    def keep(self, path, ledger=None):
        """path (a str, as a row gives it) is where an original was kept: its normalised form, and path itself."""
        k = self.norm(path)
        self.kept.add(k)
        self.raw[k].add(path)
        if ledger and self.path is None:
            self.sources[k] = ledger

    @staticmethod
    def local(where, path):
        """The path of a row: an 'archive' row's, a Windows path, as this system sees it (WSL: /mnt/<drive>/...)."""
        return str(local_path(path) if where == "archive" else path)

    def moved(self, src, where, dst, size, mtime_ns):
        """The backup file src (size, mtime_ns as read before it moved) is now at dst: 'archive' or a 'backup'
        under another name. Returns the rel whose record advanced, or None if src was not one of ours."""
        with self.lock:
            k = self.norm(src)
            h = self.held.get(k)
            if not h or h[1:] != (size, mtime_ns):
                return None
            del self.held[k]
            self.record(h[0], where, dst, size, mtime_ns)
            return h[0]

    def holds(self, path):
        """True when a record says an original is in the backup at path."""
        return self.norm(path) in self.held

    def named(self, path):
        """True when any record has named path as where an original was kept in the backup or archived to (by path
        alone: a later row, a size or a modification time that no longer match do not take it back). Such a file is
        never a source."""
        return self.norm(path) in self.kept

    def named_real(self, real):
        """True when a recorded path, junctions and links in its folder resolved, is the normalised real path real.
        Only the records of that file name are resolved, each folder once. The real paths of a name are those of its
        first lookup: rows record() adds later in the same run are not seen (the CLI picks its sources once, before
        converting)."""
        self.index()
        name = os.path.basename(real)
        if name not in self.real_named:  # the real paths of one file name, made once
            for d in self.by_name.get(name, ()):
                if d not in self.real_dirs:
                    try:
                        self.real_dirs[d] = os.path.realpath(d)
                    except (OSError, ValueError):
                        self.real_dirs[d] = d
            self.real_named[name] = {self.norm(os.path.join(self.real_dirs[d], name))
                                     for d in self.by_name.get(name, ())}
        return real in self.real_named[name]

    def index(self):
        """The recorded folders of each file name, made at the first lookup (named_real, named_in, unsure_in): their
        normalised paths (by_name), and each folder as a file in it is opened (as_opened): the folder of the path as
        recorded (file_folder) when a folder name on it ends in a space or a dot, which norm may read as another
        folder ('BK ', 'BK..': #52); else the normalised folder, the same folder."""
        if not hasattr(self, "by_name"):
            self.by_name, self.real_dirs, self.real_named = collections.defaultdict(list), {}, {}
            self.dir_stats, self.named_ids, self.unclear = {}, {}, {}
            self.as_opened = collections.defaultdict(set)
            self.for_uncertainty = collections.defaultdict(set) if self.unavailable else self.as_opened
            for k in self.kept:
                name, d = os.path.basename(k), os.path.dirname(k)
                self.by_name[name].append(d)
                for r in self.raw[k]:
                    opened = file_folder(r) if re.search(r"[ .](\\|/|$)", os.path.dirname(r)) else d
                    self.as_opened[name].add(opened)
                    # An offline child destination would otherwise exclude every same-named file
                    # despite a different size. Exact path and folder-number matches still apply.
                    if self.unavailable and k not in self.unavailable:
                        self.for_uncertainty[name].add(opened)

    def stat(self, d):
        if d not in self.dir_stats:
            self.dir_stats[d] = folder_stat(d)
        return self.dir_stats[d]

    def named_in(self, folder, name):
        """True when a record names a file called name (a normalised name) in a folder whose folder_id is folder: the
        same folder by its file number, also by another spelling that norm and realpath leave apart, such as
        \\\\localhost\\C$\\x for C:\\x (#48). The folder and the name are compared, not the file's own number, so a hard
        link under another name or in another folder is not found. Each recorded folder is read by its normalised path
        (as before #52) and as a file in it is opened (as_opened). Only the records of that file name are looked up,
        each folder once; as with named_real, the folders of a name are those of its first lookup."""
        self.index()
        if name not in self.named_ids:
            ids = map(self.stat, {*self.by_name.get(name, ()), *self.as_opened.get(name, ())})
            self.named_ids[name] = {i for i in ids if isinstance(i, tuple) and i[1]}
        return folder in self.named_ids[name]

    def short_names(self):
        """The recorded file names shaped like a Windows 8.3 short name (a '~' and a digit, as LONGVI~1.MP4), as norm
        gives them (#56). Empty elsewhere than Windows, where a name is only itself."""
        if not hasattr(self, "shorts"):
            self.shorts = frozenset(n for n in map(os.path.basename, self.kept) if SHORT_SHAPE.search(n)) \
                if os.name == "nt" else frozenset()
        return self.shorts

    def unsure_in(self, folder, name, share=False):
        """A recorded folder of a file called name, as a file in it is opened, that folder (a folder_stat result, of a
        folder holding such a file, read by a share when share) can be neither told from nor matched to by file number
        (folder_unsure: #52), or None. Each read once; when folder has a number, only those that cannot be read or give
        none are compared."""
        self.index()
        if name not in self.unclear:  # (all that are there, those without a number): a missing folder is told apart
            there = [(d, st) for d, st in ((d, self.stat(d)) for d in sorted(self.for_uncertainty.get(name, ())))
                     if st != MISSING]
            self.unclear[name] = there, [(d, st) for d, st in there if not (isinstance(st, tuple) and st[1])]
        there, unclear = self.unclear[name]
        return next((d for d, st in (unclear if isinstance(folder, tuple) and folder[1] else there)
                     if folder_unsure(folder, st, share != is_share(d))), None)


def folder_id(d):
    """(st_dev, st_ino) of the folder at d, links and junctions followed: the same number by any path to it, a share
    of this PC's disk included (#48). None when it cannot be read (missing, no access, an unreachable share) or its
    file system gives no file number (0): such a folder is never taken for another."""
    st = folder_stat(d)
    return st if isinstance(st, tuple) and st[1] else None


MISSING, UNREADABLE = "missing", "unreadable"  # folder_stat of no folder, and of one that cannot be told
# Windows errors that say a network path or share name is not there now (ERROR_REM_NOT_LIST, ERROR_BAD_NETPATH,
# ERROR_UNEXP_NET_ERR, ERROR_NETNAME_DELETED, ERROR_BAD_NET_NAME, ERROR_NETWORK_UNREACHABLE...): Python raises some as
# FileNotFoundError, but they never mean that the folder is missing (PR #55 review 2)
NET_ERRORS = {51, 53, 54, 55, 59, 64, 67, 1219, 1222, 1231, 1232, 1311}
SHARE = re.compile(r"(\\\\\?\\UNC\\|\\\\(?![?.]\\))[^\\/]+[\\/][^\\/]+", re.I)  # \\server\share, \\?\UNC\server\share


def is_share(path):
    """True when path names a folder by a share (\\\\server\\share\\..., \\\\?\\UNC\\...), not by a drive."""
    return bool(SHARE.match(str(path)))


def folder_stat(d):
    """(st_dev, st_ino) of the folder at d, links and junctions followed; st_ino 0 when its file system gives no
    number. MISSING when nothing is at d (on a share that answers); UNREADABLE when it cannot be told: no access, or a
    share that does not answer (#52), or a network error (NET_ERRORS). The share is asked again at each folder that is
    not found, never taken from an earlier answer: it may stop answering during a run (PR #55 review 2)."""
    try:
        st = os.stat(d)
    except FileNotFoundError as e:
        if getattr(e, "winerror", None) in NET_ERRORS:
            return UNREADABLE
        m = SHARE.match(str(d))
        if m:  # a share: missing only when the share itself answers, now
            try:
                os.stat(m.group() + "\\")
            except (OSError, ValueError):
                return UNREADABLE
        return MISSING
    except ValueError:  # not a path that can name a folder (a NUL in it)
        return MISSING
    except OSError:
        return UNREADABLE
    return (st.st_dev, st.st_ino)


def folder_unsure(a, b, mixed=False):
    """True when two folder_stat results a and b can be neither told apart nor matched by file number (#52): one
    folder cannot be read while the other is there, or one volume (st_dev) gives a number to one and none to the
    other, as one disk read by its drive path and by a share may, or none to either when mixed: the two were read one
    by a drive path and one by a share, which the paths cannot compare. Two numbers, another volume, a missing folder,
    or no number on either read by one kind of path (compared by path, as before) can be told."""
    if MISSING in (a, b):
        return False
    if UNREADABLE in (a, b):
        return True
    return a[0] == b[0] and ((a[1] == 0) != (b[1] == 0) or (mixed and a[1] == 0 and b[1] == 0))


def file_folder(path):
    """The folder of the file at path as opening the file reads it (#52). Windows: an extended path (\\\\?\\C:\\...,
    \\\\?\\UNC\\srv\\...), which keeps a folder name's trailing space or dots ('BK ', 'BK..') as the file's path does,
    where os.stat of C:\\x\\BK  would read C:\\x\\BK. Elsewhere the folder as it is."""
    s = str(path)
    if os.name != "nt":
        return os.path.dirname(s)
    if not s.startswith("\\\\?\\"):
        s = os.path.abspath(s)  # as Windows reads the path to the file: '/', '..', a folder name's single trailing dot
        if s.startswith("\\\\.\\"):
            s = "\\\\?\\" + s[4:]
        elif s.startswith("\\\\"):
            s = "\\\\?\\UNC\\" + s[2:]
        else:
            s = "\\\\?\\" + s
    d = s.rpartition("\\")[0]
    return d + "\\" if d.endswith(":") else d


def folder_path(d):
    """Folder d by a path that Windows opens as it is. Windows drops a space or dots at the end of a path, so
    'C:\\x\\BK ' is read as C:\\x\\BK, another folder or none, while a file in it is found (#58): such a folder is given
    as an extended path (file_folder). Any other folder, and elsewhere than Windows each one, as it is."""
    s = os.fspath(d)
    return file_folder(os.path.join(s, "x")) if os.name == "nt" and re.search(r"[ .](\\|/|$)", s) else s


SHORT_SHAPE = re.compile(r"~\d")  # in a recorded name: it may be a file's 8.3 short name (#56)


def short_name(path):
    """The 8.3 short name of the file at path, as Windows gives it (GetShortPathNameW, by the path as file_folder
    reads it): the file's own name when it has no other (8.3 names off on its volume, or a name that is already one).
    None when it cannot be read. Elsewhere than Windows, the name itself."""
    name = os.path.basename(str(path))
    if os.name != "nt":
        return name
    import ctypes
    full = os.path.join(file_folder(path), name)
    try:
        get = ctypes.windll.kernel32.GetShortPathNameW
        size = get(full, None, 0)
        buf = ctypes.create_unicode_buffer(size + 1) if size else None
        n = buf is not None and get(full, buf, size + 1)
    except (OSError, ValueError, AttributeError):
        return None
    return os.path.basename(buf.value) if n and n <= size and buf.value else None


# Base name of a file: letters + number, such as ABC-1234, xyz024, abcd00009, ABC-264_A -> ("abc", 1234)
NAME_KEY = re.compile(r"(?<![a-z])([a-z]{2,})[-_ ]?(\d{2,5})(?!\d)", re.I)


def name_key(name):
    m = NAME_KEY.search(name)
    return (m.group(1).lower(), int(m.group(2))) if m else None


def vr_group(p, root):
    """VR files group by base name, across folders (part 1 of 2 / part 2 of 2); VR files without one
    group by folder. A folder of many differently named files is therefore not one group."""
    if not VR_NAME.search(str(p.relative_to(root))):
        return p
    code = name_key(p.stem)
    return ("name", code) if code else (str(p.parent), None)


def natural(p):
    """Name order with numbers compared as numbers: part2 before part10."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def vr_groups_first(files, root, state):
    """Keep biggest-first order, but run the files of one VR group back to back
    (name order, e.g. A, B, C), starting where its biggest file would be.
    Groups with a part already converted in an earlier run come first, so they get finished."""
    started = {vr_group(root / rel, root) for rel, s in state.items() if s == "done"}
    groups = {}
    for p in files:
        groups.setdefault(vr_group(p, root), []).append(p)
    order = [k for k in groups if k in started] + [k for k in groups if k not in started]
    return [p for k in order for p in sorted(groups[k], key=natural)]


def collect_group(root, key, dirs, state, state_path, kept_here=None, stays=lambda p: None):
    """Move the video files of one VR group spread over several folders into one folder: a folder whose
    name has the base name, holding the most of its files (ties: the folder of the first part).
    A name already taken in the target is left where it is, and so are the files of kept_here (rel -> output rel):
    an original kept at its own path for errors reading the source, and its output, which state.tsv and
    originals.tsv know at that path only. A group with a file stays(p) gives a reason for (one the run leaves out
    as a kept original, or whose folder it cannot tell from one: #52) is not gathered at all: no file of it is moved,
    so no target folder is chosen without that file (PR #55 review 2). Nor is one with a file or folder that cannot be
    read, for the same reason. Emptied folders are removed.
    Returns False when an error left the group, or the rest of it, where it was."""
    stay = {r: "original kept at its own path (errors reading the source)" for r in kept_here or {}}
    stay.update({o: f"output of {r}, whose original is kept at its own path" for r, o in (kept_here or {}).items()})
    group, files = f"{key[1][0].upper()}-{key[1][1]:03d}", []
    for d in dirs:
        try:
            for p in d.iterdir():
                if p.suffix.lower() in VIDEO_EXT and not p.name.endswith(TMP_SUFFIX) and vr_group(p, root) == key:
                    try:
                        if S_ISREG(p.stat().st_mode):
                            files.append(p)
                    except FileNotFoundError:  # gone, or a link to nothing
                        pass
        except (FileNotFoundError, NotADirectoryError):  # the folder is gone
            pass
        except OSError as e:
            say(f"    collect: {group} not gathered: cannot read a file or folder of it ({e})")
            return False
    files.sort(key=natural)
    folders = {p.parent for p in files}
    if len(folders) < 2:
        return True
    why = next(((p, w) for p, w in ((p, stays(p)) for p in files) if w), None)
    if why:
        say(f"    collect: {group} not gathered: {why[0].relative_to(root)} is left out of this run: {why[1]}")
        return True
    target = max(folders, key=lambda d: (name_key(d.name) == key[1], sum(p.parent == d for p in files),
                                         d == files[0].parent))
    moved, whole = 0, True
    for p in files:
        dst = target / p.name
        if p.parent == target:
            continue
        if p.relative_to(root).as_posix() in stay:
            say(f"    collect: {p.relative_to(root)} left in place: {stay[p.relative_to(root).as_posix()]}")
            continue
        if dst.exists():
            say(f"    collect: {p.relative_to(root)} left in place, {p.name} already in target folder")
            continue
        try:
            p.rename(dst)  # same drive: a rename
        except OSError as e:  # held open by another program, or gone: the rest of the group stays too
            say(f"    collect: {p.relative_to(root)} left in place, cannot move it ({e}); no more of its group is moved")
            whole = False
            break
        rel, new_rel = p.relative_to(root).as_posix(), dst.relative_to(root).as_posix()
        if rel in state:  # keep its result, so a moved skip/fail is not tried again. A move, not a conversion:
            # readers leave rows noted MOVED out of conversion totals (the row at rel keeps the sizes)
            state[new_rel] = state[rel]
            append_state(state_path, new_rel, state[rel], (file_state(dst) or (0, 0, 0))[2], 0, 0, f"{MOVED}{rel}")
        moved += 1
    for d in folders - {target}:
        try:
            d.rmdir()  # only succeeds when empty
        except OSError:
            pass
    if moved:
        say(f"    collect: {moved} file(s) of {group} -> {target.relative_to(root)}")
    return whole


# MD5 of a file on a Windows drive that WSL may not have mounted (the archive drive)
HASH_PS = r"""
$ErrorActionPreference = 'Stop'
if (-not [IO.File]::Exists($env:AV1_SRC)) { 'MISSING'; exit }
(Get-FileHash -LiteralPath $env:AV1_SRC -Algorithm MD5).Hash
"""


def md5_file(p):
    return file_digest(p, hashlib.md5())


def file_digest(p, h):
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(8 << 20), b""):
            h.update(b)
    return h.hexdigest()


def win_md5(winpath):
    """MD5 of the file at winpath, None when there is none. Raises OSError when it cannot be read."""
    enc = base64.b64encode(HASH_PS.encode("utf-16-le")).decode()
    env = {**os.environ, "AV1_SRC": winpath, "WSLENV": "AV1_SRC"}
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                           env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=3 * 3600)
    except subprocess.TimeoutExpired:
        raise OSError(f"reading {winpath} took too long") from None
    out = r.stdout.decode(errors="replace").split()
    if out and re.fullmatch("[0-9a-fA-F]{32}", out[-1]):
        return out[-1].lower()
    if out[-1:] == ["MISSING"]:
        return None
    raise OSError(f"cannot read {winpath}")


def same_file(a, b):
    """True when paths a and b name the same file (also through case, links or another spelling)."""
    if a == b:
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def sync_fd(fd):
    """Have the data and size of open file fd written to the disk itself, not left in the system's cache: on macOS
    F_FULLFSYNC (its fsync leaves the drive's own cache), else os.fsync (FlushFileBuffers on Windows). Raises OSError
    when it fails: the file may not be whole on the disk then."""
    full = getattr(fcntl, "F_FULLFSYNC", None) if fcntl else None
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:
            pass  # a file system without it: fsync below
    os.fsync(fd)


def sync_file(path):
    """sync_fd for the file at path (opened for writing: Windows flushes only a handle that may write)."""
    fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        sync_fd(fd)
    finally:
        os.close(fd)


# what a system or file system answers when it cannot write a folder's names to the disk this way (it does not
# support it, or the folder cannot be opened for it): passed over. Any other error (EIO, ENOSPC, ...) is a write that
# failed, and goes on to the caller
NO_FOLDER_SYNC = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EBADF, errno.EACCES, errno.EPERM}


def sync_folder(path):
    """Have the names in folder path (a file renamed, linked or created there) written to the disk, on Linux and macOS.
    Windows cannot open a folder for this (NTFS keeps its names in its own journal): nothing is done there. A file
    system that does not support it is passed over too (NO_FOLDER_SYNC); another error is raised (OSError): the names
    may not be on the disk, and the caller removes no original on the strength of them."""
    if os.name == "nt":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as e:
        if e.errno in NO_FOLDER_SYNC:
            return
        raise
    try:
        os.fsync(fd)
    except OSError as e:
        if e.errno not in NO_FOLDER_SYNC:
            raise
    finally:
        os.close(fd)


def make_folder(path):
    """Make folder path and the folders above it that are missing, each written into the folder above it on the disk
    (sync_folder), before a file in it takes the place of an original. Raises OSError."""
    path, missing = folder_path(path), []
    p = path
    while not os.path.isdir(p) and os.path.dirname(p) != p:
        missing.append(p)
        p = os.path.dirname(p)
    os.makedirs(path, exist_ok=True)
    for d in reversed(missing):
        sync_folder(os.path.dirname(d))


class FolderNotSynced(OSError):
    """A folder's names could not be written to the disk (sync_folder): the files are left as they are."""


def _rename_excl(src, dst):
    """Rename src to dst in one step that fails when dst exists (Linux renameat2 RENAME_NOREPLACE, macOS renamex_np
    RENAME_EXCL). True when done; False when the system or file system has no such rename; raises FileExistsError or
    another OSError."""
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
            call = lambda: libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1)  # AT_FDCWD, NOREPLACE
        elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
            call = lambda: libc.renamex_np(os.fsencode(src), os.fsencode(dst), 0x4)  # RENAME_EXCL
        else:
            return False
    except (ImportError, OSError, AttributeError):
        return False
    if call() == 0:
        return True
    e = ctypes.get_errno()
    if e in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):
        return False
    raise (FileExistsError if e == errno.EEXIST else OSError)(e, os.strerror(e), str(dst))


def rename_no_replace(src, dst):
    """Give file src the name dst, never over a file at dst: raises FileExistsError when a file is there (however late
    it came: both are left as they are), or another OSError (both left as they are too). On Windows a rename never
    replaces. Elsewhere a rename does: a rename that fails when dst exists is used where the system has it
    (_rename_excl), else a hard link is made and then src removed. With neither (a file system without both), it fails:
    looking at dst and then renaming could replace a file put there in between. Returns None, or the OSError that kept
    src from being removed after the link: dst is the file then, and src a second name of it to remove."""
    if os.name == "nt":
        Path(src).rename(dst)
        return None
    if _rename_excl(src, dst):
        return None
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError as e:
        raise OSError(e.errno, f"cannot rename without risk of replacing a file that takes the name meanwhile "
                               f"(no hard link here: {e.strerror})", str(dst)) from e
    try:
        os.unlink(src)
    except OSError as e:
        return e.with_traceback(None)
    return None


def file_id(st):
    """Identity of a file from its stat: the same file object (NTFS/exFAT file ID, inode) unchanged."""
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


QUARANTINE = (".av1del-", ".av1arch-")  # name suffixes of files set aside while they are checked


def on_exfat(path):
    """Ask about the open file itself: the drive letter may point through a junction."""
    if os.name != "nt":
        return False
    import ctypes
    with open(path, "rb") as f:
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(f.fileno()))
        name = ctypes.create_unicode_buffer(32)
        ok = ctypes.windll.kernel32.GetVolumeInformationByHandleW(
            handle, None, 0, None, None, None, name, len(name))
        return ok and name.value.lower() == "exfat"


def remove_verified(path, expect, also=None, copied=None, errors=None):
    """Delete path only if it is still the file that was checked (file_id expect) and also() holds.
    The file is first renamed to a name nobody else uses, so what is checked is what gets deleted,
    even if path is swapped meanwhile. Otherwise it goes back unchanged. Returns True when deleted. errors: a list that
    gets the error, if one kept it from being checked or deleted."""
    if copied and file_state(path) != expect:
        return False
    q = path.with_name(f"{path.name}{QUARANTINE[0]}{os.getpid()}-{secrets.token_hex(4)}")
    try:
        os.rename(path, q)
    except FileNotFoundError:
        return False
    try:
        current = file_id(os.stat(q))
        ok = current == expect
        # Only a move by copy. exFAT may give the file another number on rename (#72).
        # Require both files to match the original bytes, as well as the other identity checks.
        if copied and current[0] == expect[0] and current[2:] == expect[2:] and on_exfat(q):
            dst, digest = copied
            ok = (verified_digest(q, current) == digest == verified_digest(dst, file_state(dst))
                  and file_state(q) == current)
        ok = ok and (also is None or also())
        if ok:
            try:
                q.unlink()
            except PermissionError:
                os.chmod(q, 0o666)  # Windows refuses to delete a read-only file
                q.unlink()
            return True
    except OSError as e:
        if errors is not None:
            errors.append(e.with_traceback(None))
    if not move_to_backup(q, path):  # no-replace: a file put at path meanwhile is kept too
        say(f"    kept {q}: {path} was taken meanwhile")
    return False


def restore_quarantined(folder, on_restore=None, recorded=None, protected=None):
    """Give files left set aside by an interrupted run (or by an archive conflict) their names back, never
    over another file. on_restore(old, new, size, mtime_ns) is told of each one, so a record naming the
    set-aside name can follow the file. recorded(path) says whether a record names the set-aside file at path:
    of files set aside from one name (two archive passes took it, and a new file came each time), such a file
    gets the name back first, whatever order the folder lists them in (#23)."""
    found = folder.rglob("*.av1*-*") if folder.is_dir() else []
    if recorded:
        found = sorted(found, key=lambda q: not recorded(q))  # stable: the others keep the folder's order
    for q in found:
        for tag in QUARANTINE:
            name, sep, token = q.name.rpartition(tag)
            if sep and name and re.fullmatch(r"(\d+-)?[0-9a-f]{8}", token) and q.is_file():
                if protected and (protected(q) or protected(q.with_name(name), q)):
                    continue
                st = q.stat()
                if move_to_backup(q, q.with_name(name)):
                    if on_restore:
                        on_restore(q, q.with_name(name), st.st_size, st.st_mtime_ns)
                    say(f"    restored {q.with_name(name)} (set aside by an interrupted run)")
                else:
                    say(f"    kept {q}: {name} is taken")


class DeleteStopped(Exception):
    """--delete-dups met an error reading, deleting or writing a record: nothing more is deleted, and the run ends."""

    def __init__(self, why, deleted):
        super().__init__(why)
        self.deleted = deleted


def find_dups(root, files, state_path, backup, archive, work, delete, kept=lambda p: False, why="report only",
              unread=None, same=None):
    """Find video files with the same content and write them to <work>/duplicates.tsv.
    Two kinds: identical files under root (same size and MD5), and a file not yet converted that is
    identical to the original of one already converted (original in the backup dir or the archive).
    Kept copy: the converted one, else one under a top-level VR folder, else the shallower path.
    With delete, the other copies are deleted and logged. kept(p): p is a kept original's place (main), never
    in a group, even as an output found from state.tsv. why: the result of a copy a search without delete keeps
    ('kept (<why>)'). unread: a dict that gets each file that could not be read (its path as text), with the error, and
    may have some already; those are in no group. same: path -> the other path of the same file (same_entries), as text.
    Returns the deleted paths.
    With delete, any error ends it, as in 0.5.3, whose run ended there (DeleteStopped, once the report is written): one
    met while files are looked up, with nothing deleted, as another copy could be chosen to be kept without that file;
    one met later, with no more deleted. So no run goes on as if it had deleted what it had not. Without delete it is
    raised only for the hash cache, which a search can do without."""
    unread = {} if unread is None else unread
    same = same or {}
    stop = None  # the first error, when it is not a file that could not be read

    def size_of(p):
        """p's size, or None when it cannot be read (gone, no access): told in unread."""
        try:
            return p.stat().st_size
        except OSError as e:
            unread.setdefault(str(p), e.with_traceback(None))
            return None
    cache_path = work / "hash_cache.json"
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}

    def cached(key, size, mtime, fn):
        nonlocal stop
        c = cache.get(key)
        if not c or c[0] != size or c[1] != mtime:
            h = fn()
            if h is None:
                return None
            c = cache[key] = [size, mtime, h]
            try:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            except OSError as e:  # the hash is right all the same: a report goes on without the cache
                stop = stop or f"cannot write {cache_path} ({e})"
        return c[2]

    ids = {}  # path -> file_id when it was hashed or chosen: a delete must find that same file

    def md5(p):
        try:
            st = p.stat()
            ids[p] = file_id(st)
            return cached(str(p), st.st_size, int(st.st_mtime), lambda: md5_file(p))
        except OSError as e:
            unread.setdefault(str(p), e.with_traceback(None))
            return None

    def fresh_md5(p):
        """MD5 read from p's bytes now, never from the cache (whose entry a file of the same name, size
        and mtime would reuse): the ground for a delete. None if changed while read; raises OSError if unreadable."""
        before = file_id(p.stat())
        h = md5_file(p)
        if file_id(p.stat()) != before:
            return None
        ids[p] = before  # remove_verified then deletes only this file, as it was read
        return h

    def fresh_orig_md5(d):
        """fresh_md5 of the original of converted file d (backup dir, else read in the archive)."""
        orig = backup / d
        if orig.is_file():
            return fresh_md5(orig)
        return win_md5(archive + "\\" + d.replace("/", "\\")) if archive else None

    def orig_md5(d, size):
        """MD5 of the original of converted file d, from the backup dir or the archive."""
        orig = backup / d
        if orig.is_file():
            return md5(orig)
        if archive:
            win = archive + "\\" + d.replace("/", "\\")
            try:
                return cached("win:" + win, size, 0, lambda: win_md5(win))
            except OSError as e:
                unread.setdefault(win, e.with_traceback(None))
        return None

    rel = lambda p: p.relative_to(root).as_posix()
    keep_first = lambda p: (p.relative_to(root).parts[0].lower() != "vr", len(p.parts), rel(p))
    # groups: (kind, md5, [keep, *remove], check); check(keep, p) re-reads the files a delete of p
    # relies on and tells whether they still show p is a duplicate (the md5s above may be cached)
    rows, groups = [], []
    by_size = collections.defaultdict(list)
    # by the path as text: on Windows pathlib takes some different names for one (K and the Kelvin sign)
    sizes = {str(p): size_of(p) for p in files}
    files = [p for p in files if sizes[str(p)] is not None]
    for p in files:
        by_size[sizes[str(p)]].append(p)
    for ps in by_size.values():
        if len(ps) < 2:
            continue
        by_md5 = collections.defaultdict(list)
        for p in ps:
            h = md5(p)
            if h:
                by_md5[h].append(p)
        for h, g in by_md5.items():
            if len(g) > 1:
                groups.append(("same", h, sorted(g, key=keep_first),
                               lambda keep, p, h=h: fresh_md5(p) == h and fresh_md5(keep) == h))
        if len(by_md5) > 1:  # same name and size but other bytes: maybe a damaged copy, left to a person
            for name in {p.name for p in ps}:
                g = sorted((p for p in ps if p.name == name and str(p) not in unread), key=keep_first)
                for p in g[1:]:
                    rows.append(("unconfirmed", "", f"{sizes[str(p)] / 1e9:.2f}", rel(g[0]), rel(p),
                                 "same name and size, content differs"))

    # converted sources: state.tsv keeps their size; the output may have been moved by collect
    # (rows written before out_md5 was recorded have none: their outputs are only found in place)
    done, out_size, out_md5, status = {}, {}, {}, {}
    for line in state_lines(state_path):
        f = line.split("\t")
        if len(f) >= 3:
            status[f[0]] = f[1]
            if f[1] == "done":
                done[f[0]] = int(f[2] or 0)
                out_size[f[0]] = int(f[3]) if len(f) > 3 and f[3].isdigit() else 0
                m = re.search(r"\bout_md5=([0-9a-f]{32})\b", f[6]) if len(f) > 6 else None
                out_md5[f[0]] = m.group(1) if m else None
    by_name = collections.defaultdict(list)
    for p in files:
        by_name[p.name].append(p)
    for p in files:
        if status.get(rel(p)) == "done":
            continue
        size = sizes[str(p)]
        for d, dsize in done.items():
            if d == rel(p) or Path(d).name != p.name or dsize != size:
                continue
            out = root / Path(d).with_suffix(".mkv")
            # the output may have been moved (collect): a file elsewhere counts as it only with the bytes
            # state.tsv recorded for it (out_md5). Name, size or codec prove nothing: an unrelated video,
            # or p itself, could match them. A file in place must match out_md5 too, when there is one.
            proven = lambda o: (not same_file(o, p) and out_md5[d] and size_of(o) == out_size[d]
                                and md5(o) == out_md5[d])
            outs = ([out] if not out_md5[d] or proven(out) else []) if out.is_file() \
                else [o for o in by_name.get(out.name, []) if proven(o)]
            h = orig_md5(d, size)
            if h and len(outs) == 1 and h == md5(p):
                # p is a copy of d's original; the output kept must be d's (out_md5), when that is known
                groups.append(("converted", h, [outs[0], p], lambda keep, p, h=h, d=d: (
                    fresh_md5(p) == h and fresh_orig_md5(d) == h
                    and (not out_md5[d] or fresh_md5(keep) == out_md5[d]))))
            else:
                why = "original not found" if not h else "content differs" if h != md5(p) else "output not found"
                rows.append(("unconfirmed", h or "", f"{size / 1e9:.2f}", d, rel(p), why))

    # converted twice: outputs differ in their MKV header, so compare the originals
    twins = collections.defaultdict(list)
    for d, dsize in done.items():
        twins[(Path(d).name, dsize)].append(d)
    grouped = {p for _, _, g, _ in groups for p in g}
    for (name, dsize), ds in twins.items():
        if len(ds) < 2:
            continue
        by_md5, src_of = collections.defaultdict(list), {}
        for d in ds:
            out = root / Path(d).with_suffix(".mkv")
            h = orig_md5(d, dsize)
            if h and out.is_file() and not kept(out):  # an output in a kept place: not compared, not deleted (#44)
                by_md5[h].append(out)
                src_of[out] = d
        # equal originals say only that the two conversions began alike: each output must also still be
        # the bytes its run recorded (out_md5), read now; without that record nothing is deleted for it
        is_output = lambda o, d: bool(out_md5[d]) and fresh_md5(o) == out_md5[d]
        for h, g in by_md5.items():
            if len(g) > 1 and not grouped & set(g):
                groups.append(("converted", h, sorted(g, key=keep_first), lambda keep, p, h=h, src_of=src_of: (
                    fresh_orig_md5(src_of[p]) == h and fresh_orig_md5(src_of[keep]) == h
                    and is_output(p, src_of[p]) and is_output(keep, src_of[keep]))))

    confirmed = {rel(p) for _, _, g, _ in groups for p in g}
    rows = [r for r in rows if r[4] not in confirmed]

    # a path met in several groups is listed for removal once at most, and a file listed for removal is
    # never another group's keeper (nor the other way round): no double delete, no copy left keepless
    # an original kept at its own path for errors reading the source, and its output: never deleted as a duplicate
    stay = {}
    for r, (_, where, out) in source_error_rows(state_path).items():
        if where == "source":
            stay[r], stay[out] = "original kept for errors reading the source", f"output of {r}, original kept"
    deleted, dup_bytes, gone, kept = [], 0, set(), set()
    removed = set()  # the files deleted, by the one path each has in same: not there by another path either
    alias = lambda p: same.get(str(p), str(p))

    def tell(msg):  # the run ends at an error, and not before it is told: also when its log cannot be written
        nonlocal stop
        try:
            say(msg)
        except OSError as e:
            stop = stop or f"cannot write the log ({e})"
    if unread and delete:
        p, e = next(iter(unread.items()))
        stop = f"cannot read {p} ({getattr(e, 'strerror', None) or e})" \
            + (f" and {len(unread) - 1} more" if len(unread) > 1 else "")
    for kind, h, g, check in groups:
        keep = g[0]
        if keep in gone or alias(keep) in removed:
            continue
        for p in g[1:]:
            if same_file(keep, p) or p in gone or p in kept or alias(p) in removed:  # never its own duplicate
                continue
            if rel(p) in stay:
                rows.append((kind, h, f"{(sizes.get(str(p)) or 0) / 1e9:.2f}", rel(keep), rel(p), f"kept: {stay[rel(p)]}"))
                tell(f"    dup: kept {rel(p)} (same as {rel(keep)}): {stay[rel(p)]}")
                continue
            deleting, size, result = delete and not stop, None, f"kept ({why})"
            if delete and stop:
                result = "kept (delete-dups stopped at an error)"
            try:
                size = p.stat().st_size
                for f in (keep, p):
                    ids.setdefault(f, file_id(f.stat()))
                gone.add(p)
                kept.add(keep)
                dup_bytes += size
                # deleted only if p is still the file checked, and keep still the file it was compared with
                keep_same = lambda: file_id(os.stat(keep)) == ids[keep]
                errors = []
                if deleting and not check(keep, p):  # read again now; a differing read deletes nothing
                    result = "kept: not confirmed by reading the files again"
                    tell(f"    dup: kept {rel(p)}, reading it and {rel(keep)} again did not confirm a duplicate")
                elif deleting and not remove_verified(p, ids[p], also=keep_same, errors=errors):
                    if errors:
                        raise errors[0]
                    result = "kept: changed since it was checked"
                    tell(f"    dup: kept {rel(p)}, it or {rel(keep)} changed since it was checked")
                elif deleting:
                    deleted.append(p)
                    removed.add(alias(p))
                    result = "deleted"
            except OSError as e:
                if deleting:
                    stop = stop or f"cannot read or delete {rel(p)}, or read {rel(keep)} ({e})"
                    result = "kept: an error stopped delete-dups"
                    tell(f"    dup: kept {rel(p)}: {e}")
                else:
                    result = f"kept ({why}); it or the copy to keep could not be read again"
            if result == "deleted":
                try:
                    append_state(state_path, rel(p), "dup_deleted", size, 0, 0, f"same as {rel(keep)}")
                    if os.path.lexists(unsaved_path(state_path)):
                        stop = f"cannot write {state_path}; the row of {rel(p)} is beside it, in " \
                               f"{unsaved_path(state_path).name}, and the next run moves it in"
                except OSError as e:  # the log and the report name it
                    stop = str(e)
                try:
                    for d in () if stop else p.parents:  # drop emptied folders, up to root
                        if d == root or any(d.iterdir()):
                            break
                        d.rmdir()
                except OSError as e:
                    stop = f"cannot remove the emptied folder of {rel(p)} ({e})"
                tell(f"    dup: deleted {rel(p)} (same as {rel(keep)})")
            rows.append((kind, h, "" if size is None else f"{size / 1e9:.2f}", rel(keep), rel(p), result))
    try:
        with (work / "duplicates.tsv").open("w", encoding="utf-8") as f:
            f.write(f"# {time.strftime('%Y-%m-%d %H:%M:%S')} kind\tmd5\tsize_gb\tkeep\tduplicate\tresult\n")
            for r in rows:
                f.write("\t".join(r) + "\n")
    except OSError as e:
        if not delete:
            raise
        stop = stop or f"cannot write {work / 'duplicates.tsv'} ({e})"
    n = len(gone)
    tell(f"duplicates: {n} file(s), {dup_bytes / 1e9:.1f} GB" + (f", {len(deleted)} deleted" if delete else "")
         + (f", {sum(r[0] == 'unconfirmed' for r in rows)} unconfirmed" if any(r[0] == "unconfirmed" for r in rows) else "")
         + f" -> {work / 'duplicates.tsv'}")
    if stop:
        raise DeleteStopped(stop, len(deleted))
    return deleted


def nv_preset(args, vs):
    """4K and above (long side >= 2560) use the faster preset; FHD and below the other."""
    long_side = max(int(vs.get("width") or 0), int(vs.get("height") or 0))
    return args.nv_preset_4k if long_side >= 2560 else args.nv_preset


def extract_covers(src, info, work):
    """Cover pictures (attached_pic streams) as files in work, for -attach: MKV keeps a cover only
    as an attachment, and cannot hold BMP. JPEG/PNG are copied, other formats become PNG.
    Returns [(path, mimetype, filename)]; a cover that fails to extract is left out, and the
    attachment count check then fails the file."""
    covers = []
    for s in info["streams"]:
        if not (s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic")):
            continue
        ext, codec = {"mjpeg": (".jpg", "copy"), "png": (".png", "copy")}.get(s.get("codec_name"), (".png", "png"))
        path = work / f"cover{len(covers)}{ext}"
        try:
            r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-y", "-v", "error", "-i", str(src),
                                "-map", f"0:{s['index']}", "-c", codec, "-frames:v", "1", "-update", "1", str(path)],
                               capture_output=True, timeout=STALL_SECS)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode == 0 and path.exists():
            name = s.get("tags", {}).get("filename") or f"cover{len(covers) or ''}{ext}"
            covers.append((path, "image/jpeg" if ext == ".jpg" else "image/png", name))
    return covers


def build_cmd(args, src, tmp, info, vs, sample_at=None, covers=(), strict=False):
    """Full conversion command, or with sample_at: 20 s video-only sample to stdout. With strict, ffmpeg stops
    with an error at the first error decoding the source (-xerror) instead of leaving the broken part out."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", "-loglevel", "error"] + (["-xerror"] if strict else [])
    cmd += ["-stats", "-stats_period", "5"] if sample_at is None else ["-ss", f"{sample_at:.1f}", "-t", "20"]
    if args.encoder == "nvenc" and vs.get("codec_name") in HWDEC_CODECS and not args.no_hwdec and not rgb(vs):
        cmd += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    if src.suffix.lower() in {".avi", ".wmv", ".flv"}:
        cmd += ["-fflags", "+genpts"]
    cmd += ["-i", str(src), "-map", f"0:{vs['index']}"]
    if sample_at is None:
        cmd += ["-map", "0:a?", "-map", "0:s?", "-map", "0:t?", "-map_metadata", "0", "-map_chapters", "0"]
    gop = str(round(fps(vs) * 5))  # keyframe every ~5 s for seeking
    if args.encoder == "nvenc":
        cmd += ["-c:v", "av1_nvenc", "-preset", nv_preset(args, vs), "-tune", "hq", "-rc", "vbr", "-cq", str(args.cq),
                "-b:v", "0", "-multipass", "disabled", "-rc-lookahead", "32", "-spatial-aq", "1", "-temporal-aq", "1",
                "-g", gop]
    else:
        cmd += ["-c:v", "libsvtav1", "-preset", str(args.preset), "-crf", str(args.crf), "-g", gop]
    # keep the source's timestamps: the default encoder time base is 1/<frame rate in the stream
    # header>, and a 29.97 fps file whose header says 29 lost every 30th frame to rounding
    cmd += ["-enc_time_base:v", "demux"]
    if rgb(vs):
        # Convert in software even for NVENC. A tag alone leaves swscale's default BT.601 pixels, and letting
        # NVENC negotiate an RGB input bypasses this matrix altogether.
        fmt = "yuv420p"
        if (bit_depth(vs) or 8) > 8:
            fmt = "p010le" if args.encoder == "nvenc" else "yuv420p10le"
        cmd += ["-vf", f"scale=out_color_matrix=bt709,format={fmt}", "-colorspace", "bt709"]
    if sample_at is not None:
        return cmd + ["-an", "-sn", "-f", "matroska", "-"]
    cmd += ["-c:a", "copy", "-c:s", "copy"]
    subs = [s for s in info["streams"] if s.get("codec_type") == "subtitle"]
    audio = [s for s in info["streams"] if s.get("codec_type") == "audio"]
    # With multiple tracks and no default, ffmpeg otherwise promotes the first (possibly a commentary).
    # Explicitly leave its default flag off, retaining other flags such as forced or hearing_impaired.
    for spec, tracks in (("a", audio), ("s", subs)):
        if len(tracks) > 1 and all(s.get("disposition", {}).get("default") == 0 for s in tracks):
            cmd += [f"-disposition:{spec}:0", "-default"]
    for i, s in enumerate(subs):
        if s.get("codec_name") == "mov_text":  # MKV cannot hold mov_text
            cmd += [f"-c:s:{i}", "srt"]
    n_att = sum(1 for s in info["streams"] if s.get("codec_type") == "attachment")
    for i, (path, mime, name) in enumerate(covers):  # after the source's own attachments
        cmd += ["-attach", str(path), f"-metadata:s:t:{n_att + i}", f"mimetype={mime}",
                f"-metadata:s:t:{n_att + i}", f"filename={name}"]
    cmd += ["-max_muxing_queue_size", "4096", str(tmp)]
    return cmd


def strict_check_cmd(src, vs):
    """Decode the source's video stream once more on the CPU, all of it, with -err_detect explode, writing nothing: run
    before an original is deleted or replaced, when the encode gave no error reading the source. The stricter decoder
    reports damage the encode's decode passes over without a line (common in HEVC, #37). In the encode itself it would
    drop each frame it reports from the output (#37), so it runs apart from it. ffmpeg can still exit 0 after such
    errors: count the lines (source_errors), not only the exit code."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-stats", "-stats_period", "5",
           "-err_detect", "explode"]
    if src.suffix.lower() in {".avi", ".wmv", ".flv"}:  # read as the encode reads it (build_cmd)
        cmd += ["-fflags", "+genpts"]
    # 4 decode threads: the check is not an encode, and the CPU is then free for other work
    return cmd + ["-threads", "4", "-i", str(src), "-map", f"0:{vs['index']}", "-f", "null", "-"]


def estimate_ratio(args, src, info, vs, dur):
    """Encode 3 x 20 s video-only samples; predict output/original size ratio."""
    if not dur or dur < 300:
        return None
    try:
        total_br = float(info["format"]["bit_rate"])
    except (KeyError, ValueError):
        return None
    audio_br = sum(float(s.get("bit_rate", 0) or 0) for s in info["streams"] if s.get("codec_type") == "audio")
    enc_bytes = 0
    for pos in (0.25, 0.5, 0.75):
        cmd = build_cmd(args, src, "-", info, vs, sample_at=dur * pos)
        try:
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=STALL_SECS)
        except subprocess.TimeoutExpired:
            return None
        if r.returncode != 0:
            return None
        enc_bytes += len(r.stdout)
    return (enc_bytes * 8 / 60 + audio_br) / total_br


def packet_count(path, vindex):
    try:  # reads the whole file: allow 20 MB/s on top of the usual limit
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", str(vindex), "-count_packets",
                            "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path)],
                           capture_output=True, **TEXT, timeout=STALL_SECS + Path(path).stat().st_size / 20e6)
    except subprocess.TimeoutExpired:
        return None
    try:
        return int(r.stdout.strip().split(",")[0])
    except ValueError:
        return None


def decode_errors(path, dur, hwdec):
    """Decode 10 s at start, middle and end (video + audio); return first error text or None."""
    for pos in (0.0, dur * 0.5, max(0.0, dur - 12)):
        try:
            r = subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", *(["-hwaccel", "cuda"] if hwdec else []),
                                "-ss", f"{pos:.1f}", "-t", "10", "-i", str(path), "-map", "0:v:0", "-map", "0:a?",
                                "-f", "null", "-"], capture_output=True, **TEXT, timeout=STALL_SECS)
        except subprocess.TimeoutExpired:
            return f"decode at {pos:.0f}s: no result in {STALL_SECS // 60} min"
        # "[null @" lines are timestamp notes from the discard muxer, not decode errors. ffmpeg writes a repeated
        # line once, then "Last message repeated N times": leave the count out too; a repeated error keeps its own line
        errs = [l for l in r.stderr.splitlines()
                if l.strip() and not l.startswith("[null @") and not l.strip().startswith("Last message repeated")]
        if r.returncode != 0 or errs:
            return f"decode at {pos:.0f}s: rc={r.returncode} {' | '.join(errs)[:200]}"
    return None


# lines of an encode log that are not about reading the source: the encoder and the output side, and SVT-AV1's
# settings, which it prints as Svt[info] lines whatever ffmpeg's log level
NOT_SOURCE = ("frame=", "Svt[", "[libsvtav1 @", "[av1_nvenc @", "[out#", "[vost#", "[enc:", "Last message repeated",
              "av1batch:")
# the timestamp note the discard muxer of the strict check (strict_check_cmd) writes after the decoder has dropped
# a frame: this exact line only, so any other "[null @" line still counts
NULL_MUXER_DTS = re.compile(r"\[null @ (0x)?[0-9a-fA-F]+\] Application provided invalid, non monotonically increasing "
                            r"dts to muxer in stream \d+: \S+ >= \S+")
# what ffmpeg (n9.1, RTX 4060) writes when the GPU cannot decode a sound 10-bit H.264 source, which it then decodes on
# the CPU, all of it: these exact lines only, so any other line of the h264 decoder still counts
HWDEC_FALLBACK = re.compile(r"\[h264 @ (0x)?[0-9a-fA-F]+\] (Hardware is lacking required capabilities"
                            r"|Failed setup for format (cuda|cuarray): hwaccel initialisation returned error\.)")
# str(log) -> [error lines, the first, True once ffmpeg's stderr was read to its end]: what run_ffmpeg read from
# ffmpeg for the last encode written to that log, so the check does not depend on opening the log again.
# One process-wide record per log path: only one encode at a time is supported (the files of a run are converted one
# after another). Two encodes to the same log at once, from two threads, would read each other's record (#35)
SOURCE_ERRORS = {}
# str(log) -> the frame count of the final statistics line ffmpeg wrote (frame= ... Lsize=, at its end) in the last run
# written to that log; missing when there was none (a progress line written on the way does not count)
FRAMES = {}
# str(log) -> what ffmpeg's report (FFREPORT, run_ffmpeg) says of the last run written to that log: a dict with "sizes",
# {"<file>:<stream>": [(w, h), ...]}, the sizes ffmpeg set each video filter graph input up for, in order, and "ended",
# the streams ("<file>:<stream>") of the summary ffmpeg writes of each video stream it read once it is done (REPORT_END):
# a report that has it for a stream was written and read to its end; and "new", (type, index, byte position) of
# each stream the demuxer found only partway through (REPORT_NEW), the position None when not given; or a str, why it
# could not be read. ffmpeg sets the graph up from the first frame and, when a later frame has another size, sets it
# up again and scales every frame to the first size: a source that goes from 720x480 to 1920x1080 partway becomes
# 720x480 throughout
FRAME_SIZES = {}
# a line of the report that gives a size: the filter graph's input as it is set up (verbose; ffmpeg 6.1 numbers the
# graph from 0, 7.0 and later write -1). Only at the start of a line: text from the source (a title, a comment) is
# written indented after a name, so it cannot pass for one
REPORT_SIZE = re.compile(r"\[graph -?\d+ input from stream (\d+:\d+) @ [0-9A-Fa-fx]+\] w:(\d+) h:(\d+) pixfmt:")
# the summary of an input video stream ffmpeg writes to the report once it is done (verbose; 6.1 to 9.1 alike)
REPORT_END = re.compile(r"\[in#(\d+)/[^\]]*\] +Input stream #\d+:(\d+) \(video\): \d+ packets read .*\d+ frames decoded")
# a stream the demuxer finds only partway through the file (warning; 6.1 to 9.1 write "with index N", older ones "0:N"):
# a TS whose video moves to another PID for a while (PMT change), or whose audio starts late. It is written at the first
# packet of the stream, and only when the index is above every index known or told before
REPORT_NEW = re.compile(r"\[[^\]]* @ [0-9A-Fa-fx]+\] New (\S+) stream (?:with index (\d+)|\d+:(\d+))"
                        r"(?: at pos:(\d+))?")
STATS_END = re.compile(r"frame=\s*\d+ .*\bLsize=")  # ffmpeg's final statistics line on stderr (not one on the way)
REPORT_LEVEL = 40  # verbose: the level of the graph-input line above
REPORT_NAME = "ffreport.log"  # in a temp folder of its own (run_ffmpeg): an ASCII name, as FFREPORT wants
NO_SIZE_CHECK = "picture size could not be checked"


def read_report(path):
    """What the ffmpeg report at path says (see FRAME_SIZES), read line by line (a line ends at \\r or \\n: ffmpeg
    ends a statistics line with \\r). Raises OSError when it cannot be read."""
    sizes, ended, new = {}, set(), []
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        for line in f:
            m = REPORT_NEW.match(line)
            if m:
                kind, index, old_index, pos = m.groups()
                new.append((kind, int(index or old_index), int(pos) if pos else None))
            m = REPORT_SIZE.match(line)
            if m:
                sizes.setdefault(m.group(1), []).append((int(m.group(2)), int(m.group(3))))
            m = REPORT_END.match(line)
            if m:
                ended.add(f"{m.group(1)}:{m.group(2)}")
    return {"sizes": sizes, "ended": ended, "new": new}


def new_video_problem(new):
    """Why a run whose report found the streams new only partway through is not taken: one is video; or None."""
    found = ", ".join(str(index) for kind, index, *_ in new or () if kind == "video")
    return found and (f"a video stream appears partway (ffmpeg: New video stream, index {found}): the video may "
                      "move to another stream for a while (a TS whose video PID changes), and the output would leave "
                      "those frames out") or None


# how the reasons of late_audio_problem start: audio found, data found that only looks like it, and not known (they are
# counted apart)
LATE_AUDIO = "an audio track appears partway"
LATE_GUESS = "data that looks like audio appears partway"
LATE_UNCHECKED = "could not check for audio that appears partway"
LATE_AUDIO_WHY = ("the first look at the file did not list it, and the output would leave its sound out (see "
                  "docs/TROUBLESHOOTING.md)")
LATE_GUESS_WHY = ("the file's track list does not say what it is, and if it is sound the output would leave it out (see "
                  "docs/TROUBLESHOOTING.md)")

# What the track list of a TS (PMT) says is audio: stream types; those of a program registered as HDMV (Blu-ray, M2TS),
# where they mean something else than elsewhere; and, for types that name no codec, the format a registration descriptor
# names or, for 0x06 (private data), a DVB descriptor. The list is ffmpeg's, with AC-4 and MPEG-H, which some versions
# do not know and list as data: audio by their standards, and left out of the output like the rest
TS_AUDIO = {0x03: "MPEG audio", 0x04: "MPEG audio", 0x0F: "AAC", 0x11: "AAC", 0x1C: "AAC", 0x2D: "MPEG-H",
            0x2E: "MPEG-H", 0x81: "AC-3", 0x87: "E-AC-3", 0x8A: "DTS", 0xC1: "AC-3", 0xC2: "E-AC-3", 0xCF: "AAC"}
TS_AUDIO_HDMV = {0x80: "PCM", 0x81: "AC-3", 0x82: "DTS", 0x83: "TrueHD", 0x84: "E-AC-3", 0x85: "DTS", 0x86: "DTS",
                 0xA1: "E-AC-3", 0xA2: "DTS"}
TS_AUDIO_DESC = {0x6A: "AC-3", 0x7A: "E-AC-3", 0x7B: "DTS", 0x7C: "AAC"}
TS_AUDIO_FORMAT = {b"AC-3": "AC-3", b"EAC3": "E-AC-3", b"AC-4": "AC-4", b"BSSD": "PCM", b"DTS1": "DTS", b"DTS2": "DTS",
                   b"DTS3": "DTS", b"Opus": "Opus"}
# A track whose list entry does not say what it is, or that is in no list, is told by its data, as ffmpeg does: this many
# PES packets in a row that begin with a frame header whose length fits (ts_sound), as other data seldom does
TS_FRAMES = 3
TS_FRAME_HEAD = 8  # bytes of a frame that show its codec and length
AC3_KBPS = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 448, 512, 576, 640)
MPEG_HZ = (44100, 48000, 32000)
MPEG_KBPS = {(3, 2): (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384),  # (MPEG-1, layer II)
             (3, 1): (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),  # layer III
             2: (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}  # MPEG-2 and 2.5, both layers
# PES packets that hold no sound whatever the list says: the stream map, padding, private stream 2, video, ECM, EMM,
# DSM-CC, metadata, the directory
TS_NOT_SOUND = {0xBC, 0xBE, 0xBF, *range(0xE0, 0xF3), 0xF8, 0xFC, 0xFF}
TS_SIZES = (188, 192, 204)  # bytes from one packet to the next: TS, M2TS, TS with error correction bytes
TS_SYNCS = 5  # this many packets in a row show where packets begin
TS_READ = 188 * 192 * 64  # bytes read at a time: 2.3 MB
TS_START = bytes(n >> 6 & 1 for n in range(256))  # a packet's second byte -> 1 when a PES packet or section starts in it
MPEG_CRC = []


def mpeg_crc(data):
    """CRC-32/MPEG-2 of data: 0 for a whole section of a TS table, which ends with its own."""
    if not MPEG_CRC:
        for n in range(256):
            n <<= 24
            for _ in range(8):
                n = (n << 1) ^ (0x104C11DB7 if n & 0x80000000 else 0)
            MPEG_CRC.append(n)
    crc = 0xFFFFFFFF
    for b in data:
        crc = (crc << 8 & 0xFFFFFFFF) ^ MPEG_CRC[crc >> 24 ^ b]
    return crc


def ts_descriptors(data):
    """(tag, content) of each descriptor in data; ends at one that does not fit."""
    at = 0
    while at + 2 <= len(data) and at + 2 + data[at + 1] <= len(data):
        yield data[at], data[at + 2:at + 2 + data[at + 1]]
        at += 2 + data[at + 1]


def ts_track_kind(stream_type, descriptors, hdmv):
    """What a track list entry says the track is: the codec's name for audio, "" for anything else, None when the
    entry does not say or names something that is not known here."""
    name = hdmv and TS_AUDIO_HDMV.get(stream_type) or TS_AUDIO.get(stream_type)
    if name or stream_type != 0x06 and stream_type < 0x80:
        return name or ""
    for tag, data in descriptors:
        name = TS_AUDIO_FORMAT.get(data[:4]) if tag == 0x05 else None if stream_type != 0x06 \
            else "AC-4" if tag == 0x7F and data[:1] == b"\x15" else TS_AUDIO_DESC.get(tag)
        if name:
            return name
    return None


def ts_frame(data):
    """(codec, length in bytes) of the audio frame that begins with data (TS_FRAME_HEAD bytes), or None."""
    a, b, c, d, e, f, g, h = data
    size = 0
    if a == 0x0B and b == 0x77:
        name = "AC-3"  # E-AC-3 as well
        if f >> 3 > 16:
            return None
        if f >> 3 > 10:
            size = (((c & 7) << 8 | d) + 1) * 2
        elif e >> 6 < 3 and (e & 63) < 2 * len(AC3_KBPS):
            kbps = AC3_KBPS[(e & 63) >> 1]
            size = (kbps * 4, 2 * (kbps * 960 // 441 + (e & 1)), kbps * 6)[e >> 6]
    elif a == 0x56 and b >= 0xE0:  # LATM
        name, size = "AAC", 3 + ((b & 31) << 8 | c)
    elif a == 0xFF and b & 0xF6 == 0xF0:  # ADTS
        name = "AAC"
        if (c >> 2 & 15) < 13:
            size = (d & 3) << 11 | e << 3 | f >> 5
    elif a == 0xFF and b >= 0xE0:
        name, version, layer = "MPEG audio", b >> 3 & 3, b >> 1 & 3  # 3: MPEG-1, 2: MPEG-2, 0: 2.5; layer II is 2, III 1
        # not layer I: UTF-16 text starts as it does (FF FE)
        if version != 1 and layer in (1, 2) and 0 < c >> 4 < 15 and (c >> 2 & 3) < 3:
            size = (72 if layer == 1 and version != 3 else 144) * 1000 * MPEG_KBPS[(3, layer) if version == 3 else 2][
                (c >> 4) - 1] // (MPEG_HZ[c >> 2 & 3] >> (4 - version) // 2) + (c >> 1 & 1)
    elif data[:4] == b"\x7f\xfe\x80\x01":
        name, size = "DTS", ((f & 3) << 12 | g << 4 | h >> 4) + 1
    return (name, size) if TS_FRAME_HEAD < size <= 8200 else None  # 8200: the longest of AAC, and more than the others


def ts_sound(data, kind, ended):
    """What the start of a PES packet, data, has in it: the codec's name, "" for no sound, or None while more of it is
    needed to tell (at most a frame and a little). kind: what the track list says of its PID; when that is None, data
    counts as sound when it begins with a frame that ends where the PES packet does or where another one begins. ended:
    the PES packet has no more than data, and None then says that it is not whole."""
    if not b"\0\0\1".startswith(data[:3]) or data[3:4] and data[3] in TS_NOT_SOUND:
        return ""
    if len(data) < 9:
        return None
    at, size = 9 + data[8], (data[4] << 8 | data[5]) + 6  # the length it gives, or 0 for none: 6
    size = size - at if size > 6 else len(data) - at if ended else None
    if size is not None and size <= 0:
        return ""
    sound = data[at:at + TS_FRAME_HEAD]
    if kind:
        return kind if sound else None
    if len(sound) < TS_FRAME_HEAD:
        return None if size is None or size >= TS_FRAME_HEAD else ""
    codec, n = ts_frame(sound) or ("", 0)
    if not n or size == n:
        return codec
    if size is not None and size < n + TS_FRAME_HEAD:
        return ""
    after = data[at + n:at + n + TS_FRAME_HEAD]
    if len(after) < TS_FRAME_HEAD:
        return None
    # DTS may have its HD part after each frame
    return codec if (ts_frame(after) or ("",))[0] == codec or codec == "DTS" and after[:4] == b"\x64\x58\x20\x25" else ""


class TsAudio:
    """Finds, in the packets of a whole TS given in order, the audio that is on none of the PIDs in known. A PID is
    audio while the track list (PMT) in force says so and only when a PES packet with data starts on it then: a track
    that is only in the list has no sound to lose. found: {PID: (codec, byte position of the first, whether only its
    data says so)}. unclear: {PID: (codec, position, why)} of those the list calls audio with a PES packet that does not
    show whether it has data."""

    def __init__(self, known):
        self.known = known
        self.found, self.unclear = {}, {}
        self.pmt_pid = {}  # program number -> the PID of its track list, by the PAT in force
        self.listed = set()  # the PIDs that had the track list of a program that is in the PAT
        self.stray = {}  # program number -> PID of the track lists of programs that are not, taken until there is one
        self.tracks = {}  # program number -> {PID: ts_track_kind} by its track list in force
        self.pat = {}  # section number -> {program number: PID} of the PAT version being read
        self.pat_version = None
        self.kinds = {}  # PID -> kind, over all programs
        self.last = {}  # what a section is of -> the last one read: most of them only repeat it
        self.open, self.count = {}, {}  # PID -> the start of a section to be continued, and its last packet's counter
        self.held = {}  # PID -> (kind, position, data, last packet's counter) of a PES packet that does not show yet
        self.runs = {}  # PID of an unknown kind -> (codec, packets in a row that begin with its frame, first position)
        self.update()

    def update(self):
        before, self.kinds = self.kinds, {}
        for tracks in self.tracks.values():
            for pid, kind in tracks.items():
                # in several programs: audio if one says so, else what one says, else not known
                self.kinds[pid] = max(kind, self.kinds.get(pid), key=lambda k: (bool(k), k is not None))
        self.runs = {pid: run for pid, run in self.runs.items() if before.get(pid, 0) == self.kinds.get(pid, 0)}
        self.tables = {0, *self.pmt_pid.values()}
        self.skip = ({0x1FFF} | self.known | set(self.found) | {pid for pid, kind in self.kinds.items() if kind == ""}) \
            - self.tables

    def packets(self, buf, at, size, n, base):
        """n packets of buf from at on, size bytes from one to the next. base: the position of buf in the file."""
        heads, low = buf[at + 1:at + n * size:size], buf[at + 2:at + n * size:size]
        starts = heads.translate(TS_START)

        def next_of(pid, i):
            i = low.find(pid & 255, i)
            while i >= 0 and heads[i] & 31 != pid >> 8:
                i = low.find(pid & 255, i + 1)
            return n if i < 0 else i

        i, start, more = -1, -1, {}
        while True:
            # the next packet where something starts, or that continues a section or a PES packet
            if start <= i:
                start = starts.find(1, i + 1)
                start = n if start < 0 else start
            if self.open or self.held:
                more = {pid: more[pid] if more.get(pid, -1) > i else next_of(pid, i + 1)
                        for pid in (*self.open, *self.held)}
                i = min(start, *more.values())
            else:
                i = start
            if i >= n:
                return
            pid = (heads[i] & 31) << 8 | low[i]
            if pid in self.skip and pid not in self.held:
                continue
            p = at + i * size
            flags, end = buf[p + 3], p + 188
            data = p + 4 + (buf[p + 4] + 1 if flags & 0x20 else 0)
            if not flags & 0x10 or data >= end:  # no payload
                continue
            hurt = heads[i] & 0x80  # the receiver's sign that there is an error in the packet
            if pid not in self.tables:
                self.pes(pid, buf[data:end], base + p, starts[i], flags & 15, flags & 0x20 and buf[p + 5] & 0x80,
                         "is scrambled" if flags & 0xC0 else "is damaged" if hurt else "")
            elif not hurt:
                self.table_packet(pid, flags & 15, buf[data:end], starts[i])

    def table_packet(self, pid, counter, data, start):
        """A packet of a PID with tables: sections may go on over packets, and several may be in one."""
        held = self.open.pop(pid, None)
        if held is not None and counter != (self.count[pid] + 1) & 15:  # a packet is missing or repeated
            if not start and counter == self.count[pid]:
                self.open[pid] = held
            held = None
        self.count[pid] = counter
        if start:  # the first byte says how much of data still belongs to the section before
            rest, data = data[1:1 + data[0]], data[1 + data[0]:]
            if held is not None and rest:
                self.sections(pid, held + rest)
                self.open.pop(pid, None)
        elif held is None:
            return
        else:
            data = held + data
        self.sections(pid, data)

    def sections(self, pid, data):
        while data and data[0] != 0xFF:
            size = 3 + ((data[1] & 15) << 8 | data[2]) if len(data) > 2 else 3
            if len(data) < size or len(data) < 3:
                self.open[pid] = data
                return
            self.section(pid, data[:size])
            data = data[size:]

    def section(self, pid, data):
        # a table's ID, its program (or the TS) and section number; and only one in force (current_next)
        if data[0] != (2 if pid else 0) or len(data) < 12 or not data[5] & 1:
            return
        key = (pid, data[3:5], data[6])
        if self.last.get(key) == data or mpeg_crc(data):
            return
        self.last[key] = data
        number, body = data[3] << 8 | data[4], data[8:-4]
        if pid == 0:
            version = (number, data[5])
            if version != self.pat_version:
                self.pat, self.pat_version = {}, version
                self.last = {k: v for k, v in self.last.items() if k[0] or k == key}  # its other sections count again
            self.pat[data[6]] = {body[k] << 8 | body[k + 1]: (body[k + 2] & 31) << 8 | body[k + 3]
                                 for k in range(0, len(body) - 3, 4) if body[k] or body[k + 1]}
            if len(self.pat) <= data[7]:  # not all of its sections yet
                return
            pmt_pid = {n: p for part in self.pat.values() for n, p in part.items()}
            if pmt_pid == self.pmt_pid:
                return
            # a program that is gone, or whose list moved, has no list until its next one
            self.tracks = {n: t for n, t in self.tracks.items() if pmt_pid.get(n, -1) == self.pmt_pid.get(n)}
            self.stray = {}
            self.pmt_pid = pmt_pid
            self.last = {k: v for k, v in self.last.items() if k[0] == 0}
        elif len(body) >= 4:
            # A list of a program that the PAT does not have is a late one of a program that is gone. But ffmpeg takes
            # it, and some files have another number in the list than in the PAT: it is in force until a list comes that
            # is the PAT's. What was found by then stays, whatever list told of it: a PID may be in several
            if self.pmt_pid.get(number) == pid:
                self.listed.add(pid)
                for n in [n for n, p in self.stray.items() if p == pid]:
                    del self.stray[n], self.tracks[n]
            elif number in self.pmt_pid or pid in self.listed:
                return
            else:
                self.stray[number] = pid
            at = 4 + ((body[2] & 15) << 8 | body[3])
            hdmv = any(tag == 0x05 and d[:4] in (b"HDMV", b"HDPR") for tag, d in ts_descriptors(body[4:at]))
            tracks = self.tracks[number] = {}
            while at + 5 <= len(body):
                size = (body[at + 3] & 15) << 8 | body[at + 4]
                tracks[(body[at + 1] & 31) << 8 | body[at + 2]] = ts_track_kind(
                    body[at], ts_descriptors(body[at + 5:at + 5 + size]), hdmv)
                at += 5 + size
        self.update()

    def pes(self, pid, data, pos, start, counter, jump, bad):
        """A packet with data on a PID that is audio or of an unknown kind. One where a PES packet starts is read, and
        those after it only until they show what is in it. jump: the counter may start anew. bad: why its data does not
        count, or ""."""
        if pid in self.held:
            kind, at, before, last = held = self.held.pop(pid)
            if counter == last and before.endswith(data) and not bad:  # sent twice
                self.held[pid] = held
                return
            if bad or not jump and counter != last + 1 & 15:  # what comes between is missing
                if kind:
                    self.unclear.setdefault(pid, (kind, at, bad or "is cut off"))
            elif not start:
                self.judge(pid, kind, at, before + data, counter)
            else:
                self.judge(pid, kind, at, before)
        if not start or pid in self.skip:
            return
        kind = self.kinds.get(pid)
        if not bad:
            self.judge(pid, kind, pos, data, counter)
        elif kind and (bad == "is scrambled" or ts_sound(data, kind, False) != ""):
            self.unclear.setdefault(pid, (kind, pos, bad))

    def judge(self, pid, kind, pos, data, counter=None):
        """What data, the start of a PES packet at pos, shows; without the counter of its last packet, all of it."""
        codec = ts_sound(data, kind, counter is None)
        if codec is None:
            if counter is not None:
                self.held[pid] = kind, pos, data, counter
            elif kind:
                self.unclear.setdefault(pid, (kind, pos, "is cut off"))
            return
        if not kind:
            name, n, first = self.runs.get(pid, ("", 0, pos))
            n, pos = (n + 1, first) if codec == name else (1, pos)
            self.runs[pid] = codec, n, pos
            if n < TS_FRAMES:
                return
        if codec:
            self.found[pid] = codec, pos, not kind
            self.skip.add(pid)

    def end(self):
        """The file has no more packets."""
        while self.held:
            pid, (kind, pos, data, _) = self.held.popitem()
            self.judge(pid, kind, pos, data)


def ts_packet_start(buf, at, last):
    """(position, bytes from one packet to the next) of the first packets in a row in buf from at on, or None. last:
    the file ends with buf, so fewer are enough at its end."""
    at = buf.find(b"G", at)
    while at >= 0:
        for size in TS_SIZES:
            there = buf[at:at + (TS_SYNCS - 1) * size + 1:size]
            if there.count(b"G") == len(there) and (len(there) == TS_SYNCS or last):
                if size == 192:  # M2TS: the 4 bytes of time before each packet can hold the same byte again and again
                    at = max(q for q in range(at, at + 5)
                             if (more := buf[q:q + (TS_SYNCS - 1) * size + 1:size]) and more.count(b"G") == len(more))
                return at, size
        at = buf.find(b"G", at + 1)
    return None


def ts_lost_audio(path, known, *others):
    """TsAudio of the whole TS at path, read once from its start to its end; others (TsAac) get the same packets. Damaged
    stretches are passed over, as ffmpeg does. Raises OSError, or ValueError when the file ends before its size or has no
    TS packets."""
    audio, seen = TsAudio(known), False
    with open(path, "rb", buffering=0) as f:
        total = os.fstat(f.fileno()).st_size
        buf, base, at, size, last = b"", 0, 0, 0, False
        while not last:
            new = f.read(TS_READ)
            last = not new
            buf, base, at = buf[at:] + new, base + at, 0
            while True:
                n = (len(buf) - at) // size if size else 0
                if size and last and (len(buf) - at) % size >= 188:  # the last packet, without its extra bytes
                    n += 1
                sync = buf[at:at + n * size:size] if n else b""
                good = n if sync.count(b"G") == n else n - len(sync.lstrip(b"G"))
                if good:
                    for reader in (audio, *others):
                        reader.packets(buf, at, size, good, base)
                    seen, at = True, at + good * size
                if size and good == n:
                    break  # the rest of a packet comes with the next read
                found = ts_packet_start(buf, at, last)
                if not found:
                    size, at = 0, max(at, len(buf) - TS_SYNCS * TS_SIZES[-1])
                    break
                at, size = found
        if base + len(buf) < total:
            raise ValueError(f"the file ended at byte {base + len(buf):,} of {total:,}")
    if not seen:
        raise ValueError("no TS packets found")
    audio.end()
    return audio


# how the reasons of sound_change start: the settings change, and not known
SOUND_CHANGE = "the sound's settings change partway"
SOUND_UNCHECKED = "could not check whether the sound's settings change partway"
# AAC in a TS comes as ADTS: each frame has a header with the sample rate, the channels and the profile, and may have
# others than the frame before. An MKV has them once for the whole track: ffmpeg takes them from the first frame and
# leaves the headers out. The other codecs of a TS (AC-3, E-AC-3, MPEG audio, DTS, TrueHD, AAC as LATM) keep what each
# frame says of itself in an MKV too, and play right whatever changes (#107)
ADTS = re.compile(b"\xff[\xf0\xf1\xf8\xf9]")
ADTS_RATES = 13  # the sample rates a header can name


def adts_header(data, at):
    """((profile, rate index, channel configuration), length in bytes) of the AAC frame at data[at], or None."""
    if len(data) < at + 7 or data[at] != 0xFF or data[at + 1] & 0xF6 != 0xF0:
        return None
    c, d = data[at + 2], data[at + 3]
    size = (d & 3) << 11 | data[at + 4] << 3 | data[at + 5] >> 5
    if c >> 2 & 15 >= ADTS_RATES or size < 8:
        return None
    return (c >> 6, c >> 2 & 15, (c & 1) << 2 | d >> 6), size


class AacTrack:
    """The ADTS headers of one AAC track, given piece by piece. doubtful: one has other settings than the first, or
    leaves the channels to the sound itself (configuration 0), where they may change too. Only then can the output sound
    otherwise. Whether it does is for sound_differs to tell: many such headers are damage, or change nothing that is
    heard. Headers are found as ffmpeg finds them: after a frame, else the next that can be one."""

    def __init__(self):
        self.first, self.doubtful, self.buf = None, False, b""
        self.skip = 0  # bytes of the last frame that are still to come

    def add(self, data):
        if self.doubtful:
            return
        buf, at = self.buf + data, self.skip
        while len(buf) - at >= 7:
            head = adts_header(buf, at)
            if head:
                self.first = self.first or head[0]
                if head[0] != self.first or not head[0][2]:
                    self.doubtful = True
                    return
                at += head[1]
            else:
                found = ADTS.search(buf, at + 1)
                at = found.start() if found else len(buf) - 1
        self.buf, self.skip = buf[at:], max(at - len(buf), 0)


class TsAac:
    """AacTrack of each of pids, from the packets of a whole TS given in order, as TsAudio gets them. Packets with the
    receiver's error sign or marked as scrambled count: ffmpeg takes their data too."""

    def __init__(self, pids):
        self.tracks = {pid: AacTrack() for pid in pids}
        self.heads = dict.fromkeys(pids)  # the start of a PES packet whose header is not whole yet; None: in no such
        self.inside = set()  # the PIDs whose next data goes on with the sound of a PES packet

    def packets(self, buf, at, size, n, base):
        heads, low = buf[at + 1:at + n * size:size], buf[at + 2:at + n * size:size]
        for pid, track in self.tracks.items():
            parts, i = [], low.find(pid & 255)
            while i >= 0:
                p = at + i * size
                if heads[i] & 0x1F == pid >> 8 and buf[p + 3] & 0x10:  # with a payload
                    data = buf[p + 4 + (buf[p + 4] + 1 if buf[p + 3] & 0x20 else 0):p + 188]
                    if heads[i] & 0x40:
                        self.inside.discard(pid)
                        self.heads[pid] = b""
                    if self.heads[pid] is not None:
                        data = self.heads[pid] = self.heads[pid] + data
                        if not b"\0\0\1".startswith(data[:3]) or data[3:4] and data[3] in TS_NOT_SOUND:
                            self.heads[pid] = None
                        elif len(data) >= 9 and len(data) >= 9 + data[8]:
                            self.heads[pid] = None
                            self.inside.add(pid)
                            data = data[9 + data[8]:]
                    if pid in self.inside:
                        parts.append(data)
                i = low.find(pid & 255, i + 1)
            if parts:
                track.add(b"".join(parts))


def from_child(p, pieces, src, feeds=()):
    """What the generator pieces takes from a pipe of the child p, which reads src, as it comes. It is read from now on,
    asked for or not, so that no child waits for another whose pipe is full. Asking raises ValueError when nothing came for
    STALL_SECS and the time a slow drive needs for all of src (the sound may end long before the video), however long
    the whole takes, and when p, or a child that feeds it, ended with an error or does not end within that time."""
    came, limit = queue.Queue(), int(STALL_SECS + os.path.getsize(src) / 20e6)

    def read():
        try:
            for piece in pieces:
                came.put(piece)
            came.put(None)
        except Exception as e:
            came.put(e)

    def give():
        while True:
            for _ in range(limit):
                try:
                    piece = came.get(timeout=1)  # no longer: on Windows Ctrl+C waits for it
                    break
                except queue.Empty:
                    pass
            else:
                raise ValueError(f"ffmpeg gave nothing for {limit // 60} min")
            if piece is None:
                break
            if isinstance(piece, Exception):
                raise ValueError(f"reading from ffmpeg: {piece}")
            yield piece
        for child in (p, *feeds):
            for _ in range(limit):
                try:
                    code = child.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    pass
            else:
                raise ValueError(f"ffmpeg did not end for {limit // 60} min")
            if code:
                raise ValueError(f"ffmpeg ended with exit code {code}")

    threading.Thread(target=read, daemon=True).start()
    return give()


def end_children(children):
    for p in children:
        if p.poll() is None:
            end_child(p, p.kill)


def copied_sound(src, index, form):
    """The packets of the audio stream index of src as ffmpeg copies them, written in form, piece by piece (from_child)."""
    children = []
    try:
        p = subprocess.Popen([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-i", str(src), "-map", f"0:{index}", "-c",
                              "copy", "-f", form, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        children.append(p)
        yield from from_child(p, iter(lambda: p.stdout.read1(1 << 16), b""), src)
    finally:  # also an interrupt
        end_children(children)


def settings_again(src, index):
    """The time (s) of the first packet of the audio stream index of src that comes with settings of its own, or None.
    MP4 (a track with several sample descriptions) and FLV (a new header, another PCM rate) give them apart from the
    sound."""
    unit = 0.0
    for line in b"".join(copied_sound(src, index, "framecrc")).decode("ascii", "replace").splitlines():
        m = re.match(r"#tb 0: (\d+)/(\d+)", line)
        if m:
            unit = int(m.group(1)) / int(m.group(2))
        cells = [c.strip() for c in line.split(",")]
        # "S=1, <name>, <bytes>, <checksum>", and "S=1, <bytes>" before ffmpeg 7; 10 bytes: samples to leave out
        if "S=1" in cells and "Skip Samples" not in cells and cells[-1] != "10":
            return int(cells[1]) * unit
    return None


# a decoded frame: (sample rate, channel layout, samples, checksum) and, when asked for, the level (dB) and the rate of
# zero crossings of each channel
HEARD = re.compile(rb"\[Parsed_ashowinfo\S* @ \S+\] n:\s*\d+ .*?chlayout:(.+?) rate:(\d+) nb_samples:(\d+) checksum:(\w+)")
LEVEL = re.compile(rb"\[Parsed_ametadata\S* @ \S+\] lavfi\.astats\.\d+\.(RMS_level|Zero_crossings_rate)=(\S+)")
LEVELS = ("astats=metadata=1:reset=1:measure_perchannel=RMS_level+Zero_crossings_rate:measure_overall=none,"
          "ametadata=print,")
QUIET = -70.0  # dB: below it two frames are as quiet as each other
# The source and the output may differ in so many frames of each in a row, at most 0.1 s of common sound. One damaged
# header in the source does that, as it is decoded with the wrong settings or not at all and the next frame begins anew,
# while the output has the sound right. One or two frames that do have other settings cannot be told from it
SLIP_SRC, SLIP_OUT = 2, 3
SLIPS = sorted(itertools.product(range(SLIP_SRC + 1), range(SLIP_OUT + 1)), key=sum)
LOST_MAX = 1000  # frames, at most, that the source may have lost in steady sound without a sign (first_difference)


def decoded(stderr):
    """The frames that ffmpeg's filters tell of in its messages."""
    levels, crossings = [], []
    with stderr:
        for line in stderr:
            m = LEVEL.match(line)
            if m:
                value = float(m.group(2))
                (levels if m.group(1) == b"RMS_level" else crossings).append(value)
                continue
            m = HEARD.match(line)
            if m:
                yield (int(m.group(2)), m.group(1).decode(), int(m.group(3)), m.group(4)), levels, crossings
                levels, crossings = [], []


def alike(a, b):
    """Whether two decoded frames sound the same: equal, or, with their levels, about as loud and as bright in each
    channel. AAC may have noise that the decoder makes up as it goes (PNS): after one damaged frame it makes up other
    noise, as loud, and no later frame is equal. Measured with made-up sound on ffmpeg 6.1.1 and 9.1: such frames are up
    to 0.6 dB and 0.044 apart, and those of a decoder that lost its settings mostly over 3 dB or 0.1."""
    if a[0][:3] != b[0][:3]:
        return False
    return a[0] == b[0] or 0 < len(a[1]) == len(b[1]) == len(a[2]) == len(b[2]) and (
        all(abs(max(x, QUIET) - max(y, QUIET)) <= 1 for x, y in zip(a[1], b[1]))
        and all(abs(x - y) <= 0.05 for x, y in zip(a[2], b[2])))


def next_alike(a, b):
    """The fewest frames (of a, of b) to pass over until the two go on alike, or None."""
    return next(((x, y) for x, y in SLIPS if x < len(a) and y < len(b) and alike(a[x], b[y])), None)


def same_end(source, output, new_source, new_output):
    """Whether the last new_source frames of source and the last new_output of output are alike to what the other has
    there, compared from the end back: before, either may have lost frames."""
    i, j = len(source), len(output)
    to_i, to_j = i - new_source, j - new_output
    while i > to_i or j > to_j:
        slip = next_alike(source[max(i - SLIP_SRC - 1, 0):i][::-1], output[max(j - SLIP_OUT - 1, 0):j][::-1])
        if not slip:
            return i - to_i <= SLIP_SRC and j - to_j <= SLIP_OUT
        i, j = i - slip[0] - 1, j - slip[1] - 1
    return True


def first_difference(src_frames, out_frames):
    """(seconds into the sound, source frame, output frame) where the two stop being alike for longer than SLIP_SRC and
    SLIP_OUT, or None. A frame is None where that side has ended. At the end it is no longer either, however many
    differences came before. But in steady sound a frame that the source lost to a damaged header shows only there, when
    one side has more left. That is no difference when both end alike (same_end) and the output has no fewer frames in
    all."""
    a, b, secs, slips, n = [], [], 0.0, 0, 0
    past, out_past = (collections.deque(maxlen=2 * LOST_MAX) for _ in "ab")  # the frames before a and b
    ahead = 0  # how many frames more of the output than of the source are in them
    while True:
        a += itertools.islice(src_frames, SLIP_SRC + 1 - len(a))
        b += itertools.islice(out_frames, SLIP_OUT + 1 - len(b))
        slip = next_alike(a, b)
        if not slip:
            lost = min(LOST_MAX, SLIP_OUT + slips + n // 100)  # how far back an end is looked at: no allowance by itself
            a_end = a + list(itertools.islice(src_frames, lost + 1))
            b_end = b + list(itertools.islice(out_frames, 2 * lost + 1))
            more = len(b_end) - len(a_end)
            if len(a_end) <= SLIP_SRC and len(b_end) <= SLIP_OUT:
                return None
            if len(a_end) <= lost and more <= lost and ahead + more >= -SLIP_SRC \
                    and same_end([*past, *a_end], [*out_past, *b_end], len(a_end), len(b_end)):
                return None
            return secs, a[-1][0] if a else None, b[min(len(a), len(b)) - 1][0] if b else None
        x, y = slip
        slips += bool(x or y)
        ahead += y - x
        n += 1
        secs += sum(f[0][2] / f[0][0] for f in a[:x + 1])
        past.extend(a[:x + 1])
        out_past.extend(b[:y + 1])
        del a[:x + 1], b[:y + 1]


def sound_differs(src, index, form):
    """first_difference of the audio stream index of src, decoded, and the same stream copied as into the output and
    decoded from there. The copy goes through a pipe, so nothing is stored, and src is read once. form: a container that
    can be piped and keeps the settings as an MKV does, once, from the first frame (flv for AAC: an MKV cannot be piped
    with them; the frames from it are those from an MKV, as measured). When the sound seems to differ though its form is
    the same, all of it is compared again by its levels (alike), which takes longer. Raises ValueError when no frame
    could be read of one side: nothing is known then."""
    env = {**os.environ, "AV_LOG_FORCE_NOCOLOR": "1"}  # it has the last word: decoded() knows plain messages only
    for levels in ("", LEVELS):
        # only the first channel goes on: a layout that damage made up may be one that ffmpeg cannot convert
        args = "-af", levels + "ashowinfo,channelmap=0:mono", "-f", "null", "-"
        children = []
        try:
            a = subprocess.Popen([FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-max_error_rate", "1", "-i", str(src), "-map",
                                  f"0:{index}", *args, "-map", f"0:{index}", "-c", "copy", "-f", form, "pipe:1"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            children.append(a)
            with a.stdout:  # the second has it: the first is to see when that ends
                b = subprocess.Popen([FFMPEG, "-hide_banner", "-nostdin", "-nostats", "-max_error_rate", "1", "-f", form, "-i",
                                      "pipe:0", "-map", "0:a:0", *args],
                                     stdin=a.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
                children.append(b)
            sides = []
            for side, frames in (("source", from_child(a, decoded(a.stderr), src)),
                                 ("output", from_child(b, decoded(b.stderr), src, (a,)))):
                first = next(frames, None)
                if first is None:
                    raise ValueError(f"no sound of the {side} could be read")
                sides.append(itertools.chain([first], frames))
            found = first_difference(*sides)
        finally:
            end_children(children)
        if not (found and found[1] and found[2] and found[1][:3] == found[2][:3]):
            return found
    return found


def sound_change(src, info):
    """(why src is not converted or None, what was read or None), before the encode, which tells nothing of it: whether
    the settings of an audio track change partway so that the output, which has them once, would sound otherwise (#107).
    What can do so is found by reading src whole (AAC that has its settings in each frame, ADTS: any TS, and other files
    when ffprobe gives no settings for the track) or its packets (PCM in an FLV, whose tags have them). Only a track with
    a sign of it is decoded and compared (sound_differs). An error is a reason too: what is not known is not taken.
    What was read: (file_state of src before, TsAudio or None), for read_again."""
    tracks = [s for s in info["streams"] if s.get("codec_type") == "audio"]
    form = (info.get("format") or {}).get("format_name")
    aac = [s for s in tracks if s.get("codec_name") == "aac" and (form == "mpegts" or not s.get("extradata_size"))]
    pcm = [s for s in tracks if form == "flv" and str(s.get("codec_name")).startswith("pcm_")]
    if not aac and not pcm:
        return None, None
    state, hidden = file_state(src), None
    try:
        say(f"    reading the source first ({os.path.getsize(src) / 1e9:.2f} GB) to check that its "
            f"{'AAC' if aac else 'PCM'} sound keeps one sample rate and channel count")
        if aac and form == "mpegts":
            if any(s.get("id") is None for s in tracks):
                raise ValueError("ffprobe gives no PID for an audio track")
            watch = TsAac([int(s["id"], 0) for s in aac])
            hidden = ts_lost_audio(src, {int(s["id"], 0) for s in tracks}, watch)
            doubtful = [(s, f"PID {s['id']}", "flv") for s in aac if watch.tracks[int(s["id"], 0)].doubtful]
        else:
            doubtful = []
            for s in aac:
                track = AacTrack()
                for data in copied_sound(src, s["index"], "data"):
                    track.add(data)
                    if track.doubtful:
                        doubtful.append((s, f"stream {s['index']}", "flv"))
                        break
        doubtful += [(s, f"stream {s['index']}", "matroska") for s in pcm if settings_again(src, s["index"]) is not None]
        if doubtful:
            say("    its settings seem to change: decoding the sound to compare it with what the output would have")
        for s, name, through in doubtful:
            found = sound_differs(src, s["index"], through)
            if found:
                at, source, output = found
                there, here = (f"{f[0]} Hz {f[1]}" if f else "no more sound" for f in (output, source))
                if there == here:
                    there = "other sound or silence"
                return (f"{SOUND_CHANGE} ({name}, {clock(at)} into the sound: {here}, and {there} in the output): an MKV holds "
                        "them once, so the sound would play wrong or fall silent from there on (see docs/TROUBLESHOOTING.md)"
                        ), (state, hidden)
    except Exception as e:
        return (f"{SOUND_UNCHECKED} ({type(e).__name__}: {' '.join(str(e).split())[:200]}): the output may play wrong (see "
                "docs/TROUBLESHOOTING.md)"), None
    return None, (state, hidden)


def read_again(src, info, seen):
    """sound_change after the encode, when src is not the file it read before (seen): it grew or was written again, and
    what was read then says nothing of what ffmpeg read since. Otherwise (None, seen)."""
    if not seen or seen[0] and file_state(src) == seen[0]:
        return None, seen
    say("    the source changed since it was read")
    return sound_change(src, info)


def clock(secs):
    return f"{int(secs) // 3600}:{int(secs) // 60 % 60:02}:{int(secs) % 60:02}"


def settings_again_problem(src, info):
    """Why ffmpeg made an output with a broken track list, when it is this, or None: the settings of AAC sound that come
    again partway, the same or not, are written over the start of the list (MP4, FLV; ffmpeg 6.1.1 and 9.1 alike)."""
    try:
        for s in info["streams"]:
            if s.get("codec_type") == "audio" and s.get("codec_name") == "aac" and s.get("extradata_size"):
                at = settings_again(src, s["index"])
                if at is not None:
                    return (f"{SOUND_CHANGE}, or are given again (stream {s['index']}: at {clock(at)}): ffmpeg cannot put "
                            "such sound in an MKV as it is (see docs/TROUBLESHOOTING.md)")
    except Exception:  # only the reason is wanted here: the output is not taken anyway
        pass
    return None


def late_audio_problem(log, info, src, hidden=None):
    """Why the last encode written to log is not taken, or None: the source src has audio that its probe info does not
    list, as it starts after what ffprobe reads to list the streams (#97), so the output has no sound from it; or that
    cannot be told. ffmpeg's report of the encode, which read the whole source, tells of each new stream (FRAME_SIZES,
    "new"). A TS lists streams before their packets, by PID, and there ffmpeg does not tell of one with a lower index
    than a stream that spoke before it, nor of audio on a PID it has as a stream of another kind (#100). Both need a
    stream that is neither the video nor audio, listed at first or new: such a TS is read once more to its end, and
    only audio that is in its track list and has packets, or whose packets show it, counts (TsAudio, #101). hidden: the
    TsAudio of src when it was read before the encode (sound_change): it is not read again then."""
    rec = FRAME_SIZES.get(str(log))
    new = rec.get("new") or [] if isinstance(rec, dict) else []
    for kind, index, pos in new:
        if kind == "audio":
            at = f", at byte {pos:,}" if pos is not None else ""
            return f"{LATE_AUDIO} (ffmpeg: New audio stream, index {index}{at}): {LATE_AUDIO_WHY}"
    if (info.get("format") or {}).get("format_name") != "mpegts" \
            or not new and all(s.get("codec_type") in ("video", "audio") for s in info["streams"]):
        return None
    listed = [s.get("id") for s in info["streams"] if s.get("codec_type") == "audio"]
    if None in listed:
        raise ValueError("ffprobe gives no PID for an audio track")
    known = {int(pid, 0) for pid in listed}
    if not hidden:
        say(f"    reading the source once more ({os.path.getsize(src) / 1e9:.2f} GB) for audio that its data or subtitle "
            "tracks can hide from ffmpeg")
    audio = hidden or ts_lost_audio(src, known)
    if audio.found:
        found = sorted(audio.found.items(), key=lambda t: t[1][2])  # what the track list calls audio first
        sure = not found[0][1][2]
        tracks = "; ".join(f"PID {pid:#x}, {'looks like ' if guess and sure else ''}{name}, from byte {pos:,}"
                           for pid, (name, pos, guess) in found)
        return f"{LATE_AUDIO if sure else LATE_GUESS} ({tracks}): {LATE_AUDIO_WHY if sure else LATE_GUESS_WHY}"
    if audio.unclear:
        pid, (name, pos, why) = next(iter(audio.unclear.items()))
        raise ValueError(f"PID {pid:#x}, {name}, {why} at byte {pos:,}")
    return None


def late_audio_check(log, info, src, hidden=None):
    """late_audio_problem, but an error in it is a reason too: what is not known is not taken, and the caller then
    removes the output and records the failure as for any other."""
    try:
        return late_audio_problem(log, info, src, hidden)
    except Exception as e:
        return (f"{LATE_UNCHECKED} ({type(e).__name__}: {' '.join(str(e).split())[:200]}): the output may leave sound out (see "
                "docs/TROUBLESHOOTING.md)")


def report_problem(log, vindex):
    """Why the last run written to log is not taken, or None (FRAME_SIZES): a video stream appeared partway, or the
    picture of the source's video stream vindex changed size partway, or that cannot be told (no report, one that
    cannot be read or is not whole, or one that gives no size for that stream): the output is not taken then either."""
    rec = FRAME_SIZES.get(str(log))
    if rec is None:
        return f"{NO_SIZE_CHECK}: ffmpeg wrote no report"
    if isinstance(rec, str):
        return f"{NO_SIZE_CHECK}: {rec}"
    problem = new_video_problem(rec.get("new"))
    if problem:
        return problem
    if f"0:{vindex}" not in rec["ended"]:
        return f"{NO_SIZE_CHECK}: ffmpeg's report ends before its summary of video stream {vindex} (cut short)"
    sizes = list(dict.fromkeys(rec["sizes"].get(f"0:{vindex}") or []))
    if not sizes:
        return f"{NO_SIZE_CHECK}: ffmpeg's report gives no picture size for video stream {vindex}"
    if len(sizes) < 2:
        return None
    return (f"picture size changes partway ({' -> '.join(f'{w}x{h}' for w, h in sizes)}): the output would keep the "
            "first size throughout")


def count_source_error(seen, line):
    """Count line (one line of ffmpeg's stderr, stripped) in seen (see SOURCE_ERRORS) if it is about reading the
    source: a demuxer or decoder error, such as a damaged packet or a file that ends early."""
    if line and not line.startswith(NOT_SOURCE) and not HWDEC_FALLBACK.fullmatch(line) \
            and not NULL_MUXER_DTS.fullmatch(line):
        seen[0] += 1
        seen[1] = seen[1] or line[:200]


def source_errors(log):
    """(count, first, checked) for the last encode run_ffmpeg wrote to log (at -loglevel error): the lines ffmpeg wrote
    while reading or decoding the source (count_source_error). Such an encode leaves the broken part out and still
    exits 0, and the output checks pass it when the source gives no frame count (MKV). Streams copied as they are
    (audio, subtitles) are not decoded, so damage there gives no line. checked is False when there is no record of
    that encode or its stderr was not read to its end: whether the source gave errors is then not known (count holds
    the lines read before)."""
    seen = SOURCE_ERRORS.get(str(log))
    return (seen[0], seen[1], seen[2]) if seen else (0, "", False)


def source_errors_note(n, first, log, checked=True, check_rc=None):
    """The note for an output made from a source that gave errors while it was read, or whose encode could not be
    checked for them (source_errors). check_rc: the exit code of a strict check (strict_check_cmd) whose messages
    were all read, with no error line, when it was not 0."""
    if not n:
        why = (f"the strict check ended with exit code {check_rc} and no error line" if check_rc
               else "ffmpeg's messages were not all read")
        return (f"note: errors reading the source could not be checked ({why}; log: "
                f"{log}). The output may be missing parts of the source; play it before deleting the original")
    return (f"note: errors reading the source: ffmpeg reported {'at least ' if not checked else ''}{n} "
            f"line{'s' if n != 1 else ''} (first: {first}; log: {log}). The output may be missing parts of the source; "
            "play it before deleting the original")


# the state.tsv note of a conversion from a source that gave errors while it was read, after out_md5: where the
# original is (left at its own path, or the backup as usual) and the output, last since a path may hold spaces
SOURCE_ERRORS_ROW = re.compile(r"\bsource_errors=(\d+|unchecked) original=(source|backup) output=(.+)$")


def source_error_rows(state_path):
    """rel -> (error lines, 'source' or 'backup', output rel) of each file whose last state.tsv row is a conversion
    from a source that gave errors while it was read (error lines None: they could not be checked)."""
    rows = {}
    for line in state_lines(state_path):
        f = line.split("\t")
        if len(f) >= 2:
            m = SOURCE_ERRORS_ROW.search(f[6]) if f[1] == "done" and len(f) > 6 else None
            n = None if m and m.group(1) == "unchecked" else int(m.group(1)) if m else None
            rows[f[0]] = (n, m.group(2), m.group(3)) if m else None
    return {rel: r for rel, r in rows.items() if r}


def log_file(logs, rel, suffix=".log"):
    """The log of rel's file in folder logs: rel with each / as __, cut from the front so that it fits, with suffix,
    in a file name. File names are capped at 255 bytes, and Korean takes 3 bytes per char in UTF-8. The .log keeps
    the name it has always had (the progress pane opens it by that name). A name that a longer suffix (.check.log)
    has to cut further ends with a short hash of rel instead, so two such names do not meet."""
    body = rel.replace("/", "__")[-150:].encode()[-251:].decode(errors="ignore")
    room = 255 - len(suffix.encode())
    if len(body.encode()) > room:
        tag = "~" + hashlib.md5(rel.encode()).hexdigest()[:8]
        body = body.encode()[len(body.encode()) - room + len(tag):].decode(errors="ignore") + tag
    return Path(logs) / (body + suffix)


def kept_output_path(src):
    """A free name beside src for the output of a source whose original stays at its own path and has the output's
    name (an MKV): <stem>.av1.mkv, then <stem>.av1 (2).mkv and so on, as --try names its outputs (trial_names). It is
    created empty (O_EXCL), so no file is written over. None when the first 999 names are all taken."""
    for n in range(1, 1000):
        p = trial_names(src.parent, src, n)[0]
        try:
            os.close(os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return p
        except FileExistsError:
            continue
    return None


def frames_problem(src_frames, tmp, oindex, what="src"):
    """Why the output tmp (its video stream oindex) does not hold src_frames frames, give or take 1% (at least 2), or
    None. The output's packets are counted, reading the whole file."""
    out_frames = packet_count(tmp, oindex)
    if not out_frames or abs(out_frames - src_frames) > max(2, src_frames * 0.01):
        return f"frame count mismatch {what}={src_frames} out={out_frames}"
    return None


def check_output(args, info, vs, tmp, log=None, delete=False, changes=None, src=None, seen=None):
    """Why the encoded tmp does not match the source, or None if it does. log: the encode's log, whose run_ffmpeg
    record says whether a video stream appeared or the picture size changed during the encode (report_problem), and,
    with src, the source, whether audio did (late_audio_check). seen: what sound_change read of src before the encode
    (read_again). delete: the original is to be deleted or replaced after: a check that cannot be made (where the
    output's video ends) fails the output then, and is only noted otherwise (the original stays in the backup folder)."""
    oinfo = probe(tmp)
    ovs = main_video(oinfo) if oinfo else None
    d_src, d_out = duration(info, vs), duration(oinfo, ovs) if ovs else None
    tol = max(1.0, d_src * 0.005) if d_src else None
    v_end = video_end(oinfo, ovs) if ovs else None
    # where the source's video ends, when the source itself says so (MKV, MP4): the output's video is held to that.
    # Else (a TS, whose video may move to another stream partway, or no such record) to the whole file's length, and a
    # source whose own video ends before its audio fails too: it is kept as it is
    src_end = video_end(info, vs, trusted_only=True)
    n_of = lambda inf, t: sum(1 for s in inf["streams"] if s.get("codec_type") == t)
    n_pics = lambda inf: sum(1 for s in inf["streams"] if s.get("disposition", {}).get("attached_pic"))
    deep = lambda s: any(b in s.get("pix_fmt", "") for b in ("10", "12"))  # more than 8 bits
    problem = None
    if not ovs or ovs.get("codec_name") != "av1":
        problem = "output has no AV1 video"
    elif log is not None and report_problem(log, vs["index"]):
        problem = report_problem(log, vs["index"])
    elif src is not None and (again := read_again(src, info, seen))[0]:
        problem = again[0]
    elif log is not None and src is not None and (late := late_audio_check(log, info, src, again[1] and again[1][1])):
        problem = late
    elif len(video_streams(oinfo)) != len(video_streams(info)):
        problem = (src is not None and settings_again_problem(src, info)
                   or f"video stream count differs src={len(video_streams(info))} out={len(video_streams(oinfo))}")
    elif d_src and (not d_out or abs(d_out - d_src) > tol):
        problem = f"duration mismatch src={d_src:.1f}s out={d_out or 0:.1f}s"
    elif d_src and v_end is None and delete:
        problem = "cannot tell where the output's video ends (the original is kept)"
    elif d_src and v_end is not None and src_end is not None and v_end < src_end - tol:
        problem = f"output video ends early: source video {src_end:.1f}s, output video {v_end:.1f}s"
    elif d_src and v_end is not None and src_end is None and v_end < d_src - tol:
        # the container's length is the longest track's: an output whose video stops early (the source's video moved
        # to another stream partway, as a TS whose video PID changes) still has the full length from its audio
        problem = (f"output video ends early: src={d_src:.1f}s, output video {v_end:.1f}s (or the source's own video "
                   "ends before its audio; this source does not say where its video ends, so it is kept as it is)")
    elif n_of(oinfo, "audio") != n_of(info, "audio"):
        problem = "audio stream count differs"
    elif n_of(oinfo, "subtitle") != n_of(info, "subtitle"):
        problem = "subtitle stream count differs"
    elif n_of(oinfo, "attachment") + n_pics(oinfo) != n_of(info, "attachment") + n_pics(info):
        problem = "attachment/cover count differs"
    elif deep(vs) and not deep(ovs):
        problem = f"bit depth lost: {vs.get('pix_fmt')} -> {ovs.get('pix_fmt')}"
    elif rgb(vs) and ovs.get("color_space") != "bt709":
        problem = "RGB conversion: output has no BT.709 matrix tag"
    elif any(vs.get(k) in HDR_TAGS and ovs.get(k) != vs.get(k) for k in ("color_transfer", "color_primaries")):
        problem = (f"HDR colour tags lost: {vs.get('color_transfer')}/{vs.get('color_primaries')}"
                   f" -> {ovs.get('color_transfer')}/{ovs.get('color_primaries')}")
    else:
        src_frames = int(vs["nb_frames"]) if str(vs.get("nb_frames", "")).isdigit() else None
        problem = frames_problem(src_frames, tmp, ovs["index"]) if src_frames else None
        if not problem:
            problem = decode_errors(tmp, d_out or d_src or 0, args.encoder == "nvenc" and not args.no_hwdec)
    if not problem and d_src and v_end is None:  # not delete: the original stays in the backup folder
        say("    note: cannot tell where the output's video ends; play its end before deleting the original")
    if not problem and changes is not None:
        if static_hdr(info, vs):
            read_frames(tmp, oinfo, ovs)
        changes.extend(output_changes(info, vs, oinfo, ovs))
    return problem


def trial_names(out_dir, src, n):
    """Output, temp output and log of the n-th try: <stem>.av1.mkv, then <stem>.av1 (2).mkv and so on."""
    final = out_dir / (src.stem + (".av1" if n == 1 else f".av1 ({n})") + ".mkv")
    return final, final.with_name(final.stem + TMP_SUFFIX), final.with_name(final.name + ".log")


def trial_reserve(out_dir, src, create=True):
    """The first n whose output, temp output and log are all free, each created empty (O_EXCL) so that
    nothing else can take them and no existing file is ever written over. With create=False, only
    the names that would be used. Never the source itself."""
    for n in range(1, 1000):
        names = trial_names(out_dir, src, n)
        if not create:
            if not any(os.path.lexists(p) for p in names) and src not in names:
                return names
            continue
        made = []
        try:
            for p in names:
                os.close(os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                made.append(p)
            return names
        except FileExistsError:
            for p in made:  # only the empty files this attempt created
                p.unlink(missing_ok=True)
    raise SystemExit(f"No free output name for {src.stem} in {out_dir}; clear out old trial outputs.")


def trial(args, src, out_dir, dry=False, fallback=None, no_svt=False):
    """Convert just this one file to a new file in out_dir. The source is only read: it is not moved,
    renamed or deleted, and nothing else in its folder is looked at. With dry, only say what would be
    done, writing nothing. With fallback, an encode that fails is tried again with that encoder, stopping at
    the first error decoding the source. With no_svt, a failed encode says what to do to get SVT.
    Returns the exit code."""
    say(f"Trial of one file{' (dry run: nothing is written)' if dry else ''}: {src}")
    say(f"    encoder={args.encoder}, original stays where it is, output goes to {out_dir}")
    say(f"    {METADATA_SCOPE}")
    info = probe(src)
    vs = main_video(info) if info else None
    if not vs:
        say("    FAIL: cannot read a video stream (not a video, or ffprobe cannot open it)")
        return FAILED_EXIT
    if vs.get("codec_name") == "av1":
        say("    already AV1: nothing to convert")
        return 0
    hdr = source_hdr(src, info, vs)
    if hdr and not args.allow_hdr_loss:
        say(f"    {hdr_skip(hdr, vs)}")
        return 0
    if len(video_streams(info)) > 1:
        say(f"    not converted: {multi_video_note(len(video_streams(info)))}; a folder run leaves it as it is too")
        return 0
    if unknown_audio_skip(info):
        say(f"    {unknown_audio_skip(info)}")
        return 0
    amount = lambda n: f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"
    say(f"    {vs.get('codec_name')} {vs.get('width')}x{vs.get('height')}, {amount(src.stat().st_size)}")
    changes = source_changes(info, vs, hdr)
    show_changes(src.name, changes + expected_changes(info, vs))
    if dry:
        say(f"    would write: {trial_reserve(out_dir, src, create=False)[0]}")
        return 0
    try:
        problem, seen = sound_change(src, info)
    except KeyboardInterrupt:
        say("\nInterrupted. No output was written; the original was not touched.")
        return 130
    if problem:
        say(f"    FAIL: {problem}. The original was not touched.")
        return FAILED_EXIT
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="av1batch-covers-") as covers_dir:
        # before the output names are reserved: Ctrl+C here leaves none of them behind, and a re-run gets the
        # first name (#21). The covers go with this temp folder
        try:
            covers = extract_covers(src, info, Path(covers_dir))
        except KeyboardInterrupt:
            say("\nInterrupted. No output was written; the original was not touched.")
            return 130
        final, tmp, log = trial_reserve(out_dir, src)
        t0 = time.time()
        try:
            rc = run_ffmpeg(build_cmd(args, src, tmp, info, vs, covers=covers), log)
            if rc != 0 and "-hwaccel" in build_cmd(args, src, tmp, info, vs):
                say(f"    ffmpeg rc={rc} with GPU decode, retrying with CPU decode")
                args = argparse.Namespace(**{**vars(args), "no_hwdec": True})
                rc = run_ffmpeg(build_cmd(args, src, tmp, info, vs, covers=covers), log)
            if rc != 0 and fallback:  # the same log: a --try writes no file but the three it reserved
                say(f"    ffmpeg rc={rc} with av1_nvenc; retrying with libsvtav1 (CPU, {STRICT_NOTE}), "
                    f"svt preset {args.preset}")
                args = argparse.Namespace(**{**vars(args), "encoder": fallback})
                rc = run_ffmpeg(build_cmd(args, src, tmp, info, vs, covers=covers, strict=True), log)
        except KeyboardInterrupt:
            tmp.unlink(missing_ok=True)
            final.unlink(missing_ok=True)
            say("\nInterrupted. Partial output removed; the original was not touched.")
            return 130
    secs = time.time() - t0
    try:
        problem = (f"ffmpeg rc={rc}, see {log}" if rc != 0 or not tmp.exists()
                   else check_output(args, info, vs, tmp, log, changes=changes, src=src, seen=seen))
    except KeyboardInterrupt:  # during the output check (test decode, frame count)
        tmp.unlink(missing_ok=True)
        final.unlink(missing_ok=True)
        say("\nInterrupted. Partial output removed; the original was not touched.")
        return 130
    if problem:
        tmp.unlink(missing_ok=True)
        final.unlink(missing_ok=True)
        say(f"    FAIL: {problem}. The original was not touched.")
        if no_svt and rc != 0:
            say(f"    {NO_SVT_HINT}: run --try again with --encoder svt")
        return FAILED_EXIT
    os.replace(tmp, final)  # over the empty file reserved for it above
    size, out_size = src.stat().st_size, final.stat().st_size
    say(f"    output:   {final}")
    say(f"    original: {src} (unchanged)")
    say(f"    size: {amount(size)} -> {amount(out_size)} ({out_size / size:.0%} of the original), "
        f"{secs / 60:.1f} min")
    if args.encoder == "svt" and chroma_note(vs):
        say(f"    {chroma_note(vs)}")
    if out_size / size > args.max_ratio:
        say(f"    note: above --max-ratio {args.max_ratio}; a folder run would keep this original as it is")
    n_err, first_err, checked = source_errors(log)
    flagged = n_err > 0 or not checked  # a folder run would keep this original, even with --delete-original
    if flagged:
        say(f"    {source_errors_note(n_err, first_err, log, checked)}")
    if changes:
        show_changes(src.name, changes)
        try:
            with log.open("a", encoding="utf-8") as f:
                f.write("\nav1batch: Keep the original: " + "; ".join(changes) + "\n")
        except OSError as e:
            say(f"    could not save these notices to {log}: {e}")
    say("Play the output and compare. Nothing else was changed; delete the output when you are done with it.")
    return SOURCE_ERRORS_EXIT if flagged else 0


def end_child(p, end):
    """End child p with end() and wait until it has ended, so the caller removes its output only then. A Ctrl+C
    meanwhile asks for kill instead (on Windows terminate is a kill already: the end asked for is not asked again) and
    the wait goes on; the Ctrl+C is passed on once it has ended. An end() that fails (the child had ended, or refuses)
    leaves it to the wait, which has no time limit (#42). On Windows the wait is for the process handle itself: when a
    kill is refused while the process is ending, Popen takes the exit code it already has, and wait() then returns
    while the process still holds its files open."""
    interrupted, asked = None, None
    while True:
        try:
            if end != asked:
                try:
                    end()
                except OSError:
                    pass
                asked = end
            rc = p.wait()
            handle = getattr(p, "_handle", None)  # Popen's own; without it, the wait above is all there is
            if _winapi and handle is not None:
                try:
                    _winapi.WaitForSingleObject(int(handle), _winapi.INFINITE)
                except (OSError, ValueError):  # a handle already closed: the process had ended
                    pass
            break
        except KeyboardInterrupt as e:
            interrupted = e
            if os.name != "nt":
                end = p.kill
    if interrupted:
        raise interrupted
    return rc


def run_ffmpeg(cmd, logfile):
    """Run ffmpeg, mirror its stats line on the terminal, keep stderr in logfile.
    Kill it when its frame count has not moved for STALL_SECS. When reading its stderr fails, it is ended too and the
    encode counts as failed: the exit code returned is never 0 then (#35). Writing the log or the terminal failing is
    not that: ffmpeg is ended and the error goes on, as before #35 (#42).
    ffmpeg also writes a report (FFREPORT) at verbose level into a temp folder of its own, its working folder, which is
    removed after: the sizes the picture was set up for, and video streams found partway, are read from it (FRAME_SIZES). A report that cannot be read is
    recorded as such, and the output is then not taken (report_problem). The command's own messages stay at the level it
    gives, so the lines counted as errors are the same."""
    seen = SOURCE_ERRORS[str(logfile)] = [0, "", False]  # filled from the stderr read below
    FRAMES.pop(str(logfile), None)
    FRAME_SIZES.pop(str(logfile), None)
    report_dir = tempfile.mkdtemp(prefix="av1batch-report-")
    try:
        rc = _run_ffmpeg(cmd, logfile, seen, report_dir)
        try:
            FRAME_SIZES[str(logfile)] = read_report(Path(report_dir) / REPORT_NAME)
        except FileNotFoundError:
            FRAME_SIZES[str(logfile)] = "ffmpeg wrote no report"
        except OSError as e:
            FRAME_SIZES[str(logfile)] = f"ffmpeg's report cannot be read ({e})"
        rec = FRAME_SIZES[str(logfile)]
        notes = [f"{NO_SIZE_CHECK}: {rec}"] if isinstance(rec, str) else [
            f"picture size changes partway in stream {k} ({' -> '.join(f'{w}x{h}' for w, h in dict.fromkeys(s))})"
            for k, s in rec["sizes"].items() if len(set(s)) > 1] + [n for n in [new_video_problem(rec["new"])] if n]
        if notes:
            with open(logfile, "ab") as log:
                log.write("".join(f"\nav1batch: {n}\n" for n in notes).encode())
        return rc
    finally:
        shutil.rmtree(report_dir, ignore_errors=True)
        if os.path.lexists(report_dir):  # a report still held open by another program: left behind, and said so
            try:
                with open(logfile, "ab") as log:
                    log.write(f"\nav1batch: could not remove {report_dir}; delete it by hand\n".encode())
            except OSError:
                pass


def _run_ffmpeg(cmd, logfile, seen, report_dir):
    """run_ffmpeg's run of ffmpeg itself, with report_dir as its working folder and its report there."""
    # a relative path to ffmpeg would be taken from the working folder given below
    exe = os.path.abspath(cmd[0]) if os.path.dirname(str(cmd[0])) else cmd[0]
    env = {**os.environ, "FFREPORT": f"file={REPORT_NAME}:level={REPORT_LEVEL}"}
    with open(logfile, "wb") as log:
        log.write((" ".join(cmd) + "\n\n").encode())
        p = subprocess.Popen([exe, *cmd[1:]], stderr=subprocess.PIPE, cwd=report_dir, env=env)
        progress = {"frame": None, "at": time.monotonic()}
        stalled = threading.Event()

        def watch():
            while p.poll() is None:
                if time.monotonic() - progress["at"] > STALL_SECS:
                    stalled.set()
                    p.kill()
                    return
                time.sleep(5)

        threading.Thread(target=watch, daemon=True).start()
        buf = b""
        try:
            while True:
                try:
                    ch = p.stderr.read(1)
                except OSError as e:
                    # the encode cannot be checked, nor its progress watched: end ffmpeg, and fail this attempt
                    # whatever ffmpeg gave. The caller then removes the temp output and keeps the original, as for
                    # any failed encode
                    rc = end_child(p, p.kill)
                    msg = f"reading ffmpeg's messages failed ({e}); ffmpeg ended, the encode counts as failed"
                    try:
                        log.write(f"\nav1batch: {msg}\n".encode())
                    except OSError:
                        pass
                    print()
                    say(f"    {msg}")
                    return rc or 1
                if not ch:
                    break
                log.write(ch)
                if ch in b"\r\n":
                    log.flush()  # the progress pane reads this log while ffmpeg runs
                    line = buf.decode(errors="replace").strip()
                    count_source_error(seen, line)
                    m = re.match(r"frame=\s*(\d+)", line)
                    if m and STATS_END.match(line):  # the final statistics line, not one written on the way
                        FRAMES[str(logfile)] = int(m.group(1))
                    if m and m.group(1) != progress["frame"]:
                        progress.update(frame=m.group(1), at=time.monotonic())
                    if line.startswith("frame=") or "time=" in line:
                        print("\r    " + line[:110].ljust(110), end="", flush=True)
                    buf = b""
                else:
                    buf += ch
            last = buf.decode(errors="replace").strip()  # a last line with no line end
            count_source_error(seen, last)
            m = re.match(r"frame=\s*(\d+)", last)
            if m and STATS_END.match(last):
                FRAMES[str(logfile)] = int(m.group(1))
            seen[2] = True
        except KeyboardInterrupt:
            # stop ffmpeg before the caller removes its partial output. Windows cannot send a child SIGINT
            # (ValueError: Unsupported signal), so end it there; it has usually had the console's Ctrl+C already
            end_child(p, p.terminate if os.name == "nt" else lambda: p.send_signal(signal.SIGINT))
            raise
        except OSError:  # writing the log or the terminal: not ffmpeg's fault, the error goes on once it has ended
            end_child(p, p.kill)
            raise
        print()
        rc = p.wait()
        if stalled.is_set():
            msg = f"no new frame for {STALL_SECS // 60} min, ffmpeg killed"
            log.write(f"\nav1batch: {msg}\n".encode())
            say(f"    {msg}")
        return rc


def tail(path, n=5):
    try:
        lines = Path(path).read_text(errors="replace").replace("\r", "\n").splitlines()
        return " | ".join(l for l in lines if l.strip() and not l.startswith("frame="))[-300:]
    except OSError:
        return ""


RUN_LOG = None
SAY_LOCK = threading.Lock()


def say(msg="", log_only=False):
    """Print to terminal and append a timestamped copy to <root>/.av1batch/av1batch.log."""
    with SAY_LOCK:
        if not log_only:
            print(msg, flush=True)
        if RUN_LOG:
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            with RUN_LOG.open("a", encoding="utf-8") as f:
                for line in str(msg).strip("\n").splitlines() or [""]:
                    f.write(f"{ts} {line}\n")


def discard(tmp):
    """Remove this run's temp output tmp, when it can be removed: one held open by another program (WinError 32) is
    left for the next run to remove, and the run goes on (#57)."""
    try:
        tmp.unlink(missing_ok=True)
    except OSError as e:
        say(f"    note: cannot remove the temp output {tmp} ({e}); the next run removes it")


def win_path(p):
    """'/mnt/d/a/b' -> 'D:\\a\\b'; a Windows path is returned as is."""
    s = str(p)
    if s.startswith("/mnt/") and len(s) > 6 and s[6:7] in ("/", ""):
        return s[5].upper() + ":\\" + s[7:].replace("/", "\\")
    return s.rstrip("\\/")


def local_path(winpath):
    """A Windows path as this system sees it: as is on Windows, 'D:\\a' -> '/mnt/d/a' elsewhere."""
    if os.name == "nt":
        return Path(winpath)
    m = re.match(r"([A-Za-z]):[\\/]*(.*)", str(winpath))
    return Path(f"/mnt/{m.group(1).lower()}", *re.split(r"[\\/]+", m.group(2))) if m \
        else Path(str(winpath).replace("\\", "/"))


def same_location(backup, archive):
    """True when the backup dir and the archive dir (a Windows path) are one folder: the archive step
    would then find each backup 'already there' and delete it. Catches other spellings (case, '/' or
    '\\', trailing separator, '..', WSL's /mnt/d for D:) and, when the folders exist, links and junctions."""
    norm = lambda p: ntpath.normpath(win_path(p)).rstrip("\\").casefold()
    if norm(backup) == norm(archive):
        return True
    try:
        return os.path.samefile(backup, local_path(archive))
    except (OSError, ValueError):
        return False


# Runs in Windows: the archive drive need not be mounted in WSL, and the copy goes at native speed.
# AV1_SRC is the backup file under a name only this run uses (archive_backups sets it aside first).
# It is held open throughout, so nobody can change, rename or delete it. Copies to a new part file
# while hashing, checks the archived copy by reading it back (MD5), and deletes the source only while
# it holds that copy open, so the copy cannot be removed or swapped (e.g. for a junction) meanwhile.
# An existing archive file counts only with the same bytes. Prints one status word.
ARCHIVE_PS = r"""
$ErrorActionPreference = 'Stop'
$srcPath = $env:AV1_SRC; $dst = $env:AV1_DST; $part = $dst + '.av1part-' + $env:AV1_TOKEN
function Hook($at) { if ($env:AV1_TEST_HOOK) { & ([scriptblock]::Create($env:AV1_TEST_HOOK)) $at } }
function Md5($fs) { [void]$fs.Seek(0, 'Begin'); $m = [Security.Cryptography.MD5]::Create()
    try { [BitConverter]::ToString($m.ComputeHash($fs)) } finally { $m.Dispose() } }
# share 'None' cannot be granted while the source is open: $p is then the source itself (junction,
# hard link, other spelling) or held open by another program; either way it is left alone
function OpenOnly($p) { try { [IO.File]::Open($p, 'Open', 'Read', 'None') } catch [IO.IOException] { $null } }
function Archive {
    if ([IO.File]::Exists($dst)) {
        $d = OpenOnly $dst
        if (-not $d) { return 'SELF' }
        try {
            if ($d.Length -ne $s.Length -or (Md5 $d) -ne (Md5 $s)) { return 'CONFLICT' }
            Hook 'before-delete'
            $s.Close(); [IO.File]::Delete($srcPath); return 'SAME'
        } finally { $d.Close() }
    }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($dst))
    if ($drive.AvailableFreeSpace -lt $s.Length + 20GB) { return 'NOSPACE' }
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dst))
    $p = [IO.File]::Open($part, 'CreateNew', 'Write', 'None')
    $m = [Security.Cryptography.MD5]::Create(); $buf = New-Object byte[] (8MB)
    try {
        while (($n = $s.Read($buf, 0, $buf.Length)) -gt 0) { [void]$m.TransformBlock($buf, 0, $n, $null, 0); $p.Write($buf, 0, $n) }
        [void]$m.TransformFinalBlock($buf, 0, 0); $h = [BitConverter]::ToString($m.Hash); $p.Flush($true)
    } catch { $p.Close(); [IO.File]::Delete($part); throw } finally { $p.Close(); $m.Dispose() }
    [IO.File]::SetLastWriteTimeUtc($part, [IO.File]::GetLastWriteTimeUtc($srcPath))
    Hook 'before-move'
    try { [IO.File]::Move($part, $dst) } catch [IO.IOException] { [IO.File]::Delete($part); return 'CONFLICT' }
    $d = OpenOnly $dst
    if (-not $d) { return 'BUSY' }
    try {
        if ((Md5 $d) -ne $h) { return 'BADCOPY' }
        Hook 'before-delete'
        $s.Close(); [IO.File]::Delete($srcPath); return 'OK'
    } finally { $d.Close() }
}
$s = [IO.File]::Open($srcPath, 'Open', 'Read', 'Read')
try { Archive } finally { $s.Close() }
"""


def archive_backups(backup, archive, on_done=None, guard=None, protected=None):
    """Move every file under the backup dir to the same relative path under archive (a Windows path).
    The backup copy is deleted only after the archived copy is in place with the same bytes (MD5).
    on_done(path, word, dst, size, mtime_ns) is called for each backup file at path that did not stay there,
    with size and mtime_ns as read before the move: word 'OK' (copied to the archive at dst), 'SAME' (the
    archive at dst already held these bytes, nothing new was written there) or 'RENAMED' (kept in the backup,
    but under the name dst, because a new file took its name meanwhile) or 'RESTORED' (a file an earlier pass
    had left under another name got its own name dst back, before this pass). guard, a lock, is held while a backup
    file is picked up: the run holds it from moving an original into the backup until it has recorded it."""
    if same_location(backup, archive):  # each backup would be its own archived copy, then deleted
        say(f"    archive: skipped, {archive} is the backup folder {backup} itself; backups kept")
        return
    restore_quarantined(backup, on_done and (lambda old, new, size, mtime_ns:
                                             on_done(old, "RESTORED", new, size, mtime_ns)), protected=protected)
    files = sorted(p for p in backup.rglob("*") if p.is_file()
                   and not any(t in p.name for t in QUARANTINE)
                   and not re.fullmatch(r"\.av1partial-[0-9a-f]{24}", p.name)) if backup.is_dir() else []
    enc = base64.b64encode(ARCHIVE_PS.encode("utf-16-le")).decode()
    for p in files:
        rel = p.relative_to(backup).as_posix()
        dst = archive + "\\" + rel.replace("/", "\\")
        if protected and (protected(p) or protected(local_path(dst), p)):
            say(f"    archive: kept on backup disk, {rel}: protected by a subfolder run")
            continue
        if same_file(p, local_path(dst)):  # e.g. a junction in the archive leading back into the backup
            say(f"    archive: kept on backup disk, {rel}: the archive path is this backup file itself")
            continue
        # set aside under a name only this run uses: what PowerShell checks is what it deletes, and a
        # file put at p meanwhile is a new one, never deleted
        token = secrets.token_hex(4)
        q = p.with_name(f"{p.name}{QUARANTINE[1]}{token}")
        try:
            with guard or threading.Lock():
                st = p.stat()
                size, mtime_ns = st.st_size, st.st_mtime_ns
                os.rename(p, q)
        except OSError as e:
            say(f"    archive: kept on backup disk, {rel}: {e}")
            continue
        env = {**os.environ, "AV1_SRC": win_path(q), "AV1_DST": dst, "AV1_TOKEN": token,
               "WSLENV": "AV1_SRC:AV1_DST:AV1_TOKEN:AV1_TEST_HOOK"}
        try:
            # a copy and a read-back at 10 MB/s plus 10 min; a PowerShell that hangs is given up on
            r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                               env=env, capture_output=True, stdin=subprocess.DEVNULL,
                               timeout=600 + 2 * size / 10e6)
            out = r.stdout.decode(errors="replace").split()
            word, err = (out[-1] if out else ""), r.stderr.decode(errors="replace").strip()[-200:]
        except (OSError, subprocess.TimeoutExpired) as e:
            word, err = "ERROR", str(e)
        if word in ("OK", "SAME") and not q.exists():
            try:
                for d in p.parents:  # drop emptied folders, up to the backup root
                    if d == backup or any(d.iterdir()):
                        break
                    d.rmdir()
            except OSError:
                pass
            say(f"    archive: {rel} -> {dst}" + (" (already there)" if word == "SAME" else ""))
            if on_done:
                on_done(p, word, dst, size, mtime_ns)
            continue
        if q.exists() and not move_to_backup(q, p):  # back under its name, never over a new file at p
            say(f"    archive: {rel} kept as {q.name}: a new file is at {p.name}")
            if on_done:
                on_done(p, "RENAMED", q, size, mtime_ns)
        why = {"CONFLICT": "a different file with this name is already there",
               "SELF": "the archive path is this backup file itself (or is held open by another program)",
               "BUSY": "the archived copy is held open by another program",
               "NOSPACE": "not enough free space", "BADCOPY": "archived copy differs from the backup"}.get(word, err)
        say(f"    archive: kept on backup disk, {rel}: {why}")


BACKUP_TAKEN = "a file is already at the backup path"


def verified_digest(path, state, source=False):
    """Hash a stable regular file. Follow a source link as the copy does, never a replacement at the backup."""
    if not state:
        return None
    try:
        if path.is_file() and (source or not path.is_symlink()) and file_state(path) == state:
            digest = file_digest(path, hashlib.sha256())
            if file_state(path) == state:
                return digest
    except OSError:
        pass
    return None


def move_to_backup(src, dst, pending=None):
    """Move original src to backup path dst. Never replaces a file already there (an earlier backup
    with the same relative path): returns False and leaves both files as they are. For a conversion,
    pending is (work, move record), updated before copying so a restart can identify a partial copy."""
    # Not shutil.move: it replaces an existing dst (on Windows by falling back to a copy), and a check
    # before it leaves a window for another process (another root sharing the backup folder) to write
    # there. Each step below fails by itself when dst exists, however late dst appeared.
    # src is removed only through remove_verified: what was linked or copied is what gets removed,
    # and only while dst still is that link or copy. Raises OSError when it cannot tell (both kept), and
    # FolderNotSynced when the new name cannot be written to the disk (both kept, the link or copy too).
    make_folder(dst.parent)
    try:
        if os.name == "nt":
            os.rename(src, dst)  # on Windows a rename never replaces
            return True
        src_id = file_id(os.stat(src))
        os.link(src, dst)  # elsewhere rename does replace; a hard link does not
    except FileExistsError:
        return False
    except OSError:  # another volume, or no hard links on this file system: copy below
        pass
    else:
        try:
            sync_folder(dst.parent)  # the new name on the disk before the old one goes
        except OSError as e:
            raise FolderNotSynced(f"cannot write {dst.parent}'s names to the disk ({e}); {src} and {dst} both kept")
        linked = lambda: file_id(os.stat(dst))[:2] == src_id[:2]
        if not remove_verified(src, src_id, also=linked):
            if linked():
                remove_verified(dst, file_id(os.stat(dst)))  # the extra name just made; src is unchanged
            raise OSError(f"{src} changed while it was being moved to the backup; left in place")
        return True
    # No extra read for a rename or hard link. Persist the original's digest before
    # writing any bytes, while the source is still available for comparison.
    digest = None
    if pending:
        work, m = pending
        digest = verified_digest(src, m["state"], source=True)
        if not digest:
            raise OSError(f"cannot verify the original before copying {src}")
    elif on_exfat(src):  # also a copy back from the backup drive during recovery
        digest = verified_digest(src, file_state(src))
        if not digest:
            raise OSError(f"cannot verify {src} before copying back")
    src_id = None  # the original as the copy below reads it
    try:
        fo = open(dst, "xb")  # exclusive create: fails if anything is at dst
    except FileExistsError:
        return False
    made = file_id(os.fstat(fo.fileno()))[:2]  # the file this call created (volume, file ID)
    is_made = lambda: file_id(os.stat(dst))[:2] == made
    try:
        with fo:
            with open(src, "rb") as fi:
                src_id = file_id(os.fstat(fi.fileno()))
                if pending:
                    if src_id != m["state"]:
                        raise OSError(f"{src} changed before copying")
                    m.update(sha256=digest, copy_id=made)
                    moving_write(work, m)
                shutil.copyfileobj(fi, fo, 8 << 20)
            fo.flush()
            # fo stays open: on Windows nobody can replace dst meanwhile (no delete sharing)
            shutil.copystat(src, dst)
            if not is_made():
                raise OSError(f"{dst} was replaced while the backup copy was made; {src} left in place")
            if os.fstat(fo.fileno()).st_size != src_id[2]:
                raise OSError(f"backup copy of {src} is incomplete")
            # the copy on the disk itself before the original is removed: a power cut or a drive pulled out just
            # after must not leave an empty or partial copy as the only one
            sync_fd(fo.fileno())
        try:
            sync_folder(dst.parent)
        except OSError as e:
            raise FolderNotSynced(f"cannot write {dst.parent}'s names to the disk ({e}); {src} and {dst} both kept")
        copied = (dst, digest) if digest else None
        if not remove_verified(src, src_id, also=is_made, copied=copied):
            raise OSError(f"{src} or its backup copy changed meanwhile; both left in place")
    except FolderNotSynced:
        raise  # the copy is whole on the disk: kept, and the caller settles both (settle_move)
    except BaseException:
        if pending:
            raise  # settle_move checks the recorded copy against the intact source
        # remove only the copy this call made, never a file put at dst since, and only while the original is still at
        # src as it was: once remove_verified has set it aside or deleted it, the copy may be the only one left
        # (#57 review: an interrupt just after that deleted both). Left there, the caller records it (settle_move)
        try:
            st = os.stat(dst)
            if file_id(st)[:2] == made and (src_id is None or file_id(os.stat(src)) == src_id):
                remove_verified(dst, file_id(st))
        except OSError:
            pass
        raise
    return True


MOVING = "moving.json"  # in <root>/.av1batch: the original a run is moving into the backup folder now (#57 review)


def moving_write(work, m):
    """Write down, before it moves, which original goes where (m: rel, src, dst, final, root, key, and the original's
    file_state as state): a run stopped at any point after (an interrupt, a crash, a kill) leaves it, and the next run
    settles it before anything else. Written whole to moving.json.new, synced, then renamed over moving.json: a
    moving.json is whole, so one that cannot be read was not cut short by its writer (moving_read). Raises OSError when
    it is not written: the original is not moved then."""
    new = work / (MOVING + ".new")
    data = json.dumps(m).encode("utf-8")
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o644)
    try:
        if os.write(fd, data) != len(data):
            raise OSError(f"{new}: written in part")
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(new, work / MOVING)
    sync_folder(work)  # its name on the disk too, before the original moves


def moving_read(work, root, key):
    """The move a run wrote down and left (moving_write): (m, None), or (None, None) when there is none, or (m or
    None, why) when there is one that cannot be used: it cannot be read (held by another program), it is not a whole
    record (cut short or changed), or it is not a move of this folder (another folder's record, or this folder renamed
    or moved since). A run that changes files stops then, and leaves it as it is (#57 review 2, rule 3)."""
    path = work / MOVING
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None, None
    except OSError as e:
        return None, f"cannot be read ({e})"
    try:
        m = json.loads(data.decode("utf-8"))
        ok = (isinstance(m, dict)
              and all(isinstance(m.get(k), str) and m[k] for k in ("rel", "src", "dst", "final", "root", "key"))
              and isinstance(m.get("state"), list) and len(m["state"]) == 4
              and all(type(v) is int for v in m["state"])
              and all(k not in m or (isinstance(m[k], str) and re.fullmatch("[0-9a-f]{%d}" % n, m[k]))
                      for k, n in (("sha256", 64), ("out_md5", 32)))
              and ("copy_id" not in m or ("sha256" in m and isinstance(m["copy_id"], list)
                  and len(m["copy_id"]) == 2 and all(type(v) is int for v in m["copy_id"]))))
    except ValueError:  # (UnicodeDecodeError and JSONDecodeError are ValueErrors)
        ok = False
    if not ok:
        return None, "is not a whole record of a move (cut short, or changed)"
    m["state"] = tuple(m["state"])
    if m["key"] != key:
        return m, f"is the record of another folder ({m['root']})"
    src, here = Path(m["src"]), root / m["rel"]
    try:
        same = os.path.normcase(src.name) == os.path.normcase(here.name) and os.path.samefile(src.parent, here.parent)
    except OSError:
        same = False
    if not same:
        return m, f"names the original {src}, which is not {here} (was the folder renamed or moved since?)"
    return m, None


def moving_clear(work):
    try:
        (work / MOVING).unlink(missing_ok=True)
    except OSError:
        pass  # settled again by the next run: the same outcome


def move_file_kind(path, m, source=False, compare_copy=False):
    """Classify without guessing that a similar timestamp or the source name proves identity."""
    state = m["state"]
    try:
        path.lstat()
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unknown"
    try:
        if not path.is_file():
            return "unknown"
        actual = file_id(path.stat())
        # A same-volume move can carry the original link itself. Accept it only
        # with the exact target identity, never as a separately created copy.
        if not source and path.is_symlink() and ("sha256" in m or actual != state):
            return "unknown"
    except OSError:
        return "unknown"
    if actual[2] == state[2]:
        if "sha256" in m:
            if compare_copy:
                return "compare"  # set_aside_copy hashes these bytes as it compares them with the original
            digest = verified_digest(path, actual, source=source)
            if not digest:
                return "unknown"
            if digest == m["sha256"]:
                return "original"
        elif actual == state or (not source and actual[3] == state[3]):
            return "metadata"
    if m.get("out_md5"):
        try:
            if md5_file(path) == m["out_md5"] and file_state(path) == actual:
                return "output"
        except OSError:
            return "unknown"
    if actual[2] < state[2]:
        return "short"
    if actual[2] == state[2] and "sha256" not in m:
        return "unverified"
    return "different"


def unlink_live_copy(aside, now):
    """Only the verified private copy. Windows will not unlink a read-only file."""
    def ours(st):
        return S_ISREG(st.st_mode) and st.st_nlink == 1 and file_id(st) == now

    if os.name != "nt":
        if not ours(aside.lstat()):
            return False
        aside.unlink()
        return True

    # Keep one exclusive handle from the identity check through changing attributes
    # and deletion. Never follow a link or chmod/unlink a replacement by name.
    import ctypes
    from stat import FILE_ATTRIBUTE_NORMAL, FILE_ATTRIBUTE_READONLY, FILE_ATTRIBUTE_REPARSE_POINT

    class BasicInfo(ctypes.Structure):
        _fields_ = [("times", ctypes.c_int64 * 4), ("attributes", ctypes.c_uint32)]

    def set_info(kind, info):
        if not ctypes.windll.kernel32.SetFileInformationByHandle(
                ctypes.c_void_p(handle), kind, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError()

    DELETE, READ_ATTRIBUTES, WRITE_ATTRIBUTES, OPEN_REPARSE_POINT = 0x10000, 0x80, 0x100, 0x00200000
    handle = _winapi.CreateFile(str(aside), DELETE | READ_ATTRIBUTES | WRITE_ATTRIBUTES, 0, 0,
                                _winapi.OPEN_EXISTING, OPEN_REPARSE_POINT, 0)
    with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb") as f:
        st = os.fstat(f.fileno())
        if not ours(st) or st.st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        if st.st_file_attributes & FILE_ATTRIBUTE_READONLY:
            info = BasicInfo()  # zero times leave the timestamps unchanged
            info.attributes = (st.st_file_attributes & ~FILE_ATTRIBUTE_READONLY) or FILE_ATTRIBUTE_NORMAL
            set_info(0, info)  # FileBasicInfo
        set_info(4, ctypes.c_ubyte(1))  # FileDispositionInfo: delete this file on close
    return True


def set_aside_copy(src, dst, m, live, aside):
    """An interrupted copy can be empty, partial or complete. Require the recorded
    identity, an exact prefix and the intact original. Never delete on restart."""
    made = tuple(m.get("copy_id", ()))
    before, part = file_state(src), file_state(dst)
    if (not before or not part or not part[1] or part[:2] != made or before[:2] == made
            or part[2] > before[2] or before[2] != m["state"][2]):
        return False
    try:
        if dst.is_symlink():
            return False
        digest = hashlib.sha256()
        with open(src, "rb") as original, open(dst, "rb") as copy:
            st = os.fstat(copy.fileno())
            if st.st_nlink != 1 or file_id(st) != part or file_id(os.fstat(original.fileno())) != before:
                return False
            for block in iter(lambda: copy.read(8 << 20), b""):
                if original.read(len(block)) != block:
                    return False
                digest.update(block)
            if copy.tell() != part[2]:
                return False
        # Every copied byte matched the source. For a complete copy this is
        # also the source hash. A shorter prefix cannot prove the whole source.
        if live and part[2] == before[2]:
            if digest.hexdigest() != m["sha256"] or file_state(src) != before:
                return False
        elif verified_digest(src, before, source=True) != m["sha256"]:
            return False
        if file_state(dst) != part or dst.is_symlink():
            return False
        if rename_no_replace(dst, aside) is not None:
            return False
    except OSError:
        return False
    if live:
        # Reclaim space for the next file only for this call's failed copy. Check
        # again under the private name, including exFAT's change of file number.
        try:
            st = aside.stat()
            now = file_id(st)
            verified = (st.st_nlink == 1 and now[:2] != before[:2] and now[0] == part[0] and now[2:] == part[2:]
                        and (now[1] == part[1] or on_exfat(aside))
                        and verified_digest(aside, now) == digest.hexdigest()
                        and verified_digest(src, before, source=True) == m["sha256"]
                        and file_state(aside) == now)
        except OSError:
            verified = False
        if not verified:
            try:
                if rename_no_replace(aside, dst) is None:
                    return False
            except OSError:
                pass
            say(f"    could not verify the file set aside at {aside}. Do not delete it")
            return False
        try:
            if unlink_live_copy(aside, now):
                return True
        except OSError:
            pass
        else:
            say(f"    the file at {aside} changed before removal. Do not delete it")
            return False
    say(f"    kept the interrupted copy of {src} at {aside}. Delete it only after verifying a complete backup")
    return True


def checking_copy(m):
    if "sha256" in m:
        say(f"    Checking interrupted backup (SHA-256): {m['src']} -> {m['dst']}. This may take a while.")


def settle_move(originals, work, m, prefer_back=False, out=None, moved=None, live_copy=False):
    """Make where the original of a move into the backup folder is (m, as moving_write wrote it) and originals.tsv
    agree, by the files themselves, not by how far the move got (#57 review): after the move or what follows it failed
    or was interrupted, and at a run's start for a record a run left. Recovery never deletes files. Only a failed
    copy made by this call (live_copy) can be discarded after verification. Returns
      'src'         the original at its own path as it was, and nothing at the backup path: no row. With prefer_back
                    it is first moved back there (out: the output's (tmp, final), when the output had taken final: back
                    to tmp first, so the original never goes over it). moved=False: the destination was already taken
      'backup'      matches the move at the backup path (hash when available), and its row is
                    originals.tsv's last whole row for it, read again as the next run reads it (written now if need be;
                    if it cannot be, it is moved back as with prefer_back)
      'unrecorded'  at the backup path, and no row can be written nor read, nor can it go back
      'unsure'      a state it cannot tell is the move's: the original at its path and a file at the backup path too (a
                    second name, a copy, or the very file by another path: a junction, a share), or a file at the
                    backup path that is not the one moved (another size or modification time)
      'missing'     found at neither path.
    A partial copy is set aside only after verifying both its identity and contents and the intact source.
    The record is removed after 'src' and 'backup' only. The others leave every file as it is and the backup path out
    of the input, and the run stops."""
    src, dst, state = Path(m["src"]), Path(m["dst"]), tuple(m["state"])
    checking_copy(m)
    source = move_file_kind(src, m, source=True)
    if source == "absent":  # restore a file set aside by remove_verified
        try:
            names = [n for n in os.listdir(src.parent) if n.startswith(src.name + QUARANTINE[0])]
        except OSError:
            names = []
        for n in names:
            q = src.parent / n
            if move_file_kind(q, m) in ("original", "metadata"):
                try:
                    move_to_backup(q, src)
                    source = move_file_kind(src, m, source=True)
                except OSError:
                    pass
                break

    def put_back():
        aside = False
        if out:
            try:  # never over a file at either name (rename_no_replace)
                aside = rename_no_replace(out[1], out[0]) is None  # else final is still a name of the output
            except OSError:
                pass  # then it goes back only when final is not src
        try:
            if move_to_backup(dst, src):
                return True
        except OSError:
            pass
        if aside:  # the output back at final: the original is recorded in the backup folder instead
            try:
                rename_no_replace(out[0], out[1])
            except OSError:
                pass
        return False

    def recorded():
        """True when originals.tsv's last whole row for it names dst as its backup (written now if need be), None
        when that cannot be read."""
        kept = file_state(dst)
        for attempt in (0, 1):
            try:
                last = originals.last_row(m["rel"])
            except OSError:
                return None
            if last and last[1] == "backup" and Originals.norm(last[2]) == Originals.norm(dst):
                originals.noted(m["rel"], "backup", dst, state[2], kept[3] if kept else "")
                return True
            if attempt:
                return False
            try:
                originals.record(m["rel"], "backup", dst, state[2], kept[3] if kept else "")
                return True
            except OSError:
                pass  # read again: it may be there whole after all

    backup = move_file_kind(dst, m, compare_copy=live_copy and source == "original")
    if source in ("original", "metadata"):
        if moved is False or backup == "absent":
            where = "src"
        elif source == "original" and backup in ("short", "original", "compare") and "copy_id" in m:
            # Keep the random name private until this run will no longer remove it.
            aside = dst.with_name(".av1partial-" + secrets.token_hex(12))
            try:
                where = "src" if set_aside_copy(src, dst, m, live_copy, aside) else "unsure"
            except KeyboardInterrupt:
                if os.path.lexists(aside):
                    say(f"    Kept {aside}. Re-run and delete it only after verifying a complete backup.")
                raise
        else:
            where = "unsure"
    elif backup == "absent":
        where = "missing"
    elif (backup not in ("original", "metadata") or source == "unknown"
          or ("sha256" in m and source not in ("absent", "output"))):
        where = "unsure"
    elif prefer_back and put_back():
        where = "src"
    else:
        r = recorded()
        where = "backup" if r else "unrecorded" if r is None else "src" if put_back() else "unrecorded"
    if where in ("src", "backup"):
        moving_clear(work)
    elif os.path.lexists(dst):
        originals.keep(str(dst))  # no input of this run, nor of the next until it is settled
    return where


def move_stop(m, where, ledger):
    """Explain the files at both names, including an MKV output at the original name."""
    def describe(path, kind):
        facts = {
            "absent": "absent",
            "unknown": "could not check this path",
            "original": "matches the recorded original (SHA-256)",
            "metadata": "matches the recorded original metadata only (no recorded hash)",
            "output": "matches the recorded AV1 output (MD5)",
            "short": "smaller than the recorded original (identity unconfirmed)",
            "unverified": "same size, other file number or time, no recorded hash to verify the original",
            "different": "does not match the recorded original",
        }
        fact = facts[kind]
        if kind in ("short", "unverified", "different", "metadata"):
            try:
                video = main_video(probe(path) or {}) or {}
            except OSError:
                video = {}
            if video.get("codec_name") == "av1":
                fact += ", AV1 video detected (output identity unconfirmed)"
            elif not video.get("codec_name"):
                fact += ", could not check video codec"
            else:
                fact += ", video codec " + video["codec_name"]
        return f"{path} ({fact})"

    src, dst = Path(m["src"]), Path(m["dst"])
    source, backup = move_file_kind(src, m, source=True), move_file_kind(dst, m)
    warning = (f"Source: {describe(src, source)}. Backup: {describe(dst, backup)}. "
               "Do not delete either file or edit or delete moving.json. One may be the only original. ")
    if where == "unrecorded":
        return warning + (f"The backup can be neither recorded in {ledger} nor moved back to {src}. "
                          "Restore write access and close programs holding these files, then run again")
    if "unknown" in (source, backup):
        return warning + "Check drive connections and read access, then run again"
    if source == backup == "absent" and "sha256" not in m:
        return warning + ("If you moved the original, put it back at its source or backup path "
                          "without changing it, then run again with --retry-failed")
    if source in ("original", "metadata"):
        if same_file(src, dst):
            return warning + ("Both paths point to the same file. Check for a junction, share or hard link. "
                              "Keep the source in place and make the backup path independent and empty before retrying")
        if source == "metadata" and backup in ("metadata", "unverified"):
            # Renames, hard links and earlier versions have no original hash. Compare both files directly.
            a = verified_digest(src, file_state(src), source=True)
            b = verified_digest(dst, file_state(dst))
            if a and b:
                warning += "Both files have the same SHA-256. " if a == b else "The two SHA-256 hashes differ. "
            else:
                return warning + "Could not compare contents. Check drive connections and read access, then run again"
        return warning + ("After verifying the original at the source and confirming the backup is a separate file, "
                          "move the backup file outside both folders without overwriting anything. "
                          "Leave the source in place and run again with --retry-failed")
    if backup == "original":
        return warning + ("Keep the verified backup in place. Preserve the unidentified source file outside "
                          "both folders without overwriting anything, then run again with --retry-failed")
    if "sha256" in m:
        return warning + (f"Preserve any file at the backup path separately. Restore a verified original "
                          f"(SHA-256 {m['sha256']}) to the empty backup path and run again with --retry-failed")
    return warning + ("The original cannot be verified from this record. Keep both paths intact. "
                      "If you have an independently verified original, copy it to a new input folder and run "
                      "on that folder with a new empty backup folder")


ENCODERS = {"nvenc": "av1_nvenc", "svt": "libsvtav1"}
# a short real encode of a generated test picture: no video file is read. 320x240 is above the
# smallest size every encoder takes. A build can list av1_nvenc while the driver or GPU cannot run it.
# -enc_time_base:v demux as every conversion has it (build_cmd): ffmpeg before 6.1 encodes the test picture without it,
# then fails every file with it
PROBE_ARGS = {"nvenc": ["-c:v", "av1_nvenc", "-preset", "p1", "-enc_time_base:v", "demux"],
              "svt": ["-c:v", "libsvtav1", "-preset", "12", "-enc_time_base:v", "demux"]}
PROBE_TIMEOUT = 60
MIN_FFMPEG = "6.1"
FIX_OLD = (f"install ffmpeg {MIN_FFMPEG} or newer (7.1 or newer for HDR sources; Windows: winget install -e --id "
           "Gyan.FFmpeg; Linux/WSL: a BtbN FFmpeg-Builds release, as the distribution's ffmpeg is often older; macOS: "
           "brew install ffmpeg) and point AV1BATCH_FFDIR at its folder if it is not on PATH")
FIX_NVENC = ("update the NVIDIA driver (AV1 NVENC needs an RTX 40 series or newer GPU), "
             "or use the CPU encoder with --encoder svt")
FIX_NONE = ("install an ffmpeg build with libsvtav1 (Windows: winget install -e --id Gyan.FFmpeg; "
            "Linux/WSL: BtbN FFmpeg-Builds; macOS: brew install ffmpeg) and point AV1BATCH_FFDIR at its folder "
            "if it is not on PATH; for NVENC also update the NVIDIA driver. Check again with --check-encoder")


def ffmpeg_list(kind):
    """ffmpeg's '-encoders' or '-decoders' listing; '' when ffmpeg cannot be run."""
    try:
        return subprocess.run([FFMPEG, "-hide_banner", kind], capture_output=True, **TEXT).stdout or ""
    except OSError:
        return ""


def ffmpeg_version():
    """ffmpeg's version as its first -version line gives it ('6.0-essentials_build-www.gyan.dev', 'n7.1', ...); ''
    when it cannot be read."""
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-version"], capture_output=True, **TEXT, timeout=PROBE_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    m = re.match(r"\S+ version (\S+)", (out.stdout or "").strip())
    return m.group(1) if m else ""


def ffmpeg_too_old():
    """What to say when this ffmpeg is older than MIN_FFMPEG, or None. Tested by what conversions need, not by the
    version number (a build from git has none): a one-frame encode of a test picture with -enc_time_base:v demux, which
    ffmpeg before 6.1 refuses ('Invalid time base: demux'). Any other failure (ffmpeg cannot be run, a build without
    lavfi) is left to the encoder checks, which say it."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
           "testsrc2=size=64x64:rate=25:duration=0.04", "-enc_time_base:v", "demux", "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, **TEXT, timeout=PROBE_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode == 0 or "invalid time base" not in (r.stderr or "").lower():
        return None
    ver = ffmpeg_version()
    return (f"{FFMPEG}{f' (version {ver})' if ver else ''} is too old: av1batch needs ffmpeg {MIN_FFMPEG} or newer "
            f"(it refuses -enc_time_base:v demux, which every conversion uses). Fix: {FIX_OLD}.")


def probe_encoder(name):
    """(True, '') when a 0.5 s test encode with this encoder works, else (False, the reason)."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi",
           "-i", "testsrc2=size=320x240:rate=30:duration=0.5", *PROBE_ARGS[name], "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, **TEXT, timeout=PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f"test encode gave no result in {PROBE_TIMEOUT} s"
    except OSError as e:
        return False, f"cannot run {FFMPEG}: {e}"
    if r.returncode == 0:
        return True, ""
    lines = [l.strip() for l in (r.stderr or "").splitlines() if l.strip()]
    return False, (" | ".join(lines[-2:]) or f"ffmpeg rc={r.returncode}")[:200]


def choose_encoder(choice, test=True):
    """Pick the encoder: (name, reason, notes). An explicit choice is kept as given (only checked to be in
    the ffmpeg build, as before). 'auto' test-encodes NVENC, and SVT only if NVENC fails; with test=False
    (report-only commands) it goes by the build's encoder list, without encoding. Exits with what to do
    when no usable encoder is found."""
    listed = ffmpeg_list("-encoders")
    old = ffmpeg_too_old() if listed else None
    if old:  # every file would fail
        sys.exit(old)
    has = {k: f" {v} " in listed for k, v in ENCODERS.items()}
    if choice != "auto":
        if not has[choice]:  # else every file would be recorded as failed
            sys.exit(f"{FFMPEG} has no {ENCODERS[choice]} encoder; point AV1BATCH_FFDIR at a build that has it.")
        return choice, "--encoder " + choice + " as given (not test-encoded)", []
    if not listed:
        sys.exit(f"Cannot run {FFMPEG}. Fix: {FIX_NONE}.")
    notes = []
    for name in ("nvenc", "svt"):
        if not has[name]:
            notes.append(f"{ENCODERS[name]}: not in this ffmpeg build")
            continue
        if not test:
            return name, f"auto: {ENCODERS[name]} is in the ffmpeg build (not test-encoded in a report-only run)", notes
        ok, why = probe_encoder(name)
        if ok:
            return name, f"auto: {ENCODERS[name]} test encode OK", notes
        notes.append(f"{ENCODERS[name]}: test encode failed: {why}")
    sys.exit("No usable AV1 encoder.\n  " + "\n  ".join(notes) + f"\nFix: {FIX_NONE}.")


def fallback_encoder(asked, chosen):
    """'svt' when auto picked NVENC and the build has libsvtav1: a file whose NVENC encode ends with an ffmpeg error
    (av1_nvenc on an RTX 4060 refuses 4:2:2 and 4:4:4 sources) is then tried again with SVT. None otherwise:
    an encoder given with --encoder is used as given."""
    if asked == "auto" and chosen == "nvenc" and f" {ENCODERS['svt']} " in ffmpeg_list("-encoders"):
        return "svt"
    return None


FALLBACK_NOTE = "a file NVENC cannot encode is tried again with libsvtav1 (CPU)"
# the fallback encode is strict (build_cmd strict=True): a source with decode errors fails instead of becoming a
# shorter output that the checks may pass (they count frames only when the source header gives a frame count)
STRICT_NOTE = "stops at the first decode error in the source"
# a failed NVENC encode in a run where auto picked NVENC but the build has no libsvtav1 to try instead
NO_SVT_HINT = ("this ffmpeg build has no libsvtav1, so the file was not tried with SVT. Check with --check-encoder, "
               "point AV1BATCH_FFDIR at a build with libsvtav1")


def chroma_note(vs):
    """The note for a source that is not 4:2:0 that SVT has converted, or None. libsvtav1 takes only yuv420p and
    yuv420p10le, so ffmpeg turns a 4:2:2 or 4:4:4 source into 4:2:0: the output keeps less colour detail.
    Said only once the output is there (done, or a --try output). No note: a gray source, an unknown format."""
    pix = vs.get("pix_fmt") or ""
    if not pix or "420" in pix or pix.startswith(("nv12", "nv21", "p010", "p016", "gray")):
        return None
    return (f"note: source pixel format {pix} is not 4:2:0; libsvtav1 encodes 4:2:0 only, "
            "so the output has less colour detail than the source")


def check_encoders():
    """--check-encoder: test both encoders, say which one a run picks and why, and what to do."""
    listed = ffmpeg_list("-encoders")
    ver = ffmpeg_version() if listed else ""
    print(f"ffmpeg: {FFMPEG}" + (f"  (version {ver})" if ver else "") + ("" if listed else "  (cannot be run)"))
    old = ffmpeg_too_old() if listed else None
    if old:
        print(old)
        return 1
    works = {}
    for name, enc in ENCODERS.items():
        if f" {enc} " not in listed:
            works[name], msg = False, "not in this ffmpeg build"
        else:
            works[name], why = probe_encoder(name)
            msg = "test encode OK" if works[name] else f"test encode failed: {why}"
        print(f"  {enc:<10} ({'--encoder ' + name}): {msg}")
    dav1d = " libdav1d " in ffmpeg_list("-decoders")
    print(f"  libdav1d   (AV1 decoder used to check outputs): {'present' if dav1d else 'missing'}")
    if works["nvenc"]:
        print("auto picks: nvenc (NVIDIA GPU)")
    elif works["svt"]:
        print("auto picks: svt (CPU, about 4x slower than NVENC)")
        if f" {ENCODERS['nvenc']} " in listed:
            print(f"  for NVENC: {FIX_NVENC}")
    else:
        print(f"No usable AV1 encoder. Fix: {FIX_NONE}.")
    if not dav1d:
        print("  without libdav1d the output check may fail to decode AV1; use a full ffmpeg build")
    return 0 if works["nvenc"] or works["svt"] else 1


def volume_of(path):
    """(volume id, free bytes) of the drive holding path, or its nearest existing parent when path does
    not exist yet; None when it cannot be read (an unmounted drive, a lookup error) or path is None."""
    if path is None:
        return None
    p = Path(path)
    for q in (p, *p.parents):
        try:
            if q.exists():
                return os.stat(q).st_dev, shutil.disk_usage(q).free
        except OSError:
            return None
    return None


def dev_of(path):
    """(volume id, the existing folder it was read from) for path or its nearest existing parent, following
    links and junctions, so a folder mounted from another drive reports that drive; None if unreadable."""
    p = Path(path)
    for q in (p, *p.parents):
        try:
            if q.exists():
                return os.stat(q).st_dev, q
        except OSError:
            return None
    return None


def drive_visible(path):
    """True when the drive of path (a local_path of a Windows path) is itself reachable here. In WSL an
    unmounted E: has no /mnt/e mount, and measuring a parent folder would measure another disk."""
    drive = Path(path.anchor) if os.name == "nt" else Path(*path.parts[:3])
    return drive.is_dir() and (os.name == "nt" or os.path.ismount(drive))


class Space:
    """What one run did to disk space, kept apart: the logical video reduction (sum of original minus output
    size), where the originals went, the free-space change expected on each drive from those sizes, and the
    change observed there (free space at start and end, which also counts any other writes meanwhile).
    Each path that takes part (the folder of every source and its output, every backup path, the archive) is
    charged to its own volume, so a folder mounted from another drive (a junction) counts on that drive, and
    a drive holding several of them counts once. A volume that cannot be read keeps a line of its own,
    marked not available. Only this run's files are counted, never earlier runs' rows in state.tsv."""

    def __init__(self, places, archive=None):
        """places: (label, path) pairs whose drives are sampled now, before anything is moved."""
        self.vols = collections.OrderedDict()  # key -> {"labels", "path", "start"}
        self.lock = threading.Lock()
        self.expect = collections.defaultdict(int)
        self.files = self.src = self.out = self.deleted = self.archived = self.already = self.in_place = 0
        self.backed = {}  # rel -> (size, volume key of its backup path)
        self.archive = archive
        for label, path in places:
            self.key(path, label)
        self.archive_key = None
        if archive:
            arch = local_path(archive)
            self.archive_key = self.key(arch, archive) if drive_visible(arch) else self.unknown(archive)

    def unknown(self, label):
        k = ("?", label)
        self.vols.setdefault(k, {"labels": [label], "path": None, "start": None})
        return k

    def key(self, path, label=None, late=False):
        """Volume key of path (or its nearest existing parent): the volume id, ('?', label) if unreadable.
        late: first seen after something was written there, so its start free space is not known."""
        named, label = label is not None, label or str(path)  # only named places add to a drive's label
        found = dev_of(path)
        if found is None:
            return self.unknown(label)
        dev, q = found
        v = self.vols.get(dev)
        if v is None:
            free = None if late else volume_of(q)
            self.vols[dev] = {"labels": [label], "path": q, "start": free[1] if free else None}
        elif named and label not in v["labels"] and len(v["labels"]) < 3:
            v["labels"].append(label)
        return dev

    def converted(self, rel, final, size, out_size, backup_path=None, in_place=False):
        """final: the output, in the source's folder. backup_path: where the original went (None: deleted).
        in_place: the original stayed at its own path, beside the output."""
        with self.lock:
            self.files += 1
            self.src += size
            self.out += out_size
            self.expect[self.key(final.parent)] += size - out_size  # the original left, the output came
            if in_place:
                self.expect[self.key(final.parent)] -= size
                self.in_place += size
            elif backup_path is None:
                self.deleted += size
            else:
                k = self.key(backup_path)
                self.expect[k] -= size
                self.backed[rel] = (size, k)

    def archive_key_of(self, dst):
        """Volume of an archive destination (a Windows path): a folder inside the archive may be mounted from
        another drive. Unknown when this system cannot see the archive drive."""
        arch = local_path(dst)
        return self.key(arch, late=True) if drive_visible(arch) else self.archive_key or self.unknown(self.archive)

    def archived_one(self, rel, word, dst=None):
        """The archive step moved the backup of rel on: 'OK' wrote it to the archive at dst, 'SAME' found it
        there (nothing new written)."""
        with self.lock:
            if rel not in self.backed:  # a backup from an earlier run: not this run's to count
                return
            size, k = self.backed.pop(rel)
            self.expect[k] += size
            if word == "OK":
                self.archived += size
                self.expect[self.archive_key_of(dst) if dst else self.archive_key] -= size
            else:
                self.already += size

    def report(self, root, backup):
        """Lines for the end of the run; call after the archive step has finished."""
        g = lambda b: f"{b / 1e9:.2f} GB"
        sg = lambda b: ("+" if b >= 0 else "-") + g(abs(b))
        lines = [f"Space this run ({self.files} file(s) converted; only this run's files are counted):",
                 f"  video size: {g(self.src)} -> {g(self.out)} ({g(self.src - self.out)} smaller; from file sizes)"]
        root_key = self.key(root, str(root))
        where = []
        if self.deleted:
            where.append(f"{g(self.deleted)} deleted")
        kept = sum(sz for sz, _ in self.backed.values())
        if kept:
            # a drive that cannot be read is unknown, never taken as "another drive"
            unknown = lambda k: isinstance(k, tuple) or isinstance(root_key, tuple)
            same = sum(sz for sz, k in self.backed.values() if not unknown(k) and k == root_key)
            unk = sum(sz for sz, k in self.backed.values() if unknown(k))
            other = kept - same - unk
            if same == kept:
                tail = " (same drive as the folder: this space is still used)"
            else:
                parts = [f"{g(same)} on the folder's drive" if same else "",
                         f"{g(other)} on another drive" if other else "",
                         f"{g(unk)} on a drive that could not be identified" if unk else ""]
                tail = " (" + ", ".join(x for x in parts if x) + ")"
            where.append(f"{g(kept)} kept in {backup}" + tail)
        if self.in_place:
            where.append(f"{g(self.in_place)} left in place (errors reading the source)")
        if self.archived:
            where.append(f"{g(self.archived)} moved on to {self.archive}")
        if self.already:
            where.append(f"{g(self.already)} already in {self.archive} (only the backup copy was removed)")
        lines.append("  originals: " + ("; ".join(where) or "none"))
        for k, v in self.vols.items():
            e = self.expect.get(k, 0)
            name = "drive of " + " and ".join(v["labels"])
            end = volume_of(v["path"]) if v["path"] is not None else None
            if v["start"] is None or end is None:
                lines.append(f"  {name}: expected {sg(e)} free from file sizes; observed: not available "
                             "(drive not reachable from here)")
                continue
            t, st = end[1], v["start"]
            lines.append(f"  {name}: expected {sg(e)} free from file sizes, observed {t / 1e9:.1f} GB free "
                         f"(was {st / 1e9:.1f} GB, {sg(t - st)}; includes any other writes to that drive)")
        return lines


def lock_key(root):
    """The key of root's lock: 12 hex digits from the folder's number (st_dev, st_ino, links and junctions followed),
    the same by any path to it: C:\\x, \\\\?\\C:\\x, \\\\localhost\\C$\\x and \\\\?\\UNC\\localhost\\C$\\x are one folder
    and one lock (#57; before, the MD5 of the path as written made them four). Raises OSError when the number cannot
    be read, or the file system gives none (0): another run by another path could not be told apart."""
    st = os.stat(root)
    if not st.st_ino:
        raise OSError(f"the file system of {root} gives no folder number")
    return hashlib.md5(f"{st.st_dev}:{st.st_ino}".encode()).hexdigest()[:12]


def lock_file(key):
    """The lock file of a key (on the local temp disk: flock on /mnt/<drive> is not reliable)."""
    return os.path.join(tempfile.gettempdir(), f"av1batch-{key}.lock")


def lock_path(root):
    """The lock file of real runs on root, one per folder whatever path names it (lock_key). Raises OSError as
    lock_key does."""
    return lock_file(lock_key(root))


def take_lock(f):
    """Take the lock of the open lock file f, without waiting: its first byte. Raises BlockingIOError or
    PermissionError when another run holds it (flock says EWOULDBLOCK, msvcrt EACCES), OSError for any other error."""
    f.seek(0)  # the byte a run locks (msvcrt locks from the current position)
    if fcntl:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)


def let_go(f):
    f.seek(0)
    if fcntl:
        fcntl.flock(f, fcntl.LOCK_UN)
    else:
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


TMP_RUN = re.compile(r"\.([0-9a-f]{12})-[0-9a-f]{4}" + re.escape(TMP_SUFFIX) + "$")  # <stem>.<lock key>-<run>.av1tmp.mkv


def tmp_path(src, key, run):
    """The temp output of src in a run on the folder of lock key key: <stem>.<key>-<run>.av1tmp.mkv beside it. Its own
    name in each run (#57): a run never writes over, or removes as a leftover, the temp output of another run going on
    (tmp_in_use). The stem is cut, at its end, to keep the name within 255 bytes."""
    tail = f".{key}-{run}{TMP_SUFFIX}"
    stem = src.stem.encode()[:255 - len(tail.encode())].decode(errors="ignore")
    return src.with_name(stem + tail)


def file_state(path):
    """(volume, file number, size, modification time in ns) of the file at path, links followed; None when it cannot
    be read. Another file put at the path, or the same file written again, gives another state."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


# why a temp output is not taken for the output: it is not the file this run wrote and checked, as it was (#57)
CHANGED = ("temp output changed after it was written and checked (another run or program wrote to it, replaced or "
           "removed it); original kept")


def tmp_in_use(path, key):
    """True when the temp output at path is another run's that is going on: its name gives the lock key of another
    folder (a run on a folder above or below this one), whose lock is held now, or cannot be tested. A name without a
    key (made before #57), or with this run's own key (an earlier run on this folder: this run holds the lock), is a
    leftover. The lock is taken and let go at once to test it (a run starting on that folder in that instant would find
    it taken)."""
    m = TMP_RUN.search(path.name)
    if not m or m.group(1) == key:
        return False
    lock = lock_file(m.group(1))
    if not os.path.exists(lock):
        return False
    try:
        with open(lock, "a") as f:  # "a": a run's lock file is never emptied or written
            try:
                take_lock(f)
            except (BlockingIOError, PermissionError):
                return True
            let_go(f)
    except OSError:
        return True
    return False


def deleted_dups_in_use(root, work):
    """Why a report-only search must not write over <work>/duplicates.tsv now, or None. It must not when the report
    lists copies deleted (a row of six fields or more whose last one is 'deleted', a --delete-dups report) and another
    run holds the root's lock: that run goes on (#29). Nor when the report is there but cannot be read, or the lock
    cannot be tested: the report is kept rather than lost (#40), and said apart from the lock being held (#42). Rows
    are the report's lines as they are in the file, split at LF only, as bytes: a name with another line separator
    (U+2028) or bytes that are not UTF-8 stay in their row. The lock is taken and let go at once to test it (a run
    starting in that instant would find it taken), and only when the report lists a deleted copy. Checked once, when
    the search starts."""
    report = work / "duplicates.tsv"
    try:
        data = report.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        return f"{report} cannot be read ({e}): it is not written over. Make it readable, or move it aside, then " \
               "search again."
    rows = (line.rstrip(b"\r").split(b"\t") for line in data.split(b"\n") if not line.startswith(b"#"))
    if not any(len(f) >= 6 and f[-1].strip() == b"deleted" for f in rows):
        return None
    unchecked = lambda e: (f"{report} lists deleted duplicate copies (--delete-dups), and whether another av1batch run "
                           f"is working on {root} cannot be checked ({e}): it is not written over. Search again when "
                           f"no run is working on it, or move the report aside.")
    try:  # (lock_path: a folder number that cannot be read cannot be tested either: #57)
        lock = open(lock_path(root), "a")  # "a": the run's lock file is never emptied or written
    except OSError as e:
        return unchecked(e)
    with lock:
        try:  # an error other than the lock being held (#42): opening, seeking, letting go, all end in one line
            try:
                take_lock(lock)
            except (BlockingIOError, PermissionError):  # held
                return (f"Another av1batch run is working on {root}, and {report} lists deleted duplicate copies "
                        "(--delete-dups): it is not written over. Search again when that run has ended.")
            let_go(lock)
        except OSError as e:
            return unchecked(e)
    return None


def append_fd(path):
    """A file descriptor that only appends to path, also when several processes write to it at once (two runs
    started with --detach on one root). On Windows the handle has append access only: a handle a child inherits
    would otherwise write at its own position, over what another process appended meanwhile."""
    if os.name != "nt":
        return os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    FILE_APPEND_DATA, SYNCHRONIZE, SHARE_ALL, OPEN_ALWAYS, NORMAL = 0x4, 0x100000, 0x7, 4, 0x80
    h = k32.CreateFileW(str(path), FILE_APPEND_DATA | SYNCHRONIZE, SHARE_ALL, None, OPEN_ALWAYS, NORMAL, None)
    if h is None or h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return msvcrt.open_osfhandle(h, os.O_APPEND)


def detach(root):
    """--detach: start this same command again in the background, apart from this terminal and session, with its
    output appended to <root>/.av1batch/run.out, and wait until it says it holds the root's lock and has opened
    its log (the ready file of the token in DETACHED_ENV), or ends. The arguments go to it as a list, never through a
    shell, so a path with spaces stays one argument. Returns the exit code: 0 when the run holds the lock and is
    converting (not that the conversion will succeed); the run's own code when it ended first (another run, no
    encoder) or finished already; 1 when it did not confirm its start within DETACH_START_SECS."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    work = root / ".av1batch"
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        sys.exit(f"Cannot make {work} ({e.strerror or e}), where a run keeps its records; no video was changed. Make the "
                 "folder writable, then run again.")
    out_path, log = work / "run.out", work / "av1batch.log"
    while True:  # this run's header in run.out, and its ready file: never an earlier run's
        token = secrets.token_hex(6)
        ready = ready_path(work, token)
        if not os.path.lexists(ready):
            break
    cmd = [sys.executable, os.path.abspath(__file__), *sys.argv[1:]]
    # the run's output file is UTF-8 whatever the console code page, so file names in any language stay readable
    env = dict(os.environ, **{DETACHED_ENV: token, "PYTHONIOENCODING": "utf-8"})
    if os.name == "nt":
        # its own hidden console: closing this terminal does not end it, Ctrl+C here does not reach it, and
        # the ffmpeg it starts opens no window. Leaving this terminal's job, where the job allows it, keeps a
        # job that ends with the terminal from ending the run too
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        tries = [{"creationflags": flags | subprocess.CREATE_BREAKAWAY_FROM_JOB}, {"creationflags": flags}]
    else:
        tries = [{"start_new_session": True}]  # setsid: no terminal, so closing it (SIGHUP) does not end the run
    shown = subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)
    out = append_fd(out_path)
    try:
        header = f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} --detach {token}: "
        os.write(out, f"\n{header}{shown}\n".encode())
        for i, kw in enumerate(tries):
            try:
                p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env,
                                     **kw)
                break
            except OSError:
                if i == len(tries) - 1:
                    raise
    finally:
        os.close(out)
    awake = ""
    if sys.platform == "darwin" and shutil.which("caffeinate"):
        # keeps the Mac from idle sleep until the run ends (-w: then caffeinate ends too)
        subprocess.Popen(["caffeinate", "-i", "-w", str(p.pid)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        awake = ", caffeinate keeps the Mac awake until it ends"
    deadline = time.monotonic() + DETACH_START_SECS
    while True:
        pid = read_ready(ready)  # the run itself (behind a venv launcher too)
        rc = p.poll()
        if pid or rc is not None or time.monotonic() > deadline:
            break
        time.sleep(DETACH_POLL_SECS)
    pid = pid or read_ready(ready)  # it may have started and finished between the two checks
    if pid:
        ready.unlink(missing_ok=True)  # made by the run for this token, which no file had before it started
        if rc is None:
            say(f"Started in the background: PID {pid}{awake}. It holds the lock on this folder and is converting; "
                "it keeps going when this terminal or session closes.")
        else:
            say(f"The background run (PID {pid}) started and has already finished, exit code {rc}.")
        say(f"    log:    {log} (this run starts at '=== run start (pid {pid})'; its last line 'Result: ...' "
            "gives the outcome and exit code)")
        say(f"    output: {out_path}")
        if rc is None:
            say(f"    stop after the current file: create {work / 'STOP'}")
        return 0 if rc is None else rc
    if rc is None:
        say(f"Could not confirm that the background run started: PID {p.pid} has not taken the lock on this folder "
            f"within {DETACH_START_SECS} s. It may still be starting or stuck; check {out_path} and {log} "
            f"before starting it again, and end PID {p.pid} if it does not get going.")
        return 1
    say(f"The background run ended before it started converting, exit code {rc}. Its output ({out_path}):")
    lines = detach_output(out_path, header, token)
    for line in lines[-15:]:
        say("    " + line)
    if not lines:
        say("    (no line of this run found in it; read the file itself)")
    return rc


def ready_path(work, token):
    """The ready file of a run --detach started, in the root's own state folder."""
    return work / f"detach-{token}.ready"


def read_ready(ready):
    """The PID in a whole ready file ('<pid>' and a newline), else None (not there yet, or being written)."""
    try:
        text = ready.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return None
    return int(text) if re.fullmatch(r"\d+\n", text) else None


def detach_output(out_path, header, token):
    """The lines this --detach's run wrote to run.out after its header (found by its token, never an earlier run's),
    without ffmpeg progress lines. Other runs on this root append to the same file, also after this header (#22): a
    line of this run is one that starts with its token's tag (Tagged writes whole lines only), and only what follows
    the tag is its own. The tag elsewhere in a line, as in another run's path, does not count (#40)."""
    text = out_path.read_bytes().decode("utf-8", errors="replace")
    at, tag = text.rfind(header), f"[{token}] "
    lines = []
    for line in text[at:].split("\n")[1:] if at >= 0 else []:
        if line.startswith(tag):
            lines += [l for l in line[len(tag):].split("\r") if l.strip() and not l.strip().startswith("frame=")]
    return lines


class Tagged:
    """sys.stdout or sys.stderr of a run --detach started, whose output goes to the run.out that other runs on the
    same root append to as well (#22). Each of its lines starts with '[<token>] ' and goes out whole, in one write,
    so --detach can tell this run's lines from theirs (detach_output). A line not yet ended waits for its end (#40: a
    piece of it written at a flush could be cut by another run's line), so ffmpeg's progress line, which ends when
    the encode does, usually reaches run.out then (a line of this run ended first takes it out with it); one still
    not ended when the run exits goes out ended with a line end."""

    def __init__(self, stream, token):
        self.stream, self.tag, self.buf, self.lock = stream, f"[{token}] ", "", threading.RLock()
        atexit.register(self.end_line)

    def write(self, s):
        with self.lock:
            if s.startswith("\r"):  # ffmpeg's progress (run_ffmpeg): it replaces the one just before it, if any (#42)
                self.buf = re.sub(r"\r    [^\r\n]{110}\Z", "", self.buf)
            self.buf += s
            if "\n" in s:
                self.flush()
        return len(s)

    def flush(self):
        with self.lock:
            lines, end, self.buf = self.buf.rpartition("\n")
            if end:
                self.stream.write("".join(self.tag + line + "\n" for line in lines.split("\n")))
            self.stream.flush()

    def end_line(self):
        with self.lock:
            if self.buf:
                self.write("\n")

    def __getattr__(self, name):  # encoding, reconfigure, fileno, ... of the stream itself
        return getattr(self.stream, name)


class Archiver:
    """Runs archive_backups in the background, one pass at a time."""

    def __init__(self, backup, archive, on_done=None, guard=None):
        self.protected = None
        self.backup, self.archive, self.on_done, self.guard, self.thread = backup, archive, on_done, guard, None

    def start(self):
        if not self.archive:
            return
        self.wait()
        args = (self.backup, self.archive, self.on_done, self.guard, self.protected)
        self.thread = threading.Thread(target=archive_backups, args=args, daemon=True)
        self.thread.start()

    def wait(self):
        if self.thread:
            self.thread.join()
            self.thread = None


def delete_warning(args):
    """The lines a folder run that deletes files (--delete-original, --delete-dups) prints first: what it deletes,
    that this cannot be undone, and the checks to do before. Printed only: the run goes on as asked, with no
    question. Empty for a run that deletes nothing."""
    if not (args.delete_original or args.delete_dups):
        return []
    root = args.root.resolve()
    backup = (args.backup_dir or root.with_name(root.name + "_orig")).resolve()
    rule = "=" * 78
    lines = ["", rule, "WARNING: this run deletes files. A deleted file cannot be brought back: av1batch keeps no",
             "other copy of it, and it does not go to the Recycle Bin or the Trash."]
    if args.delete_original:
        lines += ["  --delete-original: once a file's output passes the checks, its original is deleted (an .mkv",
                  f"    original is replaced by its output) instead of being moved to {backup}.",
                  "    VR originals are deleted too (--delete-vr-original)." if args.delete_vr_original else
                  f"    VR originals are still moved to {backup} (--delete-vr-original deletes them too).",
                  "    An original that gave errors while it was read stays where it is."]
    if args.delete_dups:
        lines += ["  --delete-dups: at the start, of each set of videos with the same content, one is kept and",
                  "    the other copies are deleted."]
    if args.delete_original:
        lines += ["  Before you let av1batch delete originals, check its outputs:",
                  "    1. Try one file: --try FILE, and play its output.",
                  f"    2. Run without --delete-original: the originals are moved to {backup}.",
                  "    3. Play several of that run's outputs yourself, to the end.",
                  f"    4. Delete {backup} by hand once you are sure of them.",
                  "    5. Only then use --delete-original."]
    if args.delete_dups:
        lines += [f"  Before --delete-dups: run --find-dups and read {root / '.av1batch' / 'duplicates.tsv'}."]
    lines += ["This run goes on now, as asked.", rule, ""]
    return lines


def delete_original_off(args):
    """What a run given --delete-original or --delete-vr-original says when it stops at once (DELETE_ORIGINAL_ON is
    off), or None for a run given neither."""
    if DELETE_ORIGINAL_ON or not (args.delete_original or args.delete_vr_original):
        return None
    given = " and ".join(o for o, on in (("--delete-original", args.delete_original),
                                         ("--delete-vr-original", args.delete_vr_original)) if on)
    return (f"av1batch: {given}: turned off in this version. Nothing was read or changed.\n"
            "  Run without it: each original is moved to <folder>_orig (or --backup-dir) once its output passes the "
            "checks,\n  and stays there until you delete it yourself. Play several outputs to the end, then delete "
            "that folder by hand.\n"
            f"  Turning --delete-original back on is worked on in {DELETE_ORIGINAL_ISSUE}")


def show_delete_warning(args):
    lines = delete_warning(args)
    if lines:
        for stream in (sys.stdout, sys.stderr):  # a folder name in any language, even on a cp949/cp1252 console
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        for line in lines:
            say(line)


def original_filter(root, held, originals, changing):
    """Return kept(path) and unsure(path) for one set of folders and recorded originals.
    Build the indexes once, also when many subfolders have records (#74)."""
    def folder_keys(d):
        """d's keys: d read as the last name of a path ('BK ' read as 'bk'), and d read as the folder of a file in it,
        as the files under d are read ('bk '). Each test below is made with both, and with 059cf30's test by path
        parts: a file any of them finds is left out (#44)."""
        return (os.path.join(Originals.norm(d), ""),
                os.path.join(os.path.dirname(Originals.norm(os.path.join(d, "x"))), ""))
    in_held = {h for h in held if root in h.parents}
    inside_keys = tuple(kb for h in held for kr, kb in zip(folder_keys(root), folder_keys(h))
                        if len(kb) > len(kr) and kb.startswith(kr))
    # (real root, real backup) each way; --backup-dir root or above it: what root holds is input
    real_keys = [k for h in held for k in zip(folder_keys(os.path.realpath(root)), folder_keys(os.path.realpath(h)))]
    real_dirs, links = {}, set()

    def real(p):
        try:
            if p.is_symlink():
                links.add(p)
                return Originals.norm(os.path.realpath(p))
            if p.parent not in real_dirs:
                real_dirs[p.parent] = os.path.realpath(p.parent)
            return Originals.norm(os.path.join(real_dirs[p.parent], p.name))
        except (OSError, ValueError):
            return None
    # and by the file number of a folder (#48): the same folder by a path the tests above read apart, such as a share
    # of this PC's disk (\\localhost\C$\x) for C:\x. A folder under root that is this run's backup or archive folder,
    # and a file whose folder a record names with its name. Each folder read once; a folder that cannot be read, or
    # whose file system gives no number, is only compared by the tests above (but see unsure below)
    # Each folder is read by its path (as before #52) and as a file in it is opened (file_folder): a folder name that
    # ends in a space or dots ('BK ', 'BK..') is read as that folder by the second, as another by the first (#52)
    stats = {}

    def stat_of(d):
        if d not in stats:
            stats[d] = folder_stat(d)
        return stats[d]

    def readings(d):
        """The paths to read folder d by: d itself, and d as a file in it is opened when that is another folder."""
        s = str(d)
        return (s,) if os.name != "nt" or s.startswith("\\\\?\\") or not s.endswith((" ", ".")) \
            else (s, file_folder(os.path.join(s, "x")))

    ids = {}

    def ids_of(d):
        if d not in ids:
            ids[d] = {st for st in map(stat_of, readings(d)) if isinstance(st, tuple) and st[1]}
        return ids[d]
    held_ids = set().union(*map(ids_of, held))

    moved_dirs = {}  # p.parent -> real_folder of a file in it that is not a link

    def real_folder(p):
        """p's folder with junctions and links resolved, when that is another path than p's folder; else None."""
        if p not in links and p.parent in moved_dirs:
            return moved_dirs[p.parent]
        try:
            rp = os.path.dirname(os.path.realpath(p)) if p in links else real_dirs.get(p.parent)
        except (OSError, ValueError):
            rp = None
        rp = rp if rp and Originals.norm(os.path.join(rp, "x")) != Originals.norm(p.parent / "x") else None
        if p not in links:
            moved_dirs[p.parent] = rp
        return rp

    def real_chain(p):
        """p's real folder and the folders that hold it, up to (not with) root: a junction under root to a folder inside
        the backup folder, such as <root>\\J for OUT\\sub, has OUT among them, which p.parents does not (#52). Empty
        when nothing on p's path is a link."""
        a = real_folder(p)
        chain = []
        while a:
            if ids_of(a) & ids_of(root):  # root, by its file number: what root holds is input, as for p.parents
                break
            chain.append(a)
            up = os.path.dirname(a)
            a = up if up != a else None
        return chain

    def upward(test):
        """f(d): test(d) for folder d under root, else f of its parent, up to (not with) root, each folder once: the
        first result that is not falsy, or None. What test gives for p's folders, p.parents up to root."""
        memo = {}

        def f(d):
            todo = []
            while d not in memo and d != root and d.parent != d:
                todo.append(d)
                d = d.parent
            found = memo.get(d)
            for t in reversed(todo):
                found = memo[t] = test(t) or found
            return found
        return f
    held_above = upward(lambda d: bool(ids_of(d) & held_ids))

    def same_folder(p):
        name = os.path.basename(Originals.norm(p))
        if any(originals.named_in(i, name) for i in ids_of(p.parent)):
            return True
        return bool(held_above(p.parent)) or any(ids_of(d) & held_ids for d in real_chain(p))

    def kept_as(p):
        if ((in_held and any(d in in_held for d in p.parents)) or (inside_keys and Originals.norm(p).startswith(inside_keys))
                or originals.named(p)):
            return True
        r = real(p)
        return (r is None or r in originals.kept or originals.named_real(r)
                or any(r.startswith(rb) and not (rr.startswith(rb) and r.startswith(rr)) for rr, rb in real_keys)
                or same_folder(p))
    # A record may name a file by its 8.3 short name (LONGVI~1.MP4 for LongVideoName.mp4: #56). Where one does, each
    # file is also tested by its own short name when that is a recorded one; a file whose short name cannot be read is
    # tested by each recorded short name in its folder, so a record of its folder by such a name keeps it out too
    # (what cannot be told is not deleted). No record by such a name, or no short name (8.3 names off, not Windows):
    # nothing changes
    shorts, aliases = originals.short_names(), {}

    def alias(p):
        """The paths p is also tested by: p's folder with its short name, or with each recorded short name."""
        if not shorts:
            return ()
        if p not in aliases:
            s = short_name(p)
            s = s if s is None else os.path.normcase(s)
            aliases[p] = (tuple(p.parent / n for n in sorted(shorts)) if s is None
                          else (p.parent / s,) if s in shorts and s != os.path.normcase(p.name) else ())
        return aliases[p]

    def kept(p):
        return kept_as(p) or any(map(kept_as, alias(p)))
    # A run that changes files leaves out a file when the file numbers cannot tell its folder from this run's backup
    # or archive folder, or from where a record names a file of its name: one of the two cannot be read, or one disk
    # gives a number by one path and none by the other (folder_unsure: #52). A run that deletes (--delete-original,
    # --delete-dups) could delete an original; a run with the backup would move it away from the path a record names,
    # where a later run that deletes looks for it (PR #55 review 2). A dry run and --find-dups go on as before
    as_read = lambda d: readings(d)[-1]  # the reading that is d as a file in it is opened

    held_stats = [(h, stat_of(as_read(h)), is_share(as_read(h))) for h in held]

    def unsure_of_folder(d):
        st, share = stat_of(as_read(d)), is_share(as_read(d))
        return next((h for h, hs, hshare in held_stats if folder_unsure(st, hs, share != hshare)), None)
    unsure_above = upward(unsure_of_folder)

    def unsure(p, preview=False):
        """The folder that p's folder cannot be told from (in a run that changes files, or preview), or None."""
        if not (changing or preview):
            return None
        d = as_read(p.parent)
        return (unsure_above(p.parent) or next(filter(None, map(unsure_of_folder, real_chain(p))), None)
                or next(filter(None, (originals.unsure_in(stat_of(d), os.path.basename(Originals.norm(q)), is_share(d))
                                      for q in (p, *alias(p)))), None))
    return kept, unsure


def check_listed(root):
    """End the run when root cannot be listed: a walk takes it for an empty folder, without a word (#75)."""
    try:
        with os.scandir(root) as d:
            next(d, None)
    except OSError as e:
        sys.exit(f"Cannot list {root} ({e.strerror or e}); no video was changed. Make the folder readable, check its "
                 "drive, then run again.")


def scan_inputs(root, work, report_only):
    """Find subfolder records even in empty trees and regardless of directory order, in the input walk. others: how many
    files there are of each video type that is not converted (OTHER_EXT)."""
    videos, temps, children, others = [], [], [], collections.Counter()
    check_listed(root)
    for p in root.rglob("*"):
        if p.name.casefold() == ".av1batch" and p.parent != root:
            try:  # is_dir() can turn an access error into False
                if S_ISDIR(p.stat().st_mode):
                    children.append(p)
            except OSError as e:
                sys.exit(f"Cannot check subfolder records at {p} ({e}). Make the folder readable and run again.")
        elif p.suffix.lower() in VIDEO_EXT and work not in p.parents and TRIAL_DIR not in p.relative_to(root).parts[:-1]:
            if not report_only and os.path.normcase(p.name).endswith(TMP_SUFFIX):
                temps.append(p)
            elif not p.name.endswith(TMP_SUFFIX) and not p.name.startswith("._") and listed_file(p):
                videos.append(p)
        elif p.suffix.lower() in OTHER_EXT and not p.name.startswith("._") and not in_work_folder(p.relative_to(root)) \
                and TRIAL_DIR not in p.relative_to(root).parts[:-1] and listed_file(p):
            others[p.suffix.lower()] += 1
    check_listed(root)  # gone meanwhile (a drive taken off): the list may lack files
    return videos, temps, children, others


def listed_file(p):
    """True when p is a file, or there is something at p that cannot be read: it is then told as such, not left out
    without a word (#75). Path.is_file() says False to some errors and raises others, differently by version."""
    try:
        return S_ISREG(os.stat(p).st_mode)
    except (FileNotFoundError, NotADirectoryError):  # gone, or a link to nothing
        return False
    except (OSError, ValueError):
        return True


def types_note(others):
    return " and ".join(f"{n} {ext}" for ext, n in sorted(others.items(), key=lambda t: (-t[1], t[0])))


def same_entries(stats):
    """path -> the path before it in stats (path, as text -> os.stat result or None) that names the same file in the same
    folder, as a junction in the root to another folder in it makes two paths of one (#58). Told by the folder's number,
    the name, and the file's number and size; where a number is 0 or a size differs, the two are files of their own. So
    are a hard link in another folder and another name, as before. Paths are text: pathlib takes K and the Kelvin sign
    for one name on Windows, which has them as two."""
    folders, first, same = {}, {}, {}
    for p, st in stats.items():
        if st is None or not st.st_ino:
            continue
        folder = Path(p).parent
        if str(folder) not in folders:
            folders[str(folder)] = folder_id(file_folder(Path(p)))
        if folders[str(folder)]:
            entry = first.setdefault((folders[str(folder)], os.path.basename(p), st.st_dev, st.st_ino, st.st_size), p)
            if entry != p:
                same[p] = entry
    return same


NO_VIDEO = "no video in it, only sound"


def sound_only(info):
    """True for a file that ffprobe reads and that has sound, or a cover picture, but no video: nothing to convert, and
    no failure. One with neither was not understood."""
    return bool(info) and not main_video(info) and any(s.get("codec_type") in ("audio", "video")
                                                       for s in info.get("streams", []))


def unread_reason(path):
    """Why ffprobe gave no video stream for path: the system's error opening it, else what ffprobe says of it."""
    try:
        with open(path, "rb") as f:
            f.read(1)
    except FileNotFoundError:
        return GONE
    except OSError as e:
        return f"cannot read it ({e.strerror or e})"
    r = subprocess.run([FFPROBE, "-v", "error", str(path)], capture_output=True, **TEXT)
    said = [" ".join(line.split()) for line in (r.stderr or "").splitlines() if line.strip()]
    return "cannot read video stream" + (f" (ffprobe: {said[-1][-200:]})" if said else "")


GONE = "the file is no longer there (moved, renamed or deleted after the run listed it)"


def no_space(args, src, dst, size, wait=None):
    """Why there is not enough free space to convert src (size bytes) and keep its original at dst (None: it is deleted),
    or None. On the drive of src, --min-free-gb must stay free after a file of its size. A backup folder on another drive
    must have room for the original, which is copied there only after the encode (#75); --min-free-gb is not asked of it.
    wait: called before that drive is found too full, for files on their way from it to the archive. Raises OSError when
    the drive of src cannot be read."""
    here = folder_path(src.parent)
    free = shutil.disk_usage(here).free
    if free - size < args.min_free_gb * 1e9:
        return (f"only {free / 1e9:.0f} GB free on target disk (need {size / 1e9:.1f} GB + {args.min_free_gb:.0f} GB "
                "margin)")
    there, mine = volume_of(dst), volume_of(here)
    if there and mine and there[0] != mine[0] and there[1] < size:
        if wait:
            wait()
            there = volume_of(dst) or there
        if there[1] < size:
            return (f"only {there[1] / 1e9:.1f} GB free on the drive of the backup folder, and the original of the next "
                    f"file needs {size / 1e9:.1f} GB there")
    return None


def subfolder_records(children):
    """Read other runs' records before cleanup, even for a report. Never recover a child's move here."""
    folders, missing = {}, collections.defaultdict(dict)
    nested = Originals()
    for work in children:
        ledger = work / ORIGINALS
        finish = ("If you renamed or moved the folder or its parent, restore the original path first. "
                  f"Finish the run on {work.parent} before running its parent. Do not delete or edit the record.")
        try:
            (work / MOVING).lstat()
        except OSError as e:
            if not isinstance(e, FileNotFoundError) or getattr(e, "winerror", None) in NET_ERRORS:
                sys.exit(f"Cannot check {work / MOVING} ({e}). {finish}")
        else:
            sys.exit(f"Unfinished move in {work / MOVING}. {finish}")
        try:
            last, loose, _ = nested.read(ledger)
        except (OSError, ValueError) as e:
            sys.exit(f"Cannot read {ledger} ({e}); no video, state.tsv or {ORIGINALS} was changed. "
                     "Close what holds it, fix its permissions, or make it UTF-8 text, then run again.")
        if loose:
            say(f"    note: {ledger} has {len(loose)} incomplete line(s)")
        if loose or not last:
            sibling = work.parent.with_name(work.parent.name + "_orig")
            if folder_stat(sibling) != MISSING:
                folders[sibling] = ledger
        for row in last.values():
            if row[1] not in ("backup", "archive") or not row[2]:
                continue
            path = Path(Originals.local(row[1], row[2]))
            try:  # Path.is_file suppresses different exceptions on different versions of Python.
                size = int(row[3])
                if S_ISREG(os.stat(path).st_mode):
                    continue
            except ValueError as e:
                sys.exit(f"Invalid backup or archive row in {ledger} ({e}). Check the recorded path and size.")
            except OSError as e:
                if not isinstance(e, FileNotFoundError) or getattr(e, "winerror", None) in NET_ERRORS:
                    say(f"    note: Cannot check {path} ({e}), recorded in {ledger}. Check the drive, share "
                        "login and permissions. Looking for possible originals by name and size.")
            nested.unavailable.add(Originals.norm(path))
            # The last path may be stale, but cameras reuse names. Never use a name alone.
            for name in (path.name, Path(row[0]).name):
                missing[name.casefold()][size] = ledger
    return nested, folders, missing


def possible_original(p, missing, source=None):
    """The ledger that could describe this file, even after a move. For a proposed rename
    or archive destination, compare the size of the file that would be moved there."""
    sizes = missing.get(p.name.casefold())
    if not sizes:
        return None
    try:
        return sizes.get((source or p).stat().st_size)
    except OSError:  # cannot establish a size difference
        return next(iter(sizes.values()))


def in_work_folder(p):
    return any(part.casefold() == ".av1batch" for part in p.parts)


def show_exclusions(root, originals, nested, paired, missing, kept_out, unsure_of, report_only):
    """Explain the selection without making a new decision. Reuse the folder lookups made for
    junctions and mixed share/drive spellings. A preview never writes a run log."""
    by_real, by_id = {}, {}
    originals.index()
    for key, ledger in nested.sources.items():
        folder, name = os.path.split(key)
        real = originals.real_dirs.get(folder)
        if real:
            by_real[Originals.norm(os.path.join(real, name))] = ledger
        number = originals.dir_stats.get(folder)
        if isinstance(number, tuple) and number[1]:
            by_id[number, name] = ledger

    def reason(p):
        key = Originals.norm(p)
        ledger = nested.sources.get(key) or next((paired[d] for d in p.parents if d in paired), None)
        if not ledger and p in unsure_of:
            d = unsure_of[p]
            ledger = paired.get(d) or nested.sources.get(Originals.norm(Path(d) / p.name))
        if not ledger:
            ledger = possible_original(p, missing)
        if not ledger and (by_real or by_id):
            try:
                real = Originals.norm(os.path.realpath(p))
                ledger = (nested.sources.get(real) or by_real.get(real)
                          or by_id.get((folder_id(p.parent), os.path.basename(key))))
            except (OSError, ValueError):
                pass
        return ledger.relative_to(root).as_posix() if ledger else unsure_of.get(p, "protected location")

    excluded = sorted(kept_out.union(unsure_of))
    shown = excluded[:3] if report_only else excluded
    details = [f"    left out: {p.relative_to(root).as_posix()} ({reason(p)})" for p in shown]
    for line in details[:3]:
        say(line)
    if len(details) > 3:
        say("\n".join(details[3:]), log_only=True)
        say(f"    All {len(details)} exclusions are listed in {RUN_LOG}.")
    say("    If these are new videos in a separate folder with no backups or records, run that folder "
        "directly. To convert a kept original, copy it under a new name to a separate input folder "
        "outside the backup and archive folders and run there.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path, nargs="?")
    ap.add_argument("--try", dest="trial", type=Path, metavar="FILE",
                    help="convert only this one file into a new file, by default in a '%s' folder beside it; "
                         "the original and every other file stay as they are, no state folder is made" % TRIAL_DIR)
    ap.add_argument("--trial-dir", type=Path, metavar="DIR", help="with --try: where the output goes")
    ap.add_argument("--encoder", choices=["auto", "nvenc", "svt"], default="auto",
                    help="auto (default): NVENC if a short test encode works, else SVT (CPU); "
                         "nvenc or svt: use that one as given, without test or fallback")
    ap.add_argument("--check-encoder", action="store_true",
                    help="test-encode a generated picture with NVENC and SVT, say which one a run would use "
                         "and what to fix, then exit (no folder needed)")
    ap.add_argument("--cq", type=int, default=38, help="av1_nvenc quality (lower=better/bigger, default 38)")
    ap.add_argument("--nv-preset-4k", choices=[f"p{i}" for i in range(1, 8)], default="p1",
                    help="av1_nvenc preset for sources with long side >= 2560 (default p1, p1=fastest)")
    ap.add_argument("--nv-preset", choices=[f"p{i}" for i in range(1, 8)], default="p2",
                    help="av1_nvenc preset for smaller sources, FHD and below (default p2)")
    ap.add_argument("--crf", type=int, default=30, help="libsvtav1 quality (default 30)")
    ap.add_argument("--preset", type=int, default=6, help="libsvtav1 preset (default 6; 8 is ~2x faster)")
    ap.add_argument("--max-ratio", type=float, default=0.85,
                    help="keep original if output/original size is above this (default 0.85)")
    ap.add_argument("--backup-dir", type=Path, help="where originals go (default: <root>_orig)")
    ap.add_argument("--delete-original", action="store_true",
                    help="turned off in this version: a run given it stops at once and changes nothing. Originals are "
                         "moved to the backup folder; delete it by hand once you have checked the outputs (%s)"
                         % DELETE_ORIGINAL_ISSUE)
    ap.add_argument("--delete-vr-original", action="store_true",
                    help="turned off in this version, as --delete-original is")
    ap.add_argument("--archive-dir", metavar="WINPATH",
                    help="move backed-up originals on to this Windows folder (e.g. 'E:\\Videos_orig'), "
                         "in the background while the next file encodes")
    ap.add_argument("--min-free-gb", type=float, default=30,
                    help="stop when free space on the folder's drive would drop below this (exit code 5). A backup "
                         "folder on another drive needs room for the next original")
    ap.add_argument("--limit", type=int, default=0, help="stop after converting N files (skips don't count)")
    ap.add_argument("--retry-failed", action="store_true",
                    help="try again the files that failed in earlier runs, and those with no readable video then")
    ap.add_argument("--no-hwdec", action="store_true", help="decode on CPU even with nvenc")
    ap.add_argument("--skip-codec", action="append", metavar="CODEC",
                    help="leave sources in this codec untouched (default: hevc; 'none' clears codec exclusions; "
                         "repeatable or comma-separated)")
    ap.add_argument("--allow-hdr-loss", action="store_true",
                    help="allow losing Dolby Vision or HDR10+ dynamic metadata (also for --try). "
                         "AV1 and --skip-codec exclusions still apply")
    ap.add_argument("--no-estimate", action="store_true", help="skip the 3x20s sample size estimate")
    ap.add_argument("--dry-run", action="store_true", help="list what would be converted, change nothing")
    ap.add_argument("--find-dups", action="store_true",
                    help="only write the duplicate report (<root>/.av1batch/duplicates.tsv), change nothing")
    ap.add_argument("--delete-dups", action="store_true",
                    help="at run start, delete duplicate copies (one copy is kept) and log them")
    ap.add_argument("--collect-vr", action="store_true",
                    help="when the last file of a VR group spread over several folders is done, move the group's "
                         "files into one folder (off by default: files stay where they are)")
    ap.add_argument("--detach", action="store_true",
                    help="start the conversion in the background, apart from this terminal and session, and return; "
                         "prints its PID and where its log and output (<root>/.av1batch/run.out) are. "
                         "On macOS it also keeps the machine awake until the run ends")
    args = ap.parse_args()
    off = delete_original_off(args)
    if off:  # before any other step: no folder is read, no encoder tested, no file made
        print(off, file=sys.stderr, flush=True)
        sys.exit(2)
    if args.detach and (args.check_encoder or args.trial or args.dry_run or args.find_dups):
        ap.error("--detach starts a folder conversion in the background; "
                 "leave out --check-encoder, --try, --dry-run and --find-dups")
    if args.check_encoder:
        sys.exit(check_encoders())
    if args.trial:
        if args.root is not None:
            ap.error("--try takes one file; leave out the folder")
        src = args.trial.resolve()
        if not src.is_file():
            ap.error(f"--try: not a file: {args.trial}")
        out_dir = (args.trial_dir or src.parent / TRIAL_DIR).resolve()
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        # a dry run only reads: the encoder list, no test encode
        asked = args.encoder
        args.encoder, why, notes = choose_encoder(args.encoder, test=not args.dry_run)
        fallback = fallback_encoder(asked, args.encoder)
        say(f"encoder choice: {why}" + "".join(f"; {n}" for n in notes) + (f"; {FALLBACK_NOTE}" if fallback else ""))
        no_svt = asked == "auto" and args.encoder == "nvenc" and not fallback
        sys.exit(trial(args, src, out_dir, dry=args.dry_run, fallback=fallback, no_svt=no_svt))
    if args.root is None:
        ap.error("the following arguments are required: root (or --try FILE)")
    if args.trial_dir:  # a folder run would not leave it out of its input (#47)
        ap.error("--trial-dir goes with --try FILE only; a folder run does not leave that folder out, so videos in it "
                 f"under the folder converted are converted (only folders named {TRIAL_DIR} are left out). "
                 "Leave out --trial-dir, and before a run with --delete-dups move the other videos "
                 "in that folder out of the folder converted")
    token = os.environ.pop(DETACHED_ENV, "")  # (not passed on to ffmpeg)
    # a run --detach started: it has --detach and a token of the form detach() makes. Anything else is ignored: a
    # run with --detach then starts its own background run, and one without it writes no ready file at all
    detached = bool(args.detach and DETACH_TOKEN.fullmatch(token))
    if detached:  # its lines in run.out, which other runs on this root append to as well, carry its token (#22)
        sys.stdout, sys.stderr = Tagged(sys.stdout, token), Tagged(sys.stderr, token)
    # before anything is made or read, in every mode (#75): a mistyped name was made into a new, empty folder
    if not os.path.isdir(args.root):
        ap.error(f"not a folder{' (it is a file; --try FILE converts one file)' if os.path.isfile(args.root) else ''}"
                 f", or it cannot be read: {args.root}. Check its name and the drive; nothing was made or changed")
    if not args.backup_dir and not args.root.resolve().name:
        ap.error(f"{args.root.resolve()} is the top of a drive, so there is no place beside it for the originals "
                 "(<folder>_orig): add --backup-dir with a folder for them, or give a folder on that drive. Nothing was "
                 "made or changed")
    check_listed(args.root.resolve())
    if args.detach and not detached:
        show_delete_warning(args)  # here, where the user sees it: the background run's output goes to a file
        sys.exit(detach(args.root.resolve()))
    report_only = args.dry_run or args.find_dups
    if not report_only and not detached:  # a dry run or a report deletes nothing
        show_delete_warning(args)
    # report-only runs go by the build's encoder list: no test encode, so they stay quick
    asked = args.encoder
    args.encoder, encoder_why, encoder_notes = choose_encoder(args.encoder, test=not report_only)
    fallback = fallback_encoder(asked, args.encoder)
    no_svt = asked == "auto" and args.encoder == "nvenc" and not fallback
    if fallback:
        encoder_notes.append(FALLBACK_NOTE)
    if args.archive_dir and not shutil.which("powershell.exe"):
        sys.exit("--archive-dir needs Windows PowerShell (Windows or WSL); use --backup-dir on other systems.")
    for stream in (sys.stdout, sys.stderr):  # file names in any language, even on a cp949/cp1252 console
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    skip_codecs = {c.strip().lower() for v in (args.skip_codec or ["hevc"]) for c in v.split(",") if c.strip()}
    skip_codecs.discard("none")
    root = args.root.resolve()
    backup = (args.backup_dir or root.with_name(root.name + "_orig")).resolve()
    if args.archive_dir and same_location(backup, args.archive_dir):
        sys.exit(f"--archive-dir {args.archive_dir} is the backup folder {backup} itself; the archive step would "
                 "delete the only copy of each original. Give --archive-dir another folder, or leave it out.")
    work = root / ".av1batch"
    if not args.dry_run or args.find_dups or args.delete_dups:  # a plain dry run creates no state folder
        try:
            (work / "logs").mkdir(parents=True, exist_ok=True)
        except OSError as e:
            sys.exit(f"Cannot make {work / 'logs'} ({e.strerror or e}), where a run keeps its records; no video was "
                     "changed. Make the folder writable, then run again.")
    state_path = work / "state.tsv"

    def no_state(e):
        sys.exit(f"Cannot {'read' if isinstance(e, ValueError) else 'open'} {state_path} ({e}); no video or record was "
                 "changed. Close the program that holds it (such as Excel), fix its permissions, or make it UTF-8 text, "
                 "then run again.")
    try:
        state = retry_state(lambda: load_state(state_path))
    except (OSError, UnicodeDecodeError) as e:
        no_state(e)
    global RUN_LOG
    if not report_only:
        # one real run per folder, whatever path names it (#57): two would convert the same files at once
        try:
            key = lock_key(root)
        except OSError as e:  # another run by another path could not be told apart: stop before anything changes
            sys.exit(f"Cannot tell whether another av1batch run is working on {root} (its folder number cannot be read: "
                     f"{e}); no video, {state_path.name} or {ORIGINALS} was changed. Make the folder readable, or use "
                     "a folder on a file system that gives "
                     "folder numbers (NTFS, ReFS, ext4 and most others do).")
        lock = open(lock_file(key), "w")
        try:
            take_lock(lock)
        except OSError:
            sys.exit(f"Another av1batch run is already working on {root}.")
        try:  # before any file is converted: its result could not be written down
            cut_rows = save_rows(state_path)
        except UnsavedLeft as e:  # read again by later runs, it would stand over newer results
            sys.exit(f"{str(e)[0].upper()}{str(e)[1:]}; its results are in {state_path.name} now, and no video was "
                     "changed. Close the program that holds it, or delete it, then run again.")
        except OSError as e:
            no_state(e)
        run_tag = secrets.token_hex(2)  # this run's temp outputs: <stem>.<key>-<run_tag>.av1tmp.mkv (tmp_path)
        RUN_LOG = work / "av1batch.log"
        say(f"=== run start (pid {os.getpid()}): {' '.join(sys.argv[1:])}")
        say(f"    encoder={args.encoder} " + (f"cq={args.cq} preset 4k={args.nv_preset_4k} fhd-and-below={args.nv_preset}" if args.encoder == "nvenc" else f"crf={args.crf} preset={args.preset}")
            + f" max_ratio={args.max_ratio} skip_codec={','.join(sorted(skip_codecs)) or '-'}")
        say(f"    encoder choice: {encoder_why}" + "".join(f"; {n}" for n in encoder_notes))
        say(f"    backup_dir={backup}")
        if cut_rows:
            say(f"    note: {cut_rows} line{'s' if cut_rows != 1 else ''} of {unsaved_path(state_path).name} (results "
                f"an earlier run could not write to {state_path.name}) cut short: not used")
        if detached:  # tell --detach this run holds the lock and has its log
            ready = ready_path(work, token)
            try:  # a new file only: an existing file of that name is neither written over nor removed
                fd = os.open(ready, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
            except OSError as e:
                say(f"    note: cannot create the --detach start signal {ready}: {e}")
            else:
                try:
                    os.write(fd, f"{os.getpid()}\n".encode())  # one small write; read_ready waits for the newline
                finally:
                    os.close(fd)

    try:
        originals = Originals(work)  # only read here; written when an original moves
    except (OSError, UnicodeDecodeError) as e:  # it may name originals kept under root: going on could delete them (#44)
        sys.exit(f"Cannot read {work / ORIGINALS} ({e}); no video, {state_path.name} or {ORIGINALS} was changed. "
                 "Close what holds it, fix its permissions, or make it UTF-8 text, then run again.")
    if originals.loose:
        say(f"    note: {originals.path} has {len(originals.loose)} line(s) that are not whole rows (cut short, or two "
            "rows run together); every path in them is left out of the input")
    videos, temps, children, not_taken = scan_inputs(root, work, report_only)
    protected = None
    if children:
        nested, paired, missing = subfolder_records(children)
        # Cleanup and archiving can move this root's backups. They must leave other runs' files alone.
        child_kept, child_unsure = original_filter(root, paired, nested, True)

        def protected(p, source=None):
            return in_work_folder(p) or possible_original(p, missing, source) or child_kept(p) or child_unsure(p)

    rescan = False
    # an original a run was moving into the backup folder when it stopped (#57 review): settled before anything else
    if report_only:
        try:
            here_key = lock_key(root)
        except OSError:
            here_key = None
    else:
        here_key = key
    left, unusable = moving_read(work, root, here_key)
    changes = not report_only or args.delete_dups
    if unusable and changes:  # rule 3 of #57 review 2: a run that changes files stops, and leaves it as it is
        sys.exit(f"{work / MOVING} {unusable}. It is the record of an original a run was moving into the backup "
                 f"folder, and no other record says where that original is. No video, {state_path.name} or "
                 f"{ORIGINALS} was changed. Close what holds it, and run on the folder whose run wrote it, by the path "
                 "it was given then; do not delete or edit it by hand. A run with --dry-run or --find-dups (without "
                 "--delete-dups) still runs.")
    if left and not unusable and not report_only:
        # moved back when its output never took its name: as before the run (else recorded, as its output is there)
        rescan = True
        where = settle_move(originals, work, left, prefer_back=not os.path.lexists(left["final"]))
        if where not in ("src", "backup"):  # rule 1: left as it is, and the run stops
            sys.exit(f"Stopped at {work / MOVING}, the record of the original of {left['rel']} a run was moving from "
                     f"{left['src']} to {left['dst']}: " + move_stop(left, where, originals.path) + ".")
        say(f"    settled the move a run had left unfinished: the original of {left['rel']} is "
            + (f"at {left['src']}" if where == "src" else f"in the backup folder, recorded: {left['dst']}"))
    elif left or unusable:  # a run that changes nothing: the file at the backup path is no input, nor a duplicate
        if left:
            originals.keep(left["dst"])
        say(f"    note: {work / MOVING} "
            + (unusable if unusable else f"records the original of {left['rel']} being moved to {left['dst']}")
            + "; a run that converts settles it first" + (f" ({left['dst']} is left out)" if left else ""))
    if not report_only:  # a dry run must not touch the temp output of a run in progress
        for t in temps:
            if protected and protected(t):
                continue
            if tmp_in_use(t, key):  # another run's, on a folder above or below this one (#57)
                say(f"    note: {t} is the temp output of another av1batch run going on; left as it is")
                continue
            try:
                t.unlink(missing_ok=True)
            except OSError as e:  # held open by another program: not this run's, which writes names of its own
                say(f"    note: cannot remove the temp output {t} ({e}); left as it is")
        # files an interrupted run had set aside to check before deleting, and originals an archive conflict
        # left under another name: the record of where an original is follows it to its name
        def restored(old, new, size, mtime_ns):
            nonlocal rescan
            rescan = True
            originals.moved(old, "backup", new, size, mtime_ns)
        restore_quarantined(root, restored, originals.holds, protected)
        restore_quarantined(backup, restored, originals.holds, protected)
    if rescan:  # recovery can return a file to the input, including through a junction
        videos, _, _, not_taken = scan_inputs(root, work, report_only)
    # this run's backup folder, and this run's --archive-dir (#47): the same tests for each
    held = [backup]
    arch_win = win_path(args.archive_dir) if args.archive_dir else None
    if arch_win and re.fullmatch(r"(\\\\[?.]\\)?[A-Za-z]:", arch_win):
        arch_win += "\\"  # a drive root, which win_path gives as C: (the archive step writes C:\<rel>)
    if arch_win:
        arch = Path(local_path(arch_win))
        try:
            arch = arch.resolve()
        except (OSError, RuntimeError):  # (Python 3.8 raises for a folder it may not read): compared as given
            pass
        held.append(arch)
    if children:
        # One set of path and folder lookups per video, however many records there are. Import only
        # exclusions, never the table of backups this run may move (originals.held).
        held.extend(paired)
        originals.unavailable.update(nested.unavailable - originals.kept)
        for paths in nested.raw.values():
            for path in paths:
                originals.keep(path)
    checked = not report_only or bool(children)
    recorded, unsure = original_filter(root, held, originals, checked)

    def kept(p):
        return recorded(p) or (bool(children) and (in_work_folder(p) or possible_original(p, missing)))

    kept_out = {p for p in videos if kept(p)}
    if kept_out:
        videos = [p for p in videos if p not in kept_out]
        shown = sorted(p.relative_to(root).as_posix() for p in kept_out)
        reasons = ""
        if children:
            reasons = " or a subfolder record names one"
            if paired:
                reasons += ", including possible originals in paired _orig folders with missing or incomplete records"
            if missing:
                reasons += ", including possible originals matching the name and size of a missing file"
        say(f"  {len(kept_out)} video file{'s' if len(kept_out) != 1 else ''} left out as kept originals, in {backup} "
            + (f"or {arch_win} " if arch_win else "")
            + f"or where {work / ORIGINALS} names one{reasons}"
            + ": not converted, not checked for duplicates: "
            + ", ".join(shown[:3]) + (", ..." if len(shown) > 3 else ""))
    unsure_of = {p: w for p, w in ((p, unsure(p)) for p in videos) if w}
    if unsure_of:
        videos = [p for p in videos if p not in unsure_of]
        shown = sorted(p.relative_to(root).as_posix() for p in unsure_of)
        n, first = len(unsure_of), min(unsure_of, key=lambda p: p.relative_to(root).as_posix())
        others = len(set(map(str, unsure_of.values()))) - 1  # one folder, the first found, for each file
        say(f"  {n} video file{'s' if n != 1 else ''} left out: cannot tell whether "
            + ("its folder is" if n == 1 else "their folders are") + f" {unsure_of[first]}"
            + (f" or {others} other folder{'s' if others != 1 else ''} (one named for each file)" if others else "")
            + ", where originals are "
            "kept: a folder number cannot be read, or is read by one path and not by the other, or by neither; not "
            "converted, not deleted (give the folders by one kind of path, drive or share): " + ", ".join(shown[:3])
            + (", ..." if len(shown) > 3 else ""))
    if children and (kept_out or unsure_of):
        show_exclusions(root, originals, nested, paired, missing, kept_out, unsure_of, report_only)
    # --collect-vr gathers nothing in a run that leaves any file out for safety (PR #55 reviews 2 and 3): a file left
    # out changes which copy --delete-dups keeps and which files a group still has, so the target folder of any group
    # can differ from a run without the protection, and other files move. Which group it belongs to is not asked.
    # A dry run shows the same: the files a run that changes files would leave out
    # --delete-dups deletes nothing in such a run either (#56, PR #60 reviews 1 and 2): a file left out takes away the
    # groups it was in, and with them the copy each kept, so another group can delete a file a run without the
    # protection keeps (a second output of the same original, an output that is another conversion's original). A dry
    # run shows the same; --find-dups says what such a run would do
    held_n = len(kept_out) + len(unsure_of) + (sum(1 for p in videos if unsure(p, preview=True))
                                               if (args.collect_vr or args.delete_dups or args.find_dups) and not checked
                                               else 0)
    held_says = f"{held_n} file{'s' if held_n != 1 else ''} left out for safety"
    collect_skip = args.collect_vr and held_n > 0
    if collect_skip:
        say(f"  collect: skipped this run ({held_says}; run again after they are resolved): --collect-vr gathers no "
            "VR group")
    dups_skip = args.delete_dups and held_n > 0
    if dups_skip:
        say(f"  delete-dups: skipped this run ({held_says}; run again after they are resolved): --delete-dups deletes "
            "no copy")
    elif args.find_dups and held_n:
        say(f"  delete-dups: a run with --delete-dups would delete no copy ({held_says}; run again after they are "
            "resolved)")
    # each file's size as it is now. One that cannot be read (gone since it was listed, no access) stays in the queue,
    # where it fails: it does not end the run (#58, #75), and is not converted in it, as it may be one a run leaves out
    # Kept by the path as text, which on Windows tells apart names that pathlib takes for one (same_entries)
    stats, unread = {}, {}
    for p in videos:
        try:
            stats[str(p)] = p.stat()
        except OSError as e:
            stats[str(p)], unread[str(p)] = None, e.with_traceback(None)
    size_of = lambda p: stats[str(p)].st_size if stats[str(p)] else 0
    videos.sort(key=size_of, reverse=True)  # biggest savings first
    files = [p for p in videos if not stats[str(p)] or size_of(p) > MIN_BYTES]
    # a file with more than one path (same_entries) is one file: converted once, and a result under any path is its result
    same = same_entries({str(p): stats[str(p)] for p in videos})
    one = lambda p: same.get(str(p), str(p))
    paths = collections.defaultdict(list)
    for p in videos:
        paths[one(p)].append(p)
    results = lambda p: {state.get(q.relative_to(root).as_posix()) for q in paths[one(p)]}

    def no_size(p):
        """Why p, whose size could not be read when the folder was listed, is not converted in this run, or None."""
        e = unread.get(str(p))
        return e and (GONE if isinstance(e, FileNotFoundError) else
                      f"cannot read it (its size could not be read when the folder was listed: {e.strerror or e})")
    # the small ones left out, said in the summary and the result line; not counted: a file state.tsv records as
    # handled, and the output of a conversion it records as done (a small source makes a small output)
    outputs = {Path(rel).with_suffix(".mkv").as_posix() for rel, s in state.items() if s == "done"}
    earlier_errors = source_error_rows(state_path)  # their output may have another name (kept_output_path)
    outputs |= {out for _, _, out in earlier_errors.values()}
    small = sum(1 for p, ps in paths.items() if stats[p] and stats[p].st_size <= MIN_BYTES
                and not results(p) & FINAL_STATES and not outputs.intersection(q.relative_to(root).as_posix() for q in ps))
    if args.find_dups or args.delete_dups:
        archive = win_path(args.archive_dir) if args.archive_dir else None
        # a report-only search (--find-dups, or --dry-run with --delete-dups) rewrites the report
        why = deleted_dups_in_use(root, work) if report_only else None
        if why:
            sys.exit(f"{why} Deleted copies stay recorded in {state_path} (dup_deleted) and {work / 'av1batch.log'}.")
        deleting = args.delete_dups and not report_only
        dups_unread = dict(unread)  # the files the search could not read: it adds its own
        try:
            if deleting and dups_unread:  # before anything is read for it: nothing is deleted, whatever the rest is
                p, e = next(iter(dups_unread.items()))
                raise DeleteStopped(f"cannot read {p} ({e.strerror or e})"
                                    + (f" and {len(dups_unread) - 1} more" if len(dups_unread) > 1 else ""), 0)
            # a run that skips deleting still writes the report, its copies marked as kept for the skip
            gone = find_dups(root, [p for p in files if str(p) not in dups_unread], state_path, backup,
                             archive, work, deleting and not dups_skip, lambda p: kept(p) or bool(unsure(p)),
                             f"delete-dups skipped: {held_says}" if dups_skip and not report_only else "report only",
                             dups_unread, same)
            if deleting and dups_unread:  # (with dups_skip)
                raise DeleteStopped(f"cannot read {next(iter(dups_unread))}", 0)
        except (DeleteStopped, OSError, UnicodeDecodeError) as e:
            if report_only and not isinstance(e, DeleteStopped):
                raise
            if report_only:
                say(f"  note: {e}")
            gone = []
            if deleting:
                n = getattr(e, "deleted", 0)
                for line in (f"\nStopping: --delete-dups met an error: {e}. {n or 'No'} "
                             f"cop{'y was' if n == 1 else 'ies were'} deleted before it, no more are deleted, and nothing "
                             "is converted or gathered. Once the cause is gone, run again.",
                             f"Result: 0 converted, 0 skipped, 0 failed (delete-dups stopped at an error, {n} deleted); "
                             f"exit code {FAILED_EXIT} (see the Stopping line above)"):
                    try:
                        say(line)
                    except OSError:  # shown, but the log cannot be written either
                        pass
                sys.exit(FAILED_EXIT)
        if dups_unread:
            n = len(dups_unread)
            say(f"  duplicates: {n} file{'s' if n != 1 else ''} left out, could not be read; a run with --delete-dups "
                "would stop there and delete no copy: "
                + ", ".join(f"{p} ({getattr(e, 'strerror', None) or e})" for p, e in list(dups_unread.items())[:3])
                + (", ..." if n > 3 else ""))
        if args.find_dups:
            if dups_unread:
                sys.exit(FAILED_EXIT)
            return
        gone = {one(p) for p in gone}  # a deleted file is gone by each path to it
        files = [p for p in files if one(p) not in gone]

    todo = []
    earlier_fail = 0  # left out below; counted in the result line, not in the exit code
    earlier_unread = 0  # those of skip_noprobe (RETRY_STATES)
    for p in files:
        if str(p) in same:
            continue
        final = results(p) & (FINAL_STATES - RETRY_STATES) or not args.retry_failed and results(p) & RETRY_STATES
        if final:
            earlier_fail += final == {"fail"}
            earlier_unread += final == {"skip_noprobe"}
        else:
            todo.append(p)
    todo = vr_groups_first(todo, root, state)
    total_gb = sum(map(size_of, todo)) / 1e9
    twice = [(q, p) for p in todo for q in paths[str(p)][1:]]
    if args.dry_run and args.limit:
        todo = todo[:args.limit]
    archive = win_path(args.archive_dir) if args.archive_dir else None
    say(f"{len(todo)} files to process ({total_gb:.0f} GB), encoder={args.encoder}, "
          f"originals -> {'DELETE' if args.delete_original else backup}"
          + (f" -> {archive}" if archive else ""))
    if small:
        say(f"  {small} video file{'s' if small != 1 else ''} of {MIN_BYTES:,} bytes or less left out: "
            "not converted or listed (--try FILE converts one)")
    if not_taken:
        n = sum(not_taken.values())
        say(f"  {n} video file{'s' if n != 1 else ''} of types that are not converted: {types_note(not_taken)} "
            "(--try FILE converts one)")
    if earlier_unread:
        say(f"  {earlier_unread} file{'s' if earlier_unread != 1 else ''} whose video could not be read in an earlier "
            "run (skip_noprobe) left out: add --retry-failed to try again")
    if twice:
        n = len(twice)
        say(f"  {n} more path{'s' if n != 1 else ''} to the same file{'s' if n != 1 else ''} (a junction or mount in the "
            "folder); each file is converted once: "
            + ", ".join(f"{q.relative_to(root).as_posix()} is {p.relative_to(root).as_posix()}" for q, p in twice[:3])
            + (", ..." if n > 3 else ""))
    if todo:
        say(f"  {METADATA_SCOPE}")
    if earlier_errors:  # said again on every run, so the note is not lost with an earlier run's output
        say(f"  {len(earlier_errors)} file{'s' if len(earlier_errors) != 1 else ''} converted in earlier runs from a "
            "source with errors reading it; play each output before deleting its original:")
        for rel, (n_err, where, out) in earlier_errors.items():  # where the files were left, as found now
            found = lambda r: (root / r).is_file()
            say(f"    {out}{'' if found(out) else ' (not found at this recorded path)'}: "
                + ("errors reading the source not checked" if n_err is None
                   else f"{n_err} error line{'s' if n_err != 1 else ''}") + "; original "
                + ((f"kept at {rel}" if found(rel) else f"not found at its recorded path {rel}") if where == "source"
                   else f"{rel} kept as a backup (see {ORIGINALS})"))
    if args.dry_run:
        if todo:
            say("  The number and size above include files that a run skips once it has read them: AV1"
                + (f", and codec {', '.join(sorted(skip_codecs))} (--skip-codec)" if skip_codecs else ""))
        say(f"  encoder choice: {encoder_why}" + "".join(f"; {n}" for n in encoder_notes))
        if not args.delete_original or not args.delete_vr_original:
            rv, bv = volume_of(root), volume_of(backup)
            if rv and bv and rv[0] == bv[0] and not archive:
                say(f"  note: {backup} is on the same drive as {root}. Kept originals stay there, so free space"
                    " drops by each output's size until you delete or move them.")
        spread = collections.defaultdict(set)
        for p in files:
            k = vr_group(p, root)
            if isinstance(k, tuple) and k[0] == "name":
                spread[k].add(p.parent)
        if any(len(d) > 1 for d in spread.values()):
            say("  VR files of one name in several folders stay where they are"
                + (" (--collect-vr: not gathered in this run, see 'collect: skipped' above)" if collect_skip
                   else " (--collect-vr: gathered into one folder)" if args.collect_vr
                   else " (add --collect-vr to gather them)"))
        skipped = collections.defaultdict(list)  # codec -> the sizes of the files a run skips for it
        for p in todo:
            say(f"  {size_of(p) / 1e9:7.2f} GB  {p.relative_to(root)}")
            if no_size(p):
                say(f"    not converted: {no_size(p)}; a run records it as failed")
                continue
            info = probe(p)
            vs = main_video(info) if info else None
            if not vs:
                say("    cannot check information changes: " + (NO_VIDEO if sound_only(info) else unread_reason(p)))
                continue
            if vs.get("codec_name") == "av1" or vs.get("codec_name") in skip_codecs:
                skipped[vs["codec_name"]].append(size_of(p))
            if vs.get("codec_name") == "av1":
                continue
            hdr = source_hdr(p, info, vs, skip_codecs)
            if hdr and not args.allow_hdr_loss:
                say(f"    {hdr_skip(hdr, vs, skip_codecs)}")
            elif vs.get("codec_name") not in skip_codecs and len(video_streams(info)) == 1:
                if unknown_audio_skip(info):
                    say(f"    {unknown_audio_skip(info)}")
                    continue
                show_changes(p.relative_to(root), source_changes(info, vs, hdr) + expected_changes(info, vs))
        for codec, sizes in sorted(skipped.items()):
            say(f"  {len(sizes)} of the {len(todo)} files above ({sum(sizes) / 1e9:.2f} GB) would be skipped: "
                + ("already AV1" if codec == "av1" else f"codec {codec} (--skip-codec)"))
        return

    # free space before anything moves, the archive step included: every folder a source sits in (one may be
    # a junction to another drive) and every backup path, each sampled once per volume
    # (a folder inside the archive may also be mounted from another drive)
    arch_dirs = [(None, local_path(archive + "\\" + p.relative_to(root).as_posix().replace("/", "\\")).parent)
                 for p in todo] if archive and drive_visible(local_path(archive)) else []
    space = Space([(str(root), root), (str(backup), backup)]
                  + [(None, d) for d in sorted({p.parent for p in todo})]
                  + [(None, d) for d in sorted({(backup / p.relative_to(root)).parent for p in todo})]
                  + sorted(set(arch_dirs)), archive)

    def archived(path, word, dst, size, mtime_ns):  # the archive step's outcome, from its thread
        kept = word in ("RENAMED", "RESTORED")  # still in the backup folder, under the name dst
        rel = originals.moved(path, "backup" if kept else "archive", dst, size, mtime_ns)
        if rel and not kept:
            space.archived_one(rel, word, dst)
    archiver = Archiver(backup, archive, archived, originals.lock)
    archiver.protected = protected
    archiver.start()  # backups left from earlier runs

    # VR groups over several folders are gathered into one once their last file has been handled
    name_dirs = collections.defaultdict(set)
    for p in files:
        k = vr_group(p, root)
        if isinstance(k, tuple) and k[0] == "name":
            name_dirs[k].add(p.parent)
    left = collections.Counter(vr_group(p, root) for p in todo)

    def stays(p):  # why p must not move, as this run leaves it out (#52), or None
        if kept(p):
            return "an original kept there (where originals are kept, or where " + ORIGINALS + " names one)"
        # a move would take an original away from the path a record names, where a later run that deletes looks for
        # it (PR #55 review 1)
        w = unsure(p)
        return w and f"cannot tell whether its folder is {w}, where originals are kept"

    stopped = None  # why the run stops before its next file (#57 review 2), or None
    ungathered = 0  # VR groups left where they were, in whole or in part, for an error

    def collect(k):
        nonlocal stopped, ungathered
        p = next((p for p in files if str(p) in unread and vr_group(p, root) == k), None)
        if p and len(name_dirs[k]) > 1:  # which folder the group goes to depends on it
            say(f"    collect: {k[1][0].upper()}-{k[1][1]:03d} not gathered: the size of {p.relative_to(root)} could not be "
                "read when the folder was listed")
            ungathered += 1
            return
        try:
            if not stopped and not collect_group(root, k, name_dirs[k], state, state_path, kept_here, stays):
                ungathered += 1
        except StateLost as e:
            say(f"    WARNING: {e}")
            stopped = str(e)

    def settle(p):
        k = vr_group(p, root)
        left[k] -= 1
        if left[k] == 0 and k in name_dirs:
            collect(k)

    # originals kept at their own path for errors reading the source (earlier runs and this one): not collected
    kept_here = {r: out for r, (_, where, out) in earlier_errors.items() if where == "source"}
    if not args.collect_vr or collect_skip:  # opt-in: by default no file is moved to another folder
        name_dirs.clear()
    for k, dirs in name_dirs.items():  # groups finished in earlier runs
        if left[k] == 0 and len(dirs) > 1:
            collect(k)

    counts = collections.Counter()  # this run's files: done, skip, fail

    def outcome(rel, status, *a):
        nonlocal stopped
        try:
            append_state(state_path, rel, status, *a)
        except StateLost as e:  # the files are as they are; the run does not go on with results it cannot keep
            say(f"    WARNING: {e}")
            stopped = stopped or str(e)
        counts["done" if status == "done" else "fail" if status == "fail" else "skip"] += 1

    def to_backup(src, rel, tmp, final, size):
        """Move the original src to the backup folder, its output tmp to final, and record the original's move in
        originals.tsv, in that order. Returns (None, 'backup', unsynced) when all are done, unsynced being why the
        folder of final could not be written to the disk after the output took its name (an I/O error: the files are
        in place, but a power cut before the system writes them could undo that), or None; else (why, where the
        original is, as settle_move says, None). The move is written down first (moving_write), and any failure or interrupt from the move
        on is settled by where the files are (settle_move): an original moved is recorded, or moved back (#57)."""
        dst = backup / rel
        if os.path.lexists(dst):  # checked again by the move itself
            return BACKUP_TAKEN, "src", None
        if os.path.lexists(work / MOVING):  # one written down before is not settled: it is not written over
            return f"an earlier move into the backup folder is not settled yet ({work / MOVING})", "src", None
        m = {"rel": rel, "src": str(src), "dst": str(dst), "state": file_state(src), "final": str(final),
             "root": str(root), "key": key, "out_md5": out_hash}
        try:
            if not m["state"]:
                raise OSError(f"cannot read {src}")
            moving_write(work, m)
        except OSError as e:
            return f"cannot write down the move in {work / MOVING} ({e})", "src", None
        output_at_final = False
        unsynced = None
        # originals.lock is held until the row is written: an archive pass already running cannot pick the file up
        # (and record its move) before the record of the move into the backup is written
        with originals.lock:
            moving = True  # only this call's copy can be discarded, never one found on restart
            checking_failed_copy = False
            try:
                why = None
                moved = None  # False: the move said it moved nothing
                try:
                    if not move_to_backup(src, dst, (work, m)):
                        why, moved = BACKUP_TAKEN, False
                    moving = False
                except FolderNotSynced as e:  # keep both names and the record on a directory I/O error
                    originals.keep(str(dst))
                    checking_failed_copy = "sha256" in m
                    checking_copy(m)
                    return f"backup move failed: {e}. " + move_stop(m, "unsure", originals.path), "unsure", None
                except OSError as e:
                    why = f"backup move failed: {e}"
                if why is None:
                    try:
                        second_name = rename_no_replace(tmp, final)  # never over a file that took the name meanwhile
                        output_at_final = True
                        if second_name:
                            say(f"    note: {tmp} could not be removed ({second_name}); it is a second name of "
                                f"{final.name}, delete it")
                    except OSError as e:  # the original goes back
                        why = f"output rename failed: {e}"
                if why is None:
                    try:
                        sync_folder(final.parent)  # an error here is an I/O error: one of no support is passed over
                    except OSError as e:  # both files are in place: the move is recorded, and the error told
                        unsynced = f"cannot write {final.parent}'s names to the disk ({e})"
                if why is None:
                    kept = file_state(dst)  # the archive pass cannot have taken it yet
                    try:  # unreadable: no later step can match it, the record stays as written
                        originals.record(rel, "backup", dst, size, kept[3] if kept else "")
                        moving_clear(work)
                        return None, "backup", unsynced
                    except OSError as e:
                        why = f"cannot write {originals.path} ({e})"
                checking_failed_copy = moving and "sha256" in m
                where = settle_move(originals, work, m, prefer_back=not output_at_final,
                                    out=(tmp, final) if output_at_final else None, moved=moved, live_copy=moving)
                if where == "backup" and output_at_final and final.exists():  # its row was written after all
                    return None, "backup", unsynced
                if where not in ("src", "backup"):
                    why += ". " + move_stop(m, where, originals.path)
                return why, where, None
            except BaseException:  # an interrupt: settled as it is, then it goes on
                if not checking_failed_copy:  # an interrupt during verification leaves the record for a re-run
                    settle_move(originals, work, m, prefer_back=not output_at_final,
                                out=(tmp, final) if output_at_final else None, live_copy=moving)
                raise

    converted = 0
    changes_by_file = {}
    multi_video = 0  # this run's files left as they are for more than one video track
    unknown_audio = 0  # this run's files left as they are for an audio codec ffmpeg does not know
    late_audio = 0  # this run's files that failed for audio that appears partway (late_audio_check)
    late_guess = 0  # those for data that only looks like audio
    late_unchecked = 0  # and those for which that could not be told
    sound_changed = 0  # this run's files that failed for sound whose settings change partway (sound_change)
    sound_unchecked = 0  # and those for which that could not be told
    source_errors_done = 0  # this run's files converted from a source that gave errors while it was read
    unchecked_done = 0  # this run's files converted whose encode could not be checked for such errors
    not_on_disk = 0  # this run's files converted whose folder's names could not be written to the disk (I/O error)
    prev = None
    short = None  # why the run stopped for want of free space, or None
    cut_stop = lambda: (f"{originals.cut}. The line is left as it is: it is not read as a row, and every path in it "
                        "is left out of the input of later runs")
    for i, src in enumerate(todo, 1):
        if prev is not None:  # the file before has been handled, whatever its outcome
            settle(prev)
            prev = None
        if originals.cut and not stopped:  # rule 2: a row written in part stops the run
            stopped = cut_stop()
        if stopped:
            say(f"\nStopping: {stopped}.")
            break
        if args.limit and converted >= args.limit:
            break
        if (work / "STOP").exists():
            (work / "STOP").unlink()
            say(f"\nStopping: {work / 'STOP'} found.")
            break
        prev = src
        rel = src.relative_to(root).as_posix()  # "/" on every OS: state.tsv keys
        size, why = 0, no_size(src)
        if not why:
            try:
                size = src.stat().st_size
            except OSError as e:  # only this file fails, the run goes on (#58, #75)
                size = size_of(src)
                why = GONE if isinstance(e, FileNotFoundError) else f"cannot read it ({e.strerror or e})"
        say(f"[{i}/{len(todo)}] {rel} ({size / 1e9:.2f} GB)")
        if not why and size <= MIN_BYTES:  # no row, as for the small files left out when the folder was listed
            say(f"    skip: {MIN_BYTES:,} bytes or less now")
            counts["skip"] += 1
            continue
        info = None if why else probe(src)
        vs = main_video(info) if info else None
        if not vs and sound_only(info):
            say(f"    skip: {NO_VIDEO}")
            outcome(rel, "skip_noprobe", size, 0, 0, NO_VIDEO)
            continue
        if not vs:  # it may be locked or half downloaded now: a failure, which --retry-failed tries again (#75)
            why = why or unread_reason(src)
            say(f"    FAIL: {why}; to try it again, add --retry-failed")
            outcome(rel, "fail", size, 0, 0, why)
            continue
        if vs.get("codec_name") == "av1":
            say("    skip: already AV1")
            outcome(rel, "skip_av1", size)
            continue
        hdr = source_hdr(src, info, vs, skip_codecs)
        if hdr and not args.allow_hdr_loss:  # no state row: a later run can opt in
            reason = hdr_skip(hdr, vs, skip_codecs)
            changes_by_file[rel] = [reason]
            say(f"    {reason}")
            counts["skip"] += 1
            continue
        if vs.get("codec_name") in skip_codecs:
            say(f"    skip: codec {vs.get('codec_name')} excluded by --skip-codec")
            counts["skip"] += 1
            continue
        if len(video_streams(info)) > 1:  # no row: every run says it again, and it is converted once that is supported
            say(f"    skip: {multi_video_note(len(video_streams(info)))}")
            counts["skip"] += 1
            multi_video += 1
            continue
        reason = unknown_audio_skip(info)
        if reason:  # no row: a later ffmpeg may know the codec
            changes_by_file[rel] = [reason]
            say(f"    {reason}")
            counts["skip"] += 1
            unknown_audio += 1
            continue
        changes = source_changes(info, vs, hdr)
        preview = changes + expected_changes(info, vs)
        if preview:
            changes_by_file[rel] = preview
            show_changes(rel, preview)
        final = src.with_suffix(".mkv")
        if final != src and final.exists():
            say(f"    skip: {final.name} already exists")
            outcome(rel, "skip_conflict", size)
            continue
        vr = is_vr(rel, vs)
        delete = args.delete_original and (args.delete_vr_original or not vr)
        if vr:
            say(f"    VR by {vr}" + ("; its original is kept despite --delete-original"
                                       if args.delete_original and not delete else ""))
        if not delete and os.path.lexists(backup / rel):  # checked again at the move; this saves the encode
            say(f"    FAIL: {BACKUP_TAKEN} ({backup / rel}); move or rename it, then re-run with --retry-failed")
            outcome(rel, "fail", size, 0, 0, BACKUP_TAKEN)
            continue
        try:
            short = no_space(args, src, None if delete else backup / rel, size, archiver.wait)
        except OSError as e:
            why = f"cannot read the free space of its drive ({e.strerror or e})" if file_state(src) else GONE
            say(f"    FAIL: {why}")
            outcome(rel, "fail", size, 0, 0, why)
            continue
        if short:
            say(f"\nStopping: {short}. "
                "Free some space (once you have checked their outputs, delete originals you no longer need from "
                f"{backup}), or keep the originals on another drive (--backup-dir; on Windows or WSL also "
                "--archive-dir), then re-run.")
            break

        if not args.no_estimate:
            est = estimate_ratio(args, src, info, vs, duration(info, vs))
            if est is not None and est > args.max_ratio + 0.05:
                say(f"    keep original: sample estimate {est:.0%} of original")
                outcome(rel, "skip_ratio", size, 0, 0, f"estimate {est:.3f}")
                continue
            if est is not None:
                say(f"    sample estimate {est:.0%}")

        # as late audio, a failure: read again only with --retry-failed. Before the encode, which would be for nothing
        problem, seen = sound_change(src, info)
        if problem:
            say(f"    FAIL: {problem}")
            changes_by_file[rel] = [f"not converted: {problem}"]
            sound_changed += problem.startswith(SOUND_CHANGE)
            sound_unchecked += problem.startswith(SOUND_UNCHECKED)
            outcome(rel, "fail", size, 0, 0, problem)
            continue

        tmp = tmp_path(src, key, run_tag)
        # an original this run deletes or replaces: decoded on the CPU, whose decoder reports damage that the GPU
        # decoder passes over without a line (#34); such lines keep the original (source_errors)
        enc_args = args
        if delete and "-hwaccel" in build_cmd(args, src, tmp, info, vs):
            enc_args = argparse.Namespace(**{**vars(args), "no_hwdec": True})
            say("    CPU decode (--delete-original): the GPU decoder passes over some damage")
        if args.encoder == "nvenc":
            say(f"    {vs.get('codec_name')} {vs.get('width')}x{vs.get('height')}, preset {nv_preset(args, vs)}")
        else:
            say(f"    {vs.get('codec_name')} {vs.get('width')}x{vs.get('height')}, svt preset {args.preset}")

        log = log_file(work / "logs", rel)
        t0 = time.time()
        covers = extract_covers(src, info, work)
        file_args, used_log = args, log  # the encoder settings and the log of the last attempt
        try:
            rc = run_ffmpeg(build_cmd(enc_args, src, tmp, info, vs, covers=covers), log)
            used_hwdec = "-hwaccel" in build_cmd(enc_args, src, tmp, info, vs)
            if rc != 0 and used_hwdec:
                say(f"    ffmpeg rc={rc} with GPU decode, retrying with CPU decode")
                cpu_args = argparse.Namespace(**{**vars(args), "no_hwdec": True})
                used_log = log_file(work / "logs", rel, ".cpu.log")
                rc = run_ffmpeg(build_cmd(cpu_args, src, tmp, info, vs, covers=covers), used_log)
            if rc != 0 and fallback:
                # "svt preset N" as the line above has it for a file started with SVT: the progress pane reads it
                say(f"    ffmpeg rc={rc} with av1_nvenc (see {used_log.name}); "
                    f"retrying with libsvtav1 (CPU, {STRICT_NOTE}), svt preset {args.preset}")
                file_args = argparse.Namespace(**{**vars(args), "encoder": fallback})
                used_log = log_file(work / "logs", rel, ".svt.log")
                rc = run_ffmpeg(build_cmd(file_args, src, tmp, info, vs, covers=covers, strict=True), used_log)
        except KeyboardInterrupt:
            discard(tmp)
            say("\nInterrupted. Partial output removed; re-run to resume.")
            sys.exit(130)
        secs = time.time() - t0
        for path, _, _ in covers:
            path.unlink(missing_ok=True)

        if rc != 0 or not tmp.exists():
            discard(tmp)
            say(f"    FAIL (ffmpeg rc={rc}), see {used_log}")
            if no_svt and rc != 0:
                say(f"    {NO_SVT_HINT}, then re-run with --retry-failed --encoder svt")
            outcome(rel, "fail", size, 0, secs, f"rc={rc} {tail(used_log)}")
            continue

        # the output as ffmpeg left it: what is checked below has to be this file, as it is now, until it takes the
        # original's place (#57)
        written = file_state(tmp)
        out_size = written[2] if written else 0
        try:
            compared = []
            problem = check_output(file_args, info, vs, tmp, used_log, delete, compared, src, seen)
            if compared:
                changes_by_file[rel] = changes + compared
                show_changes(rel, compared)
        except KeyboardInterrupt:  # during the output check (test decode, frame count)
            discard(tmp)
            say("\nInterrupted. Partial output removed; re-run to resume.")
            sys.exit(130)
        d_src = duration(info, vs)
        if problem:
            discard(tmp)
            say(f"    FAIL verify: {problem}")
            if problem.startswith((LATE_AUDIO, LATE_GUESS, LATE_UNCHECKED, SOUND_CHANGE, SOUND_UNCHECKED)):
                changes_by_file[rel] = [f"not converted: {problem}"]
                late_audio += problem.startswith(LATE_AUDIO)
                late_guess += problem.startswith(LATE_GUESS)
                late_unchecked += problem.startswith(LATE_UNCHECKED)
                sound_changed += problem.startswith(SOUND_CHANGE)
                sound_unchecked += problem.startswith(SOUND_UNCHECKED)
            outcome(rel, "fail", size, out_size, secs, problem)
            continue

        ratio = out_size / size
        if ratio > args.max_ratio:
            discard(tmp)
            say(f"    keep original: output would be {ratio:.0%} of original")
            outcome(rel, "skip_ratio", size, out_size, secs)
            continue

        # errors reading the source: the output may lack part of it, so its original is neither deleted nor replaced
        # (or the encode could not be checked for them): it stays at its own path despite --delete-original
        n_err, first_err, checked = source_errors(used_log)
        err_log, check_rc, check_secs = used_log, None, None
        if delete and not n_err and checked:
            # an original to delete or replace, from an encode with no error reading the source: decoded once more
            # with -err_detect explode (#37). Its error lines, or a check that did not end with exit code 0 and all of
            # ffmpeg's messages read, keep the original as the encode's own errors do
            err_log = log_file(work / "logs", rel, ".check.log")
            say("    strict check (--delete-original): decoding the video once more on the CPU (-err_detect explode)")
            t1 = time.time()
            try:
                check_rc = run_ffmpeg(strict_check_cmd(src, vs), err_log)
            except KeyboardInterrupt:
                discard(tmp)
                say("\nInterrupted. Partial output removed; re-run to resume.")
                sys.exit(130)
            # its time apart from the encode's: secs, and the speed from it, stay the encode's own
            check_secs = time.time() - t1
            n_err, first_err, checked = source_errors(err_log)
            say(f"    strict check: {check_secs:.1f} s, exit code {check_rc}, {n_err} error line"
                f"{'s' if n_err != 1 else ''}{'' if checked else ' (messages not all read)'}")
            if checked and check_rc != 0 and not n_err:
                checked = False  # failed without an error line: not known to be sound
            else:
                check_rc = None  # the note tells only that case apart from messages not all read
            # the strict check decodes the whole video stream: its frame count checks an output whose source header
            # gives none (MKV, TS), and its picture sizes a change the encode did not show
            problem = report_problem(err_log, vs["index"])
            if problem and problem.startswith(NO_SIZE_CHECK) and (n_err or not checked):
                problem = None  # its original is kept anyway (flagged below); the encode's own report was checked
            if not problem and not n_err and checked and not str(vs.get("nb_frames", "")).isdigit():
                check_frames = FRAMES.get(str(err_log))  # from its final statistics line only
                ovs = main_video(probe(tmp) or {})
                if not check_frames:
                    problem = ("the strict check gave no final frame count, so the output's frames cannot be counted "
                               "against the source's")
                elif not ovs:
                    problem = "output has no AV1 video"
                else:
                    problem = frames_problem(check_frames, tmp, ovs["index"], "strict check")
            if problem:
                discard(tmp)
                say(f"    FAIL verify: {problem}")
                outcome(rel, "fail", size, out_size, secs, problem)
                continue
        if not file_state(src):
            discard(tmp)
            say(f"    FAIL: {GONE}")
            outcome(rel, "fail", size, out_size, secs, GONE)
            continue
        # the output's bytes, so --delete-dups can later tell it from another file of its name and size; read while
        # the output is still the file written and checked (#57: another run could empty it during the strict check).
        # Read last here: from now on only the commit below (a rename) comes before it takes the original's place.
        # Written to the disk itself before the last look at it: on the disk before it takes the original's place, or
        # the original is deleted or moved, and the wait for the disk is not between that look and the commit
        checked_state = None
        unsynced = None
        if written and written[2] and file_state(tmp) == written:
            try:
                out_hash = md5_file(tmp)
                if file_state(tmp) == written:
                    st = src.stat()
                    os.utime(tmp, (st.st_atime, st.st_mtime))
                    try:
                        sync_file(tmp)
                    except OSError as e:
                        unsynced = str(e)  # not e: its traceback would hold this frame (and the run's lock) alive
                    else:
                        checked_state = file_state(tmp)  # with the source's times, as it takes the original's place
            except OSError:
                pass
        if unsynced:
            discard(tmp)
            say(f"    FAIL: cannot write the output to the disk ({unsynced}); original kept")
            outcome(rel, "fail", size, out_size, secs, f"output not synced to disk: {unsynced}")
            continue
        if not checked_state or checked_state[:3] != written[:3]:
            discard(tmp)
            say(f"    FAIL: {CHANGED}")
            outcome(rel, "fail", size, out_size, secs, CHANGED)
            continue
        flagged = n_err > 0 or not checked
        why_kept = "errors reading the source" + ("" if n_err else " could not be checked")
        keep = delete and flagged
        reserved = False  # final is an empty file made for the output (kept_output_path)
        if keep and final == src:  # an MKV source: the output must not take its name
            final, reserved = kept_output_path(src), True
            if final is None:  # the temp output is a leftover that the next run removes
                say(f"    FAIL: no free output name beside {src} (its original is kept: {why_kept})")
                outcome(rel, "fail", size, out_size, secs, f"no free output name; {why_kept}")
                continue
        if delete:
            # commit the output first, so a crash here never loses both files. Only an MKV source's own name, or the
            # empty file reserved for it above, is written over: a file that took the name meanwhile is kept
            try:
                if final == src or reserved:
                    os.replace(tmp, final)
                else:
                    second_name = rename_no_replace(tmp, final)
                    if second_name:
                        say(f"    note: {tmp} could not be removed ({second_name}); it is a second name of {final.name}, "
                            "delete it")
            except OSError as e:
                discard(tmp)
                why = (f"{final.name} appeared while converting; it and the original are kept"
                       if isinstance(e, FileExistsError) else f"output rename failed: {e}; original kept")
                if reserved:  # not removed: whether it is still the empty file made for the output is not known
                    why += f"; {final} was made for the output and is left, delete it if it is empty"
                say(f"    FAIL: {why}")
                outcome(rel, "fail", size, out_size, secs, why)
                continue
            try:
                sync_folder(final.parent)
            except OSError as e:
                if final != src and not keep:  # the original is still at its path: it is not deleted now
                    why = (f"cannot write the folder's names to the disk ({e}); the output {final.name} and the "
                           "original are both kept")
                    say(f"    FAIL: {why}")
                    outcome(rel, "fail", size, out_size, secs, why)
                    continue
                say(f"    note: cannot write the folder's names to the disk ({e}); {final.name} has its new content, "
                    "but a power cut before the system writes it could undo that")
            if final != src and not keep:
                if file_state(final) != checked_state:  # replaced in the instant before: the original is kept
                    say(f"    FAIL: {CHANGED}; {final} is not the output checked")
                    outcome(rel, "fail", size, out_size, secs, CHANGED)
                    continue
                try:
                    src.unlink()
                except FileNotFoundError:  # gone already (a run on a folder above or below this one)
                    pass
                except PermissionError:
                    os.chmod(src, 0o666)  # Windows refuses to delete a read-only file
                    src.unlink()
        else:
            why, where, unsynced = to_backup(src, rel, tmp, final, size)
            if unsynced:  # converted and moved, but not known to be on the disk: told, and in the exit code
                say(f"    WARNING: {unsynced}. The output {final.name} and the original in {backup / rel} are both "
                    "in place, but a power cut before the system writes them could undo the move; check the disk")
                not_on_disk += 1
            if why:
                discard(tmp)
                if where == "src":
                    say(f"    FAIL: {why} ({backup / rel}); original left in place")
                    outcome(rel, "fail", size, out_size, secs, why)
                elif where == "backup":
                    say(f"    FAIL: {why}. Original kept at {backup / rel}, recorded in {originals.path}. "
                        f"Do not delete it. To retry, restore it to {src} only if empty, then use --retry-failed")
                    outcome(rel, "fail", size, out_size, secs, f"{why}; original at {backup / rel}")
                else:  # 'unsure', 'unrecorded' or 'missing': left as it is, and the run stops (rule 1)
                    say(f"    FAIL: {why}. {work / MOVING} keeps the move for the next run")
                    outcome(rel, "fail", size, out_size, secs, f"{why}; move not settled ({where})")
                    stopped = f"the move of the original of {rel} is not settled ({where}; see the FAIL line above)"
                continue
        say(f"    output: {final}")
        if keep:
            say(f"    original: kept at {src} (not deleted despite --delete-original: {why_kept})")
            kept_here[rel] = final.relative_to(root).as_posix()
        else:
            say(f"    original: {'deleted' if delete else backup / rel}" + (" (VR, kept)" if vr and not delete else ""))
        space.converted(rel, final, size, out_size, None if delete else backup / rel, in_place=keep)
        try:
            if keep:
                originals.record(rel, "source", src, size)
            elif delete:
                originals.record(rel, "deleted", "", size)
        except LedgerCut:  # (originals.cut) the run stops before its next file
            pass
        else:  # recorded by to_backup
            archiver.start()  # moves this backup on while the next file encodes
        converted += 1
        speed = (d_src or 0) / secs if secs else 0
        # video size only: a kept original still takes its space (see the space report at the end)
        say(f"    done: {size / 1e9:.2f} -> {out_size / 1e9:.2f} GB ({ratio:.0%}), "
              f"{secs / 60:.1f} min ({speed:.2f}x realtime), video size -{(space.src - space.out) / 1e9:.1f} GB so far")
        if file_args.encoder == "svt" and chroma_note(vs):  # only now: a skip or a failure keeps the original as it was
            say(f"    {chroma_note(vs)}")
        # check_secs before source_errors: SOURCE_ERRORS_ROW wants output= last
        note = f"out_md5={out_hash}" + (f" check_secs={check_secs:.1f}" if check_secs is not None else "")
        if flagged:
            say(f"    {source_errors_note(n_err, first_err, err_log, checked, check_rc)}")
            source_errors_done += n_err > 0
            unchecked_done += not n_err
            note += (f" source_errors={n_err or 'unchecked'} original={'source' if keep else 'backup'} "
                     f"output={final.relative_to(root).as_posix()}")
        outcome(rel, "done", size, out_size, secs, note)

    if prev is not None:
        settle(prev)
    if originals.cut and not stopped:  # the last file's row
        stopped = cut_stop()
        say(f"\nStopping: {stopped}.")
    unsaved = None  # why the rows kept beside state.tsv could not be moved into it, or None
    if os.path.lexists(unsaved_path(state_path)):
        try:
            save_rows(state_path)
            say(f"    The results kept beside {state_path.name} are in it now")
        except UnsavedLeft as e:
            say(f"    note: {e}; its results are in {state_path.name} now. The next run removes it")
        except OSError as e:
            unsaved = str(e)
            say(f"    WARNING: cannot write {state_path} ({e}). The results of this run it lacks are in "
                f"{unsaved_path(state_path)}: leave that file there, and close the program that holds {state_path.name}. "
                "The next run reads both, and moves them into it")
    if archiver.thread:
        say(f"Waiting for the move to {archive} to finish...")
        archiver.wait()
    say("")
    for line in space.report(root, backup):
        say(line)
    if changes_by_file:
        say("Information changes if converted (keep these originals):")
        for rel, changes in changes_by_file.items():
            say(f"    {rel}: " + "; ".join(changes))
    say(f"Finished. Video size -{(space.src - space.out) / 1e9:.1f} GB this run (not the same as free space: "
        f"see above). State: {state_path}")
    code = FAILED_EXIT if counts["fail"] or stopped or not_on_disk or unsaved or ungathered else LOW_SPACE_EXIT if short \
        else SOURCE_ERRORS_EXIT if source_errors_done or unchecked_done else 0
    left = len(todo) - sum(counts.values())
    n, k, m = source_errors_done, unchecked_done, len(earlier_errors)
    notes = (["stopped for want of free space"] if short else []) \
        + ([f"some results only in {unsaved_path(state_path).name}, not in {state_path.name}"] if unsaved else []) \
        + ([f"{earlier_fail} failed in earlier runs, not retried: add --retry-failed"] if earlier_fail else []) \
        + ([f"{earlier_unread} with no readable video in earlier runs, not retried: add --retry-failed"]
           if earlier_unread else []) \
        + ([f"{n} converted from a source with errors reading it, original{'s' if n != 1 else ''} kept"] if n else []) \
        + ([f"{k} converted without a check for errors reading the source, original{'s' if k != 1 else ''} kept"]
           if k else []) \
        + ([f"{m} converted in earlier runs from a source with errors reading it, listed at the start"] if m else []) \
        + ([f"{small} file{'s' if small != 1 else ''} of {MIN_BYTES:,} bytes or less left out"] if small else []) \
        + ([f"{types_note(not_taken)} not converted: types left out"] if not_taken else []) \
        + ([f"{multi_video} with more than one video track left as {'they are' if multi_video != 1 else 'it is'}"]
           if multi_video else []) \
        + ([f"{unknown_audio} with an audio codec unknown to ffmpeg left as {'they are' if unknown_audio != 1 else 'it is'}"]
           if unknown_audio else []) \
        + ([f"{late_audio} with audio that appears partway left as {'they are' if late_audio != 1 else 'it is'}"]
           if late_audio else []) \
        + ([f"{late_guess} with data that looks like audio left as {'they are' if late_guess != 1 else 'it is'}"]
           if late_guess else []) \
        + ([f"{late_unchecked} not checked for audio that appears partway left as "
            f"{'they are' if late_unchecked != 1 else 'it is'}"] if late_unchecked else []) \
        + ([f"{sound_changed} with sound whose settings change partway left as "
            f"{'they are' if sound_changed != 1 else 'it is'}"] if sound_changed else []) \
        + ([f"{sound_unchecked} not checked for sound whose settings change partway left as "
            f"{'they are' if sound_unchecked != 1 else 'it is'}"] if sound_unchecked else []) \
        + ([f"{not_on_disk} converted whose folder could not be written to the disk"]
           if not_on_disk else []) \
        + ([held_says] if children and held_n and not (collect_skip or dups_skip) else []) \
        + ([f"{ungathered} VR group{'s' if ungathered != 1 else ''} not gathered for an error"] if ungathered else []) \
        + ([f"VR collect skipped: {held_says}"] if collect_skip else []) \
        + ([f"delete-dups skipped: {held_says}"] if dups_skip else [])
    say(f"Result: {counts['done']} converted, {counts['skip']} skipped, {counts['fail']} failed"
        + (f", {left} not started" if left else "")
        + (f" ({'; '.join(notes)})" if notes else "")
        + f"; exit code {code}" + (" (see the FAIL lines above)" if code == FAILED_EXIT and (counts["fail"] or stopped)
                                   else " (see the collect lines above)" if code == FAILED_EXIT and ungathered
                                   else " (see the WARNING lines above)" if code == FAILED_EXIT
                                   else " (see the Stopping line above)" if code == LOW_SPACE_EXIT
                                   else " (see the 'errors reading the source' notes above)" if code else ""))
    if code:
        sys.exit(code)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:  # at any other moment (probe, sample estimate, the move); a re-run resumes
        print("\nInterrupted.", flush=True)
        sys.exit(130)
