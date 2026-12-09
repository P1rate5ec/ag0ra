import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BotDmButton } from "../BotDmButton";
import { bots } from "@/lib/api";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";

beforeEach(() => { setMockMode(true); resetMock(); });
afterEach(() => { setMockMode(null); vi.restoreAllMocks(); });

describe("bot direct messages", () => {
  it("opens the DM through Agora and links to it", async () => {
    const open = vi.spyOn(bots, "openDm").mockResolvedValue({
      conversation_id: "dm:4,7,9", created: true,
      bot: { id: "b1", name: "Helper", handle: "helper", description: "", kind: "third_party", label: "", commands: [], is_public: true, status: "active" },
    });
    render(<BotDmButton botId="b1" botName="Helper" />);
    await userEvent.click(screen.getByRole("button", { name: /Message Helper/ }));
    expect(open).toHaveBeenCalledWith("b1");
    const link = await screen.findByRole("link", { name: /Open chat with Helper/ });
    expect(link.getAttribute("href")).toContain("#narrow/dm/4,7,9-group");
  });
  it("shows the error when the bot is not available", async () => {
    vi.spyOn(bots, "openDm").mockRejectedValue(new Error("bot not found"));
    render(<BotDmButton botId="b2" botName="Gone" />);
    await userEvent.click(screen.getByRole("button", { name: /Message Gone/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("bot not found");
  });
});
