"""Search published reader text on the main service and the public replica."""


# 小程序按四个阅读方向浏览，每个方向包含一个或多个文章类别。
DIRECTIONS = {
    "agent": ("agent",),
    "software": ("analytics", "platform"),
    "timeseries": ("timeseries", "phm"),
    "cases": ("application",),
}


def alias_topic_ids(term, rules):
    if not term:
        return set()
    return {rule["id"] for rule in rules if any(term in alias.casefold() for alias in rule["terms"])}


def article_terms(content):
    for key in ("title", "publisher", "source_date", "basis"):
        yield content.get(key)
    summary = content.get("summary", {})
    yield summary.get("reading")
    yield summary.get("insight")
    for key in ("reading", "insight"):
        section = content.get(key, {})
        yield section.get("lead")
        for block in section.get("blocks", []):
            yield block.get("text")
            if block.get("type") == "list":
                yield from block.get("items", [])
            if block.get("type") == "table":
                yield from block.get("headers", [])
                for row in block.get("rows", []):
                    yield from row
        diagram = section.get("diagram")
        if diagram:
            for field in ("title", "caption", "alt"):
                yield diagram.get(field)
            for element in (*diagram.get("nodes", []), *diagram.get("edges", [])):
                yield element.get("label")


def article_matches(term, content, topics, alias_ids):
    if any(topic["id"] in alias_ids or term in topic["name"].casefold() for topic in topics):
        return True
    return any(isinstance(value, str) and term in value.casefold() for value in article_terms(content))
