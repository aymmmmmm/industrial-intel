import { useEffect, useState } from "react";
import { api, post } from "./api";
import { categories } from "./types";

type Plan = {
  id: string;
  name: string;
  enabled: boolean;
  next_check_at: string;
  last_success_at: string | null;
  consecutive_failures: number;
  config: {
    url: string;
    interval_minutes: number;
    lookback_days: number;
    category: keyof typeof categories;
  };
};
type Run = {
  id: string;
  plan_id: string;
  status: string;
  discovered: number;
  duplicates: number;
  created_at: string;
  error: string | null;
};
type Item = {
  id: string;
  title: string;
  url: string;
  status: string;
  reason: string | null;
  listed_date: string | null;
  article_id: string | null;
  import_id: string | null;
  generation_id: string | null;
  document_version_id: string | null;
};
type Page<T> = { items: T[]; total: number };
type Limits = {
  revision: number;
  daily_generation_limit: number;
  day: string;
  reserved: number;
};
type BatchResult = {
  items: { id: string; status: string; reason: string | null }[];
};
type Plans = {
  enabled: boolean;
  daily_generation_limit: number;
  model: string;
  reasoning_effort: string;
  morning_supply?: {
    enabled: boolean;
    today: string;
    latest: {
      day: string;
      message: string;
      title: string | null;
      created_at: string;
    } | null;
  };
  items: Plan[];
};
const labels: Record<string, string> = {
  queued: "等待检查",
  processing: "检查中",
  succeeded: "检查完成",
  failed: "失败",
  cancelled: "已取消",
  discovered: "等待读取",
  importing: "读取原文",
  ready: "等待生成",
  budget_wait: "达到应用每日上限",
  generating: "生成中",
  draft: "待审核草稿",
  skipped: "已跳过",
  needs_review: "需人工核对",
  duplicate: "重复正文",
};
const time = (value: string | null) =>
  value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "尚无记录";

export function CollectionPanel({
  onOpenArticle,
  onOpenDocument,
}: {
  onOpenDocument: (id: string) => void;
  onOpenArticle: (id: string) => void;
}) {
  const [limits, setLimits] = useState<Limits | null>(null);
  const [limitInput, setLimitInput] = useState(6);
  const [picked, setPicked] = useState<string[]>([]);
  const [batchKey, setBatchKey] = useState(() => crypto.randomUUID());
  const [batchResult, setBatchResult] = useState<BatchResult | null>(null);
  const [plans, setPlans] = useState<Plans | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [items, setItems] = useState<Page<Item>>({ items: [], total: 0 });
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    const filter = selected ? `&plan_id=${selected}` : "";
    const [p, r, i, limits] = await Promise.all([
      api<Plans>("/admin/collection/plans"),
      api<Page<Run>>(`/admin/collection/runs?limit=10${filter}`),
      api<Page<Item>>(
        `/admin/collection/items?limit=20&offset=${offset}${filter}`,
      ),
      api<Limits>("/admin/collection/settings"),
    ]);
    setLimits(limits);
    setLimitInput(limits.daily_generation_limit);
    setPlans(p);
    setRuns(r.items);
    setItems(i);
  }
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
  useEffect(() => {
    void act(async () => {});
  }, [selected, offset]);
  const morningSupply = plans?.morning_supply;
  const latestSupply = morningSupply?.latest;
  return (
    <>
      <div className="page-title">
        <h1>固定来源采集</h1>
        <button disabled={busy} onClick={() => act(async () => {})}>
          刷新
        </button>
      </div>
      {error && (
        <div role="alert" className="error">
          {error}
        </div>
      )}
      {plans && (
        <p className="notice">
          {plans.enabled ? "定时采集已启用" : "定时采集已暂停"} ·
          自动生成每天最多 {plans.daily_generation_limit} 篇 · 北京时间 ·{" "}
          {plans.model} / {plans.reasoning_effort}
        </p>
      )}
      {plans && morningSupply && (
        <section className="card" aria-label="晨报供稿补位">
          <h2>晨报供稿补位</h2>
          {!morningSupply.enabled && <p>当前未启用</p>}
          {morningSupply.enabled && !plans.enabled && (
            <p>补位已启用，固定采集已暂停</p>
          )}
          {morningSupply.enabled &&
            plans.enabled &&
            latestSupply?.day !== morningSupply.today && (
              <p>{morningSupply.today} 暂无检查记录</p>
            )}
          {latestSupply && (
            <>
              <p>{latestSupply.message}</p>
              {latestSupply.title && <p>补位候选 · {latestSupply.title}</p>}
              <small className="muted">
                最近检查 · {time(latestSupply.created_at)}（北京时间）
              </small>
            </>
          )}
        </section>
      )}
      {limits && (
        <section className="card" aria-label="生成上限">
          <h2>自动生成上限</h2>
          <p>
            {limits.day} 已预留 {limits.reserved}{" "}
            篇；修改后对尚未开始的自动任务生效，已有任务继续执行。
          </p>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              void act(() =>
                api("/admin/collection/settings", {
                  method: "PUT",
                  body: JSON.stringify({
                    expected_revision: limits.revision,
                    daily_generation_limit: limitInput,
                  }),
                }),
              );
            }}
          >
            <label>
              每天最多生成篇数
              <input
                type="number"
                min={1}
                max={100}
                required
                value={limitInput}
                onChange={(e) => setLimitInput(Number(e.target.value))}
              />
            </label>
            <button disabled={busy}>保存上限</button>
          </form>
        </section>
      )}
      <div className="card">
        <h2>采集栏目</h2>
        {plans?.items.map((p) => (
          <div className="collection-plan" key={p.id} data-plan-id={p.id}>
            <div>
              <strong>{p.name}</strong>
              <p>
                <a href={p.config.url} target="_blank" rel="noreferrer">
                  原始栏目 ↗
                </a>{" "}
                · {categories[p.config.category]} · 每{" "}
                {p.config.interval_minutes / 60} 小时 · 近{" "}
                {p.config.lookback_days} 天
              </p>
              <small>
                最近成功：{time(p.last_success_at)} · 下次检查：
                {p.enabled ? time(p.next_check_at) : "已暂停"} · 连续失败{" "}
                {p.consecutive_failures} 次
              </small>
            </div>
            <div className="row">
              <span className="badge">{p.enabled ? "已启用" : "已暂停"}</span>
              <button
                disabled={busy || !p.enabled || !plans.enabled}
                onClick={() =>
                  act(() => post(`/admin/collection/plans/${p.id}/check`, {}))
                }
              >
                立即检查
              </button>
              <button
                disabled={busy}
                onClick={() =>
                  act(() =>
                    post(`/admin/collection/plans/${p.id}/enabled`, {
                      enabled: !p.enabled,
                    }),
                  )
                }
              >
                {p.enabled ? "暂停" : "启用"}
              </button>
            </div>
          </div>
        ))}
        <p className="muted">
          暂停后停止新增读取和未开始的自动生成；正在执行的模型调用会完成并保存待审核草稿。
        </p>
      </div>
      <div className="row collection-filter">
        <label>
          查看来源
          <select
            value={selected}
            onChange={(e) => {
              setSelected(e.target.value);
              setPicked([]);
              setBatchKey(crypto.randomUUID());
              setOffset(0);
            }}
          >
            <option value="">全部来源</option>
            {plans?.items.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="card">
        <h2>最近检查</h2>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>来源 / 北京时间</th>
                <th>状态</th>
                <th>新候选</th>
                <th>重复链接</th>
                <th>错误</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td>
                    {plans?.items.find((p) => p.id === r.plan_id)?.name}
                    <br />
                    {time(r.created_at)}
                  </td>
                  <td>{labels[r.status] || r.status}</td>
                  <td>{r.discovered}</td>
                  <td>{r.duplicates}</td>
                  <td>{r.error || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="card">
        <h2>候选内容 · {items.total}</h2>
        <p>
          手动处理所选内容会调用模型，不占自动采集的每日篇数，也不修改长期上限；结果保存为待审核草稿。
        </p>
        <div className="row">
          <button
            disabled={busy || !picked.length}
            onClick={() =>
              act(async () => {
                const result = await post<BatchResult>(
                  "/admin/collection/batch",
                  { request_key: batchKey, item_ids: picked },
                );
                setBatchResult(result);
                setPicked([]);
                setBatchKey(crypto.randomUUID());
              })
            }
          >
            生成所选 {picked.length} 篇
          </button>
          <span>每批最多 20 篇</span>
        </div>
        {batchResult && (
          <ul role="status">
            {batchResult.items.map((r) => (
              <li key={r.id}>
                {items.items.find((i) => i.id === r.id)?.title || r.id}：
                {labels[r.status] ||
                  (r.status === "rejected" ? "未处理" : r.status)}
                {r.reason ? `，${r.reason}` : ""}
              </li>
            ))}
          </ul>
        )}
        {items.items.map((i) => (
          <div className="collection-candidate" key={i.id} data-item-id={i.id}>
            <div>
              {i.document_version_id &&
                (["ready", "budget_wait"].includes(i.status) ||
                  (i.status === "failed" && i.generation_id) ||
                  (i.status === "needs_review" &&
                    i.reason?.startsWith("原文超过本批生成长度上限"))) && (
                  <label className="collection-select">
                    <input
                      type="checkbox"
                      aria-label={`选择 ${i.title}`}
                      checked={picked.includes(i.id)}
                      disabled={
                        busy || (!picked.includes(i.id) && picked.length >= 20)
                      }
                      onChange={(e) => {
                        setPicked(
                          e.target.checked
                            ? [...picked, i.id]
                            : picked.filter((id) => id !== i.id),
                        );
                        setBatchKey(crypto.randomUUID());
                      }}
                    />
                    选择
                  </label>
                )}
              <a href={i.url} target="_blank" rel="noreferrer">
                {i.title}
              </a>
              <p>
                {i.listed_date || "列表日期未知"} ·{" "}
                <span className="badge">{labels[i.status] || i.status}</span>
              </p>
              {i.reason && <p className="muted">{i.reason}</p>}
            </div>
            <div className="row">
              {i.document_version_id && (
                <button onClick={() => onOpenDocument(i.document_version_id!)}>
                  原文与生成任务
                </button>
              )}
              {i.article_id && (
                <button onClick={() => onOpenArticle(i.article_id!)}>
                  打开草稿
                </button>
              )}
              {i.status === "failed" && (
                <button
                  disabled={busy}
                  onClick={() =>
                    act(() => post(`/admin/collection/items/${i.id}/retry`, {}))
                  }
                >
                  重试处理
                </button>
              )}
            </div>
          </div>
        ))}
        <div className="row">
          <button
            disabled={busy || offset === 0}
            onClick={() => setOffset(offset - 20)}
          >
            上一页
          </button>
          <span>{Math.floor(offset / 20) + 1}</span>
          <button
            disabled={busy || offset + 20 >= items.total}
            onClick={() => setOffset(offset + 20)}
          >
            下一页
          </button>
        </div>
      </div>
    </>
  );
}
