/**
 * Requests to the API's PUBLIC routes (the waitlist: status, join, confirm, unsubscribe). Unlike `request` in
 * http.ts these never look at the member session: no Authorization header, no cookies (`credentials: "omit"`), no
 * "session expired" gate and no token refresh. So a visitor whose stored session expired can still use the pages,
 * and a signed-in member's identity is never attached to a waitlist action. Same base URL, mock mode and error shape
 * (ApiError with the FastAPI `detail`) as `request`.
 */
import { ApiError, buildUrl, errorMessage, isMock } from "./http";
import { mockHandle } from "./mock/router";

export async function publicRequest<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  if (isMock()) return mockHandle<T>(method, path, body);
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(buildUrl(path), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
    });
  } catch {
    throw new ApiError(0, "Could not reach Agora. Check your connection and try again.");
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let data: unknown = undefined;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | undefined)?.detail;
    throw new ApiError(res.status, errorMessage(res.status, detail), detail ?? data);
  }
  return data as T;
}
