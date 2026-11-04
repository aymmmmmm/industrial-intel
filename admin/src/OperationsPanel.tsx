import { useEffect, useState } from "react";
import { api } from "./api";
type Check = { key: string; label: string; status: string; detail: string };
type Snapshot = {
  checked_at: string | null;
  stale: boolean;
  status: string;
  checks: Check[];
  sources: {
    name: string;
    failures: number;
    next_check_at: string;
    last_success_at: string | null;
  }[];
  tasks: {
    name: string;
    queued: number;
    processing: number;
    recent_failures: number;
  }[];
};
const labels: Record<string, string> = {
  ok: "正常",
  warning: "需关注",
  critical: "异常",
  unknown: "未知",
};
const time = (s: string | null) =>
  s
    ? new Date(s).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "暂无";
export function OperationsPanel() {
  const [data, setData] = useState<Snapshot | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    const load = async () => {
      try {
        const d = await api<Snapshot>("/admin/operations");
        if (live) {
          setData(d);
          setError("");
        }
      } catch (e) {
        if (live) setError((e as Error).message);
      }
    };
    void load();
    const timer = setInterval(load, 30000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);
  return (
    <section className="card">
      <h2>服务与备份</h2>
      {error && <p className="error">{error}</p>}
      {data ? (
        <>
          <p className="muted">
            监测时间：{time(data.checked_at)}（北京时间） ·{" "}
            {error || data.stale ? "当前状态未知" : labels[data.status]}
          </p>
          {data.stale && (
            <p className="error">
              监测结果缺失或已超过 3 分钟，以下历史结果不能代表当前状态。
            </p>
          )}
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>项目</th>
                  <th>状态</th>
                  <th>结果</th>
                </tr>
              </thead>
              <tbody>
                {data.checks.map((c) => (
                  <tr key={c.key}>
                    <td>{c.label}</td>
                    <td>{data.stale || error ? "未知" : labels[c.status]}</td>
                    <td>{c.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3>任务处理</h3>
          <table>
            <thead>
              <tr>
                <th>类型</th>
                <th>等待</th>
                <th>处理中</th>
                <th>近 24 小时失败</th>
              </tr>
            </thead>
            <tbody>
              {data.tasks.map((t) => (
                <tr key={t.name}>
                  <td>{t.name}</td>
                  <td>{t.queued}</td>
                  <td>{t.processing}</td>
                  <td>{t.recent_failures}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>启用的信息源</h3>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>来源</th>
                  <th>连续失败</th>
                  <th>最近成功</th>
                  <th>下次采集</th>
                </tr>
              </thead>
              <tbody>
                {data.sources.map((s) => (
                  <tr key={s.name}>
                    <td>{s.name}</td>
                    <td>{s.failures}</td>
                    <td>{time(s.last_success_at)}</td>
                    <td>{time(s.next_check_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        !error && <p>正在读取监测结果…</p>
      )}
    </section>
  );
}
