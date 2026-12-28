import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def _h2_headings(text: str) -> list[str]:
    in_code = False
    headings = []
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if not in_code and line.startswith("## "):
            headings.append(line[3:].strip())
    return headings


def _code_blocks(text: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"```bash\n(.*?)```", text, flags=re.DOTALL)]


class ReadmeParityTest(unittest.TestCase):
    def test_language_switchers_on_first_line(self) -> None:
        en_first = _read("README.md").splitlines()[0]
        cs_first = _read("README.cs.md").splitlines()[0]
        self.assertIn("English", en_first)
        self.assertIn("README.cs.md", en_first)
        self.assertIn("README.md", cs_first)
        self.assertIn("Česky", cs_first)

    def test_h2_headings_count_matches(self) -> None:
        en_h2 = _h2_headings(_read("README.md"))
        cs_h2 = _h2_headings(_read("README.cs.md"))
        self.assertEqual(len(en_h2), len(cs_h2), f"EN={en_h2} CS={cs_h2}")
        self.assertGreaterEqual(len(en_h2), 8)

    def test_bash_command_blocks_match_exactly(self) -> None:
        en_blocks = _code_blocks(_read("README.md"))
        cs_blocks = _code_blocks(_read("README.cs.md"))
        self.assertEqual(en_blocks, cs_blocks)


if __name__ == "__main__":
    unittest.main()
