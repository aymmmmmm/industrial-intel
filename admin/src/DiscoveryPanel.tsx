import { useEffect, useState } from "react";
import { api, post } from "./api";
import { TopicSuggestionsPanel } from "./TopicSuggestionsPanel";
import { categories } from "./types";
type Search = {
  id: string;
  query: string;
  category: string;
  provider: string;
  enabled: boolean;
  status: string;
  error: string | null;
  checked_at: string | null;
};
type Candidate = {
  id: string;
  search_id: string;
  title: string;
  url: string;
  status: string;
  listed_date: string | null;
  import_id: string | null;
  import_status: string | null;
  review_note: string;
};
type Data = { searches: Search[]; candidates: Candidate[]; total: number };
export function DiscoveryPanel() {
  const [data, setData] = useState<Data | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [query, setQuery] = useState(""),
    [category, setCategory] = useState("platform"),
    [provider, setProvider] = useState("bing"),
    [status, setStatus] = useState("pending"),
    [offset, setOffset] = useState(0),
    [notes, setNotes] = useState<Record<string, string>>({}),
    [publishers, setPublishers] = useState<Record<string, string>>({}),
    [listings, setListings] = useState<Record<string, string>>({}),
    [links, setLinks] = useState<Record<string, string>>({});
  async function load() {
    setData(
      await api<Data>(
        `/admin/discovery?status=${status}&offset=${offset}&limit=50`,
      ),
    );
  }
  useEffect(() => {
    void load().catch((e) => setError(e.message));
  }, [status, offset]);
  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await fn();
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <h1>新来源发现</h1>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <TopicSuggestionsPanel onConfirm={load} />
      <section className="card">
        <div className="row">
          <input
            aria-label="发现关键词"
            placeholder="产品类别、技术方向或新厂商"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value)}
          >
            {Object.entries(categories).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
          >
            <option value="bing">Bing 新闻搜索</option>
            <option value="gdelt">GDELT 近七日新闻</option>
            <option value="google_news">Google News 近七日新闻</option>
          </select>
          <button
            disabled={busy || query.trim().length < 3}
            onClick={() =>
              void act(async () => {
                await post("/admin/discovery/searches", {
                  query,
                  category,
                  provider,
                  enabled: true,
                });
                setQuery("");
              })
            }
          >
            添加搜索
          </button>
          <button disabled={busy} onClick={() => void act(load)}>
            刷新
          </button>
        </div>
        <p className="muted">
          正常每十二小时检查一次，失败后延后重试。搜索时间不等于原文发布日期；新闻报道需追溯厂商公告或论文原文。
        </p>
        <table>
          <thead>
            <tr>
              <th>关键词</th>
              <th>最近执行</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {data?.searches.map((s) => (
              <tr key={s.id}>
                <td>{s.query}</td>
                <td>
                  {s.checked_at
                    ? new Date(s.checked_at).toLocaleString("zh-CN")
                    : "尚未执行"}
                </td>
                <td>
                  {s.error ||
                    {
                      queued: "等待检查",
                      processing: "搜索中",
                      succeeded: "检查完成",
                      failed: "搜索失败",
                    }[s.status] ||
                    s.status}
                </td>
                <td>
                  <button
                    disabled={busy || !s.enabled}
                    onClick={() =>
                      void act(() =>
                        post(`/admin/discovery/searches/${s.id}/check`, {}),
                      )
                    }
                  >
                    检查
                  </button>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void act(() =>
                        api(`/admin/discovery/searches/${s.id}`, {
                          method: "PUT",
                          body: JSON.stringify({
                            query: s.query,
                            category: s.category,
                            provider: s.provider,
                            enabled: !s.enabled,
                          }),
                        }),
                      )
                    }
                  >
                    {s.enabled ? "暂停" : "启用"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className="card">
        <h2>候选来源 · {data?.total ?? 0} 条</h2>
        <div className="row">
          <select
            aria-label="候选处理状态"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setOffset(0);
            }}
          >
            <option value="pending">待核对</option>
            <option value="imported">已确认收录</option>
            <option value="dismissed">已忽略</option>
          </select>
          <button
            disabled={busy || offset === 0}
            onClick={() => setOffset(Math.max(0, offset - 50))}
          >
            上一页
          </button>
          <span>第 {Math.floor(offset / 50) + 1} 页</span>
          <button
            disabled={busy || offset + 50 >= (data?.total || 0)}
            onClick={() => setOffset(offset + 50)}
          >
            下一页
          </button>
        </div>
        {data?.candidates.map((c) => (
          <div className="source-row" key={c.id}>
            <div>
              <a href={c.url} target="_blank" rel="noreferrer">
                {c.title}
              </a>
              <small>{c.url}</small>
              {c.review_note && <p>{c.review_note}</p>}
              {c.status === "pending" ? (
                <>
                  <label>
                    已核对的原始链接
                    <input
                      value={
                        links[c.id] ??
                        (new URL(c.url).hostname === "news.google.com"
                          ? ""
                          : c.url)
                      }
                      onChange={(e) =>
                        setLinks({ ...links, [c.id]: e.target.value })
                      }
                    />
                  </label>
                  <label>
                    核对结论
                    <input
                      maxLength={1000}
                      value={notes[c.id] || ""}
                      onChange={(e) =>
                        setNotes({ ...notes, [c.id]: e.target.value })
                      }
                    />
                  </label>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void act(() =>
                        post(`/admin/discovery/candidates/${c.id}/review`, {
                          action: "import",
                          note: notes[c.id] || "",
                          original_url:
                            links[c.id] ??
                            (new URL(c.url).hostname === "news.google.com"
                              ? ""
                              : c.url),
                        }),
                      )
                    }
                  >
                    确认原始链接并导入
                  </button>
                  {!["phm", "timeseries"].includes(
                    data.searches.find((s) => s.id === c.search_id)?.category ||
                      "",
                  ) && (
                    <details>
                      <summary>纳入厂商公告自动选题</summary>
                      <label>
                        已核实的发布机构
                        <input
                          value={publishers[c.id] || ""}
                          maxLength={150}
                          onChange={(e) =>
                            setPublishers({
                              ...publishers,
                              [c.id]: e.target.value,
                            })
                          }
                        />
                      </label>
                      <label>
                        列有这篇原文的官网公告栏目
                        <input
                          type="url"
                          value={listings[c.id] || ""}
                          onChange={(e) =>
                            setListings({ ...listings, [c.id]: e.target.value })
                          }
                        />
                      </label>
                      <p>
                        核实后，同一主题后续搜索命中该官网栏目的原文也将参加自动选题。
                      </p>
                      <button
                        disabled={
                          busy ||
                          !publishers[c.id]?.trim() ||
                          !listings[c.id]?.trim()
                        }
                        onClick={() =>
                          void act(() =>
                            post(`/admin/discovery/candidates/${c.id}/review`, {
                              action: "admit_official",
                              original_url: links[c.id] ?? c.url,
                              publisher: publishers[c.id],
                              official_listing: listings[c.id],
                              note: notes[c.id] || "",
                            }),
                          )
                        }
                      >
                        核对官网链接并纳入选题
                      </button>
                    </details>
                  )}
                  <button
                    disabled={busy || !(notes[c.id] || "").trim()}
                    onClick={() =>
                      void act(() =>
                        post(`/admin/discovery/candidates/${c.id}/review`, {
                          action: "defer",
                          note: notes[c.id],
                        }),
                      )
                    }
                  >
                    保存待核对结论
                  </button>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void act(() =>
                        post(`/admin/discovery/candidates/${c.id}/review`, {
                          action: "dismiss",
                          note: notes[c.id] || "",
                        }),
                      )
                    }
                  >
                    忽略
                  </button>
                </>
              ) : (
                <p>
                  {c.status === "dismissed"
                    ? "已忽略"
                    : {
                        queued: "原文等待导入",
                        processing: "正在导入原文",
                        succeeded: "原文已导入",
                        failed: "原文导入失败，请在原文导入页核对",
                      }[c.import_status || ""] || "已确认，等待采集"}
                </p>
              )}
            </div>
          </div>
        ))}
        {!data?.candidates.length && <p>尚无候选来源。</p>}
      </section>
    </>
  );
}
