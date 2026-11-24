import { useEffect, useState } from "react";
import { api, post } from "./api";
type Item = {
  id: string;
  kind: string;
  title: string;
  status: string;
  error: string | null;
  attempts: number;
  page: string;
};
type Data = {
  configured: boolean;
  message: string;
  sending_enabled: boolean;
  readiness?: Record<
    string,
    {
      template: boolean;
      subscribers: number;
      bound: number;
      authorized: number;
      ready: number;
    }
  >;
  items: Item[];
};
const statuses: Record<string, string> = {
  queued: "等待发送",
  blocked: "等待配置或授权",
  sending: "发送中",
  sent: "微信已受理",
  failed: "确定失败",
  unknown: "发送结果未知",
  cancelled: "已取消",
};
export function DeliveryPanel() {
  const [data, setData] = useState<Data | null>(null),
    [error, setError] = useState(""),
    [target, setTarget] = useState(""),
    [kind, setKind] = useState("major"),
    [busy, setBusy] = useState(false);
  async function load() {
    setData(await api<Data>("/admin/notifications"));
  }
  useEffect(() => {
    void load().catch((e) => setError(e.message));
  }, []);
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
      <h1>通知发送</h1>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <section className="card">
        <p>{data?.message || "正在读取通知配置…"}</p>
        {data?.readiness && (
          <table>
            <thead>
              <tr>
                <th>通知类型</th>
                <th>模板</th>
                <th>开启偏好人数</th>
                <th>已绑定微信</th>
                <th>有可用授权</th>
                <th>可发送人数</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries({
                daily: "日报",
                weekly: "周报",
                major: "重要文章",
              }).map(([key, label]) => {
                const r = data.readiness?.[key];
                return (
                  r && (
                    <tr key={key}>
                      <td>{label}</td>
                      <td>{r.template ? "已配置" : "待配置"}</td>
                      <td>{r.subscribers}</td>
                      <td>{r.bound}</td>
                      <td>{r.authorized}</td>
                      <td>{r.ready}</td>
                    </tr>
                  )
                );
              })}
            </tbody>
          </table>
        )}
        <div className="row">
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="major">重要文章</option>
            <option value="daily">日报</option>
            <option value="weekly">周报</option>
          </select>
          <input
            aria-label="通知内容编号"
            placeholder="已发布文章或汇总编号"
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          />
          <button
            disabled={busy || !target}
            onClick={() =>
              void act(() =>
                post("/admin/notifications", { kind, target_id: target }),
              )
            }
          >
            加入通知队列
          </button>
          <button disabled={busy} onClick={() => void act(load)}>
            刷新
          </button>
        </div>
      </section>
      <section className="card">
        <table>
          <thead>
            <tr>
              <th>内容</th>
              <th>状态</th>
              <th>发送次数</th>
              <th>原因与操作</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((n) => (
              <tr key={n.id}>
                <td>{n.title}</td>
                <td>{statuses[n.status] || n.status}</td>
                <td>{n.attempts}</td>
                <td>
                  {n.error}
                  {["failed", "blocked"].includes(n.status) &&
                    n.attempts < 3 && (
                      <button
                        disabled={busy}
                        onClick={() =>
                          void act(() =>
                            post(`/admin/notifications/${n.id}/retry`, {}),
                          )
                        }
                      >
                        重试
                      </button>
                    )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {!data?.items.length && <p>暂无通知记录。</p>}
      </section>
    </>
  );
}
