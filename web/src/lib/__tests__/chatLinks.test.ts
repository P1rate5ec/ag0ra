import { describe, expect, it } from "vitest";
import { channelUrl, dmUrl } from "../chatLinks";
import { config } from "../config";

describe("chat deep links (LIVE-052)", () => {
  it("opens a group's own channel by engine id", () => {
    expect(channelUrl("31")).toBe(`${config.chatUrl}/#narrow/channel/31`);
  });
  it("opens the intro chat from a conversation id", () => {
    expect(dmUrl("dm:12,31")).toBe(`${config.chatUrl}/#narrow/dm/12,31-dm`);
    expect(dmUrl("dm:12,31,99")).toBe(`${config.chatUrl}/#narrow/dm/12,31,99-group`);
  });
  it("falls back to the inbox only without a conversation", () => {
    expect(dmUrl(null)).toBe(`${config.chatUrl}/#inbox`);
    expect(dmUrl("garbage")).toBe(`${config.chatUrl}/#inbox`);
  });
});
