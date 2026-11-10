import { AuxiliaryReviewPanel } from "./AuxiliaryReviewPanel";
import { useEffect, useState } from "react";
import { api, post } from "./api";
import type { Article, Content, Evidence, SourceDocument } from "./types";
import { ArticlePreview } from "./ArticleEditor";

type Candidate = {
  id: string;
  status: string;
  error: string | null;
  base_revision: number;
  applied_version: number | null;
  content: Content | null;
  sources: Evidence[];
};
function text(value: unknown): string {
  if (value == null) return "无";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(text).join("\n");
  return Object.entries(value as Record<string, unknown>)
    .filter(([k]) => !["evidence_ids", "type"].includes(k))
    .map(([, v]) => text(v))
    .join("\n");
}
function Difference({ before, after }: { before: Content; after: Content }) {
  const fields = {
    title: "标题",
    category: "类别",
    publisher: "发布机构",
    source_date: "发布日期",
    basis: "依据",
    summary: "首页摘要",
    reading: "解读",
    insight: "洞察",
  };
  const changed = Object.entries(fields).filter(
    ([key]) =>
      JSON.stringify(before[key as keyof Content]) !==
      JSON.stringify(after[key as keyof Content]),
  );
  return changed.length ? (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th>项目</th>
            <th>对照版本</th>
            <th>待审核内容</th>
          </tr>
        </thead>
        <tbody>
          {changed.map(([key, label]) => (
            <tr key={key}>
              <td>{label}</td>
              <td style={{ whiteSpace: "pre-wrap" }}>
                {text(before[key as keyof Content])}
              </td>
              <td style={{ whiteSpace: "pre-wrap" }}>
                {text(after[key as keyof Content])}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  ) : (
    <p>两个版本内容一致。</p>
  );
}
export function ReviewPanel({
  article,
  dirty,
  onApply,
}: {
  article: Article;
  dirty: boolean;
  onApply: (a: Article) => void;
}) {
  const [open, setOpen] = useState(false),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [doc, setDoc] = useState<SourceDocument | null>(null),
    [selected, setSelected] = useState<Evidence | null>(null);
  const [previous, setPrevious] = useState<Article | null>(null),
    [number, setNumber] = useState(article.published_version || 1);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [sourceId, setSourceId] = useState(
    article.sources[0]?.document_version_id || "",
  );
  const [nature, setNature] = useState(
    article.sources[0]?.nature || "independent",
  );
  async function load() {
    const r = await api<{ items: Candidate[] }>(
      `/admin/articles/${article.id}/candidates`,
    );
    setCandidates(r.items);
  }
  useEffect(() => {
    if (!open) return;
    let live = true;
    const refresh = () =>
      api<{ items: Candidate[] }>(`/admin/articles/${article.id}/candidates`)
        .then((r) => {
          if (live) setCandidates(r.items);
        })
        .catch((e) => {
          if (live) setError(e.message);
        });
    void refresh();
    const t = setInterval(refresh, 5000);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [open, article.id]);
  async function action(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card">
      <button onClick={() => setOpen(!open)}>
        {open ? "收起审核对照" : "原文、版本与候选稿"}
      </button>
      {open && (
        <>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <AuxiliaryReviewPanel article={article} dirty={dirty} />
          <h3>原文对照</h3>
          <div className="review-columns">
            <div>
              <label>
                原文证据
                <select
                  value={selected?.id || ""}
                  onChange={(e) => {
                    const selected = article.sources.find(
                      (s) => s.id === e.target.value,
                    );
                    if (!selected) return;
                    setSelected(selected);
                    setDoc(null);
                    void action(async () =>
                      setDoc(
                        await api<SourceDocument>(
                          `/admin/documents/${selected.document_version_id}`,
                        ),
                      ),
                    );
                  }}
                >
                  <option value="">选择证据位置</option>
                  {article.sources.map((e) => (
                    <option value={e.id} key={e.id}>
                      {e.claim.slice(0, 70)}
                    </option>
                  ))}
                </select>
              </label>
              {selected && (
                <>
                  <p>{selected.claim}</p>
                  <blockquote>{selected.quote}</blockquote>
                  <p>{selected.conditions}</p>
                  <a href={selected.url} target="_blank" rel="noreferrer">
                    查看原文
                  </a>
                </>
              )}
            </div>
            <div className="review-source">
              {doc && selected && (
                <>
                  <h4>{doc.title}</h4>
                  {doc.blocks
                    .slice(
                      Math.max(
                        0,
                        doc.blocks.findIndex(
                          (b) => b.id === selected.block_id,
                        ) - 1,
                      ),
                      doc.blocks.findIndex((b) => b.id === selected.block_id) +
                        2,
                    )
                    .map((b) => (
                      <div
                        key={b.id}
                        className={b.id === selected.block_id ? "notice" : ""}
                      >
                        <strong>{b.locator}</strong>
                        <p style={{ whiteSpace: "pre-wrap" }}>{b.text}</p>
                      </div>
                    ))}
                </>
              )}
            </div>
          </div>
          <h3>版本比较</h3>
          <div className="row">
            <label>
              对照版本
              <input
                type="number"
                min="1"
                max={article.version}
                value={number}
                onChange={(e) => setNumber(Number(e.target.value))}
              />
            </label>
            <button
              disabled={busy}
              onClick={() =>
                void action(async () =>
                  setPrevious(
                    await api<Article>(
                      `/admin/articles/${article.id}/versions/${number}`,
                    ),
                  ),
                )
              }
            >
              比较与当前草稿的差异
            </button>
          </div>
          {previous && (
            <Difference before={previous.content} after={article.content} />
          )}
          <h3>重新生成候选稿</h3>
          <label>
            原文版本
            <input
              value={sourceId}
              onChange={(e) => setSourceId(e.target.value)}
            />
          </label>
          <label>
            依据性质
            <select value={nature} onChange={(e) => setNature(e.target.value)}>
              <option value="paper">期刊论文</option>
              <option value="preprint">预印本</option>
              <option value="vendor">厂商自述</option>
              <option value="independent">独立资料</option>
            </select>
          </label>
          {dirty && (
            <p className="notice">请先保存当前修改，再生成或采用候选稿。</p>
          )}
          <button
            disabled={
              dirty ||
              busy ||
              !sourceId ||
              candidates.some((c) =>
                ["queued", "processing"].includes(c.status),
              )
            }
            onClick={() =>
              void action(async () => {
                await post(`/admin/articles/${article.id}/candidates`, {
                  expected_revision: article.revision,
                  document_version_id: sourceId,
                  category: article.content.category,
                  publisher: article.content.publisher,
                  nature,
                  request_key: crypto.randomUUID(),
                });
                await load();
              })
            }
          >
            生成候选稿
          </button>
          {candidates.map((c) => (
            <details key={c.id}>
              <summary>
                {c.applied_version
                  ? `已采用为版本 ${c.applied_version}`
                  : {
                      queued: "等待生成",
                      processing: "正在生成",
                      succeeded: "候选稿待审核",
                      failed: "生成失败",
                    }[c.status] || c.status}{" "}
                · 基于修订 {c.base_revision}
              </summary>
              {c.error && <p className="error">{c.error}</p>}
              {c.status === "failed" && (
                <button
                  disabled={busy}
                  onClick={() =>
                    void action(async () => {
                      await post(`/admin/generations/${c.id}/retry`, {});
                      await load();
                    })
                  }
                >
                  重试生成
                </button>
              )}
              {c.content && (
                <>
                  <Difference before={article.content} after={c.content} />
                  <ArticlePreview content={c.content} evidence={c.sources} />
                  <button
                    disabled={
                      dirty ||
                      busy ||
                      !!c.applied_version ||
                      c.base_revision !== article.revision
                    }
                    onClick={() =>
                      void action(async () => {
                        onApply(
                          await post<Article>(
                            `/admin/articles/${article.id}/candidates/${c.id}/apply`,
                            { expected_revision: article.revision },
                          ),
                        );
                        await load();
                      })
                    }
                  >
                    采用为待审核草稿
                  </button>
                  {c.base_revision !== article.revision &&
                    !c.applied_version && (
                      <p>
                        文章已有其他修改，保留此候选稿供比较，不能直接覆盖。
                      </p>
                    )}
                </>
              )}
            </details>
          ))}
        </>
      )}
    </section>
  );
}
