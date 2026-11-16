import { useEffect, useState } from "react";
import { api, post } from "./api";

type Item = {
  article_id: string;
  title: string;
  revision: number;
  version: number;
  source_date: string | null;
  category: string;
  decision: string;
  relevance: string | null;
  reviewed_version: number | null;
  note: string;
  reason: string;
  planned_date: string | null;
};
type State = {
  enabled: boolean;
  automatic_enabled: boolean;
  automatic_start_at: string | null;
  time: string;
  published_today: number;
  daily_max: number;
  items: Item[];
};
export function PublicationPanel({ onOpen }: { onOpen: (id: string) => void }) {
  const [data, setData] = useState<State | null>(null);
  const [selected, setSelected] = useState<Item | null>(null);
  const [note, setNote] = useState("");
  const [relevance, setRelevance] = useState("direct");
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  async function load() {
    setData(await api<State>("/admin/publication"));
  }
  useEffect(() => {
    load().catch((e) => setError(e.message));
  }, []);
  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
      await load();
      setSelected(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function choose(item: Item) {
    setSelected(item);
    setNote(item.note);
    setRelevance(item.relevance || "direct");
    setChecked(false);
  }
  async function review(decision: string) {
    if (!selected) return;
    await api(`/admin/publication/reviews/${selected.article_id}`, {
      method: "PUT",
      body: JSON.stringify({
        expected_revision: selected.revision,
        version: selected.version,
        decision,
        relevance,
        note,
        evidence_reviewed: checked,
      }),
    });
  }
  return (
    <section>
      <h1>选题排期</h1>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {data && (
        <>
          <div className="card">
            <p>
              {data.enabled ? "排期已启用" : "排期已暂停"} · 北京时间周一至周五
              08:00 · 每天最多 {data.daily_max} 篇 · 今日已发布{" "}
              {data.published_today} 篇
            </p>
            <p>
              直接相关优先，相近主题补充。正文改版后需要重新检查；超过30天的原文暂缓。预计日期会随新稿、检查结果和手动发布变化。
            </p>
            <p>
              {data.automatic_enabled
                ? "检查通过后自动发布，异常留待审核"
                : "自动检查发布已暂停"}
              {data.automatic_start_at &&
                ` · 适用于 ${new Date(data.automatic_start_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })} 起的新内容`}
            </p>
            <button
              disabled={busy}
              onClick={() =>
                act(() =>
                  api("/admin/publication/automatic", {
                    method: "PUT",
                    body: JSON.stringify({ enabled: !data.automatic_enabled }),
                  }),
                )
              }
            >
              {data.automatic_enabled ? "暂停自动检查发布" : "启用自动检查发布"}
            </button>
            <button
              disabled={busy}
              onClick={() =>
                act(() =>
                  api("/admin/publication/enabled", {
                    method: "PUT",
                    body: JSON.stringify({ enabled: !data.enabled }),
                  }),
                )
              }
            >
              {data.enabled ? "暂停排期" : "启用排期"}
            </button>
            <button
              disabled={busy || !data.enabled}
              onClick={() =>
                act(async () => {
                  const r = await post<{ published: string[]; reason: string }>(
                    "/admin/publication/run",
                    {},
                  );
                  setMessage(
                    r.published.length
                      ? `已发布 ${r.published.length} 篇`
                      : r.reason,
                  );
                })
              }
            >
              立即发布今日剩余名额
            </button>
            <button disabled={busy} onClick={() => act(load)}>
              刷新
            </button>
          </div>
          <div className="card">
            <table className="publication-table">
              <colgroup>
                <col style={{ width: "42%" }} />
                <col style={{ width: "12%" }} />
                <col style={{ width: "14%" }} />
                <col style={{ width: "32%" }} />
              </colgroup>
              <thead>
                <tr>
                  <th>文章 / 原文日期</th>
                  <th>审核 / 相关性</th>
                  <th>预计发布日</th>
                  <th>状态与操作</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => (
                  <tr key={item.article_id}>
                    <td>
                      <button onClick={() => onOpen(item.article_id)}>
                        {item.title}
                      </button>
                      <div>
                        {item.source_date || "日期未知"} · 第 {item.version} 版
                      </div>
                    </td>
                    <td>
                      {item.decision === "approved"
                        ? "已通过"
                        : item.decision === "automatic"
                          ? "自动检查通过"
                          : item.decision === "hold"
                            ? "暂缓"
                            : "待审核"}
                      <div>
                        {item.relevance === "direct"
                          ? "直接相关"
                          : item.relevance === "adjacent"
                            ? "相近主题"
                            : "未分类"}
                      </div>
                    </td>
                    <td>{item.planned_date || "未排期"}</td>
                    <td>
                      {item.reason}
                      <button disabled={busy} onClick={() => choose(item)}>
                        审核与排期
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!data.items.length && <p>没有待发布草稿</p>}
          </div>
          {selected && (
            <div className="card">
              <h2>{selected.title}</h2>
              <label>
                相关性{" "}
                <select
                  value={relevance}
                  onChange={(e) => setRelevance(e.target.value)}
                >
                  <option value="direct">直接相关</option>
                  <option value="adjacent">相近主题</option>
                </select>
              </label>
              <label>
                审核依据或暂缓原因
                <textarea
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  rows={4}
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={(e) => setChecked(e.target.checked)}
                />
                已对照原文核对事实、数字、实验条件和洞察边界
              </label>
              <button
                disabled={busy || !checked || note.trim().length < 10}
                onClick={() => act(() => review("approved"))}
              >
                通过并加入排期
              </button>
              <button
                disabled={busy || note.trim().length < 10}
                onClick={() => act(() => review("hold"))}
              >
                暂缓并取消排期
              </button>
              <button disabled={busy} onClick={() => setSelected(null)}>
                取消
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
