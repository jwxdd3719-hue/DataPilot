/**
 * 统一 fetch 封装：JWT 注入、统一错误 {error:{code,message}} 解析（§9.1 约定）。
 */

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class RequestError extends Error {
  code: string;
  status: number;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("datapilot_token");
}

export function setToken(token: string | null): void {
  if (token === null) localStorage.removeItem("datapilot_token");
  else localStorage.setItem("datapilot_token", token);
}

export async function api<T = unknown>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Content-Type", "application/json");
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (res.status === 204) return undefined as T;

  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const err = body?.error ?? { code: "UNKNOWN", message: `HTTP ${res.status}` };
    if (res.status === 401 && typeof window !== "undefined") {
      // token 失效：清理本地状态，由页面层跳转登录
      setToken(null);
    }
    throw new RequestError(res.status, err.code, err.message);
  }
  return body as T;
}
