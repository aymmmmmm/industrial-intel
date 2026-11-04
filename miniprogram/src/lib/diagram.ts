export interface DiagramNode {
  id: string;
  label: string;
  evidence_ids: string[];
}
export interface DiagramEdge {
  from: string;
  to: string;
  label: string;
  basis: "reported" | "inference";
  evidence_ids: string[];
}
export interface Diagram {
  kind: "flow" | "logic";
  title: string;
  caption: string;
  alt: string;
  nodes: DiagramNode[];
  edges: DiagramEdge[];
}

function wrap(text: string, width: number): string[] {
  const lines: string[] = [];
  let line = "",
    used = 0;
  for (const ch of text) {
    const w = /[\u0000-\u00ff]/.test(ch) ? 0.58 : 1;
    if (used + w > width && line) {
      lines.push(line);
      line = "";
      used = 0;
    }
    line += ch;
    used += w;
  }
  if (line) lines.push(line);
  return lines;
}

/** Fixed mobile-readable typography; wide diagrams scroll instead of shrinking text. */
export function layoutDiagram(graph: Diagram) {
  if (
    !graph ||
    graph.nodes.length < 3 ||
    graph.nodes.length > 6 ||
    graph.edges.length > 7
  )
    return null;
  const ids = new Set(graph.nodes.map((n) => n.id));
  if (
    ids.size !== graph.nodes.length ||
    graph.edges.some((e) => !ids.has(e.from) || !ids.has(e.to))
  )
    return null;
  const levels: Record<string, number> = {},
    pending = new Set(ids);
  for (let pass = 0; pass < graph.nodes.length && pending.size; pass++) {
    for (const id of Array.from(pending)) {
      const parents = graph.edges.filter((e) => e.to === id).map((e) => e.from);
      if (parents.every((p) => levels[p] !== undefined)) {
        levels[id] = parents.length
          ? Math.max(...parents.map((p) => levels[p])) + 1
          : 0;
        pending.delete(id);
      }
    }
  }
  if (pending.size) return null;
  const rows = Array.from(
    { length: Math.max(...Object.values(levels)) + 1 },
    (_, l) => graph.nodes.filter((n) => levels[n.id] === l),
  );
  const width = Math.max(640, ...rows.map((row) => row.length * 200 + 40));
  const nodes: Array<
    DiagramNode & {
      x: number;
      y: number;
      width: number;
      height: number;
      lines: string[];
    }
  > = [];
  let y = 24;
  for (const [rowIndex, row] of rows.entries()) {
    const boxWidth = row.length === 1 ? 420 : 180;
    const start = (width - (row.length * boxWidth + (row.length - 1) * 20)) / 2;
    const lines = row.map((n) => wrap(n.label, (boxWidth - 28) / 26));
    const height = Math.max(96, ...lines.map((l) => l.length * 34 + 32));
    row.forEach((n, i) =>
      nodes.push({
        ...n,
        x: start + i * (boxWidth + 20),
        y,
        width: boxWidth,
        height,
        lines: lines[i],
      }),
    );
    const nextLabels = graph.edges.filter(e => levels[e.to] === rowIndex + 1)
      .map(e => wrap(e.label + (e.basis === "inference" ? "（条件推断）" : ""), 7).length * 28 + 62);
    y += height + (rowIndex === rows.length - 1 ? 24 : Math.max(90, ...nextLabels));
  }
  const edges = graph.edges.map((e, i) => {
    const a = nodes.find((n) => n.id === e.from)!,
      b = nodes.find((n) => n.id === e.to)!;
    const x1 = a.x + a.width / 2,
      x2 = b.x + b.width / 2,
      y1 = a.y + a.height,
      y2 = b.y;
    const short = levels[e.to] === levels[e.from] + 1;
    const mid = y1 + 18 + i * 2;
    const lane = 8 + i * 5;
    const points = short
      ? [
          [x1, y1],
          [x1, mid],
          [x2, mid],
          [x2, y2 - 8],
        ]
      : [
          [x1, y1],
          [x1, mid],
          [lane, mid],
          [lane, y2 - 170],
          [x2, y2 - 170],
          [x2, y2 - 8],
        ];
    const segments = points.slice(1).map((p, j) => ({
      x: Math.min(points[j][0], p[0]),
      y: Math.min(points[j][1], p[1]),
      width: Math.max(2, Math.abs(points[j][0] - p[0])),
      height: Math.max(2, Math.abs(points[j][1] - p[1])),
      horizontal: points[j][1] === p[1],
    }));
    const lines = wrap(
      e.label + (e.basis === "inference" ? "（条件推断）" : ""),
      7,
    );
    return {
      ...e,
      id: "edge-" + i,
      points: points.map((p) => p.join(",")).join(" "),
      segments,
      arrowX: x2,
      arrowY: y2,
      labelX: x2 - 94,
      labelY: y2 - (lines.length * 28 + 12) - 24,
      labelWidth: 188,
      labelHeight: lines.length * 28 + 12,
      lines,
    };
  });
  return { width, height: y, nodes, edges };
}
