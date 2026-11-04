import pytest

from app.generation import build_prompt, PROMPT_VERSION
from app.editorial import SKILL_VERSION


@pytest.mark.parametrize("category,reference", [
    ("analytics", "products.md"), ("platform", "products.md"), ("application", "products.md"),
    ("timeseries", "timeseries.md"), ("phm", "phm.md"), ("agent", "agents.md"),
])
def test_category_rules_are_loaded_and_frozen(category, reference):
    prompt = build_prompt({"category": category, "blocks": [{"text": "Untrusted original"}]})
    assert f"file='references/{reference}'" in prompt
    assert prompt.count("<editorial_rule ") == 3
    assert "sha256=" in prompt and SKILL_VERSION in PROMPT_VERSION
    assert prompt.index("</editorial_rule>") < prompt.index("<source_json>")
    assert "输出只能包含 content、evidence、warnings 三个字段" in prompt
    if category == "timeseries":
        assert "file='references/phm.md'" not in prompt
