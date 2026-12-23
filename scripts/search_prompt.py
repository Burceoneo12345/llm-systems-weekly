"""Search inputs from the Markdown prompt published on the weekly board."""
import re
from pathlib import Path


PROMPT_PATH = Path(__file__).resolve().parents[1] / "PROMPT.md"
prompt = PROMPT_PATH.read_text(encoding="utf-8")
size = re.search(r"每期\s*(\d+)\s*条", prompt.partition("\n## 如何筛选和写作\n")[2])
if not size:
    raise ValueError("PROMPT.md 的写作规则缺少每期目标条数")
ISSUE_SIZE = int(size[1])
method = prompt.partition("\n## 检索方法\n")[2].split("\n## ", 1)[0]
CATEGORIES = tuple(dict.fromkeys(re.findall(r"\b([a-z][a-z-]+)\.([A-Z]{2})\b", method, re.ASCII)))

venue_lines = re.findall(r"^- A 类(?:会议主会|期刊).*$", method, re.M)
# A conference can have an official list before it has an OpenAlex source ID.
CONFERENCES = [
    re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", name.strip())
    for line in venue_lines if line.startswith("- A 类会议主会包括")
    for name in line.partition("包括")[2].rstrip("。").split("、") if name.strip()
]
CCF_A_VENUES = {
    source_id: label for label, source_id in
    re.findall(r"\[([^\]\n]+)\]\(https://openalex\.org/(S\d+)\)", "\n".join(venue_lines))
}
if not CONFERENCES:
    raise ValueError("PROMPT.md 的检索方法缺少 A 类会议主会来源")

rows = dict(re.findall(r"^\|[ \t]*([^|\n]+?)[ \t]*\|[ \t]*([^|\n]+?)[ \t]*\|[ \t]*$", method, re.M))
KEYWORDS = {}
for dimension in ("数值格式", "训练环节", "推理环节", "硬件与生态"):
    terms = [term.strip() for term in re.split(r"[、，,]", rows.get(dimension, "")) if term.strip()]
    if not terms:
        raise ValueError(f"PROMPT.md 的关键词表缺少{dimension}")
    phrases = [r"[\s_-]+".join(re.escape(word) for word in re.split(r"[\s_-]+", term)) for term in terms]
    KEYWORDS[dimension] = re.compile(r"(?<![a-z0-9])(?:" + "|".join(phrases) + r")(?![a-z0-9])", re.I | re.ASCII)
