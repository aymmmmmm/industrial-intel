import { useEffect, useState } from "react";
import { api } from "./api";
type Observation = {
  first_recorded_collection: string | null;
  next_daily: string | null;
  next_weekly: string | null;
  automatic_daily_succeeded: boolean;
  automatic_weekly_succeeded: boolean;
  collection: Record<string, number>;
  periods: {
    kind: string;
    edition: string;
    window_end: string;
    automatic: boolean;
    status: string;
    error: string | null;
    published: boolean;
    published_automatically: boolean;
  }[];
};
const time = (v: string | null) =>
  v
    ? new Date(v).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "暂无记录";
export function ObservationPanel() {
  const [value, setValue] = useState<Observation | null>(null),
    [error, setError] = useState("");
  useEffect(() => {
    void api<Observation>("/admin/operations/observation")
      .then(setValue)
      .catch((e) => setError(e.message));
  }, []);
  return (
    <section className="card">
      <h2>近七日运行记录</h2>
      {error && <p className="error">{error}</p>}
      {value && (
        <>
          <p>
            最早采集记录：{time(value.first_recorded_collection)}
            。此处只统计实际任务记录。
          </p>
          <p>
            采集成功 {value.collection.succeeded || 0} 次，失败{" "}
            {value.collection.failed || 0} 次。
          </p>
          <table>
            <thead>
              <tr>
                <th>汇总</th>
                <th>近七日定时生成</th>
                <th>下次执行（北京时间）</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>日报</td>
                <td>
                  {value.automatic_daily_succeeded
                    ? "已有成功记录"
                    : "尚无成功记录"}
                </td>
                <td>{time(value.next_daily)}</td>
              </tr>
              <tr>
                <td>周报</td>
                <td>
                  {value.automatic_weekly_succeeded
                    ? "已有成功记录"
                    : "等待实际定时执行"}
                </td>
                <td>{time(value.next_weekly)}</td>
              </tr>
            </tbody>
          </table>
          <table>
            <thead>
              <tr>
                <th>期次</th>
                <th>触发方式</th>
                <th>处理结果</th>
                <th>发布状态</th>
              </tr>
            </thead>
            <tbody>
              {value.periods.map((p, i) => (
                <tr key={i}>
                  <td>
                    {p.kind === "daily" ? "日报" : "周报"} ·{" "}
                    {time(p.window_end)} ·{" "}
                    {p.edition === "interim" ? "临时汇总" : "计划汇总"}
                  </td>
                  <td>{p.automatic ? "定时" : "手动"}</td>
                  <td>
                    {p.error ||
                      {
                        succeeded: "生成完成",
                        processing: "生成中",
                        queued: "等待生成",
                        failed: "生成失败",
                        empty: "没有符合条件的文章",
                      }[p.status] ||
                      p.status}
                  </td>
                  <td>
                    {p.published_automatically
                      ? "已自动发布"
                      : p.published
                        ? "已发布"
                        : "未发布"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}
