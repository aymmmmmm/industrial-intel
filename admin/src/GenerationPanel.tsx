import { useEffect, useState } from "react";
import { api, post } from "./api";
import { categories, natures } from "./types";
import type { Page, SourceDocument } from "./types";

type GenerationTask = {
  id: string;
  status: string;
  model: string;
  reasoning_effort: string;
  attempts: number;
  progress?: {
    mode: string;
    sections_total: number;
    sections_complete: number;
    api_calls: number;
  } | null;
  article_id: string | null;
  error: string | null;
  prompt_hash: string;
  usage: Record<string, number> | null;
  validation: { warnings: string[] } | null;
};
const states: Record<string, string> = {
  queued: "等待生成",
  processing: "正在生成",
  succeeded: "已保存待审核草稿",
  failed: "生成失败",
};

export function GenerationPanel({
  doc,
  onOpenArticle,
}: {
  doc: SourceDocument;
  onOpenArticle: (id: string) => void;
}) {
  const [task, setTask] = useState<GenerationTask | null>(null);
  const [category, setCategory] = useState("platform");
  const [publisher, setPublisher] = useState("");
  const [nature, setNature] = useState("vendor");
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [requestKey] = useState(() => crypto.randomUUID());
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const result = await api<Page<GenerationTask>>(
          `/admin/generations?document_version_id=${doc.id}`,
        );
        if (active) {
          setTask(result.items[0] || null);
          setLoaded(true);
        }
      } catch (e) {
        if (active) setError((e as Error).message);
      }
    }
    refresh();
    const timer = window.setInterval(refresh, 4000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [doc.id]);
  async function submit(retry: boolean) {
    setBusy(true);
    setError("");
    try {
      const result =
        retry && task
          ? await post<GenerationTask>(
              `/admin/generations/${task.id}/retry`,
              {},
            )
          : await post<GenerationTask>("/admin/generations", {
              document_version_id: doc.id,
              category,
              publisher,
              nature,
              request_key: requestKey,
            });
      setTask(result);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card generation-panel" aria-label="解读与洞察生成">
      <div className="row between">
        <h2>解读与洞察</h2>
        {task && (
          <span className={`badge ${task.status}`}>{states[task.status]}</span>
        )}
      </div>
      {task?.progress?.mode === "sections" && (
        <p>
          全文分段证据：已完成 {task.progress.sections_complete} /{" "}
          {task.progress.sections_total} 段；全部完成后综合生成文章。
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!loaded ? (
        <p>正在读取生成记录…</p>
      ) : !task ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit(false);
          }}
        >
          <label>
            文章类别
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              {Object.entries(categories).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            发布机构
            <input
              required
              maxLength={250}
              value={publisher}
              onChange={(e) => setPublisher(e.target.value)}
            />
          </label>
          <label>
            原文性质
            <select value={nature} onChange={(e) => setNature(e.target.value)}>
              {Object.entries(natures).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <button className="primary" disabled={busy || !publisher.trim()}>
            生成待审核草稿
          </button>
        </form>
      ) : (
        <>
          {task.error && (
            <p className="error" role="alert">
              {task.error}
            </p>
          )}
          {task.status === "processing" && (
            <p className="muted">正在整理原文证据、解读与行业洞察。</p>
          )}
          {task.article_id && (
            <button
              className="primary"
              onClick={() => onOpenArticle(task.article_id!)}
            >
              打开待审核草稿
            </button>
          )}
          {["failed", "queued"].includes(task.status) && (
            <button
              disabled={busy || task.attempts >= 3}
              onClick={() => submit(true)}
            >
              {task.status === "failed"
                ? "重新生成（再次使用额度）"
                : "重新提交等待任务"}
            </button>
          )}
          {task.validation?.warnings.map((w) => (
            <p className="notice" key={w}>
              {w}
            </p>
          ))}
          <details>
            <summary>生成详情</summary>
            <p>
              {task.model} ·{" "}
              {task.reasoning_effort === "medium" ? "中等推理" : "轻度推理"} ·
              已启动 {task.attempts} 次
            </p>
            <p>任务编号：{task.id}</p>
            <p className="url">输入校验值：{task.prompt_hash}</p>
            <p>
              输入词元：{task.usage?.input_tokens ?? "未返回"} · 输出词元：
              {task.usage?.output_tokens ?? "未返回"}
            </p>
          </details>
        </>
      )}
    </section>
  );
}
