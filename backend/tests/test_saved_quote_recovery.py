import pytest

from app import generation
from app.codex_provider import GenerationFailure
from test_generation import output


@pytest.mark.parametrize("quote,accepted", [("See Appendix H.", True), ("See Appendix I.", False)])
def test_quote_whitespace_is_restored_only_from_the_exact_original(parsed, quote, accepted):
    _, _, _, document, _ = parsed
    original = "See Appendix H ."
    blocks = [dict(document["blocks"][0], kind="paragraph", text=original), *document["blocks"][1:]]
    body = output(document)
    metadata = {key: body["content"][key] for key in ("category", "publisher")}
    source = {**document, **metadata, "published_date": body["content"]["source_date"], "blocks": blocks}
    body["evidence"][0]["quote"] = quote
    if not accepted:
        with pytest.raises(GenerationFailure) as rejected:
            generation.validate_for_save(body, source)
        assert rejected.value.code == "invalid_quote"
        return
    result, _, _ = generation.validate_for_save(body, source)
    assert result.evidence[0].quote == original
