import { describe, expect, it } from "vitest";
import { groupJoinLink, inviteLinkUrl, looksLikeInviteToken, parseGroupRef } from "../groupLink";

const HEX = "0123456789abcdef0123456789abcdef";

describe("parseGroupRef (audit Kimi M10)", () => {
  it("reads the id from invite links, group page links and ?group= links", () => {
    expect(parseGroupRef(`https://agora.example/join/${HEX}`)).toEqual({ kind: "id", id: HEX });
    expect(parseGroupRef(`  https://agora.example/join/${HEX}?utm=x#top `)).toEqual({ kind: "id", id: HEX });
    expect(parseGroupRef(`agora.example/chats/${HEX}`)).toEqual({ kind: "id", id: HEX });
    expect(parseGroupRef(`/join/g_bayes`)).toEqual({ kind: "id", id: "g_bayes" });
    expect(parseGroupRef(`https://agora.example/chats?group=${HEX}`)).toEqual({ kind: "id", id: HEX });
  });
  it("keeps a bare id working (old path) and treats other text as a name", () => {
    expect(parseGroupRef(HEX)).toEqual({ kind: "id", id: HEX });
    expect(parseGroupRef("grp_abc123")).toEqual({ kind: "id", id: "grp_abc123" });
    expect(parseGroupRef("Plankton Modelling")).toEqual({ kind: "name", q: "Plankton Modelling" });
    expect(parseGroupRef("https://agora.example/home")).toEqual({ kind: "name", q: "https://agora.example/home" });
    expect(parseGroupRef("   ")).toEqual({ kind: "empty" });
  });
  it("builds the share link", () => {
    expect(groupJoinLink("g 1", "https://agora.example")).toBe("https://agora.example/join/g%201");
  });
  it("recognises signed invite tokens in links and pasted alone (plan Phase 2 item 5)", () => {
    const tok = `${HEX}.AbCdEfGhIjKlMnOpQrStUvWxYz012345`;
    expect(looksLikeInviteToken(tok)).toBe(true);
    expect(parseGroupRef(`https://agora.example/join/${tok}`)).toEqual({ kind: "token", token: tok });
    expect(parseGroupRef(`/join/${tok}?utm=x`)).toEqual({ kind: "token", token: tok });
    expect(parseGroupRef(` ${tok} `)).toEqual({ kind: "token", token: tok });
    // ids, names and short dotted text are not tokens
    expect(looksLikeInviteToken(HEX)).toBe(false);
    expect(looksLikeInviteToken("Dr. Smith lab")).toBe(false);
    expect(parseGroupRef("v2.0 group")).toEqual({ kind: "name", q: "v2.0 group" });
    expect(inviteLinkUrl(`/join/${tok}`, "https://agora.example")).toBe(`https://agora.example/join/${tok}`);
  });
});
