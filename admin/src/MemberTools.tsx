import { useState } from "react";
import { post } from "./api";
type Issued = { member: { username: string }; temporary_password: string };
export function MemberTools({
  memberId,
  onChange,
}: {
  memberId?: string;
  onChange: () => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [display, setDisplay] = useState("");
  const [issued, setIssued] = useState<Issued | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit() {
    if (busy) return;
    if (
      memberId &&
      !window.confirm(
        "重置后，此成员的所有登录会话立即失效，下次登录必须修改临时密码。是否继续？",
      )
    )
      return;
    setBusy(true);
    setError("");
    setIssued(null);
    try {
      setIssued(
        await post<Issued>(
          memberId
            ? `/admin/members/${memberId}/reset-password`
            : "/admin/members",
          memberId ? {} : { username: name, display_name: display },
        ),
      );
      setName("");
      setDisplay("");
      await onChange();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div>
      {!memberId && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <h2>新增阅读账号</h2>
          <label>
            登录名
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
              pattern="[a-zA-Z0-9_.-]{3,80}"
              autoComplete="off"
            />
          </label>
          <label>
            显示名
            <input
              value={display}
              onChange={(e) => setDisplay(e.target.value)}
              required
              maxLength={100}
            />
          </label>
          <button disabled={busy}>创建账号</button>
        </form>
      )}
      {memberId && (
        <button disabled={busy} onClick={submit}>
          重置密码
        </button>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {issued && (
        <div className="notice" role="status">
          <p>账号：{issued.member.username}</p>
          <p>
            临时密码：<code>{issued.temporary_password}</code>
          </p>
          <p>关闭后不再显示。首次登录须改密。</p>
          <button onClick={() => setIssued(null)}>已保存，关闭</button>
        </div>
      )}
    </div>
  );
}
