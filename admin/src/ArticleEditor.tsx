import { ReviewPanel } from "./ReviewPanel";
import { DiagramEditor, DiagramView } from "./Diagram";
import { useEffect, useState } from "react";
import { api, post } from "./api";
import {
  blankBlock,
  blankContent,
  categories,
  natures,
  statusNames,
} from "./types";
import type {
  Article,
  Block,
  Checks,
  Content,
  Evidence,
  Page,
  Section,
  SourceDocument,
} from "./types";

export function ContentBlocks({
  blocks,
  evidence,
}: {
  blocks: Block[];
  evidence: Evidence[];
}) {
  function renderBlock(b: Block, i: number) {
    return (
      <div key={i}>
        {b.type !== "paragraph" && b.text.trim() && <p>{b.text}</p>}
        {b.type === "paragraph" ? (
          <p>{b.text}</p>
        ) : b.type === "list" ? (
          <ul>
            {b.items.map((x, j) => (
              <li key={j}>{x}</li>
            ))}
          </ul>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {b.headers.map((x, j) => (
                    <th key={j}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {b.rows.map((r, k) => (
                  <tr key={k}>
                    {r.map((x, j) => (
                      <td key={j}>{x}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {b.evidence_ids.map((id) => {
          const e = evidence.find((x) => x.id === id);
          return (
            e && (
              <details className="citation" key={id}>
                <summary>
                  {e.source_title} · {e.locator}
                </summary>
                <p>{e.quote}</p>
                <a href={e.url} target="_blank" rel="noreferrer">
                  原文链接 ↗
                </a>
              </details>
            )
          );
        })}
      </div>
    );
  }
  return <>{blocks.map(renderBlock)}</>;
}

export function ArticlePreview({
  content,
  evidence,
}: {
  content: Content;
  evidence: Evidence[];
}) {
  return (
    <article className="article-preview">
      <div className="eyebrow">
        {categories[content.category]} · {content.source_date || "日期未知"} ·{" "}
        {content.publisher}
      </div>
      <h1>{content.title}</h1>
      <span className="badge">{content.basis}</span>
      {(["reading", "insight"] as const).map((key) => (
        <section className={key} key={key}>
          <h2>{key === "reading" ? "解读" : "洞察"}</h2>
          <p className="lead">{content[key].lead}</p>
          <DiagramView graph={content[key].diagram} evidence={evidence} />
          <ContentBlocks blocks={content[key].blocks} evidence={evidence} />
        </section>
      ))}
    </article>
  );
}

export function SectionEditor({
  allowDiagram = true,
  section,
  label,
  evidence,
  onChange,
}: {
  allowDiagram?: boolean;
  section: Section;
  label: string;
  evidence: Evidence[];
  onChange: (section: Section) => void;
}) {
  const update = (index: number, patch: Partial<Block>) =>
    onChange({
      ...section,
      blocks: section.blocks.map((b, i) =>
        i === index ? { ...b, ...patch } : b,
      ),
    });
  return (
    <section
      className={`section-editor ${label === "洞察" ? "insight" : "reading"}`}
    >
      <h2>{label}</h2>
      <label>
        一句话{label}
        <textarea
          aria-label={`一句话${label}`}
          value={section.lead}
          onChange={(e) => onChange({ ...section, lead: e.target.value })}
          rows={2}
        />
      </label>
      {allowDiagram && (
        <DiagramEditor
          value={section.diagram}
          evidence={evidence}
          onChange={(diagram) => onChange({ ...section, diagram })}
        />
      )}
      {section.blocks.map((b, i) => (
        <div className="block-editor" key={i}>
          <div className="row between">
            <strong>
              {label}正文 {i + 1}
            </strong>
            <div className="row">
              <select
                aria-label={`${label}正文 ${i + 1} 类型`}
                value={b.type}
                onChange={(e) =>
                  update(i, {
                    type: e.target.value as Block["type"],
                    ...(e.target.value === "table" && !b.headers.length
                      ? { headers: ["项目", "说明"], rows: [["", ""]] }
                      : {}),
                  })
                }
              >
                <option value="paragraph">段落</option>
                <option value="list">列表</option>
                <option value="table">表格</option>
              </select>
              <button
                type="button"
                onClick={() =>
                  onChange({
                    ...section,
                    blocks: section.blocks.filter((_, j) => j !== i),
                  })
                }
              >
                删除
              </button>
            </div>
          </div>
          {b.type === "paragraph" && (
            <textarea
              aria-label={`${label}正文 ${i + 1}`}
              value={b.text}
              onChange={(e) => update(i, { text: e.target.value })}
              rows={5}
            />
          )}
          {b.type !== "paragraph" && (
            <label>
              {b.type === "table" ? "表格说明" : "列表说明"}
              <textarea
                aria-label={`${label}正文 ${i + 1} 说明`}
                value={b.text}
                onChange={(e) => update(i, { text: e.target.value })}
                rows={3}
              />
            </label>
          )}
          {b.type === "list" && (
            <label>
              每行一项
              <textarea
                value={b.items.join("\n")}
                onChange={(e) =>
                  update(i, { items: e.target.value.split("\n") })
                }
                rows={5}
              />
            </label>
          )}
          {b.type === "table" && (
            <>
              <div className="table-scroll">
                <table className="table-input">
                  <thead>
                    <tr>
                      {b.headers.map((h, j) => (
                        <th key={j}>
                          <input
                            aria-label={`表头 ${j + 1}`}
                            value={h}
                            onChange={(e) =>
                              update(i, {
                                headers: b.headers.map((x, k) =>
                                  k === j ? e.target.value : x,
                                ),
                              })
                            }
                          />
                        </th>
                      ))}
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r, k) => (
                      <tr key={k}>
                        {r.map((cell, j) => (
                          <td key={j}>
                            <input
                              aria-label={`第 ${k + 1} 行第 ${j + 1} 列`}
                              value={cell}
                              onChange={(e) =>
                                update(i, {
                                  rows: b.rows.map((row, n) =>
                                    n === k
                                      ? row.map((x, m) =>
                                          m === j ? e.target.value : x,
                                        )
                                      : row,
                                  ),
                                })
                              }
                            />
                          </td>
                        ))}
                        <td>
                          <button
                            type="button"
                            onClick={() =>
                              update(i, {
                                rows: b.rows.filter((_, n) => n !== k),
                              })
                            }
                          >
                            删行
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="row">
                <button
                  type="button"
                  onClick={() =>
                    update(i, { rows: [...b.rows, b.headers.map(() => "")] })
                  }
                >
                  添加行
                </button>
                <button
                  type="button"
                  disabled={b.headers.length >= 12}
                  onClick={() =>
                    update(i, {
                      headers: [...b.headers, ""],
                      rows: b.rows.map((r) => [...r, ""]),
                    })
                  }
                >
                  添加列
                </button>
                <button
                  type="button"
                  disabled={b.headers.length <= 1}
                  onClick={() =>
                    update(i, {
                      headers: b.headers.slice(0, -1),
                      rows: b.rows.map((r) => r.slice(0, -1)),
                    })
                  }
                >
                  删除末列
                </button>
              </div>
            </>
          )}
          <details className="evidence-picker">
            <summary>原文证据 · 已选 {b.evidence_ids.length} 条</summary>
            {!evidence.length && (
              <p className="muted">暂无证据，请先从导入的原文中整理。</p>
            )}
            {evidence.map((e) => (
              <label className="checkbox" key={e.id}>
                <input
                  type="checkbox"
                  checked={b.evidence_ids.includes(e.id)}
                  onChange={(ev) =>
                    update(i, {
                      evidence_ids: ev.target.checked
                        ? [...b.evidence_ids, e.id]
                        : b.evidence_ids.filter((x) => x !== e.id),
                    })
                  }
                />
                <span>
                  {e.claim}
                  <small>
                    {natures[e.nature]} · {e.locator} · {e.source_title}
                  </small>
                </span>
              </label>
            ))}
          </details>
        </div>
      ))}
      <button
        type="button"
        onClick={() =>
          onChange({ ...section, blocks: [...section.blocks, blankBlock()] })
        }
      >
        ＋ 添加正文块
      </button>
    </section>
  );
}

export function ArticleEditor({
  seed,
  initialArticleId,
  onDirty,
}: {
  seed: SourceDocument | null;
  initialArticleId?: string | null;
  onDirty: (dirty: boolean) => void;
}) {
  const [articles, setArticles] = useState<Page<Article>>({
    items: [],
    total: 0,
  });
  const [offset, setOffset] = useState(0);
  const [current, setCurrent] = useState<Article | null>(null);
  const [content, setContent] = useState<Content | null>(
    seed
      ? {
          ...blankContent(),
          title: seed.title,
          source_date: seed.published_date,
          publisher: new URL(seed.final_url).hostname,
        }
      : null,
  );
  const [eventKey, setEventKey] = useState(seed?.final_url || "");
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [dirty, setDirty] = useState(!!seed);
  const [preview, setPreview] = useState(false);
  const [checks, setChecks] = useState<Checks | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  async function load() {
    setArticles(
      await api<Page<Article>>(`/admin/articles?offset=${offset}&limit=20`),
    );
  }
  useEffect(() => {
    load().catch((e) => setError(e.message));
  }, [offset]);
  useEffect(() => {
    // Load all evidence pages so older saved citations remain selectable.
    let active = true;
    (async () => {
      const result: Evidence[] = [];
      let more = true;
      while (more) {
        const page = await api<Page<Evidence>>(
          `/admin/evidence?limit=100&offset=${result.length}`,
        );
        result.push(...page.items);
        more = result.length < page.total;
      }
      if (active) setEvidence(result);
    })().catch((e) => {
      if (active) setError(e.message);
    });
    return () => {
      active = false;
    };
  }, []);
  useEffect(() => {
    onDirty(dirty);
  }, [dirty, onDirty]);
  useEffect(() => {
    if (!initialArticleId) return;
    let active = true;
    api<Article>(`/admin/articles/${initialArticleId}`)
      .then((article) => {
        if (active) {
          apply(article);
          setEventKey(article.event_key || "");
        }
      })
      .catch((e) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [initialArticleId]);
  const change = (next: Content) => {
    setContent(next);
    setDirty(true);
    setReviewed(false);
    setChecks(null);
    setMessage("");
  };
  const mayLeave = () =>
    !dirty || window.confirm("有未保存的修改，是否放弃这些修改？");
  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function apply(article: Article) {
    setCurrent(article);
    setContent(article.content);
    setEvidence((pool) => [
      ...pool.filter((e) => !article.sources.some((s) => s.id === e.id)),
      ...article.sources,
    ]);
    setDirty(false);
    setReviewed(false);
    setChecks(null);
  }
  async function save() {
    if (!content) return;
    await run(async () => {
      const result = current
        ? await api<Article>(`/admin/articles/${current.id}`, {
            method: "PUT",
            body: JSON.stringify({
              expected_revision: current.revision,
              content,
            }),
          })
        : await post<Article>("/admin/articles", {
            event_key: eventKey,
            content,
          });
      apply(result);
      setMessage("草稿已保存");
      await load();
    });
  }
  return (
    <>
      <div className="page-title">
        <div>
          <h1>文章管理</h1>
          <p>{articles.total} 篇文章 · 解读与洞察</p>
        </div>
        <button
          className="primary"
          onClick={() => {
            if (mayLeave()) {
              setCurrent(null);
              setContent(blankContent());
              setEventKey("");
              setDirty(true);
              setChecks(null);
              setReviewed(false);
              setPreview(false);
              setError("");
            }
          }}
        >
          新建文章
        </button>
      </div>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {message && (
        <div className="success" role="status">
          {message}
        </div>
      )}
      <div className="article-layout">
        <aside className="card article-list">
          <h2>全部文章</h2>
          {!articles.items.length && <div className="empty">暂无文章</div>}
          {articles.items.map((a) => (
            <button
              key={a.id}
              className={`article-list-row ${current?.id === a.id ? "selected" : ""}`}
              onClick={() => {
                if (mayLeave())
                  run(async () => {
                    const fresh = await api<Article>(`/admin/articles/${a.id}`);
                    apply(fresh);
                    setEventKey(fresh.event_key || "");
                    setPreview(false);
                  });
              }}
            >
              <span className={`badge ${a.status}`}>
                {statusNames[a.status]}
              </span>
              <strong>{a.content.title}</strong>
              <small>{categories[a.content.category]}</small>
            </button>
          ))}
          <div className="pagination">
            <button
              disabled={!offset}
              onClick={() => setOffset((v) => Math.max(0, v - 20))}
            >
              上一页
            </button>
            <span>{Math.floor(offset / 20) + 1}</span>
            <button
              disabled={offset + 20 >= articles.total}
              onClick={() => setOffset((v) => v + 20)}
            >
              下一页
            </button>
          </div>
        </aside>
        <div>
          {!content ? (
            <div className="card empty large">尚未打开文章</div>
          ) : (
            <>
              <div className="card editor-bar">
                <div>
                  <span className={`badge ${current?.status || "draft"}`}>
                    {current ? statusNames[current.status] : "新文章"}
                  </span>
                  <span className="muted">
                    {dirty ? " 有未保存修改" : ` 当前版本 ${current?.version}`}
                    {current?.published_version
                      ? ` · 已发布版本 ${current.published_version}`
                      : ""}
                  </span>
                </div>
                <div className="row">
                  <button onClick={() => setPreview((v) => !v)}>
                    {preview ? "返回编辑" : "预览文章"}
                  </button>
                  <button
                    className="primary"
                    onClick={save}
                    disabled={
                      busy ||
                      !dirty ||
                      !content.title.trim() ||
                      (!current && !eventKey.trim())
                    }
                  >
                    保存草稿
                  </button>
                </div>
              </div>
              {current?.status === "published" && (
                <p className="notice">
                  成员继续阅读已发布版本；草稿修改在重新发布后才生效。
                </p>
              )}
              {current && (
                <ReviewPanel
                  key={current.id}
                  article={current}
                  dirty={dirty}
                  onApply={apply}
                />
              )}
              {preview ? (
                <div className="card">
                  <ArticlePreview content={content} evidence={evidence} />
                </div>
              ) : (
                <div className="card editor-form">
                  <label>
                    文章标题
                    <input
                      aria-label="文章标题"
                      value={content.title}
                      onChange={(e) =>
                        change({ ...content, title: e.target.value })
                      }
                    />
                  </label>
                  {!current && (
                    <label>
                      事件标识（原文链接、DOI 或产品版本）
                      <input
                        aria-label="事件标识"
                        value={eventKey}
                        onChange={(e) => {
                          setEventKey(e.target.value);
                          setDirty(true);
                        }}
                        placeholder="同一事件使用相同标识"
                      />
                    </label>
                  )}
                  <div className="form-grid">
                    <label>
                      主要类别
                      <select
                        value={content.category}
                        onChange={(e) =>
                          change({ ...content, category: e.target.value })
                        }
                      >
                        {Object.entries(categories).map(([k, v]) => (
                          <option key={k} value={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      发布机构或期刊
                      <input
                        value={content.publisher}
                        onChange={(e) =>
                          change({ ...content, publisher: e.target.value })
                        }
                      />
                    </label>
                    <label>
                      原始发布日期
                      <input
                        type="date"
                        value={content.source_date || ""}
                        onChange={(e) =>
                          change({
                            ...content,
                            source_date: e.target.value || null,
                          })
                        }
                      />
                    </label>
                    <label>
                      证据性质说明
                      <input
                        value={content.basis}
                        onChange={(e) =>
                          change({ ...content, basis: e.target.value })
                        }
                        placeholder="例如：依据期刊论文全文"
                      />
                    </label>
                  </div>
                  <div className="short-summaries">
                    <h2>首页短摘要</h2>
                    <label>
                      短版解读
                      <textarea
                        value={content.summary.reading}
                        onChange={(e) =>
                          change({
                            ...content,
                            summary: {
                              ...content.summary,
                              reading: e.target.value,
                            },
                          })
                        }
                        rows={2}
                      />
                    </label>
                    <label>
                      短版洞察
                      <textarea
                        value={content.summary.insight}
                        onChange={(e) =>
                          change({
                            ...content,
                            summary: {
                              ...content.summary,
                              insight: e.target.value,
                            },
                          })
                        }
                        rows={2}
                      />
                    </label>
                  </div>
                  <SectionEditor
                    section={content.reading}
                    label="解读"
                    evidence={evidence}
                    onChange={(reading) => change({ ...content, reading })}
                  />
                  <SectionEditor
                    section={content.insight}
                    label="洞察"
                    evidence={evidence}
                    onChange={(insight) => change({ ...content, insight })}
                  />
                </div>
              )}
              {current && (
                <div className="card publish-panel">
                  <h2>发布检查</h2>
                  <button
                    disabled={busy || dirty}
                    onClick={() =>
                      run(async () =>
                        setChecks(
                          await api<Checks>(
                            `/admin/articles/${current.id}/checks`,
                          ),
                        ),
                      )
                    }
                  >
                    检查已保存的文章
                  </button>
                  {checks && (
                    <>
                      <div
                        className={checks.errors.length ? "error" : "success"}
                      >
                        {checks.errors.length
                          ? checks.errors.map((e) => <p key={e}>{e}</p>)
                          : "结构与引用完整性检查通过"}
                      </div>
                      {checks.warnings.map((w) => (
                        <p className="notice" key={w}>
                          {w}
                        </p>
                      ))}
                    </>
                  )}
                  <label className="checkbox review-check">
                    <input
                      type="checkbox"
                      checked={reviewed}
                      onChange={(e) => setReviewed(e.target.checked)}
                    />
                    <span>已人工核对事实、数字、实验条件及洞察的适用边界</span>
                  </label>
                  <div className="row">
                    <button
                      className="primary"
                      disabled={
                        busy ||
                        dirty ||
                        !checks ||
                        checks.errors.length > 0 ||
                        !reviewed
                      }
                      onClick={() =>
                        run(async () => {
                          apply(
                            await post<Article>(
                              `/admin/articles/${current.id}/publish`,
                              {
                                expected_revision: current.revision,
                                evidence_reviewed: reviewed,
                              },
                            ),
                          );
                          setMessage("文章已发布，团队成员可以阅读");
                          await load();
                        })
                      }
                    >
                      发布给团队
                    </button>
                    {current.status === "published" && (
                      <button
                        className="danger"
                        disabled={busy || dirty}
                        onClick={() => {
                          if (
                            window.confirm(
                              "撤回后，团队成员将无法读取这篇文章。是否继续？",
                            )
                          )
                            run(async () => {
                              apply(
                                await post<Article>(
                                  `/admin/articles/${current.id}/withdraw`,
                                  { expected_revision: current.revision },
                                ),
                              );
                              setMessage("文章已撤回");
                              await load();
                            });
                        }}
                      >
                        撤回文章
                      </button>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </>
  );
}
