let csrf = "";
export function setCsrf(value: string) {
  csrf = value;
}

export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch("/api" + path, {
    ...options,
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrf,
      ...options.headers,
    },
  });
  if (!response.ok) {
    const data = await response
      .json()
      .catch(() => ({ detail: `请求失败（${response.status}）` }));
    let message = data.detail;
    if (Array.isArray(message))
      message = message.map((x: { msg: string }) => x.msg).join("；");
    else if (typeof message === "object")
      message = [message.message, ...(message.errors || [])]
        .filter(Boolean)
        .join("；");
    if (response.status === 401 && path !== "/auth/login")
      window.dispatchEvent(new Event("session-expired"));
    throw new Error(message || "请求失败，请重试");
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

export const post = <T>(path: string, data: unknown) =>
  api<T>(path, { method: "POST", body: JSON.stringify(data) });
