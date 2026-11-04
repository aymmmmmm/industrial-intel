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
  items: Item[];
};
const statuses: Record<string, string> = {
  queued: "等待发送",
  blocked: "等待配置或授权",
  sending: "发送中",
  sent: "已发送",
  failed: "确定失败",
  unknown: "送达未知",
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
        <p>
          日报、周报发布后进入通知队列。重要文章由管理员选择通知；仅向已开启相应偏好且有一次性授权的阅读账号发送。
        </p>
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
