/** In-memory mock of /v1/securemsg: a key directory and sealed mailbox that, like the real server, only ever holds
 * public keys and ciphertext. `makeSecureServer()` is also used by tests to simulate two members' devices. */
import type { Api } from "@/lib/securemsg/client";

type Obj = Record<string, unknown>;
interface Device { device_id: string; user_id: string; suite: string; bundle: Obj | null; openpgp_key: string | null; revoked: boolean }
interface Delivery { delivery_id: string; device_id: string; user_id: string; msg: Obj; wrapped_key: Obj | null; expires_at: string }
type Result = { hit: boolean; out?: unknown; status?: number; error?: string };

export function makeSecureServer(opts: { pq?: boolean; retentionDays?: number } = {}) {
  const devices: Device[] = [];
  let deliveries: Delivery[] = [];
  let n = 0;
  const id = (p: string) => `${p}_${(++n).toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  const suites = opts.pq ? ["agora-e2e/v1", "openpgp"] : ["openpgp"];
  const retention = opts.retentionDays ?? 14;
  const view = (d: Device) => ({ device_id: d.device_id, suite: d.suite, bundle: d.bundle, openpgp_key: d.openpgp_key });
  const bad = (error: string): Result => ({ hit: true, status: 422, error });

  function handle(method: string, path: string, body: unknown, me: string): Result {
    const b = (body ?? {}) as Obj;
    let m: RegExpExecArray | null;
    if (method === "GET" && path === "/securemsg/config") {
      return { hit: true, out: { suites, default_suite: "openpgp", pq_enabled: !!opts.pq, retention_days: retention, max_devices: 10, min_expiry_seconds: 60 } };
    }
    if (method === "POST" && path === "/securemsg/devices") {
      const suite = String(b.suite);
      if (!suites.includes(suite)) return bad(`suite ${suite} is not enabled on this server; use openpgp`);
      const key = typeof b.openpgp_key === "string" ? b.openpgp_key : null;
      if (key?.includes("PRIVATE KEY")) return bad("that is a PRIVATE key. Never paste it anywhere; upload only your public key");
      if (suite === "openpgp" && !key?.trim().startsWith("-----BEGIN PGP PUBLIC KEY BLOCK-----")) return bad("openpgp_key must be one ASCII-armoured PGP PUBLIC KEY BLOCK");
      const d: Device = { device_id: id("dev"), user_id: me, suite, bundle: suite === "openpgp" ? null : (b.bundle as Obj), openpgp_key: suite === "openpgp" ? key!.trim() : null, revoked: false };
      devices.push(d);
      return { hit: true, out: view(d) };
    }
    if (method === "GET" && path === "/securemsg/devices/me") return { hit: true, out: { devices: devices.filter((d) => d.user_id === me && !d.revoked).map(view) } };
    if ((m = /^\/securemsg\/devices\/([^/]+)(\/prekey)?$/.exec(path))) {
      const d = devices.find((x) => x.device_id === m![1] && x.user_id === me && !x.revoked);
      if (!d) return { hit: true, status: 404, error: "device not found" };
      if (method === "DELETE" && !m[2]) {
        d.revoked = true;
        deliveries = deliveries.filter((x) => x.device_id !== d.device_id);
        return { hit: true, out: { revoked: d.device_id } };
      }
      if (method === "PUT" && m[2]) {
        d.bundle = b.bundle as Obj;
        return { hit: true, out: view(d) };
      }
    }
    if (method === "POST" && path === "/securemsg/bundles/query") {
      const users: Record<string, unknown[]> = {};
      for (const uid of (b.user_ids as string[]) ?? []) {
        const ds = devices.filter((d) => d.user_id === uid && !d.revoked).map(view);
        if (ds.length) users[uid] = ds;
      }
      return { hit: true, out: { users } };
    }
    if (method === "POST" && path === "/securemsg/conversations/new-id") return { hit: true, out: { conv_id: id("conv").padEnd(12, "x") } };
    if (method === "POST" && path === "/securemsg/messages") {
      const mode = String(b.mode);
      const header = (b.header ?? {}) as Obj;
      if (!suites.includes(mode)) return bad("unknown or disabled mode");
      if (Object.keys(header).sort().join() !== "conv,msg,suite,v" || header.suite !== mode) return bad("header must be exactly {v, suite, conv, msg} with suite equal to mode");
      const ds = (b.deliveries as { device_id: string; wrapped_key?: Obj | null }[]) ?? [];
      if (!ds.length) return bad("message too large or bad recipient count");
      const max = retention * 86400;
      const ttl = b.expires_in_seconds == null ? max : Math.max(60, Math.min(max, Number(b.expires_in_seconds)));
      const expires_at = new Date(Date.now() + ttl * 1000).toISOString();
      const msg = { id: id("msg"), sender_user_id: me, mode, header, nonce: b.nonce ?? "", ciphertext: b.ciphertext };
      const rows: Delivery[] = [];
      for (const x of ds) {
        const d = devices.find((y) => y.device_id === x.device_id && !y.revoked);
        if (!d) return bad("unknown recipient device");
        if (d.suite !== mode) return bad("recipient device uses another suite");
        rows.push({ delivery_id: id("dl"), device_id: d.device_id, user_id: d.user_id, msg, wrapped_key: x.wrapped_key ?? null, expires_at });
      }
      deliveries.push(...rows);
      return { hit: true, out: { id: msg.id, expires_at } };
    }
    if (method === "POST" && path === "/securemsg/inbox/fetch") {
      const d = devices.find((x) => x.device_id === b.device_id && x.user_id === me && !x.revoked);
      if (!d) return { hit: true, status: 404, error: "device not found" };
      const now = Date.now();
      const items = deliveries.filter((x) => x.device_id === d.device_id && Date.parse(x.expires_at) > now)
        .map((x) => ({ delivery_id: x.delivery_id, ...x.msg, wrapped_key: x.wrapped_key, expires_at: x.expires_at }));
      return { hit: true, out: { items } };
    }
    if (method === "POST" && path === "/securemsg/inbox/ack") {
      const ids = new Set((b.delivery_ids as string[]) ?? []);
      const before = deliveries.length;
      deliveries = deliveries.filter((x) => !(ids.has(x.delivery_id) && x.device_id === b.device_id && x.user_id === me));
      return { hit: true, out: { deleted: before - deliveries.length } };
    }
    return { hit: false };
  }

  /** A typed client bound to one member, for tests ("two simulated devices"). */
  function apiFor(userId: string): Api {
    const call = async <T,>(method: string, path: string, body?: unknown): Promise<T> => {
      const r = handle(method, path, structuredClone(body), userId);
      if (!r.hit) throw new Error(`no mock route ${method} ${path}`);
      if (r.status) throw Object.assign(new Error(r.error), { status: r.status });
      return structuredClone(r.out) as T;
    };
    return {
      config: () => call("GET", "/securemsg/config"),
      register: (body) => call("POST", "/securemsg/devices", body),
      myDevices: () => call("GET", "/securemsg/devices/me"),
      rotatePrekey: (deviceId, bundle) => call("PUT", `/securemsg/devices/${deviceId}/prekey`, { bundle }),
      revoke: (deviceId) => call("DELETE", `/securemsg/devices/${deviceId}`),
      bundles: (user_ids) => call("POST", "/securemsg/bundles/query", { user_ids }),
      newConversationId: () => call("POST", "/securemsg/conversations/new-id"),
      send: (body) => call("POST", "/securemsg/messages", body),
      fetch: (device_id) => call("POST", "/securemsg/inbox/fetch", { device_id }),
      ack: (device_id, delivery_ids) => call("POST", "/securemsg/inbox/ack", { device_id, delivery_ids }),
    };
  }

  return { handle, apiFor, deliveries: () => deliveries, devices: () => devices };
}

let server = makeSecureServer();
export function resetSecuremsg(opts: { pq?: boolean } = {}): void {
  server = makeSecureServer(opts);
}
export function securemsgMock(method: string, path: string, body: unknown, me: string): Result {
  return path.startsWith("/securemsg/") ? server.handle(method, path, body, me) : { hit: false };
}
/** Tests: the mock-mode server, e.g. to give another fixture member a device. */
export function mockSecureServer(): ReturnType<typeof makeSecureServer> {
  return server;
}
