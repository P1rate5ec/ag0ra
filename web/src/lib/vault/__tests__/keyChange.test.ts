import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { vault } from "@/lib/api/vault";
import { ApiError, setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { generateIdentity } from "../crypto";
import { fingerprint } from "../fingerprint";
import { isReauthRequired, registerKey } from "../keyChange";

describe("vault key replacement (mock server)", () => {
  beforeEach(() => { setMockMode(true); resetMock(); });
  afterEach(() => setMockMode(null));

  it("refuses a silent replacement and accepts one that names the old key", async () => {
    const a = await generateIdentity();
    const b = await generateIdentity();
    await vault.putMyKey(a.publicKeyB64);
    await expect(vault.putMyKey(b.publicKeyB64)).rejects.toMatchObject({ status: 409 });
    const cur = await vault.getKey("u_me").catch(() => null);
    await registerKey(b.publicKeyB64, cur ?? { user_id: "", alg: "", public_key: a.publicKeyB64 });
    const hist = await vault.keyHistory();
    expect(hist.map((h) => h.fingerprint)).toEqual([fingerprint(a.publicKeyB64), fingerprint(b.publicKeyB64)]);
    expect(hist[0]!.retired_at).not.toBeNull();
  });

  it("recognises the server's fresh sign-in error", () => {
    expect(isReauthRequired(new ApiError(401, "x", { code: "reauth_required" }))).toBe(true);
    expect(isReauthRequired(new ApiError(401, "x"))).toBe(false);
  });
});
