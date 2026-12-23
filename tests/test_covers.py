import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class HeadlineCoverTest(unittest.TestCase):
    def test_new_issues_require_venue_metadata_and_acceptance_link(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "reports").mkdir()
            report = root / "reports/2026-12-25.md"
            base = "# 周报\n\n覆盖区间\n\n## 论文\n\n`2026-12-20` `OSDI 2026` `CCF A 类会议论文` `推理`\n\n"
            valid = base + "[录用依据](https://www.usenix.org/conference/osdi26)"
            journal = base.replace("OSDI", "TPDS").replace("会议论文", "期刊论文") + "[录用依据](https://doi.org/10.1234/journal)"
            command = ["node", ROOT / "build.mjs", "--missing-covers"]
            for story in (base + "无依据", valid.replace("OSDI 2026", "arXiv").replace("CCF A 类会议论文", "预印本 v1"),
                          valid.replace("OSDI 2026", "OSDI Workshop 2026"), valid.replace("OSDI 2026", "OSDI"),
                          base + "[录用依据](https://arxiv.org/abs/2612.00001)",
                          journal + " · [全文](https://arxiv.org/abs/2612.00001)",
                          journal.replace("10.1234/journal", "10.48550/arXiv.2612.00001")):
                report.write_text(story)
                result = subprocess.run(command, cwd=root, capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("官方录用依据", result.stderr)
            for story in (valid, journal):
                report.write_text(story)
                self.assertEqual(len(json.loads(subprocess.check_output(command, cwd=root))), 1)

    def test_per_edition_and_headline_with_stable_archive_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "reports").mkdir()
            (root / "assets/covers").mkdir(parents=True)
            for asset in ("site.css", "filter.js", "assets/favicon.svg", "assets/apple-touch-icon.png"):
                shutil.copy(ROOT / asset, root / asset)
            (root / "PROMPT.md").write_text("# 周报提示词")
            base = "# 周报\n\n覆盖区间\n"
            story = "\n## 同一头条\n\n`2026-11-20` `TRL` `已合并` `训练`\n\n打包微批次。\n\n> 图注：两组微批次。\n"
            for date in ("2026-11-20", "2026-11-23"):
                (root / "reports" / f"{date}.md").write_text(base + story)
            (root / "reports/2026-11-16.md").write_text(base)

            pending = ["node", ROOT / "build.mjs", "--missing-covers"]
            covers = json.loads(subprocess.check_output(pending, cwd=root))
            files = [item["file"] for item in covers]
            self.assertEqual(len(covers), 2)
            self.assertNotEqual(*files)
            build = ["node", ROOT / "build.mjs"]
            missing = subprocess.run(build, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn(files[0], missing.stderr)
            # A one-pixel lossless WebP.
            image = bytes.fromhex("524946461e000000574542505650384c110000002f0000000007d0fffef7bfff8188e87f0000")
            for file in files:
                (root / file).write_bytes(image)
            self.assertEqual(json.loads(subprocess.check_output(pending, cwd=root)), [])
            subprocess.run(build, cwd=root, check=True)
            for page, file in (("index.html", files[0]), ("weeks/2026-11-23/index.html", files[0]),
                               ("weeks/2026-11-20/index.html", files[1])):
                html = (root / "_site" / page).read_text()
                self.assertIn(file, html)
                self.assertIn("<figcaption>两组微批次。</figcaption>", html)
                self.assertEqual(html.count("两组微批次。"), 1)
            self.assertNotIn("cover-art", (root / "_site/weeks/2026-11-16/index.html").read_text())
            self.assertEqual((root / "_site/weeks/2026-11-23/2026-11-23.md").read_text(), base + story)
            (root / files[0]).write_bytes(image[:-1])
            invalid = subprocess.run(build, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("WebP", invalid.stderr)
            (root / "reports/2026-11-23.md").write_text(base + story.replace("同一头条", "新的头条"))
            changed = json.loads(subprocess.check_output(pending, cwd=root))
            self.assertEqual(len(changed), 1)
            self.assertNotIn(changed[0]["file"], files)
