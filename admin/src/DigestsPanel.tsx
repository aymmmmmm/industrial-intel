import { useEffect, useState } from "react";
import { api, post } from "./api";
import { ContentBlocks, SectionEditor } from "./ArticleEditor";
import type { Content, Evidence, Section } from "./types";

type Kind = "daily" | "weekly";
type Source = {
  id: string;
  version: number;
  content: Content;
  sources: Evidence[];
};
type Theme = {
  title: string;
  article_ids: string[];
  reading: Section;
  insight: Section;
};
type DigestContent = {
  title: string;
  lead: string;
  themes: Theme[];
  omitted_articles: { article_id: string; reason: string }[];
};
type Task = {
  id: string;
  status: string;
  attempts: number;
  model: string;
  reasoning_effort: string;
  error: string | null;
  validation: { warnings: string[] } | null;
};
type Issue = {
  id: string;
  kind: Kind;
  edition: "scheduled" | "interim";
  status: string;
  revision: number;
  version: number | null;
  published_version: number | null;
  window_start: string;
  window_end: string;
  content: DigestContent | null;
  sources: Source[];
  excluded: { id: string; title: string; reason: string }[];
  checks: { errors: string[]; warnings: string[] };
  task: Task | null;
  automatic_publication: {
    ready: boolean;
    reason: string;
    hold: boolean;
    check: {
      status: string;
      error: string | null;
      result: {
        summary: string;
        issues: {
          claim: string;
          explanation: string;
          suggested_change: string;
          evidence: { quote: string }[];
        }[];
      } | null;
    } | null;
  };
};
type Schedule = {
  enabled: boolean;
  config: {
    daily_time: string;
    daily_weekends: boolean;
    weekly_time: string;
    weekly_weekday: number;
  };
  timezone: string;
  next_daily: string | null;
  next_weekly: string | null;
  latest_daily_date: string;
  latest_weekly_date: string;
  last_error: string | null;
  daily_limit: number;
  model: string;
  reasoning_effort: string;
};
const kinds = { daily: "每日摘要", weekly: "每周汇总" };
const states: Record<string, string> = {
  draft: "待审核草稿",
  published: "已发布",
  withdrawn: "已撤回",
  empty: "本期无合格文章",
  queued: "等待生成",
  processing: "生成中",
  failed: "生成失败",
  succeeded: "生成完成",
};
const clock = (s: string | null) =>
  s
    ? new Date(s).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
      })
    : "未启用";

export function DigestsPanel({
  onDirty,
}: {
  onDirty: (dirty: boolean) => void;
}) {
  const [kind, setKind] = useState<Kind>("daily");
  const [date, setDate] = useState("");
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [rows, setRows] = useState<Issue[]>([]);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<Issue | null>(null);
  const [content, setContent] = useState<DigestContent | null>(null);
  const [selection, setSelection] = useState<{
    articles: Source[];
    excluded: { title: string; reason: string }[];
    window_start: string;
    window_end: string;
  } | null>(null);
  const [dirty, setDirty] = useState(false);
  const [preview, setPreview] = useState(true);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const generating =
    !!selected?.task && ["queued", "processing"].includes(selected.task.status);
  const evidence =
    selected?.sources
      .flatMap((a) => a.sources)
      .filter((a, i, all) => all.findIndex((b) => b.id === a.id) === i) || [];
  async function loadList() {
    const result = await api<{ items: Issue[]; total: number }>(
      `/admin/digests?kind=${kind}&offset=${offset}&limit=10`,
    );
    setRows(result.items);
    setTotal(result.total);
  }
  function accept(value: Issue) {
    setSelected(value);
    setContent(value.content);
    setDirty(false);
    onDirty(false);
    setReviewed(false);
  }
  async function action(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
      await loadList();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function mayLeave() {
    return !dirty || window.confirm("有未保存的汇总修改，是否放弃？");
  }
  function change(value: DigestContent) {
    setContent(value);
    setDirty(true);
    onDirty(true);
    setReviewed(false);
  }
  useEffect(() => {
    api<Schedule>("/admin/digests/schedule")
      .then((s) => {
        setSchedule(s);
        setDate(s.latest_daily_date);
      })
      .catch((e) => setError(e.message));
    return () => onDirty(false);
  }, []);
  useEffect(() => {
    void loadList().catch((e) => setError(e.message));
  }, [kind, offset]);
  useEffect(() => {
    if (!selected || dirty) return;
    let active = true;
    const timer = window.setInterval(
      () =>
        api<Issue>(`/admin/digests/${selected.id}`)
          .then((v) => {
            if (active) {
              setPollError("");
              if (
                v.revision !== selected.revision ||
                v.task?.status !== selected.task?.status
              ) {
                accept(v);
                void loadList();
              } else setSelected(v);
            }
          })
          .catch((e) => {
            if (active) setPollError(e.message);
          }),
      4000,
    );
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [selected?.id, selected?.revision, selected?.task?.status, dirty]);
  function switchKind(next: Kind) {
    if (!mayLeave()) return;
    setKind(next);
    setOffset(0);
    setSelected(null);
    setContent(null);
    setSelection(null);
    setDirty(false);
    onDirty(false);
    setDate(
      schedule?.[
        next === "daily" ? "latest_daily_date" : "latest_weekly_date"
      ] || "",
    );
  }
  function editTheme(index: number, patch: Partial<Theme>) {
    if (content)
      change({
        ...content,
        themes: content.themes.map((t, i) =>
          i === index ? { ...t, ...patch } : t,
        ),
      });
  }
  return (
    <>
      <div className="page-title">
        <h1>日报与周报</h1>
        <button
          disabled={busy}
          onClick={() =>
            action(async () => {
              if (selected && !dirty)
                accept(await api<Issue>(`/admin/digests/${selected.id}`));
            })
          }
        >
          刷新
        </button>
      </div>
      {(error || pollError) && (
        <div className="error" role="alert">
          {error || pollError}
        </div>
      )}
      {schedule && (
        <details className="card digest-schedule">
          <summary>
            定时汇总 · {schedule.enabled ? "已启用" : "已暂停"} · 北京时间
          </summary>
          <div className="digest-settings">
            <label>
              日报时间
              <input
                type="time"
                value={schedule.config.daily_time}
                onChange={(e) =>
                  setSchedule({
                    ...schedule,
                    config: { ...schedule.config, daily_time: e.target.value },
                  })
                }
              />
            </label>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={schedule.config.daily_weekends}
                onChange={(e) =>
                  setSchedule({
                    ...schedule,
                    config: {
                      ...schedule.config,
                      daily_weekends: e.target.checked,
                    },
                  })
                }
              />
              日报包含周末
            </label>
            <label>
              周报星期
              <select
                value={schedule.config.weekly_weekday}
                onChange={(e) =>
                  setSchedule({
                    ...schedule,
                    config: {
                      ...schedule.config,
                      weekly_weekday: Number(e.target.value),
                    },
                  })
                }
              >
                {["一", "二", "三", "四", "五", "六", "日"].map((d, i) => (
                  <option value={i} key={i}>
                    星期{d}
                  </option>
                ))}
              </select>
            </label>
            <label>
              周报时间
              <input
                type="time"
                value={schedule.config.weekly_time}
                onChange={(e) =>
                  setSchedule({
                    ...schedule,
                    config: { ...schedule.config, weekly_time: e.target.value },
                  })
                }
              />
            </label>
            <label className="checkbox">
              <input
                type="checkbox"
                checked={schedule.enabled}
                onChange={(e) =>
                  setSchedule({ ...schedule, enabled: e.target.checked })
                }
              />
              启用定时生成草稿
            </label>
            <button
              disabled={busy}
              onClick={() =>
                action(async () => {
                  const next = await api<Schedule>("/admin/digests/schedule", {
                    method: "PUT",
                    body: JSON.stringify({
                      enabled: schedule.enabled,
                      config: schedule.config,
                    }),
                  });
                  setSchedule(next);
                })
              }
            >
              保存日程
            </button>
          </div>
          <p className="muted">
            下次日报：{clock(schedule.next_daily)} · 下次周报：
            {clock(schedule.next_weekly)}
          </p>
          <p className="muted">
            {schedule.model} / {schedule.reasoning_effort} · 每天最多自动创建{" "}
            {schedule.daily_limit}{" "}
            个非空汇总任务。修改日程从下一个截止时间生效。
          </p>
          {schedule.last_error && (
            <p className="error">{schedule.last_error}</p>
          )}
        </details>
      )}
      <div className="row digest-tabs">
        {(["daily", "weekly"] as const).map((k) => (
          <button
            key={k}
            className={kind === k ? "primary" : ""}
            onClick={() => switchKind(k)}
          >
            {kinds[k]}
          </button>
        ))}
      </div>
      <div className="card">
        <div className="digest-create">
          <label>
            截止日期（北京时间）
            <input
              type="date"
              value={date}
              onChange={(e) => {
                setDate(e.target.value);
                setSelection(null);
              }}
            />
          </label>
          <button
            disabled={busy || !date}
            onClick={() =>
              action(async () => {
                setSelection(
                  await api(
                    `/admin/digests/selection?kind=${kind}&cutoff_date=${date}`,
                  ),
                );
              })
            }
          >
            查看收录文章
          </button>
          <button
            className="primary"
            disabled={busy || !date}
            onClick={() => {
              if (mayLeave())
                void action(async () => {
                  accept(
                    await post<Issue>("/admin/digests", {
                      kind,
                      cutoff_date: date,
                    }),
                  );
                  setPreview(true);
                });
            }}
          >
            生成待审核汇总
          </button>
          <button
            disabled={busy}
            onClick={() => {
              if (mayLeave())
                void action(async () => {
                  accept(
                    await post<Issue>("/admin/digests/current", {
                      kind,
                      cutoff_at: new Date().toISOString(),
                    }),
                  );
                  setPreview(true);
                });
            }}
          >
            生成截至当前的阶段汇总
          </button>
        </div>
        <p className="muted">
          阶段汇总收录上一个定时截止点至当前的已发布文章，不替代定期日报或周报。
        </p>
        {selection && (
          <div className="digest-selection">
            <p>
              {clock(selection.window_start)}（含）至{" "}
              {clock(selection.window_end)}（不含）
            </p>
            <strong>
              {selection.articles.length} 篇合格文章 ·{" "}
              {selection.excluded.length} 篇排除
            </strong>
            {!selection.articles.length && (
              <p className="muted">
                没有符合窗口的已审核发布文章，不会调用模型。
              </p>
            )}
            {selection.articles.map((a) => (
              <p key={a.id}>
                {a.content.title} · 已发布版本 {a.version}
              </p>
            ))}
            {selection.excluded.map((a, i) => (
              <p className="muted" key={i}>
                {a.title}：{a.reason}
              </p>
            ))}
          </div>
        )}
      </div>
      <div className="digest-layout">
        <aside className="card digest-list">
          <h2>
            {kinds[kind]} · {total} 期
          </h2>
          {!rows.length && <p className="empty">尚无期次</p>}
          {rows.map((r) => (
            <button
              className={`digest-list-item ${selected?.id === r.id ? "selected" : ""}`}
              key={r.id}
              onClick={() => {
                if (mayLeave())
                  void action(async () => {
                    accept(await api<Issue>(`/admin/digests/${r.id}`));
                    setPreview(true);
                  });
              }}
            >
              <strong>
                {r.content?.title ||
                  `${kinds[r.kind]} · ${clock(r.window_end)}`}
              </strong>
              <span>
                {states[r.status]}
                {r.task &&
                r.task.status !== "succeeded" &&
                r.task.status !== r.status
                  ? ` · ${states[r.task.status]}`
                  : ""}
              </span>
            </button>
          ))}
          <div className="row">
            <button
              disabled={offset === 0 || busy}
              onClick={() => setOffset(offset - 10)}
            >
              上一页
            </button>
            <span>{Math.floor(offset / 10) + 1}</span>
            <button
              disabled={offset + 10 >= total || busy}
              onClick={() => setOffset(offset + 10)}
            >
              下一页
            </button>
          </div>
        </aside>
        <div>
          {selected && (
            <>
              <div className="card digest-toolbar">
                <div>
                  <span className="badge">{states[selected.status]}</span>{" "}
                  {selected.version && `版本 ${selected.version}`}{" "}
                  {selected.published_version &&
                    `· 已发布版本 ${selected.published_version}`}
                  <p className="muted">
                    {clock(selected.window_start)}（含）至{" "}
                    {clock(selected.window_end)}（不含）
                  </p>
                </div>
                <div className="row">
                  {content && (
                    <button onClick={() => setPreview(!preview)}>
                      {preview ? "编辑汇总" : "预览汇总"}
                    </button>
                  )}
                  {content && (
                    <button
                      disabled={!dirty || busy || generating}
                      onClick={() =>
                        action(async () =>
                          accept(
                            await api<Issue>(`/admin/digests/${selected.id}`, {
                              method: "PUT",
                              body: JSON.stringify({
                                expected_revision: selected.revision,
                                content,
                              }),
                            }),
                          ),
                        )
                      }
                    >
                      保存修改
                    </button>
                  )}
                  <button
                    disabled={busy || dirty || generating}
                    onClick={() =>
                      action(async () => {
                        accept(
                          await post<Issue>(
                            `/admin/digests/${selected.id}/regenerate`,
                            { expected_revision: selected.revision },
                          ),
                        );
                      })
                    }
                  >
                    重新选取来源生成
                  </button>
                  {selected.task?.status === "failed" && (
                    <button
                      disabled={busy || dirty || selected.task.attempts >= 3}
                      onClick={() =>
                        action(async () =>
                          accept(
                            await post<Issue>(
                              `/admin/digests/${selected.id}/retry`,
                              { expected_revision: selected.revision },
                            ),
                          ),
                        )
                      }
                    >
                      重试原任务
                    </button>
                  )}
                </div>
                {selected.automatic_publication && (
                  <div className="card">
                    <strong>
                      自动发布：{selected.automatic_publication.reason}
                    </strong>
                    {selected.status === "draft" &&
                      !selected.automatic_publication.hold && (
                        <button
                          disabled={busy || dirty}
                          onClick={() =>
                            action(async () =>
                              accept(
                                await post<Issue>(
                                  `/admin/digests/${selected.id}/automatic-hold`,
                                  { expected_revision: selected.revision },
                                ),
                              ),
                            )
                          }
                        >
                          暂停本期自动发布
                        </button>
                      )}
                    {selected.automatic_publication.check?.result && (
                      <details>
                        <summary>查看检查依据</summary>
                        <p>
                          {selected.automatic_publication.check.result.summary}
                        </p>
                        {selected.automatic_publication.check.result.issues.map(
                          (issue, i) => (
                            <div key={i}>
                              <p>{issue.claim}</p>
                              <p>{issue.explanation}</p>
                              <p>{issue.suggested_change}</p>
                              {issue.evidence.map((e, j) => (
                                <blockquote key={j}>{e.quote}</blockquote>
                              ))}
                            </div>
                          ),
                        )}
                      </details>
                    )}
                  </div>
                )}
                {selected.task && (
                  <p className={selected.task.error ? "error" : "muted"}>
                    {states[selected.task.status]} · {selected.task.model} /{" "}
                    {selected.task.reasoning_effort}
                    {selected.task.error ? ` · ${selected.task.error}` : ""}
                  </p>
                )}
                {selected.task?.status === "empty" && (
                  <p className="notice">
                    本期没有符合条件的已审核发布文章，未调用模型。已有版本不会被空结果覆盖。
                  </p>
                )}
                {[
                  ...selected.checks.errors,
                  ...selected.checks.warnings,
                  ...(selected.task?.validation?.warnings || []),
                ].map((w, i) => (
                  <p className="notice" key={i}>
                    {w}
                  </p>
                ))}
              </div>
              {content && (
                <div className="card">
                  {preview ? (
                    <article className="article-preview digest-preview">
                      <h1>{content.title}</h1>
                      <p>{content.lead}</p>
                      {content.themes.map((t, i) => (
                        <div className="digest-theme" key={i}>
                          <h2>{t.title}</h2>
                          {(["reading", "insight"] as const).map((key) => (
                            <section key={key} className={key}>
                              <h2>{key === "reading" ? "解读" : "洞察"}</h2>
                              <p className="lead">{t[key].lead}</p>
                              <ContentBlocks
                                blocks={t[key].blocks}
                                evidence={evidence}
                              />
                            </section>
                          ))}
                          <p className="muted">
                            关联文章：
                            {t.article_ids
                              .map((id) => {
                                const a = selected.sources.find(
                                  (a) => a.id === id,
                                );
                                return `${a?.content.title || id}（版本 ${a?.version}）`;
                              })
                              .join("；")}
                          </p>
                        </div>
                      ))}
                      {!content.themes.length && (
                        <p className="notice">
                          本期未选出主题，未收录原因见下方。
                        </p>
                      )}
                    </article>
                  ) : (
                    <>
                      <label>
                        汇总标题
                        <input
                          value={content.title}
                          onChange={(e) =>
                            change({ ...content, title: e.target.value })
                          }
                        />
                      </label>
                      <label>
                        汇总概览
                        <textarea
                          value={content.lead}
                          onChange={(e) =>
                            change({ ...content, lead: e.target.value })
                          }
                        />
                      </label>
                      {content.themes.map((t, i) => (
                        <fieldset className="digest-theme-editor" key={i}>
                          <legend>主题 {i + 1}</legend>
                          <label>
                            主题标题
                            <input
                              value={t.title}
                              onChange={(e) =>
                                editTheme(i, { title: e.target.value })
                              }
                            />
                          </label>
                          <SectionEditor
                            allowDiagram={false}
                            label="解读"
                            section={t.reading}
                            evidence={evidence.filter((e) =>
                              t.article_ids.some((id) =>
                                selected.sources
                                  .find((a) => a.id === id)
                                  ?.sources.some((s) => s.id === e.id),
                              ),
                            )}
                            onChange={(reading) => editTheme(i, { reading })}
                          />
                          <SectionEditor
                            allowDiagram={false}
                            label="洞察"
                            section={t.insight}
                            evidence={evidence.filter((e) =>
                              t.article_ids.some((id) =>
                                selected.sources
                                  .find((a) => a.id === id)
                                  ?.sources.some((s) => s.id === e.id),
                              ),
                            )}
                            onChange={(insight) => editTheme(i, { insight })}
                          />
                        </fieldset>
                      ))}
                    </>
                  )}
                </div>
              )}
              <details className="card digest-sources">
                <summary>收录依据 · {selected.sources.length} 篇文章</summary>
                {selected.sources.map((a) => (
                  <div key={a.id}>
                    <strong>{a.content.title}</strong>
                    <p>
                      版本 {a.version} · 原始日期{" "}
                      {a.content.source_date || "未知"} · {a.content.publisher}
                    </p>
                    <p>{a.content.basis}</p>
                    <details className="digest-frozen-source">
                      <summary>查看本期引用版本</summary>
                      <div className="article-preview">
                        {(["reading", "insight"] as const).map((key) => (
                          <section key={key} className={key}>
                            <h2>{key === "reading" ? "解读" : "洞察"}</h2>
                            <p className="lead">{a.content[key].lead}</p>
                            <ContentBlocks
                              blocks={a.content[key].blocks}
                              evidence={a.sources}
                            />
                          </section>
                        ))}
                      </div>
                    </details>
                    {[...new Set(a.sources.map((e) => e.url))].map((u) => (
                      <p key={u}>
                        <a href={u} target="_blank" rel="noreferrer">
                          原文链接 ↗
                        </a>
                      </p>
                    ))}
                  </div>
                ))}
                {selected.excluded.map((a, i) => (
                  <p key={i}>
                    {a.title}：{a.reason}
                  </p>
                ))}
                {content?.omitted_articles.map((a) => (
                  <p key={a.article_id}>
                    未收录：
                    {
                      selected.sources.find((s) => s.id === a.article_id)
                        ?.content.title
                    }{" "}
                    · {a.reason}
                  </p>
                ))}
              </details>
              {content && (
                <div className="card">
                  <h2>审核发布</h2>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={reviewed}
                      disabled={dirty || generating}
                      onChange={(e) => setReviewed(e.target.checked)}
                    />
                    已核对主题结论、原文引用、适用条件及来源版本变化
                  </label>
                  <div className="row">
                    <button
                      className="primary"
                      disabled={
                        busy ||
                        dirty ||
                        generating ||
                        !reviewed ||
                        !!selected.checks.errors.length
                      }
                      onClick={() =>
                        action(async () =>
                          accept(
                            await post<Issue>(
                              `/admin/digests/${selected.id}/publish`,
                              {
                                expected_revision: selected.revision,
                                evidence_reviewed: reviewed,
                              },
                            ),
                          ),
                        )
                      }
                    >
                      审核并发布
                    </button>
                    {selected.status === "published" && (
                      <button
                        disabled={busy || dirty}
                        onClick={() =>
                          action(async () =>
                            accept(
                              await post<Issue>(
                                `/admin/digests/${selected.id}/withdraw`,
                                { expected_revision: selected.revision },
                              ),
                            ),
                          )
                        }
                      >
                        撤回汇总
                      </button>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </>
  );
}
