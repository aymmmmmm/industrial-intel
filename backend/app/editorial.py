"""Load trusted, category-specific editorial rules into the frozen generation prompt."""

import hashlib

from .config import PROJECT_ROOT

SKILL_ROOT = PROJECT_ROOT / "skills/industrial-intel-editor"
SKILL_VERSION = "0.2.1"
REFERENCES = {
    "analytics": "products.md",
    "platform": "products.md",
    "application": "products.md",
    "timeseries": "timeseries.md",
    "phm": "phm.md",
    "agent": "agents.md",
}


def instructions(category: str) -> str:
    files = ["SKILL.md", "references/" + REFERENCES[category], "references/diagrams.md"]
    parts = [
        "以下为已加载的编辑规范，无需读取外部文件。正文与可选图解共同生成并引用原文，按后续 API 输出约定保存。"
    ]
    for name in files:
        raw = (SKILL_ROOT / name).read_text()
        digest = hashlib.sha256(raw.encode()).hexdigest()
        parts.append(
            f"<editorial_rule file={name!r} version={SKILL_VERSION!r} sha256={digest!r}>\n{raw}\n</editorial_rule>"
        )
    return "\n".join(parts)
