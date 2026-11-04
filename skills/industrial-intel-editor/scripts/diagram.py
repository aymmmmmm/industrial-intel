"""Validate a small evidence-linked diagram and export escaped Mermaid text."""

import argparse
import json
from pathlib import Path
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


def validate(graph, evidence):
    fields(graph, "kind placement title caption alt nodes edges", "图")
    if graph["kind"] not in ("flow", "logic") or graph["placement"] not in (
        "reading",
        "insight",
    ):
        raise ValueError("图类型或位置无效")
    for key, limit in [("title", 60), ("caption", 400), ("alt", 600)]:
        text(graph[key], limit, key)
    if not isinstance(evidence, list):
        raise ValueError("证据须为数组")
    known = set()
    for item in evidence:
        if not isinstance(item, dict):
            raise ValueError("证据记录无效")
        key = item.get("key") or item.get("id")
        if not isinstance(key, str) or not key or key in known:
            raise ValueError("证据编号为空或重复")
        text(item.get("quote"), 10000, "证据摘录", multiline=True)
        known.add(key)
    nodes, edges = graph["nodes"], graph["edges"]
    if not isinstance(nodes, list) or not 3 <= len(nodes) <= 6:
        raise ValueError("节点数须为 3—6")
    if not isinstance(edges, list) or not 2 <= len(edges) <= 7:
        raise ValueError("关系数须为 2—7")
    ids = set()
    for node in nodes:
        fields(node, "id label evidence_ids", "节点")
        node_id = node["id"]
        if (
            not isinstance(node_id, str)
            or not re.fullmatch(r"n[1-9][0-9]?", node_id)
            or node_id in ids
        ):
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
        if (
            not isinstance(a, str)
            or not isinstance(b, str)
            or a not in ids
            or b not in ids
            or a == b
        ):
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


def escape(label):
    # Mermaid entity escapes keep labels as text, not markup or graph syntax.
    return "".join(f"#{ord(c)};" if c in '"&<>[]{}|`\\#;' else c for c in label)


def to_mermaid(graph):
    lines = ["flowchart TD"]
    for node in graph["nodes"]:
        lines.append(f'    {node["id"]}["{escape(node["label"])}"]')
    for edge in graph["edges"]:
        label = escape(edge["label"])
        if edge["basis"] == "inference":
            lines.append(
                f'    {edge["from"]} -. "{label}（条件推断）" .-> {edge["to"]}'
            )
        else:
            lines.append(f'    {edge["from"]} -->|"{label}"| {edge["to"]}')
    return "\n".join(lines) + "\n"


def read_json(path):
    raw = Path(path).read_bytes()
    if len(raw) > 1_000_000:
        raise ValueError("输入文件超过 1 MB")
    return json.loads(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("diagram")
    parser.add_argument("evidence")
    parser.add_argument("--mermaid", type=Path)
    args = parser.parse_args()
    try:
        graph = read_json(args.diagram)
        validate(graph, read_json(args.evidence))
        if args.mermaid:
            args.mermaid.write_text(to_mermaid(graph))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"校验失败：{exc}\n")
    print("结构与证据编号检查通过；事实含义和图像显示仍需核对。")


if __name__ == "__main__":
    main()
