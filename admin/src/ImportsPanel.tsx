import { useEffect, useRef, useState } from "react";
import { GenerationPanel } from "./GenerationPanel";
import { api, post } from "./api";
import { natures, statusNames } from "./types";
import type {
  Evidence,
  ImportTask,
  Page,
  SourceBlock,
  SourceDocument,
} from "./types";

export function ImportsPanel({
  onDraft,
  onOpenArticle,
  initialDocumentId,
}: {
  initialDocumentId?: string | null;
  onOpenArticle: (id: string) => void;
  onDraft: (doc: SourceDocument) => void;
}) {
  const [tasks, setTasks] = useState<Page<ImportTask>>({ items: [], total: 0 });
  const [offset, setOffset] = useState(0);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [doc, setDoc] = useState<SourceDocument | null>(null);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [block, setBlock] = useState<SourceBlock | null>(null);
  const [quote, setQuote] = useState("");
  const [claim, setClaim] = useState("");
  const [nature, setNature] = useState("vendor");
  const [conditions, setConditions] = useState("");
  const requestSerial = useRef(0);
  async function load() {
    setTasks(
      await api<Page<ImportTask>>(`/admin/imports?offset=${offset}&limit=20`),
    );
  }
  useEffect(() => {
    let active = true;
    const refresh = () =>
      api<Page<ImportTask>>(`/admin/imports?offset=${offset}&limit=20`)
        .then((data) => {
          if (active) setTasks(data);
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    refresh();
    const timer = window.setInterval(refresh, 4000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [offset]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function openDocument(id: string) {
    const serial = ++requestSerial.current;
    await run(async () => {
      const [nextDoc, nextEvidence] = await Promise.all([
        api<SourceDocument>(`/admin/documents/${id}`),
        api<Page<Evidence>>(`/admin/evidence?document_version_id=${id}`),
      ]);
      if (serial !== requestSerial.current) return;
      setDoc(nextDoc);
      setEvidence(nextEvidence.items);
      setBlock(null);
      setClaim("");
      setQuote("");
    });
  }
  useEffect(() => {
    if (initialDocumentId) void openDocument(initialDocumentId);
  }, [initialDocumentId]);

  function selectBlock(next: SourceBlock) {
    setBlock(next);
    setQuote(next.text.slice(0, 300));
    setClaim("");
    setConditions("");
  }

  return (
    <>
      <div className="page-title">
        <div>
          <h1>原文导入</h1>
          <p>{tasks.total} 个导入任务 · 网页与 PDF</p>
        </div>
        <button onClick={() => run(load)} disabled={busy}>
          刷新
        </button>
      </div>
      <form
        className="card import-form"
        onSubmit={(e) => {
          e.preventDefault();
          run(async () => {
            await post("/admin/imports", {
              url,
              request_key: crypto.randomUUID(),
            });
            setUrl("");
            await load();
          });
        }}
      >
        <label className="grow">
          原文链接
          <input
            aria-label="原文链接"
            type="url"
            required
            placeholder="https://…"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
        </label>
        <button className="primary" disabled={busy || !url.trim()}>
          导入原文
        </button>
      </form>
      {error && (
        <div role="alert" className="error">
          {error}
        </div>
      )}
      <div className="import-layout">
        <div className="card task-list">
          <h2>处理记录</h2>
          {!tasks.items.length && <div className="empty">暂无导入记录</div>}
          {tasks.items.map((t) => (
            <div
              className={`task ${t.version_id === doc?.id ? "selected" : ""}`}
              key={t.id}
              data-task-id={t.id}
            >
              <div className="row between">
                <span className={`badge ${t.status}`}>
                  {statusNames[t.status]}
                </span>
                <time>
                  {new Date(t.created_at).toLocaleString("zh-CN", {
                    hour12: false,
                  })}
                </time>
              </div>
              <div className="url">{t.url}</div>
              {t.error && <p className="task-error">{t.error}</p>}
              <div className="row between">
                <span className="muted">已处理 {t.attempts} 次</span>
                {t.version_id ? (
                  <button
                    className="text-button"
                    onClick={() => openDocument(t.version_id!)}
                  >
                    查看原文
                  </button>
                ) : (
                  ["failed", "queued"].includes(t.status) && (
                    <button
                      disabled={busy || t.attempts >= 3}
                      onClick={() =>
                        run(async () => {
                          await post(`/admin/imports/${t.id}/retry`, {});
                          await load();
                        })
                      }
                    >
                      重新提交
                    </button>
                  )
                )}
              </div>
            </div>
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
              disabled={offset + 20 >= tasks.total}
              onClick={() => setOffset((v) => v + 20)}
            >
              下一页
            </button>
          </div>
        </div>
        <div className="document-column">
          {!doc ? (
            <div className="card empty large">尚未打开原文</div>
          ) : (
            <>
              <div className="card document-head">
                <div className="eyebrow">原文解析结果</div>
                <h2>{doc.title}</h2>
                <a href={doc.final_url} target="_blank" rel="noreferrer">
                  {doc.final_url}
                </a>
                <p className="muted">
                  来源日期：{doc.published_date || "未知"} · {doc.blocks.length}{" "}
                  个正文块
                </p>
                {doc.warnings.map((w) => (
                  <div className="notice" key={w}>
                    {w}
                  </div>
                ))}
                <button onClick={() => onDraft(doc)}>整理为文章</button>
              </div>
              <GenerationPanel
                key={doc.id}
                doc={doc}
                onOpenArticle={onOpenArticle}
              />
              {block && (
                <form
                  className="card evidence-form"
                  onSubmit={(e) => {
                    e.preventDefault();
                    run(async () => {
                      const created = await post<Evidence>("/admin/evidence", {
                        document_version_id: doc.id,
                        block_id: block.id,
                        quote,
                        claim,
                        nature,
                        conditions,
                      });
                      setEvidence((old) => [created, ...old]);
                      setBlock(null);
                    });
                  }}
                >
                  <div className="row between">
                    <h2>保存证据 · {block.locator}</h2>
                    <button type="button" onClick={() => setBlock(null)}>
                      取消
                    </button>
                  </div>
                  <label>
                    原文摘录
                    <textarea
                      required
                      value={quote}
                      onChange={(e) => setQuote(e.target.value)}
                      rows={4}
                    />
                  </label>
                  <label>
                    支持的事实
                    <textarea
                      required
                      value={claim}
                      onChange={(e) => setClaim(e.target.value)}
                      rows={2}
                    />
                  </label>
                  <label>
                    证据性质
                    <select
                      value={nature}
                      onChange={(e) => setNature(e.target.value)}
                    >
                      {Object.entries(natures).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    适用条件与限制
                    <textarea
                      value={conditions}
                      onChange={(e) => setConditions(e.target.value)}
                      rows={2}
                    />
                  </label>
                  <button className="primary" disabled={busy}>
                    保存证据
                  </button>
                </form>
              )}
              {evidence.length > 0 && (
                <div className="card">
                  <h2>已整理证据 · {evidence.length}</h2>
                  {evidence.map((e) => (
                    <div className="evidence-item" key={e.id}>
                      <span className="badge">{natures[e.nature]}</span>
                      <strong>{e.claim}</strong>
                      <p>{e.quote}</p>
                      <small>
                        {e.locator}
                        {e.conditions && ` · ${e.conditions}`}
                      </small>
                    </div>
                  ))}
                </div>
              )}
              <div className="card source-body">
                {doc.blocks.map((b) => (
                  <section key={b.id} className="source-block">
                    <div className="row between">
                      <span className="muted">{b.locator}</span>
                      <button
                        className="text-button"
                        onClick={() => selectBlock(b)}
                      >
                        提取证据
                      </button>
                    </div>
                    {b.rows ? (
                      <div className="table-scroll">
                        <table>
                          <tbody>
                            {b.rows.map((r, i) => (
                              <tr key={i}>
                                {r.map((c, j) => (
                                  <td key={j}>{c}</td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p>{b.text}</p>
                    )}
                  </section>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </>
  );
}
