// Matches services/agora/modules/notifications/router.py: pause, quiet hours, e-mail summary, browser push, test.
import { http, request } from "./http";
import type { NotificationPrefs } from "./notifications";

export type PauseChoice = "1h" | "8h" | "24h" | "forever";

export interface NotificationControls extends NotificationPrefs {
  email: { address: string | null; digest_kinds: string[]; digest_on: boolean; opted_out: boolean };
  webpush: { configured: boolean; subscriptions: number };
}

export interface WebPushSubscriptionJSON {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

export const notifyPrefs = {
  controls: () => http.get<NotificationControls>("/notifications/controls"),
  pause: (duration: PauseChoice) => http.post<NotificationPrefs>("/notifications/pause", { duration }),
  resume: () => http.del<NotificationPrefs>("/notifications/pause"),
  /** Quiet hours in the member's time zone ("HH:MM"); `null` start and end turn them off. */
  setQuietHours: (start: string | null, end: string | null, timezone: string) =>
    http.put<NotificationPrefs>("/notifications/preferences",
      start && end ? { quiet_start: start, quiet_end: end, timezone } : { clear_quiet: true, timezone }),
  setEmail: (p: { email_opt_out?: boolean; email_include_body?: boolean }) =>
    http.put<NotificationPrefs>("/notifications/preferences", p),
  test: () => http.post<{ devices: number; sent: number }>("/notifications/test"),
  webPushKey: () => http.get<{ public_key: string | null; configured: boolean }>("/notifications/webpush/public-key"),
  subscribeWeb: (sub: WebPushSubscriptionJSON) =>
    http.post<{ id: string; platform: "web" }>("/notifications/webpush/subscriptions", { ...sub, app_version: "web" }),
  unsubscribeWeb: (endpoint: string) =>
    request<{ removed: boolean }>("DELETE", "/notifications/webpush/subscriptions", { query: { endpoint } }),
};

/** "in 3 h 20 min" style remaining time for a pause (null when not paused or already over). */
export function remaining(untilIso: string | null | undefined, now = Date.now()): string | null {
  if (!untilIso) return null;
  const mins = Math.ceil((new Date(untilIso).getTime() - now) / 60000);
  if (!(mins > 0)) return null;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return h ? `${h} h${m ? ` ${m} min` : ""}` : `${m} min`;
}

/** base64url VAPID key -> bytes for pushManager.subscribe. */
export function urlBase64ToBytes(base64url: string): Uint8Array {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob((base64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/** Turn on browser notifications: register the service worker, ask permission (only now, after the member's
 * click), subscribe, and send the subscription to Agora. Returns a sentence for the member. */
export async function enableBrowserPush(): Promise<{ ok: boolean; message: string }> {
  if (typeof window === "undefined" || !("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    return { ok: false, message: "This browser cannot show notifications from Agora." };
  }
  const { public_key: key, configured } = await notifyPrefs.webPushKey();
  if (!configured || !key) return { ok: false, message: "Browser notifications are not available on this server yet." };
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    return { ok: false, message: "Notifications are blocked for Agora in this browser. You can allow them in the browser's site settings." };
  }
  const reg = await navigator.serviceWorker.register("/push-sw.js");
  await navigator.serviceWorker.ready;
  const sub = (await reg.pushManager.getSubscription())
    ?? (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlBase64ToBytes(key) as BufferSource }));
  const json = sub.toJSON() as { endpoint?: string; keys?: { p256dh?: string; auth?: string } };
  if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) return { ok: false, message: "The browser did not finish setting up notifications." };
  await notifyPrefs.subscribeWeb({ endpoint: json.endpoint, keys: { p256dh: json.keys.p256dh, auth: json.keys.auth } });
  return { ok: true, message: "Browser notifications are on for this browser." };
}

export async function disableBrowserPush(): Promise<void> {
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;
  const reg = await navigator.serviceWorker.getRegistration("/push-sw.js");
  const sub = await reg?.pushManager.getSubscription();
  if (!sub) return;
  await notifyPrefs.unsubscribeWeb(sub.endpoint);
  await sub.unsubscribe();
}
