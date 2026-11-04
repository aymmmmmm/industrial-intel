"""Validate bounded, evidence-linked flow and logic diagrams."""

import re


def fields(value, expected, context):
    if not isinstance(value, dict) or set(value) != set(expected.split()):
        raise ValueError(f"{context}: 字段不符合约定")


def text(value, limit, context, multiline=False):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{context}: 文本为空或过长")
    if any(ord(c) < 32 and not (multiline and c in "\n\r\t") for c in value):
        raise ValueError(f"{context}: 不允许控制字符")


def references(value, known):
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        raise ValueError("每个节点和关系需要 1—10 个证据编号")
    if any(not isinstance(k, str) or k not in known for k in value):
        raise ValueError("存在未知证据编号")
    if len(value) != len(set(value)):
        raise ValueError("证据编号重复")


def validate_graph(graph):
    fields(graph, "kind title caption alt nodes edges", "图")
    if graph["kind"] not in ("flow", "logic"):
        raise ValueError("图类型或位置无效")
    for key, limit in [("title", 60), ("caption", 400), ("alt", 600)]:
        text(graph[key], limit, key)
    known = {key for item in graph["nodes"] + graph["edges"] for key in item["evidence_ids"]}
    nodes, edges = graph["nodes"], graph["edges"]
    if not isinstance(nodes, list) or not 3 <= len(nodes) <= 6:
        raise ValueError("节点数须为 3—6")
    if not isinstance(edges, list) or not 2 <= len(edges) <= 7:
        raise ValueError("关系数须为 2—7")
    ids = set()
    for node in nodes:
        fields(node, "id label evidence_ids", "节点")
        node_id = node["id"]
        if not isinstance(node_id, str) or not re.fullmatch(r"n[1-9][0-9]?", node_id) or node_id in ids:
            raise ValueError("节点编号应唯一，格式为 n1、n2 等")
        ids.add(node_id)
        text(node["label"], 28, "节点标签")
        references(node["evidence_ids"], known)
    adjacent = {k: set() for k in ids}
    outgoing = {k: set() for k in ids}
    pairs = set()
    for edge in edges:
        fields(edge, "from to label basis evidence_ids", "关系")
        a, b = edge["from"], edge["to"]
        if not isinstance(a, str) or not isinstance(b, str) or a not in ids or b not in ids or a == b:
            raise ValueError("关系引用无效节点")
        if (a, b) in pairs:
            raise ValueError("关系重复")
        pairs.add((a, b))
        text(edge["label"], 24, "关系标签")
        if edge["basis"] not in ("reported", "inference"):
            raise ValueError("关系依据类型无效")
        if graph["kind"] == "flow" and edge["basis"] != "reported":
            raise ValueError("流程图不能混入未经原文报告的关系")
        references(edge["evidence_ids"], known)
        adjacent[a].add(b)
        adjacent[b].add(a)
        outgoing[a].add(b)
    seen, stack = set(), [nodes[0]["id"]]
    while stack:
        k = stack.pop()
        if k not in seen:
            seen.add(k)
            stack.extend(adjacent[k] - seen)
    if seen != ids:
        raise ValueError("存在不连通的节点")
    active, done = set(), set()

    def visit(k):
        if k in active:
            raise ValueError("首版简图不支持循环，请提炼一个阶段")
        if k in done:
            return
        active.add(k)
        for nxt in outgoing[k]:
            visit(nxt)
        active.remove(k)
        done.add(k)

    for node_id in ids:
        visit(node_id)


def reference_groups(content):
    """Yield mutable evidence lists from text and diagrams for validation and ID mapping."""
    for key in ("reading", "insight"):
        section = content[key]
        for block in section["blocks"]:
            yield block
        graph = section.get("diagram")
        if graph:
            yield from graph["nodes"]
            yield from graph["edges"]
