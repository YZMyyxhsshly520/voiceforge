"""文档完整性测试：必需文档存在，且 Markdown 内部链接都能落到真实文件。"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/RUNBOOK.md",
    "docs/REQUIREMENTS.md",
    "docs/TEST-REPORT.md",
    "adapters/trae-pet.json",
)
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


class DocsTest(unittest.TestCase):
    def test_required_docs_exist(self) -> None:
        for name in REQUIRED:
            path = ROOT / name
            self.assertTrue(path.is_file(), f"缺少文档：{name}")
            self.assertGreater(path.stat().st_size, 200, f"文档内容过少：{name}")

    def test_local_markdown_links_resolve(self) -> None:
        checked = 0
        for path in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
            text = path.read_text(encoding="utf-8")
            for target in LINK.findall(text):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                relative = target.split("#", 1)[0]
                if not relative.endswith(".md"):
                    continue
                resolved = (path.parent / relative).resolve()
                self.assertTrue(resolved.is_file(), f"{path.name} 的链接失效：{target}")
                checked += 1
        self.assertGreater(checked, 5)

    def test_readme_covers_docs_index(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for name in ("ARCHITECTURE.md", "RUNBOOK.md", "REQUIREMENTS.md", "TEST-REPORT.md"):
            self.assertIn(name, readme)
        self.assertIn("http://127.0.0.1:8765/ui", readme)

    def test_diagrams_and_code_fences_are_balanced(self) -> None:
        files = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count("```") % 2, 0, f"{path.name} 的代码围栏不成对")
        self.assertIn("```mermaid", (ROOT / "README.md").read_text(encoding="utf-8"))
        architecture = (ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
        self.assertGreaterEqual(architecture.count("```mermaid"), 2)


if __name__ == "__main__":
    unittest.main()
