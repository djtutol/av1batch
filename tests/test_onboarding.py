"""Regression tests for first-use onboarding, on synthetic files in a temp folder: the one-file trial
(--try), the Windows setup check (setup-windows.ps1, with a stand-in winget) and the plugin manifests
for Claude Code and Codex CLI.

ffmpeg/ffprobe are replaced by stubs; nothing is installed and no client configuration is touched.
Run from the repository root:  python -m unittest discover -s tests -v
"""
import base64, hashlib, io, json, os, re, shutil, subprocess, sys, tempfile, unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_file_loss import REPO, SCRIPTS, SRC_BYTES, Tmp  # noqa: E402
from test_release_usability import Run  # noqa: E402
import av1batch  # noqa: E402

SIBLING = b"another video in the same folder" * 40_000


def digest(p):
    return hashlib.md5(p.read_bytes()).hexdigest()


def tree(folder):
    """Every file under folder with its bytes' digest."""
    return {p.relative_to(folder).as_posix(): digest(p) for p in folder.rglob("*") if p.is_file()}


class Trial(Run):
    def setUp(self):
        super().setUp()
        self.dir = self.tmp / "내 영상 폴더"
        self.src = self.write(self.dir / "여름 휴가 clip.mkv", SRC_BYTES)  # an H.264 .mkv: same suffix as outputs
        self.write(self.dir / "여름 휴가 clip.mp4", SIBLING)  # same stem
        self.write(self.dir / "옆 파일.mkv", SIBLING)
        self.write(self.dir / "sub" / "다른 영상.mp4", SIBLING)
        self.before = tree(self.dir)
        self.out_dir = self.dir / av1batch.TRIAL_DIR

    def outputs(self):
        return sorted(p.name for p in self.out_dir.glob("*.mkv")) if self.out_dir.exists() else []

    def assert_untouched(self):
        now = tree(self.dir)
        self.assertEqual({k: v for k, v in now.items() if not k.startswith(av1batch.TRIAL_DIR + "/")}, self.before)
        self.assertFalse((self.dir / ".av1batch").exists())
        self.assertFalse(list(self.tmp.rglob("*" + av1batch.TMP_SUFFIX)))

    def test_one_file_leaves_original_and_siblings(self):
        self.assertEqual(self.main("--try", self.src), 0)
        self.assertEqual(self.outputs(), ["여름 휴가 clip.av1.mkv"])
        self.assertIn(str(self.out_dir / "여름 휴가 clip.av1.mkv"), self.out)
        self.assertIn(f"original: {self.src} (unchanged)", self.out)
        self.assert_untouched()

    def test_repeat_runs_and_taken_names_never_overwrite(self):
        self.assertEqual(self.main("--try", self.src), 0)
        first = digest(self.out_dir / "여름 휴가 clip.av1.mkv")
        taken = self.write(self.out_dir / "여름 휴가 clip.av1 (3).mkv", b"someone else's file")
        self.assertEqual(self.main("--try", self.src), 0)
        self.assertEqual(self.main("--try", self.src), 0)
        self.assertEqual(self.outputs(), ["여름 휴가 clip.av1 (2).mkv", "여름 휴가 clip.av1 (3).mkv",
                                          "여름 휴가 clip.av1 (4).mkv", "여름 휴가 clip.av1.mkv"])
        self.assertEqual(digest(self.out_dir / "여름 휴가 clip.av1.mkv"), first)
        self.assertEqual(taken.read_bytes(), b"someone else's file")
        self.assert_untouched()

    def test_output_beside_the_original(self):
        self.assertEqual(self.main("--try", self.src, "--trial-dir", self.dir), 0)
        self.assertTrue((self.dir / "여름 휴가 clip.av1.mkv").is_file())
        self.assertEqual(self.src.read_bytes(), SRC_BYTES)
        self.before["여름 휴가 clip.av1.mkv"] = digest(self.dir / "여름 휴가 clip.av1.mkv")
        self.before["여름 휴가 clip.av1.mkv.log"] = digest(self.dir / "여름 휴가 clip.av1.mkv.log")
        self.assert_untouched()

    def test_failed_encode_leaves_nothing(self):
        def broken(cmd, logfile):
            Path(cmd[-1]).write_bytes(b"partial")
            return 1
        self.assertEqual(self.main("--try", self.src, ffmpeg=broken), av1batch.FAILED_EXIT)
        self.assertEqual(self.outputs(), [])
        self.assertIn("The original was not touched", self.out)
        self.assert_untouched()

    def test_already_av1_makes_nothing(self):
        av1 = self.write(self.dir / ("done" + av1batch.TMP_SUFFIX), SRC_BYTES)  # fake_probe calls this AV1
        self.before = tree(self.dir)
        self.assertEqual(self.main("--try", av1), 0)
        self.assertIn("already AV1", self.out)
        self.assertFalse(self.out_dir.exists())

    def test_existing_temp_and_log_names_are_left_alone(self):
        # PR #7 finding 1: with the output beside the original, files already named like this try's temp
        # output and log (a sibling video, an earlier log) are neither written to nor removed
        sibling = self.write(self.dir / ("여름 휴가 clip.av1" + av1batch.TMP_SUFFIX), SIBLING)
        old_log = self.write(self.dir / "여름 휴가 clip.av1.mkv.log", b"earlier log")
        self.before = tree(self.dir)
        self.assertEqual(self.main("--try", self.src, "--trial-dir", self.dir), 0)
        self.assertEqual(sibling.read_bytes(), SIBLING)
        self.assertEqual(old_log.read_bytes(), b"earlier log")
        self.assertFalse((self.dir / "여름 휴가 clip.av1.mkv").exists())
        out = self.dir / "여름 휴가 clip.av1 (2).mkv"
        self.assertEqual(out.read_bytes(), b"\0" * 100_000)
        self.assertTrue((self.dir / "여름 휴가 clip.av1 (2).mkv.log").is_file())
        now = tree(self.dir)
        for k, v in self.before.items():
            self.assertEqual(now.get(k), v, k)

    def test_failed_encode_leaves_existing_names_alone(self):
        sibling = self.write(self.out_dir / ("여름 휴가 clip.av1" + av1batch.TMP_SUFFIX), SIBLING)

        def broken(cmd, logfile):
            Path(cmd[-1]).write_bytes(b"partial")
            return 1
        self.assertEqual(self.main("--try", self.src, ffmpeg=broken), av1batch.FAILED_EXIT)
        self.assertEqual(sibling.read_bytes(), SIBLING)
        self.assertEqual(sorted(p.name for p in self.out_dir.iterdir()),
                         ["여름 휴가 clip.av1 (2).mkv.log", "여름 휴가 clip.av1" + av1batch.TMP_SUFFIX])

    def test_dry_run_writes_nothing(self):
        # PR #7 finding 3
        encodes = []
        self.assertEqual(self.main("--try", self.src, "--dry-run",
                                   ffmpeg=lambda cmd, log: encodes.append(cmd) or 0), 0)
        self.assertEqual(encodes, [])
        self.assertEqual(self.ff.tests, [])  # no test encode either
        self.assertIn("would write: " + str(self.out_dir / "여름 휴가 clip.av1.mkv"), self.out)
        self.assertFalse(self.out_dir.exists())
        self.assert_untouched()

    def test_try_is_not_combined_with_a_folder(self):
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.main(self.dir, "--try", self.src), 2)
            self.assertEqual(self.main("--try", self.dir), 2)  # a folder is not a file
        self.assertIn("--try takes one file", err.getvalue())
        self.assert_untouched()

    def test_folder_runs_leave_trial_outputs_out(self):
        self.write(self.out_dir / "큰 시험본.av1.mkv", SRC_BYTES)
        self.root = self.dir
        self.main(self.dir, "--dry-run")
        self.assertIn("여름 휴가 clip.mkv", self.out)
        self.assertNotIn("큰 시험본", self.out)


FF_FOUND = all(shutil.which(n, path=os.environ.get("AV1BATCH_FFDIR")) for n in ("ffmpeg", "ffprobe"))


@unittest.skipUnless(FF_FOUND, "needs ffmpeg and ffprobe")
class TrialRealFFmpeg(Tmp):
    """PR #7 finding 2, with real ffmpeg on a generated clip: the script runs as a user would start it, with
    the system's default text encoding (CP949 on Korean Windows) and no PYTHONUTF8/PYTHONIOENCODING."""

    def setUp(self):
        super().setUp()
        self.dir = self.tmp / "내 영상 폴더"
        self.dir.mkdir()
        self.src = self.dir / "여름 휴가.mp4"
        ff = shutil.which("ffmpeg", path=os.environ.get("AV1BATCH_FFDIR"))
        subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=15:d=1", "-f", "lavfi",
                        "-i", "sine=d=1", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(self.src)], check=True)
        self.sibling = self.write(self.dir / "옆 파일.mkv", SIBLING)

    def run_script(self, *args):
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        return subprocess.run([sys.executable, str(SCRIPTS / "av1batch.py"), *args], env=env, capture_output=True,
                              timeout=300)

    def test_dry_run_then_trial_with_default_encoding(self):
        src_bytes = self.src.read_bytes()
        r = self.run_script("--try", str(self.src), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.dir / av1batch.TRIAL_DIR).exists())
        r = self.run_script("--try", str(self.src))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = self.dir / av1batch.TRIAL_DIR / "여름 휴가.av1.mkv"
        self.assertTrue(out.is_file())
        self.assertEqual(av1batch.main_video(av1batch.probe(out))["codec_name"], "av1")
        self.assertEqual(self.src.read_bytes(), src_bytes)
        self.assertEqual(self.sibling.read_bytes(), SIBLING)
        self.assertFalse((self.dir / ".av1batch").exists())

    def test_copied_skill_folder_runs_without_av1batch_script(self):
        """#11: only skills/av1batch copied elsewhere (npx skills add, a manual copy), AV1BATCH_SCRIPT unset: the
        script SKILL.md names, scripts/av1batch.py beside it, runs --try."""
        skill = self.tmp / "copied skill" / "av1batch"
        shutil.copytree(REPO / "skills" / "av1batch", skill, ignore=shutil.ignore_patterns("__pycache__"))
        self.assertIn("`scripts/av1batch.py` in the folder of this `SKILL.md`", (skill / "SKILL.md").read_text(encoding="utf-8"))
        self.assertTrue((skill / "scripts" / "setup-windows.ps1").is_file())
        # the reference files SKILL.md points to come along with the folder (#15)
        for name in SkillDocument.reference_names():
            self.assertTrue((skill / "references" / name).is_file(), name)
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("AV1BATCH_SCRIPT", "PYTHONPATH")}
        for args in (["--dry-run"], []):
            r = subprocess.run([sys.executable, str(skill / "scripts" / "av1batch.py"), "--try", str(self.src), *args],
                               env=env, cwd=self.tmp, capture_output=True, timeout=300, encoding="utf-8",
                               errors="replace")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.dir / av1batch.TRIAL_DIR / "여름 휴가.av1.mkv").is_file())

    def test_root_launcher_runs_the_script_and_passes_its_exit_code(self):
        """#11: `python av1batch.py ...` in the repository folder still works, through the launcher left there."""
        r = subprocess.run([sys.executable, str(REPO / "av1batch.py"), "--try", str(self.src), "--dry-run"],
                           cwd=REPO, capture_output=True, timeout=300, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("would write:", r.stdout)
        not_video = self.write(self.dir / "not a video.mp4", b"text, not a video")
        r = subprocess.run([sys.executable, str(REPO / "av1batch.py"), "--try", str(not_video)],
                           cwd=REPO, capture_output=True, timeout=300, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, av1batch.FAILED_EXIT, r.stdout + r.stderr)
        self.assertIn("FAIL: cannot read a video stream", r.stdout)


class RootLauncher(unittest.TestCase):
    """#11: the launcher at the repository root, without ffmpeg."""

    def test_argument_error_exit_code_and_name(self):
        r = subprocess.run([sys.executable, str(REPO / "av1batch.py"), "--try", str(REPO / "no such file.mp4")],
                           capture_output=True, timeout=60, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("av1batch.py: error: --try: not a file", r.stderr)

    def test_alone_without_the_skill_folder_says_so_in_one_line(self):
        """#11 review finding 2: the launcher copied alone ends with one line naming the missing script, not a
        traceback, and a code that is not 0."""
        tmp = Path(tempfile.mkdtemp(prefix="av1batch-test-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        lone = tmp / "lone launcher" / "av1batch.py"
        lone.parent.mkdir()
        shutil.copy(REPO / "av1batch.py", lone)
        r = subprocess.run([sys.executable, str(lone), "--help"], cwd=lone.parent, capture_output=True, timeout=60,
                           encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertEqual(r.stderr.splitlines(), [
            f"av1batch.py: the script this file runs is not there: {lone.parent / 'skills' / 'av1batch' / 'scripts' / 'av1batch.py'} "
            "(get the whole repository, or run skills/av1batch/scripts/av1batch.py from it)"])

    def test_importing_it_runs_nothing(self):
        r = subprocess.run([sys.executable, "-c", "import runpy, sys; runpy.run_path(sys.argv[1]); print('imported')",
                            str(REPO / "av1batch.py"), "--check-encoder"],
                           capture_output=True, timeout=60, encoding="utf-8", errors="replace")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "imported"), r.stderr)


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "needs Windows PowerShell")
class SetupWindows(Tmp):
    """setup-windows.ps1 against stand-ins: a PATH with only fake tools and a fake winget that records
    what it was asked to install and then 'installs' it into the fake folder."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin with space"
        self.bin.mkdir()
        self.calls = self.tmp / "winget-calls.txt"
        self.winget = self.tmp / "winget.cmd"
        self.winget.write_text(
            "@echo off\r\n"
            f'echo %* >> "{self.calls}"\r\n'
            'echo %* | find "Python.Python" > nul && (echo @echo 3.12> "%~dp0bin with space\\python.cmd")\r\n'
            'echo %* | find "Gyan.FFmpeg" > nul && ((echo @echo  V....D libsvtav1  SVT-AV1)> "%~dp0bin with space\\ffmpeg.cmd"'
            ' & (echo @echo ffprobe version 7)> "%~dp0bin with space\\ffprobe.cmd")\r\n'
            "exit /b 0\r\n", encoding="ascii")

    def tool(self, name, line):
        (self.bin / (name + ".cmd")).write_text(f"@echo {line}\r\n", encoding="ascii")

    def run_setup(self, *args, script=SCRIPTS / "setup-windows.ps1", cwd=None):
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PATH", "AV1BATCH_FFDIR")}
        system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        env.update(PATH=f"{self.bin};{system}", AV1BATCH_WINGET=str(self.winget))
        r = subprocess.run([shutil.which("powershell.exe"), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(script), *args], env=env, capture_output=True, text=True, timeout=120, cwd=cwd)
        return r.returncode, r.stdout

    def printed_paths(self, out):
        """The quoted file paths in the PowerShell commands the check printed (install, then encoder check)."""
        return [Path(p.replace("''", "'")) for p in re.findall(r"-File '((?:[^']|'')+)' -Install"
                                                               r"| '((?:[^']|'')+)' --check-encoder", out)
                for p in p if p]

    def run_setup_utf8(self, script):
        """run_setup, with the output in UTF-8 whatever the console code page, so a path in any language comes back
        as printed. The script path goes in through -EncodedCommand: no shell quoting on the way."""
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PATH", "AV1BATCH_FFDIR")}
        system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        env.update(PATH=f"{self.bin};{system}", AV1BATCH_WINGET=str(self.winget))
        literal = "'" + str(script).replace("'", "''").replace("\u2019", "\u2019\u2019") + "'"
        command = f"[Console]::OutputEncoding = [Text.Encoding]::UTF8; & {literal}; exit $LASTEXITCODE"
        r = subprocess.run([shutil.which("powershell.exe"), "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-EncodedCommand", base64.b64encode(command.encode("utf-16-le")).decode()],
                           env=env, capture_output=True, timeout=120)
        return r.returncode, r.stdout.decode("utf-8", errors="replace")

    def pasted_into_powershell(self, line):
        """The file path that the command line printed for PowerShell gives the program it starts, pasted as it is
        into PowerShell: functions stand in for powershell and python and write down the path they get."""
        got = self.tmp / "pasted.txt"
        got.unlink(missing_ok=True)
        command = ("function Save-Arg($a) { [IO.File]::WriteAllText($env:AV1_PASTED, [string]$a) }\n"
                   "function powershell { Save-Arg $args[[array]::IndexOf($args, '-File') + 1] }\n"
                   "function python { Save-Arg $args[0] }\n" + line + "\n")
        subprocess.run([shutil.which("powershell.exe"), "-NoProfile", "-EncodedCommand",
                        base64.b64encode(command.encode("utf-16-le")).decode()],
                       env=dict(os.environ, AV1_PASTED=str(got)), capture_output=True, timeout=120)
        return got.read_text(encoding="utf-8-sig") if got.exists() else None

    def pasted_into_cmd(self, line):
        """The same for the line printed for cmd.exe, run by cmd.exe with stand-in powershell.cmd and python.cmd."""
        stand_ins, got = self.tmp / "cmd stand-ins", self.tmp / "pasted-cmd.txt"
        stand_ins.mkdir(exist_ok=True)
        got.unlink(missing_ok=True)
        (stand_ins / "powershell.cmd").write_text('@>"%AV1_PASTED%" echo(%~4\r\n', encoding="ascii")
        (stand_ins / "python.cmd").write_text('@>"%AV1_PASTED%" echo(%~1\r\n', encoding="ascii")
        system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        env = dict(os.environ, AV1_PASTED=str(got), PATH=f"{stand_ins};{system}")
        subprocess.run(f'cmd /d /s /c "{line}"', env=env, capture_output=True, timeout=120)
        return got.read_text(encoding="mbcs").strip() if got.exists() else None

    def test_printed_commands_work_pasted_into_powershell(self):
        """#25: in double quotes, PowerShell took $Av1AuditVar in a path for a variable and a backtick for an escape,
        so the printed commands named another file. In single quotes they name the file, and a path with spaces,
        Korean or quotes (straight or curly) keeps working; the cmd.exe line keeps the double quotes."""
        for name in ("dollar$Av1AuditVar xyz", "tick`q sample", "quote's and it\u2019s \ud55c\uae00 \ud3f4\ub354"):
            with self.subTest(name=name):
                copy = self.tmp / name / "av1batch"
                shutil.copytree(REPO / "skills" / "av1batch", copy, ignore=shutil.ignore_patterns("__pycache__"))
                script = copy / "scripts" / "setup-windows.ps1"
                for f in self.bin.iterdir():
                    f.unlink()
                code, out = self.run_setup_utf8(script)  # missing tools: the install command
                self.assertEqual(code, 1, out)
                ps = out.split("run:  ", 1)[1].splitlines()[0]
                self.assertEqual(self.pasted_into_powershell(ps), str(script), out)
                cmd = re.search(r"\(in cmd\.exe: (powershell .*-Install)\)", out).group(1)
                self.tool("python", "3.12")
                self.tool("ffmpeg", " V....D libsvtav1  SVT-AV1")
                self.tool("ffprobe", "ffprobe version 7")
                code, out = self.run_setup_utf8(script)  # all there: the encoder check
                self.assertEqual(code, 0, out)
                ps2 = out.split("Next: ", 1)[1].splitlines()[0]
                self.assertEqual(self.pasted_into_powershell(ps2), str(script.parent / "av1batch.py"), out)
                cmd2 = re.search(r"\(in cmd\.exe: (python .*--check-encoder)\)", out).group(1)
                if name.isascii():  # (cmd.exe's echo writes the console code page: Korean is not kept)
                    self.assertEqual(self.pasted_into_cmd(cmd), str(script), out)
                    self.assertEqual(self.pasted_into_cmd(cmd2), str(script.parent / "av1batch.py"), out)

    def test_printed_commands_name_files_that_exist(self):
        """#11 review finding 1: the commands the check prints name both files by full path, from the repository
        folder (started as the README says) and from a copy of the skill folder alone
        in a path with spaces, so they work as printed wherever they are run."""
        copy = self.tmp / "copied skill" / "av1batch"
        shutil.copytree(REPO / "skills" / "av1batch", copy, ignore=shutil.ignore_patterns("__pycache__"))
        for where, script, cwd in (("repository", Path("skills") / "av1batch" / "scripts" / "setup-windows.ps1", REPO),
                                   ("skill copy", Path("scripts") / "setup-windows.ps1", copy)):
            with self.subTest(where=where):
                for f in self.bin.iterdir():
                    f.unlink()
                here = (cwd / script).resolve()
                code, out = self.run_setup(script=script, cwd=cwd)  # missing tools: prints the install command
                self.assertEqual(code, 1, out)
                self.assertEqual(self.printed_paths(out), [here], out)
                self.tool("python", "3.12")
                self.tool("ffmpeg", " V....D libsvtav1  SVT-AV1")
                self.tool("ffprobe", "ffprobe version 7")
                code, out = self.run_setup(script=script, cwd=cwd)  # all there: prints the encoder check
                self.assertEqual(code, 0, out)
                self.assertEqual(self.printed_paths(out), [here.parent / "av1batch.py"], out)
                self.assertTrue((here.parent / "av1batch.py").is_file())

    def installed(self):
        return self.calls.read_text().split() if self.calls.exists() else []

    def test_check_only_changes_nothing(self):
        code, out = self.run_setup()
        self.assertEqual(code, 1, out)
        self.assertIn("Missing: Python.Python.3.12, Gyan.FFmpeg. Nothing was changed.", out)
        self.assertEqual(self.installed(), [])
        self.assertEqual(sorted(p.name for p in self.bin.iterdir()), [])

    def test_install_only_what_is_missing_then_nothing_on_rerun(self):
        self.tool("python", "3.11")
        code, out = self.run_setup("-Install")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.printed_paths(out), [SCRIPTS / "av1batch.py"], out)  # in the "Done." line
        self.assertNotIn("Python.Python.3.12", self.installed())
        self.assertIn("Gyan.FFmpeg", self.installed())
        self.assertIn("--accept-package-agreements", self.installed())
        self.calls.unlink()
        code, out = self.run_setup("-Install")
        self.assertEqual(code, 0, out)
        self.assertIn("Everything av1batch needs is here", out)
        self.assertEqual(self.installed(), [])

    def test_old_python_and_ffmpeg_without_av1(self):
        self.tool("python", "3.7")
        self.tool("ffmpeg", " V....D libx264  H.264")
        self.tool("ffprobe", "ffprobe version 4")
        code, out = self.run_setup()
        self.assertEqual(code, 1, out)
        self.assertIn("OLD   Python 3.7", out)
        self.assertIn("has neither av1_nvenc nor libsvtav1", out)
        self.assertIn("Missing: Python.Python.3.12, Gyan.FFmpeg.", out)


    def test_old_python_does_not_hide_a_good_py_launcher(self):
        # PR #7 finding 5: 'python' is 3.7 but 'py -3' is 3.12: no Python install is asked for
        self.tool("python", "3.7")
        self.tool("py", "3.12")
        self.tool("ffmpeg", " V....D libsvtav1  SVT-AV1")
        self.tool("ffprobe", "ffprobe version 7")
        code, out = self.run_setup("-Install")
        self.assertEqual(code, 0, out)
        self.assertIn("OK    Python 3.12 (run it as: py -3)", out)
        self.assertEqual(self.installed(), [])

    def test_unusable_ffprobe_after_install_fails(self):
        # PR #7 finding 6: winget fails (exit 7) and ffprobe still does not run: no "Done", exit code 1
        self.tool("python", "3.12")
        self.tool("ffmpeg", " V....D libsvtav1  SVT-AV1")
        (self.bin / "ffprobe.cmd").write_text("@exit /b 1\r\n", encoding="ascii")
        self.winget.write_text(f'@echo off\r\necho %* >> "{self.calls}"\r\nexit /b 7\r\n', encoding="ascii")
        code, out = self.run_setup("-Install")
        self.assertEqual(code, 1, out)
        self.assertIn("MISSING FFprobe", out.split("After installing:")[1])
        self.assertIn("winget exit code 7", out)
        self.assertNotIn("Done.", out)


class PluginManifests(unittest.TestCase):
    def load(self, rel):
        return json.loads((REPO / rel).read_text(encoding="utf-8"))

    def test_both_clients_point_at_the_same_plugin(self):
        claude, codex = self.load(".claude-plugin/plugin.json"), self.load(".codex-plugin/plugin.json")
        self.assertEqual((claude["name"], claude["version"]), (codex["name"], codex["version"]))
        self.assertEqual(claude["skills"], codex["skills"])
        cm, xm = self.load(".claude-plugin/marketplace.json"), self.load(".agents/plugins/marketplace.json")
        self.assertEqual(cm["plugins"][0]["source"], "./")
        self.assertEqual(xm["plugins"][0]["source"], {"source": "local", "path": "./"})
        self.assertEqual({cm["plugins"][0]["name"], xm["plugins"][0]["name"]}, {claude["name"]})
        for entry in cm["plugins"]:
            self.assertTrue((REPO / entry["source"] / ".claude-plugin" / "plugin.json").is_file(), entry)

    def test_skill_finds_the_script_inside_the_plugin(self):
        """A plugin install is a copy of this folder: the skill's lookup (scripts/ beside SKILL.md, #11)
        must land on files that are in it, and the setup check must sit beside the script."""
        for rel in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
            with self.subTest(manifest=rel):
                skill = REPO / self.load(rel)["skills"] / "av1batch" / "SKILL.md"
                self.assertTrue(skill.is_file())
                script = skill.parent / "scripts" / "av1batch.py"
                self.assertTrue(script.is_file())
                self.assertTrue((script.parent / "setup-windows.ps1").is_file())
                for name in SkillDocument.reference_names():
                    self.assertTrue((skill.parent / "references" / name).is_file(), name)

    @unittest.skipUnless(shutil.which("git") and (REPO / ".git").exists(), "needs a git checkout")
    def test_plugin_files_are_not_ignored(self):
        env = dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0="*")
        if subprocess.run(["git", "rev-parse"], cwd=REPO, env=env, capture_output=True).returncode:
            self.skipTest("git cannot read this checkout here (a worktree made on another system)")
        for rel in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", ".codex-plugin/plugin.json",
                    ".agents/plugins/marketplace.json", "skills/av1batch/SKILL.md", "skills/av1batch/scripts/av1batch.py",
                    "skills/av1batch/scripts/setup-windows.ps1", "av1batch.py",
                    *(f"skills/av1batch/references/{n}" for n in SkillDocument.reference_names())):
            r = subprocess.run(["git", "check-ignore", "-q", rel], cwd=REPO, env=env)
            self.assertEqual(r.returncode, 1, f"{rel} is ignored by .gitignore")
        # what a run can leave beside the script (cache, a root's state folder, a trial output): never tracked
        for rel in ("skills/av1batch/scripts/__pycache__/av1batch.cpython-38.pyc", "skills/av1batch/scripts/.av1batch/run.out",
                    "skills/av1batch/scripts/av1batch-trial/sample.av1.mkv",
                    "skills/av1batch/scripts/av1batch-trial/sample.av1.mkv.log"):
            r = subprocess.run(["git", "check-ignore", "--no-index", "-q", rel], cwd=REPO, env=env)
            self.assertEqual(r.returncode, 0, f"{rel} is not ignored by .gitignore")


class SkillDocument(unittest.TestCase):
    """#15: SKILL.md is a short guide with a table of reference files, each with when to read it; the safety
    rules stay in SKILL.md itself, so an agent that reads no reference file still keeps the originals."""
    SKILL = REPO / "skills" / "av1batch" / "SKILL.md"
    REFS = REPO / "skills" / "av1batch" / "references"

    @classmethod
    def reference_names(cls):
        return sorted(p.name for p in cls.REFS.glob("*.md"))

    def text(self):
        return self.SKILL.read_text(encoding="utf-8")

    def section(self, title):
        m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", self.text(), re.M | re.S)
        self.assertIsNotNone(m, f"no section '## {title}' in SKILL.md")
        return m.group(1)

    def test_every_reference_file_has_a_row_saying_when_to_read_it(self):
        names = self.reference_names()
        self.assertGreaterEqual(len(names), 4)
        rows = []  # (file, when) from the table's rows, cells stripped: the spacing of the Markdown is free
        for line in self.section("Reference files").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
            m = re.fullmatch(r"`references/([\w.-]+\.md)`", cells[0]) if len(cells) == 2 else None
            if m:
                rows.append((m.group(1), " ".join(cells[1].split())))
        self.assertEqual(sorted(n for n, _ in rows), names, "one row for each reference file")
        for name, when in rows:
            self.assertGreater(len(when.split()), 5, f"{name}: say when to read it")
        # every reference file SKILL.md names is there
        for name in re.findall(r"references/([\w.-]+\.md)", self.text()):
            self.assertIn(name, names, f"SKILL.md names a missing references/{name}")
        # a reference file names its neighbours by file name (references/x.md would be references/references/)
        for doc in self.REFS.glob("*.md"):
            text = doc.read_text(encoding="utf-8")
            self.assertNotIn("references/", text, doc.name)
            for name in re.findall(r"`([\w.-]+\.md)`", text):
                self.assertIn(name, [*names, "SKILL.md"], f"{doc.name} names a missing {name}")

    def test_safety_rules_are_in_skill_md_itself(self):
        rules = " ".join(self.section("Safety rules").split())  # line breaks and spacing do not matter
        for needle in ("`--dry-run`", "explicit user confirmation", "`--delete-original`", "`--delete-vr-original`",
                       "`--delete-dups`", "ask the user which copy to keep", "`--limit 1` is not a one-file trial",
                       "`--collect-vr`", "Never overwrite a file to restore one", "Never use `pkill -f` or `killall`",
                       "Only one real run per root", "Could not confirm that the background run started",
                       "only after the user says yes", "Never install drivers"):
            self.assertIn(needle, rules)

    def test_body_lines_are_short(self):
        """The frontmatter (name, description) is left as it is; every line after it is under 300 characters."""
        lines = self.text().split("\n")
        self.assertEqual(lines[0], "---")
        body = lines[lines.index("---", 1) + 1:]
        longest = max(body, key=len)
        self.assertLess(len(longest), 300, longest)


if __name__ == "__main__":
    unittest.main()
