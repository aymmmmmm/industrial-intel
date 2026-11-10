import { useEffect, useState } from "react";
import { api, post, setCsrf } from "./api";
import { PublicationPanel } from "./PublicationPanel";
import { ObservationPanel } from "./ObservationPanel";
import { DiscoveryPanel } from "./DiscoveryPanel";
import { DeliveryPanel } from "./DeliveryPanel";
import { ArticleEditor } from "./ArticleEditor";
import { DigestsPanel } from "./DigestsPanel";
import { CollectionPanel } from "./CollectionPanel";
import { OperationsPanel } from "./OperationsPanel";
import { MemberTools } from "./MemberTools";
import { ImportsPanel } from "./ImportsPanel";
import type { Member, Overview, Session, SourceDocument } from "./types";

const pages = [
  ["imports", "原文导入"],
  ["articles", "文章管理"],
  ["publication", "选题排期"],
  ["collection", "固定采集"],
  ["digests", "日报与周报"],
  ["sources", "来源登记"],
  ["discovery", "新来源发现"],
  ["notifications", "通知发送"],
  ["members", "阅读账号"],
  ["overview", "运行状态"],
] as const;

function Login({ onLogin }: { onLogin: (session: Session) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <main className="login-stage">
      <form
        className="card login-card"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            onLogin(await post<Session>("/auth/login", { username, password }));
          } catch (err) {
            setError((err as Error).message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="brand-mark">工</div>
        <div className="eyebrow">INDUSTRIAL INTELLIGENCE</div>
        <h1>工业情报</h1>
        <p className="muted">内容管理后台</p>
        <label>
          账号
          <input
            autoComplete="username"
            required
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
        </label>
        <label>
          密码
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {error && (
          <div role="alert" className="error">
            {error}
          </div>
        )}
        <button className="primary" disabled={busy}>
          {busy ? "正在登录…" : "登录"}
        </button>
      </form>
    </main>
  );
}

function Operations({ page }: { page: string }) {
  const [data, setData] = useState<Overview | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [sources, setSources] = useState<
    { id: string; name: string; url: string; kind: string }[]
  >([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function load() {
    setError("");
    setBusy(true);
    try {
      if (page === "members") setMembers(await api<Member[]>("/admin/members"));
      else if (page === "sources")
        setSources(await api<typeof sources>("/admin/sources"));
      else setData(await api<Overview>("/admin/overview"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    load();
  }, [page]);
  return (
    <>
      <div className="page-title">
        <div>
          <h1>{pages.find((p) => p[0] === page)?.[1]}</h1>
        </div>
        <button onClick={load} disabled={busy}>
          刷新
        </button>
      </div>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {page === "overview" && data && (
        <>
          <OperationsPanel />
          <ObservationPanel />
          <div className="stat-grid">
            {[
              ["导入完成", data.imports.succeeded || 0],
              [
                "待处理",
                (data.imports.queued || 0) + (data.imports.processing || 0),
              ],
              ["处理失败", data.imports.failed || 0],
              ["已发布文章", data.articles.published || 0],
            ].map(([label, value]) => (
              <div className="card stat" key={label}>
                <span>{label}</span>
                <strong>{value}</strong>
              </div>
            ))}
          </div>
          <div className="card">
            <h2>内容处理能力</h2>
            <div className="capability">
              <span>原文解析与证据</span>
              <strong>
                {data.documents} 份原文 · {data.evidence} 条证据
              </strong>
            </div>
            <div className="capability">
              <span>模型生成</span>
              <span className="badge">
                {data.generation.available
                  ? `已接入 ${data.generation.provider_label}`
                  : "未启用"}
              </span>
            </div>
            <p className="notice">{data.generation.reason}</p>
            <div className="capability">
              <span>小程序与通知</span>
              <span className="muted">
                手机接入状态见运行检查；通知配置与发送结果见“通知发送”
              </span>
            </div>
          </div>
        </>
      )}
      {page === "sources" && (
        <div className="card">
          <h2>已导入来源 · {sources.length}</h2>
          {!sources.length && <div className="empty">尚未导入原文</div>}
          {sources.map((s) => (
            <div className="source-row" key={s.id}>
              <div>
                <strong>{s.name}</strong>
                <a href={s.url} rel="noreferrer" target="_blank">
                  {s.url}
                </a>
              </div>
              <span className="badge">已读取原文</span>
            </div>
          ))}
        </div>
      )}
      {page === "members" && (
        <div className="card">
          <MemberTools onChange={load} />
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>成员</th>
                  <th>账号</th>
                  <th>角色</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {members.map((m) => (
                  <tr key={m.id}>
                    <td>{m.display_name}</td>
                    <td>{m.username}</td>
                    <td>{m.role === "admin" ? "管理员" : "成员"}</td>
                    <td>{m.active ? "启用" : "停用"}</td>
                    <td>
                      {m.role === "member" && (
                        <MemberTools memberId={m.id} onChange={load} />
                      )}
                      <button
                        disabled={busy}
                        onClick={async () => {
                          if (
                            m.active &&
                            !window.confirm(
                              `停用后，${m.display_name}的已有登录会话也将无法读取内容。是否继续？`,
                            )
                          )
                            return;
                          setBusy(true);
                          setError("");
                          try {
                            await api(`/admin/members/${m.id}`, {
                              method: "PATCH",
                              body: JSON.stringify({ active: !m.active }),
                            });
                            await load();
                          } catch (e) {
                            setError((e as Error).message);
                          } finally {
                            setBusy(false);
                          }
                        }}
                      >
                        {m.active ? "停用" : "启用"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState("imports");
  const [sourceDocumentId, setSourceDocumentId] = useState<string | null>(null);
  const [seed, setSeed] = useState<SourceDocument | null>(null);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState("");
  const [articleId, setArticleId] = useState<string | null>(null);
  function login(s: Session) {
    setCsrf(s.csrf_token);
    setSession(s);
  }
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [page]);
  useEffect(() => {
    api<Session>("/auth/session")
      .then(login)
      .catch(() => {})
      .finally(() => setLoading(false));
    const expired = () => {
      setSession(null);
      setCsrf("");
    };
    window.addEventListener("session-expired", expired);
    return () => window.removeEventListener("session-expired", expired);
  }, []);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirty) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  function navigate(next: string) {
    if (next === page) return;
    if (dirty && !window.confirm("有未保存的修改，是否放弃这些修改？")) return;
    setDirty(false);
    setSeed(null);
    setArticleId(null);
    setPage(next);
    setError("");
  }
  if (loading) return <div className="empty">正在读取会话…</div>;
  if (!session) return <Login onLogin={login} />;
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">工</span>
          <div>
            <strong>工业情报</strong>
            <small>内容管理</small>
          </div>
        </div>
        <nav aria-label="后台导航">
          {pages.map(([key, label], i) => (
            <button
              key={key}
              className={page === key ? "active" : ""}
              onClick={() => navigate(key)}
            >
              <span className="nav-number">0{i + 1}</span>
              {label}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <strong>{session.member.display_name}</strong>
          <small>
            {session.member.role === "admin" ? "管理员" : "团队成员"}
          </small>
          <button
            onClick={async () => {
              if (dirty && !window.confirm("有未保存的修改，仍要退出登录吗？"))
                return;
              try {
                await post("/auth/logout", {});
                setSession(null);
                setCsrf("");
                setDirty(false);
              } catch (e) {
                setError((e as Error).message);
              }
            }}
          >
            退出登录
          </button>
        </div>
      </aside>
      <main className="workspace">
        <header className="topline">
          <span>内容工作台</span>
          <span>原文 · 自动生成 · 审核发布</span>
        </header>
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        {session.member.role !== "admin" ? (
          <div className="card empty">
            <h1>此页面需要管理员权限</h1>
            <p>成员阅读接口已开放，请使用小程序阅读。</p>
          </div>
        ) : page === "imports" ? (
          <ImportsPanel
            initialDocumentId={sourceDocumentId}
            onOpenArticle={(id) => {
              setArticleId(id);
              setSeed(null);
              setPage("articles");
            }}
            onDraft={(doc) => {
              setArticleId(null);
              setSeed(doc);
              setPage("articles");
            }}
          />
        ) : page === "publication" ? (
          <PublicationPanel
            onOpen={(id) => {
              setArticleId(id);
              setSeed(null);
              setPage("articles");
            }}
          />
        ) : page === "collection" ? (
          <CollectionPanel
            onOpenDocument={(id) => {
              setSourceDocumentId(id);
              setPage("imports");
            }}
            onOpenArticle={(id) => {
              setArticleId(id);
              setSeed(null);
              setPage("articles");
            }}
          />
        ) : page === "digests" ? (
          <DigestsPanel onDirty={setDirty} />
        ) : page === "discovery" ? (
          <DiscoveryPanel />
        ) : page === "notifications" ? (
          <DeliveryPanel />
        ) : page === "articles" ? (
          <ArticleEditor
            seed={seed}
            initialArticleId={articleId}
            onDirty={setDirty}
          />
        ) : (
          <Operations page={page} />
        )}
      </main>
    </div>
  );
}
