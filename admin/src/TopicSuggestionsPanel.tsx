import { useEffect, useState } from "react";
import { api, post } from "./api";
import { categories } from "./types";

type Evidence = {
  title: string;
  url: string;
  original_url: string | null;
  original_status: "verified" | "pending";
};

type SuggestionStatus = "pending" | "approved" | "dismissed";

type Suggestion = {
  id: string;
  title: string;
  reason: string;
  query: string;
  category: string;
  evidence: Evidence[];
  status: SuggestionStatus;
  search_id: string | null;
  created_at: string;
  reviewed_at: string | null;
};

type Result = {
  suggestions: Suggestion[];
  latest_run: {
    status: string;
    window_start: string;
    window_end: string;
    finished_at: string | null;
    error: string | null;
  } | null;
};

const path = "/admin/topic-suggestions";
const statuses: Record<SuggestionStatus, string> = {
  pending: "待确认",
  approved: "已确认跟踪",
  dismissed: "已忽略",
};
const runStatuses: Record<string, string> = {
  queued: "等待检查",
  running: "检查中",
  succeeded: "检查完成",
  failed: "检查失败",
};
const timeFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  dateStyle: "medium",
  timeStyle: "short",
});

function webUrl(value: string | null) {
  if (!value) return;
  try {
    const url = new URL(value);
    if (url.protocol === "https:" || url.protocol === "http:") return url.href;
  } catch {
    return;
  }
}

function Sources({ evidence }: { evidence: Evidence[] }) {
  if (evidence.length === 0) return <p className="muted">暂无核对材料</p>;
  return (
    <ul>
      {evidence.map((source) => {
        const reference = webUrl(source.url);
        const original = webUrl(source.original_url);
        return (
          <li key={`${source.url}:${source.title}`}>
            {reference ? (
              <a href={reference} target="_blank" rel="noreferrer">
                {source.title}
              </a>
            ) : (
              source.title
            )}{" "}
            <span className="muted">
              {source.original_status === "verified"
                ? "原文已归档"
                : "原文待核实"}
            </span>
            {original && original !== reference && (
              <a href={original} target="_blank" rel="noreferrer">
                {source.original_status === "verified"
                  ? "查看原文"
                  : "查看待核实链接"}
              </a>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function TopicSuggestionsPanel({
  onConfirm,
}: {
  onConfirm: () => Promise<void>;
}) {
  const [data, setData] = useState<Result | null>(null);
  const [queries, setQueries] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  async function refresh() {
    setLoading(true);
    setError("");
    try {
      setData(await api<Result>(path));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  async function review(suggestion: Suggestion, action: "confirm" | "dismiss") {
    setBusy(true);
    setError("");
    const query = (queries[suggestion.id] ?? suggestion.query).trim();
    const endpoint = `${path}/${suggestion.id}/${action}`;
    try {
      const update =
        action === "confirm"
          ? await post<Pick<Suggestion, "status" | "search_id">>(endpoint, {
              query,
            })
          : await api<void>(endpoint, { method: "POST" }).then(() => ({
              status: "dismissed" as const,
              search_id: null,
            }));
      setData(
        (current) =>
          current && {
            ...current,
            suggestions: current.suggestions.map((item) =>
              item.id === suggestion.id ? { ...item, ...update, query } : item,
            ),
          },
      );
      await Promise.all([
        refresh(),
        action === "confirm" ? onConfirm() : undefined,
      ]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const run = data?.latest_run;
  return (
    <section className="card" aria-labelledby="topic-suggestions-heading">
      <div className="row between">
        <h2 id="topic-suggestions-heading">主题建议</h2>
        <button disabled={loading || busy} onClick={() => void refresh()}>
          刷新主题建议
        </button>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {loading && !data && <p role="status">正在加载主题建议</p>}
      {run && (
        <p className="muted">
          最近检查（北京时间）{timeFormat.format(new Date(run.window_start))} 至{" "}
          {timeFormat.format(new Date(run.window_end))} ·{" "}
          {runStatuses[run.status] || "已记录"}
          {run.finished_at &&
            ` · ${timeFormat.format(new Date(run.finished_at))} 结束`}
        </p>
      )}
      {run?.error && (
        <p className="error" role="alert">
          {run.error}
        </p>
      )}
      {data && data.suggestions.length === 0 && (
        <p className="empty">{run ? "暂无主题建议" : "尚无主题检查记录"}</p>
      )}
      {data?.suggestions.map((suggestion) => {
        const query = queries[suggestion.id] ?? suggestion.query;
        return (
          <article className="source-row" key={suggestion.id}>
            <div className="grow">
              <h3>{suggestion.title}</h3>
              <p className="muted">
                {categories[suggestion.category]} ·{" "}
                {statuses[suggestion.status]}
              </p>
              <p>{suggestion.reason}</p>
              <Sources evidence={suggestion.evidence} />
              {suggestion.status === "pending" ? (
                <>
                  <label>
                    跟踪关键词
                    <input
                      maxLength={300}
                      value={query}
                      disabled={busy}
                      onChange={(e) =>
                        setQueries({
                          ...queries,
                          [suggestion.id]: e.target.value,
                        })
                      }
                    />
                  </label>
                  <p className="muted">
                    确认后启用定时搜索，稿件仍须经过原有审核才能发布。
                  </p>
                  <div className="row">
                    <button
                      className="primary"
                      disabled={busy || loading || query.trim().length < 3}
                      onClick={() => void review(suggestion, "confirm")}
                    >
                      确认并开始跟踪
                    </button>
                    <button
                      disabled={busy || loading}
                      onClick={() => void review(suggestion, "dismiss")}
                    >
                      忽略建议
                    </button>
                  </div>
                </>
              ) : (
                suggestion.status === "approved" && (
                  <p className="muted">搜索关键词 {suggestion.query}</p>
                )
              )}
            </div>
          </article>
        );
      })}
    </section>
  );
}
