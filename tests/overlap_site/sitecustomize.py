"""Test-only (#57): ffmpeg and ffprobe stand-ins for av1batch runs that tests/test_overlap.py starts as processes, two
at a time on one folder, and the moments where one run waits for the test. Python loads this file at start-up when its
folder is on PYTHONPATH; it does nothing unless AV1FAKE_DIR is set. No real ffmpeg runs: every ffmpeg or ffprobe
command is answered by a small Python child (subprocess.Popen is wrapped), so the runs read their files as usual.

AV1FAKE_DIR      the folder of the marker files the test and the runs leave for each other
AV1FAKE_ROLE     this run's name in the markers (A, B)
AV1FAKE_PAUSE    where this run waits for '<role>-go' after leaving '<role>-paused': encode (its first encode, which
                 has written its output), decode (its first test decode of an output), strict (its first strict
                 check before an original is deleted), move (just before its first original moves to the backup)
AV1FAKE_FATE     what this run's encodes do: run (write the output and end), kill (leave the output empty and end
                 the whole run at once, as a run that is killed), hold (leave the output empty and hold it open,
                 without delete sharing on Windows, until '<role>-release'; then end as a failed encode)

ffprobe says h264 for any file but a temp output (.av1tmp.mkv), which it says is AV1; 10 s, no frame count in the
header, 300 packets counted. An encode writes OUTPUT; it and the strict check write a report (FFREPORT) and a final
statistics line as ffmpeg does. Waits end after WAIT seconds: the run then goes on.
"""
import os, subprocess, sys, time

DIR = os.environ.get("AV1FAKE_DIR")
OUTPUT_SIZE = 100_000
WAIT = 120


def _mark(name):
    open(os.path.join(DIR, name), "w").close()


def _wait(name):
    end = time.monotonic() + WAIT
    while not os.path.exists(os.path.join(DIR, name)) and time.monotonic() < end:
        time.sleep(0.02)


if DIR:
    ROLE = os.environ.get("AV1FAKE_ROLE", "A")
    PAUSE = os.environ.get("AV1FAKE_PAUSE", "")
    FATE = os.environ.get("AV1FAKE_FATE", "run")
    _paused = []
    _real_popen = subprocess.Popen

    def _pause(at):
        if PAUSE == at and not _paused:
            _paused.append(at)
            _mark(f"{ROLE}-paused")
            _wait(f"{ROLE}-go")

    PROBE = ("import json, sys\n"
             "p = sys.argv[1]\n"
             "av1 = p.endswith('.av1tmp.mkv')\n"
             "print(json.dumps({'format': {'duration': '10.0'}, 'streams': [{'index': 0, 'codec_type': 'video',"
             " 'codec_name': 'av1' if av1 else 'h264', 'width': 640, 'height': 360, 'pix_fmt': 'yuv420p',"
             " **({'tags': {'DURATION': '00:00:10.000000000'}} if av1 else {})}]}))\n")
    # what ffmpeg writes to its report (in its working folder, when FFREPORT is set) and, last, to stderr
    REPORT = ("import os, sys\n"
              "if os.environ.get('FFREPORT'):\n"
              "    open('ffreport.log', 'w').write('[graph 0 input from stream 0:0 @ 0x1] w:640 h:360 pixfmt:yuv420p\\n'\n"
              "        '[in#0/mov @ 0x2]   Input stream #0:0 (video): 300 packets read (9 bytes); 300 frames decoded;\\n')\n"
              "sys.stderr.write('frame=  300 fps=0.0 q=-0.0 Lsize=N/A time=00:00:10.00 bitrate=N/A speed=9x    \\r\\n')\n")
    WRITE = (REPORT + "import sys\n"
             f"open(sys.argv[1], 'wb').write(b'\\x1aE\\xdf\\xa3' + bytes({OUTPUT_SIZE - 4}))\n")
    HOLD = ("import os, sys, time\n"
            "f = open(sys.argv[1], 'wb')\n"  # Python's open shares read and write on Windows, never delete
            "open(sys.argv[2], 'w').close()\n"
            "end = time.monotonic() + 120\n"
            "while not os.path.exists(sys.argv[3]) and time.monotonic() < end:\n"
            "    time.sleep(0.02)\n"
            "f.close()\n"
            "sys.exit(1)\n")

    def _child(code, *args):
        return [sys.executable, "-c", code, *map(str, args)]

    def _fake(cmd):
        """The stand-in command for an ffmpeg or ffprobe command, or None for any other."""
        name = os.path.basename(str(cmd[0])).lower()
        if name.startswith("ffprobe"):
            if "-count_packets" in cmd:
                return _child("print('300')")
            return _child(PROBE, cmd[-1])
        if not name.startswith("ffmpeg"):
            return None
        if "-encoders" in cmd or "-decoders" in cmd:
            return _child("print(' V....D libsvtav1            SVT-AV1\\n V....D libdav1d   dav1d')")
        if "-err_detect" in cmd:  # the strict check before an original is deleted
            _pause("strict")
            return _child(REPORT)
        if cmd[-1] == "-" and "-ss" in cmd:  # a test decode of an output (decode_errors)
            _pause("decode")
            return _child("pass")
        out = str(cmd[-1])
        if not out.endswith(".av1tmp.mkv"):
            return _child("pass")
        if FATE == "kill":
            open(out, "wb").close()
            _mark(f"{ROLE}-killed")
            os._exit(9)
        if FATE == "hold":
            return _child(HOLD, out, os.path.join(DIR, f"{ROLE}-holding"), os.path.join(DIR, f"{ROLE}-release"))
        return _child(WRITE, out)

    class _Popen(_real_popen):
        def __init__(self, args, *a, **kw):
            fake = _fake(args) if isinstance(args, (list, tuple)) and args else None
            super().__init__(fake or args, *a, **kw)
            if fake and PAUSE == "encode" and str(args[-1]).endswith(".av1tmp.mkv") and FATE == "run":
                self.wait()  # the output is written: wait here, as an encode that has not ended yet
                _pause("encode")

    subprocess.Popen = _Popen

    class _Moving:
        """os.rename or os.link, waiting first at 'move'. An object, not a function: Python 3.8's pathlib keeps
        os.rename as a class attribute (_NormalAccessor), where a function would be bound as a method."""

        def __init__(self, fn):
            self.fn = fn

        def __call__(self, a, b, *x, **kw):
            if not str(a).endswith(".av1tmp.mkv") and str(a).lower().endswith(".mp4"):
                _pause("move")  # an original is about to move (os.rename on Windows; os.link first elsewhere)
            return self.fn(a, b, *x, **kw)
    os.rename, os.link = _Moving(os.rename), _Moving(os.link)
