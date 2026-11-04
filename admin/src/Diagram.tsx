import { layoutDiagram } from "../../miniprogram/src/lib/diagram";
import type { Diagram, Evidence } from "./types";

export function DiagramView({
  graph,
  evidence,
}: {
  graph?: Diagram | null;
  evidence: Evidence[];
}) {
  if (!graph) return null;
  const layout = layoutDiagram(graph);
  const refs = new Set(
    [...graph.nodes, ...graph.edges].flatMap((n) => n.evidence_ids),
  );
  return (
    <figure className="article-diagram">
      <figcaption>{graph.title}</figcaption>
      {layout && (
        <div className="diagram-scroll">
          <svg
            viewBox={`0 0 ${layout.width} ${layout.height}`}
            style={{ width: layout.width / 2, minWidth: layout.width / 2 }}
            role="img"
            aria-label={graph.alt}
          >
            {layout.edges.map((e) => (
              <g key={e.id}>
                <polyline
                  points={e.points}
                  fill="none"
                  stroke={e.basis === "inference" ? "#a87932" : "#6584ad"}
                  strokeWidth="2"
                  strokeDasharray={e.basis === "inference" ? "8 6" : undefined}
                />
                <path
                  d={`M ${e.arrowX - 7} ${e.arrowY - 10} L ${e.arrowX} ${e.arrowY} L ${e.arrowX + 7} ${e.arrowY - 10}`}
                  fill="#6584ad"
                />
                <rect
                  x={e.labelX}
                  y={e.labelY}
                  width={e.labelWidth}
                  height={e.labelHeight}
                  fill="#f7f9fc"
                />
                {e.lines.map((line, i) => (
                  <text
                    key={i}
                    x={e.arrowX}
                    y={e.labelY + 25 + i * 28}
                    textAnchor="middle"
                    fontSize="24"
                    fill={e.basis === "inference" ? "#8b6226" : "#50647f"}
                  >
                    {line}
                  </text>
                ))}
              </g>
            ))}
            {layout.nodes.map((n) => (
              <g key={n.id}>
                <rect
                  x={n.x}
                  y={n.y}
                  width={n.width}
                  height={n.height}
                  rx="12"
                  fill="#fff"
                  stroke="#7295c4"
                  strokeWidth="2"
                />
                {n.lines.map((line, i) => (
                  <text
                    key={i}
                    x={n.x + n.width / 2}
                    y={n.y + (n.height - n.lines.length * 34) / 2 + 26 + i * 34}
                    textAnchor="middle"
                    fontSize="26"
                    fill="#203d63"
                  >
                    {line}
                  </text>
                ))}
              </g>
            ))}
          </svg>
        </div>
      )}
      <p>{graph.caption}</p>
      <details>
        <summary>文字说明</summary>
        <p>{graph.alt}</p>
      </details>
      <details>
        <summary>图中原文依据 · {refs.size} 条</summary>
        {[...refs].map((id) => {
          const e = evidence.find((x) => x.id === id);
          return e ? (
            <div key={id}>
              <p>{e.quote}</p>
              <a href={e.url} target="_blank" rel="noreferrer">
                {e.source_title} · {e.locator}
              </a>
            </div>
          ) : (
            <p key={id} role="alert">
              证据引用不存在
            </p>
          );
        })}
      </details>
    </figure>
  );
}

export function DiagramEditor({
  value,
  evidence,
  onChange,
}: {
  value?: Diagram | null;
  evidence: Evidence[];
  onChange: (value: Diagram | null) => void;
}) {
  const initial = (): Diagram => ({
    kind: "flow",
    title: "",
    caption: "",
    alt: "",
    nodes: [1, 2, 3].map((i) => ({ id: "n" + i, label: "", evidence_ids: [] })),
    edges: [1, 2].map((i) => ({
      from: "n" + i,
      to: "n" + (i + 1),
      label: "",
      basis: "reported",
      evidence_ids: [],
    })),
  });
  if (!value)
    return (
      <button type="button" onClick={() => onChange(initial())}>
        ＋ 添加图解
      </button>
    );
  const patch = (p: Partial<Diagram>) => onChange({ ...value, ...p });
  const picker = (ids: string[], set: (ids: string[]) => void) => (
    <details>
      <summary>原文依据 · 已选 {ids.length} 条</summary>
      {evidence.map((e) => (
        <label className="checkbox" key={e.id}>
          <input
            type="checkbox"
            checked={ids.includes(e.id)}
            onChange={(ev) =>
              set(
                ev.target.checked
                  ? [...ids, e.id]
                  : ids.filter((x) => x !== e.id),
              )
            }
          />
          <span>
            {e.claim}
            <small>
              {e.source_title} · {e.locator}
            </small>
          </span>
        </label>
      ))}
    </details>
  );
  return (
    <div className="diagram-editor">
      <div className="row between">
        <h3>图解</h3>
        <button type="button" onClick={() => onChange(null)}>
          删除图解
        </button>
      </div>
      <label>
        图标题
        <input
          value={value.title}
          maxLength={60}
          onChange={(e) => patch({ title: e.target.value })}
        />
      </label>
      <label>
        类型
        <select
          value={value.kind}
          onChange={(e) => patch({ kind: e.target.value as Diagram["kind"] })}
        >
          <option value="flow">流程图</option>
          <option value="logic">逻辑图</option>
        </select>
      </label>
      <label>
        图注与适用条件
        <textarea
          value={value.caption}
          maxLength={400}
          onChange={(e) => patch({ caption: e.target.value })}
        />
      </label>
      <label>
        文字说明
        <textarea
          value={value.alt}
          maxLength={600}
          onChange={(e) => patch({ alt: e.target.value })}
        />
      </label>
      {value.nodes.map((n, i) => (
        <div className="block-editor" key={n.id}>
          <label>
            节点 {i + 1}
            <input
              value={n.label}
              maxLength={28}
              onChange={(e) =>
                patch({
                  nodes: value.nodes.map((x, j) =>
                    j === i ? { ...x, label: e.target.value } : x,
                  ),
                })
              }
            />
          </label>
          {picker(n.evidence_ids, (ids) =>
            patch({
              nodes: value.nodes.map((x, j) =>
                j === i ? { ...x, evidence_ids: ids } : x,
              ),
            }),
          )}
          <button
            type="button"
            disabled={value.nodes.length <= 3}
            onClick={() =>
              patch({
                nodes: value.nodes.filter((x) => x.id !== n.id),
                edges: value.edges.filter(
                  (e) => e.from !== n.id && e.to !== n.id,
                ),
              })
            }
          >
            删除节点及其连线
          </button>
        </div>
      ))}
      <button
        type="button"
        disabled={value.nodes.length >= 6}
        onClick={() => {
          const id = Array.from({ length: 99 }, (_, i) => "n" + (i + 1)).find(
            (id) => !value.nodes.some((n) => n.id === id),
          )!;
          patch({
            nodes: [...value.nodes, { id, label: "", evidence_ids: [] }],
          });
        }}
      >
        ＋ 添加节点
      </button>
      {value.edges.map((edge, i) => (
        <div className="block-editor" key={i}>
          <div className="row">
            <label>
              起点
              <select
                value={edge.from}
                onChange={(e) =>
                  patch({
                    edges: value.edges.map((x, j) =>
                      j === i ? { ...x, from: e.target.value } : x,
                    ),
                  })
                }
              >
                {value.nodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.label || "未命名节点"}
                  </option>
                ))}
              </select>
            </label>
            <label>
              终点
              <select
                value={edge.to}
                onChange={(e) =>
                  patch({
                    edges: value.edges.map((x, j) =>
                      j === i ? { ...x, to: e.target.value } : x,
                    ),
                  })
                }
              >
                {value.nodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.label || "未命名节点"}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label>
            关系说明
            <input
              value={edge.label}
              maxLength={24}
              onChange={(e) =>
                patch({
                  edges: value.edges.map((x, j) =>
                    j === i ? { ...x, label: e.target.value } : x,
                  ),
                })
              }
            />
          </label>
          <label>
            关系依据
            <select
              value={edge.basis}
              onChange={(e) =>
                patch({
                  edges: value.edges.map((x, j) =>
                    j === i
                      ? {
                          ...x,
                          basis: e.target.value as "reported" | "inference",
                        }
                      : x,
                  ),
                })
              }
            >
              <option value="reported">原文报告</option>
              <option value="inference">条件推断（逻辑图）</option>
            </select>
          </label>
          {picker(edge.evidence_ids, (ids) =>
            patch({
              edges: value.edges.map((x, j) =>
                j === i ? { ...x, evidence_ids: ids } : x,
              ),
            }),
          )}
          <button
            type="button"
            disabled={value.edges.length <= 2}
            onClick={() =>
              patch({ edges: value.edges.filter((_, j) => i !== j) })
            }
          >
            删除连线
          </button>
        </div>
      ))}
      <button
        type="button"
        disabled={value.edges.length >= 7}
        onClick={() =>
          patch({
            edges: [
              ...value.edges,
              {
                from: value.nodes[0].id,
                to: value.nodes[1].id,
                label: "",
                basis: "reported",
                evidence_ids: [],
              },
            ],
          })
        }
      >
        ＋ 添加连线
      </button>
      <DiagramView graph={value} evidence={evidence} />
    </div>
  );
}
