import { useEffect, useState } from "react";
import { api, post } from "./api";
import type { Article, SourceDocument } from "./types";
type Finding = {
  severity: string;
  kind?: "fact" | "wording";
  section: string;
  claim: string;
  explanation: string;
  suggested_change: string;
  evidence: { document_version_id: string; block_id: string; quote: string }[];
};
type Review = {
  id: string;
  version: number;
  status: string;
  attempts: number;
  stale: boolean;
  can_retry: boolean;
  error: string | null;
  result: { summary: string; issues: Finding[] } | null;
  model: string;
};
export function AuxiliaryReviewPanel({
  article,
  dirty,
}: {
  article: Article;
  dirty: boolean;
}) {
  const [items, setItems] = useState<Review[]>([]),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [doc, setDoc] = useState<SourceDocument | null>(null),
    [blockId, setBlockId] = useState("");
  useEffect(() => {
    let live = true;
    setItems([]);
    setDoc(null);
    setError("");
    const load = () =>
      api<{ items: Review[] }>(
        `/admin/articles/${article.id}/auxiliary-reviews`,
      )
        .then((r) => {
          if (live) {
            setItems(r.items);
            setError("");
          }
        })
        .catch((e) => {
          if (live) setError(e.message);
        });
    void load();
    const timer = setInterval(load, 5000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [article.id, article.version]);
  const current = items.find((r) => r.version === article.version);
  async function request(retry = false) {
    setBusy(true);
    setError("");
    try {
      const result = await post<Review>(
        `/admin/articles/${article.id}/auxiliary-reviews`,
        { expected_revision: article.revision, retry },
      );
      setItems((old) => [result, ...old.filter((r) => r.id !== result.id)]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card">
      <h3>原文辅助审核</h3>
      <p className="muted">
        发现问题的版本留待处理；未发现问题的版本仍需满足当前自动发布策略。
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {dirty && <p>正文有未保存的修改，保存后才能审核当前内容。</p>}
      {!current && (
        <button disabled={busy || dirty} onClick={() => void request()}>
          审核当前版本
        </button>
      )}
      {items.map((r) => (
        <div key={r.id} className="auxiliary-review-item">
          <h4>
            版本 {r.version} ·{" "}
            {
              (
                {
                  queued: "等待审核",
                  processing: "审核中",
                  succeeded: "审核完成",
                  failed: "审核失败",
                } as Record<string, string>
              )[r.status]
            }
          </h4>
          {(r.stale || r.version !== article.version) && (
            <p className="notice">文章已修改，此结果不适用于当前版本。</p>
          )}
          {r.error && <p className="error">{r.error}</p>}
          {r.can_retry && r.version === article.version && (
            <button disabled={busy || dirty} onClick={() => void request(true)}>
              重试一次
            </button>
          )}
          {r.result && (
            <>
              <p>{r.result.summary}</p>
              {r.result.issues.length === 0 && (
                <p>
                  本次检查未指出具体问题。是否进入排期以“选题排期”中的版本、日期和相关性检查为准。
                </p>
              )}
              {r.result.issues.map((issue, index) => (
                <div className="card" key={index}>
                  <h4>
                    {issue.severity === "blocking" ? "需修改" : "需核对"} ·{" "}
                    {issue.kind === "wording" ? "表述" : "事实"} ·{" "}
                    {
                      (
                        {
                          metadata: "来源信息",
                          summary: "摘要",
                          reading: "解读",
                          insight: "洞察",
                          diagram: "图解",
                        } as Record<string, string>
                      )[issue.section]
                    }
                  </h4>
                  <blockquote>{issue.claim}</blockquote>
                  <p>{issue.explanation}</p>
                  <p>建议：{issue.suggested_change}</p>
                  {issue.evidence.map((e, i) => (
                    <div key={i}>
                      <blockquote>{e.quote}</blockquote>
                      <button
                        onClick={async () => {
                          try {
                            setDoc(
                              await api<SourceDocument>(
                                `/admin/documents/${e.document_version_id}`,
                              ),
                            );
                            setBlockId(e.block_id);
                          } catch (error) {
                            setError((error as Error).message);
                          }
                        }}
                      >
                        查看原文位置
                      </button>
                    </div>
                  ))}
                </div>
              ))}
            </>
          )}
        </div>
      ))}
      {doc && (
        <details open>
          <summary>{doc.title}</summary>
          <a href={doc.final_url} target="_blank" rel="noreferrer">
            打开原文
          </a>
          {doc.blocks
            .filter((b) => b.id === blockId)
            .map((b) => (
              <div key={b.id}>
                <strong>{b.locator}</strong>
                <p style={{ whiteSpace: "pre-wrap" }}>{b.text}</p>
              </div>
            ))}
        </details>
      )}
    </section>
  );
}
