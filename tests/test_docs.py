"""The README's first screen and the guides in docs/ (#13, #16).

README.md is the short first screen; what used to be in it is in docs/. What these tests hold:
- the README stays short, in the approved order, with the install commands the manifests give;
- the safety notes are on the README itself and each leads to the guide with the details; the details are in docs/;
- the picture shows what a real run printed (docs/images/example-run.txt) and the sizes it gave;
- relative links, with their anchors, lead somewhere.
The restore commands in docs/ORIGINALS.md and README.en.md are run as written by test_release_usability.py.
"""
import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote

REPO = Path(__file__).resolve().parents[1]
README, README_EN = REPO / "README.md", REPO / "README.en.md"
GUIDES = ("INSTALL.md", "USAGE.md", "ORIGINALS.md", "HOW-IT-WORKS.md", "OPTIONS.md", "LIMITS.md", "TROUBLESHOOTING.md")
LIGHT, DARK = "docs/images/example-run-light.svg", "docs/images/example-run-dark.svg"
RUN = REPO / "docs" / "images" / "example-run.txt"
VERSION = json.loads((REPO / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]


def read(path):
    return path.read_text(encoding="utf-8")


def guide(name):
    return read(REPO / "docs" / name)


def outside_fences(text):
    return re.sub(r"^ *```.*?^ *```$", "", text, flags=re.M | re.S)


def section(text, heading, level=2):
    """The body of one section, up to the next heading of the same or a higher level (code blocks skipped)."""
    out, inside, fence = [], False, False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"(#{1,6}) (.+)", line)
        if m and inside and len(m[1]) <= level:
            break
        if inside:
            out.append(line)
        if m and len(m[1]) == level and m[2] == heading:
            inside = True
    assert inside, f"no section {heading!r}"
    return "\n".join(out)


def shell_blocks(text):
    return [b.strip().split("\n") for b in re.findall(r"^```sh\n(.*?)^```$", text, re.M | re.S)]


class FirstScreen(unittest.TestCase):
    def test_order_of_the_first_screen(self):
        text = read(README)
        heads = re.findall(r"^## (.+)$", outside_fences(text), re.M)
        self.assertEqual(heads[:4], ["얼마나 줄어드나요", "설치", "쓰는 말", "꼭 알아 두세요"])
        top = text[:text.index("\n## ")]
        self.assertIn("(README.en.md)", top)
        self.assertLess(top.index("(README.en.md)"), top.index("<picture>"))
        self.assertIn("(README.md)", read(README_EN).split("\n## ")[0])

    def test_readme_stays_short(self):
        # #16: about 10 KB; the owner's goal is 3,000 to 4,000 characters. Details go to docs/.
        text = read(README).replace("\r\n", "\n")
        self.assertLessEqual(len(text), 4000)
        self.assertLessEqual(len(text.encode("utf-8")), 10_000)

    def test_measured_sizes_come_with_their_conditions(self):
        measured = " ".join(section(read(README), "얼마나 줄어드나요").split())
        table = section(guide("OPTIONS.md"), "실측 예 (RTX 40 시리즈 GPU, cq 38)")
        self.assertIn("| 4K·VR H.264 용량 | 원본의 35~52% (비트레이트가 낮은 4K 원본은 약 68%) |", table)
        for needle in ("35~52%", "약 68%", "4K·VR H.264", "RTX 40 시리즈", "`--cq 38`", "모든 영상이 이만큼 줄지는 않아요",
                       "위 그림과 별도로 잰", "폴더를 변환할 때는 이미 AV1이나 HEVC인 영상을 건너뛰고", "원본의 85%보다 크면"):
            self.assertIn(needle, measured)

    def test_install_commands_match_the_manifests(self):
        def commands(tool, market, verb):
            data = json.loads(read(REPO / market))
            return [f"{tool} plugin marketplace add djtutol/av1batch",
                    f"{tool} plugin {verb} {data['plugins'][0]['name']}@{data['name']}"]
        claude = commands("claude", ".claude-plugin/marketplace.json", "install")
        codex = commands("codex", ".agents/plugins/marketplace.json", "add")
        self.assertEqual(shell_blocks(section(read(README), "설치")), [claude, codex])
        quick = guide("INSTALL.md").split("\n## ")[1]
        top = read(README_EN).split("\n## ")[0]
        for line in claude + codex:
            self.assertIn(line, quick)
            self.assertIn(f"`{line}`", top)

    def test_every_guide_is_linked(self):
        text = read(README)
        self.assertEqual(sorted(p.name for p in (REPO / "docs").glob("*.md")), sorted(GUIDES))
        for name in GUIDES:
            self.assertIn(f"(docs/{name}", text)
            self.assertIn("(../README.md)", guide(name).split("\n## ")[0])


class SafetyNotes(unittest.TestCase):
    """Shortening the README must not drop what keeps someone's originals."""

    def test_readme_says_them_and_leads_to_the_details(self):
        notes = section(read(README), "꼭 알아 두세요")
        for needle in (
                # whole sentences where a changed word would turn the meaning round ("무손실 변환" holds "손실 변환")
                "- **손실 변환이에요.** 화질이 조금 떨어지고, 원본을 지우면 되돌릴 수 없어요.",
                "`<폴더>_orig`", "(docs/ORIGINALS.md#원본-되돌리기)",               # originals are kept, and come back
                f"이 버전({VERSION})", "`--delete-original`", "꺼져 있어요",                      # the delete option is off
                "(docs/ORIGINALS.md#원본을-지우기-전에)",                            # what to check before deleting by hand
                "변환본을 재생해 확인한 원본만 직접 지우세요.", "오래된", "재생하지 못할 수 있어요",
                "Dolby Vision", "HDR10+", "인터레이스", "(docs/LIMITS.md#시작하기-전에)",  # not kept
                "ffmpeg와 ffprobe 6.1 이상", "HDR 영상은 7.1 이상 권장", "시험을 통과하면 GPU로, 아니면 CPU로", "며칠"):
            self.assertIn(needle, notes)
        for text in (read(README), *map(guide, GUIDES)):
            self.assertNotIn("무손실", text)

    def test_cpu_speed_is_the_guides_own(self):
        slower = re.search(r"CPU는 (약 \d+배) 느리고", section(read(README), "꼭 알아 두세요"))[1]
        self.assertIn(f"`svt`(CPU, {slower} 느림)", section(guide("INSTALL.md"), "준비물"))
        self.assertIn(f"{slower} 느림) |", section(guide("OPTIONS.md"), "옵션"))

    def test_one_file_of_a_folder_is_not_the_first_file(self):
        """--limit 1 stops after one success: what it converts may not be the first in the list; --try takes the file named."""
        steps = section(read(README), "폴더 전체 변환")
        for needle in ("변환에 성공한 파일이 한 개가 되면 멈추고, 그 원본을 `_orig`로 옮겨요", "첫 파일이 아닐 수 있어요", "시험 변환을 쓰세요"):
            self.assertIn(needle, steps)
        usage = section(guide("USAGE.md"), "폴더 전체 변환 (Windows)")
        for needle in ("변환에 성공한 파일이 1개가 되면 멈춥니다", "목록의 첫 파일이 아닐 수 있습니다", "`--try <파일>` 을 쓰세요"):
            self.assertIn(needle, usage)

    def test_details_are_in_the_guides(self):
        before = section(guide("LIMITS.md"), "시작하기 전에")
        for needle in ("- **손실 변환입니다.**", "원본을 지운 뒤에는 되돌릴 수 없습니다", "`--delete-original`, `--delete-vr-original`",
                       "꺼져 있습니다", "종료 코드 2", "`_orig` 를 직접 확인한 뒤 손으로 지우세요", "issues/79", "**재생 기기를 확인하세요.**",
                       "**ffmpeg 6.1 이상**", "HDR 원본은 7.1 이상", "이런 원본은 지우지 마세요", "Dolby Vision, HDR10+", "투명(알파)",
                       "인터레이스", "데이터 트랙", "폐쇄 자막", "12비트 이상은 10비트로", "RGB 원본의 색", "비디오 트랙이 둘 이상인 파일"):
            self.assertIn(needle, before)
        delete = section(guide("ORIGINALS.md"), "원본을 지우기 전에")
        for needle in (f"이 버전({VERSION})에서는 `--delete-original` 이 꺼져 있어", "지운 원본은 되돌릴 수 없습니다", "1. 시험 실행",
                       "2. 기본 실행", "3. 결과 확인", "4. `_orig` 를 직접 확인한 뒤 지우기: 변환본과 짝이 맞는지 확인하고, 확인이 끝난 원본만 `D:\\Videos_orig` 에서 손으로 지웁니다.",
                       "`turned off in this version`",
                       "`WARNING: this run deletes files.`"):
            self.assertIn(needle, delete)
        options = section(guide("OPTIONS.md"), "옵션")
        for option in ("--delete-original", "--delete-vr-original"):
            self.assertIn(f"| `{option}` | 이 버전에서 사용 불가 |", options)
        limits = section(guide("LIMITS.md"), "알려진 제한")
        for issue in (58, 59, 61, 62, 65, 72, 74):
            self.assertIn(f"issues/{issue})", limits)

    def test_english_first_screen(self):
        """The English summary that was at the top of README.md is in README.en.md."""
        text = read(README_EN)
        top = text.split("\n## ")[0]
        for needle in ("Python script", "converts videos to AV1 (`.mkv`) to save disk space", "checks every output before it touches an original",
                       "`--delete-original` is turned off", "git clone https://github.com/djtutol/av1batch.git", "Python 3.8 or later",
                       "ffmpeg with an AV1 encoder", '--try "D:\\Videos\\clip.mp4"', "`av1batch-trial` folder beside it", "the original stays as it is"):
            self.assertIn(needle, top)
        before = section(text, "Before you start")
        for needle in ("The conversion is lossy", "cannot be brought back", "cannot play AV1 or MKV", "hours to days", "ffmpeg 6.1 or later",
                       "7.1 or later", "Dolby Vision and HDR10+", "transparency", "interlacing", "data tracks", "exit code 2",
                       "before it reads or changes anything", "`<folder>_orig`", "delete it by hand", "issues/79"):
            self.assertIn(needle, before)

    def test_this_version_is_the_manifests(self):
        """"이 버전(x.y.z)" and "this version (x.y.z)" name the version being released (.claude-plugin/plugin.json),
        so a release that bumps the manifests cannot leave a guide saying the delete option is off in an older one.
        A measurement's conditions ("av1batch 0.4.1" in OPTIONS.md) name the version measured and are not checked."""
        pattern = re.compile(r"(?:이 버전|this version) ?\((\d+\.\d+\.\d+)\)", re.I)
        found = {}
        for path in (README, README_EN, *(REPO / "docs" / name for name in GUIDES)):
            for named in pattern.findall(read(path)):
                found.setdefault(named, []).append(path.name)
        self.assertIn(VERSION, found)
        self.assertEqual(set(found), {VERSION}, found)


class Picture(unittest.TestCase):
    """The README's picture: the words of one real run, kept in docs/images/example-run.txt."""
    NS = "{http://www.w3.org/2000/svg}"

    def group(self, path, name):
        found = [g for g in ET.fromstring(read(REPO / path)).iter(self.NS + "g") if g.get("id") == name]
        self.assertEqual(len(found), 1, (path, name))
        return found[0]

    def test_output_lines_are_the_runs_own(self):
        run = [line.strip() for line in read(RUN).split("\n")]
        for path in (LIGHT, DARK):
            shown = ["".join(t.itertext()).strip() for t in self.group(path, "output").iter(self.NS + "text")]
            self.assertGreaterEqual(len(shown), 5)
            at = -1
            for line in shown:  # whole lines, in the run's order
                self.assertIn(line, run)
                self.assertGreater(run.index(line), at, line)
                at = run.index(line)
            self.assertTrue(any(line.startswith("Space this run") for line in shown), "#13: the space report")

    def films(self):
        """(before, after, percent) as the folder run printed them, one for each film."""
        return re.findall(r"^    done: ([\d.]+) -> ([\d.]+) GB \((\d+)%\)", read(RUN), re.M)

    def test_bars_are_drawn_to_the_runs_sizes(self):
        films = self.films()
        self.assertEqual(len(films), 2)
        for path in (LIGHT, DARK):
            for n, (before, after, percent) in enumerate(films, 1):
                with self.subTest(picture=path, film=n):
                    bars = self.group(path, f"film{n}")
                    a, b = (float(next(r for r in bars.iter(self.NS + "rect") if r.get("class") == c).get("width"))
                            for c in ("before", "after"))
                    self.assertAlmostEqual(b / a, float(after) / float(before), delta=0.01)
                    words = ["".join(t.itertext()) for t in bars.iter(self.NS + "text")]
                    self.assertIn(f"{before} → {after} GB (원본의 {percent}%)", words)
            self.assertIn("크게 달라요", "".join(self.group(path, "legend").itertext()))

    def test_light_and_dark_differ_only_in_color(self):
        light, dark = (re.sub(r"#[0-9a-f]{6}\b", "#", read(REPO / p)) for p in (LIGHT, DARK))
        self.assertEqual(light, dark)

    def test_readme_shows_both_with_words_and_conditions(self):
        top = read(README).split("\n## ")[0]
        self.assertIn(f'<source media="(prefers-color-scheme: dark)" srcset="{DARK}">', top)
        img = re.search(r'<img src="([^"]+)" width="\d+" alt="([^"]+)">', top)
        self.assertEqual(img[1], LIGHT)
        for before, after, percent in self.films():
            self.assertIn(f"{before} GB에서 {after} GB로(원본의 {percent}%)", img[2])
        caption = top[top.index("</picture>"):]
        for needle in ("Tears of Steel, Big Buck Bunny, CC BY 3.0", "변환한 뒤 남은 크기", "100에 가까울수록 원본과 비슷하게 보임", "대표값이 아니라",
                       "영상마다 달라요", "(docs/OPTIONS.md#실행-예)"):
            self.assertIn(needle, caption)

    def test_quality_scores_match_the_table(self):
        rows = re.findall(r"^\| (Tears of Steel|Big Buck Bunny),.*\| (\d+)% \| ([\d.]+) \|$", section(guide("OPTIONS.md"), "실행 예"), re.M)
        self.assertEqual([r[1] for r in rows], [f[2] for f in self.films()])
        self.assertIn(f"{rows[0][2]}와 {rows[1][2]}", read(README).split("\n## ")[0])

    def test_bit_rates_match_the_table(self):
        table = re.findall(r"^\| (?:Tears of Steel|Big Buck Bunny),.*\| H\.264 (\d+ Mbps), ", section(guide("OPTIONS.md"), "실행 예"), re.M)
        self.assertEqual(len(table), 2)
        for path in (LIGHT, DARK):
            for n, rate in enumerate(table, 1):
                self.assertIn(f"({rate})", "".join(self.group(path, f"film{n}").itertext()))
        self.assertEqual(re.findall(r"\d+ Mbps", read(README)), table)  # the picture's words for a screen reader

    def test_no_personal_path_in_the_recorded_run(self):
        for path in (RUN, REPO / LIGHT, REPO / DARK):
            self.assertNotRegex(read(path), r"(?i)[\\/]users[\\/]|[\\/]home[\\/]|appdata")


class Links(unittest.TestCase):
    @staticmethod
    def anchors(text):
        """The ids GitHub gives headings: lower case, only letters, digits, _, - and spaces kept, spaces to -."""
        seen, out = {}, set()
        for title in re.findall(r"^#{1,6} +(.+?) *$", outside_fences(text), re.M):
            title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
            slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
            n = seen.get(slug, 0)
            seen[slug] = n + 1
            out.add(f"{slug}-{n}" if n else slug)
        return out

    def test_relative_links_lead_somewhere(self):
        docs = [*REPO.glob("*.md"), *(REPO / "docs").rglob("*.md"), *(REPO / "skills").rglob("*.md")]
        checked = 0
        for doc in docs:
            text = re.sub(r"`[^`\n]*`", "", outside_fences(read(doc)))
            for link in re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|srcset)="([^"]+)"', text):
                if re.match(r"[a-z]+:", link):
                    continue
                path, _, anchor = unquote(link).partition("#")
                target = (doc.parent / path).resolve() if path else doc
                with self.subTest(doc=doc.name, link=link):
                    self.assertTrue(target.exists(), "no such file")
                    if anchor:
                        self.assertIn(anchor, self.anchors(read(target)), "no such section")
                checked += 1
        self.assertGreater(checked, 60)

    def test_sections_named_in_words(self):
        """The skill's files and the setup script name sections without a link: those sections are there."""
        refs = REPO / "skills" / "av1batch" / "references"
        self.assertIn('docs/ORIGINALS.md section "원본 되돌리기" / README.en.md "Restore an original"', read(refs / "originals.md"))
        self.assertIn('docs/INSTALL.md "환경별 설정" / README.en.md "Linux, WSL and macOS"', read(refs / "setup.md"))
        self.assertIn("see docs/INSTALL.md in the repository", read(REPO / "skills" / "av1batch" / "scripts" / "setup-windows.ps1"))
        for text, heading in ((guide("ORIGINALS.md"), "원본 되돌리기"), (guide("INSTALL.md"), "환경별 설정"),
                              (read(README_EN), "Restore an original"), (read(README_EN), "Linux, WSL and macOS")):
            self.assertTrue(section(text, heading).strip())


if __name__ == "__main__":
    unittest.main()
