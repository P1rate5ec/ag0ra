import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { tools } from "@/lib/api/tools";
import { feed } from "@/lib/api/feed";
import { notificationLink, type Notification } from "@/lib/api/notifications";
import { BlindSpotCard, bridgeText } from "../Wave2Cards";
import HomePage from "@/app/(app)/home/page";

const params = vi.hoisted(() => ({ userId: "u_ada" }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/home",
  useSearchParams: () => new URLSearchParams(), useParams: () => params }));
beforeEach(() => { setMockMode(true); resetMock(); vi.restoreAllMocks(); });

const n = (kind: string, data: Record<string, unknown> = {}, source: Notification["source"] = "agora"): Notification =>
  ({ id: "n1", kind, source, title: "t", body: "", data, read: false, created_at: new Date().toISOString() });

describe("notification links (review 736d350 #14)", () => {
  it("links every common kind to its screen", () => {
    expect(notificationLink(n("connect_request", { request_id: "r1" }))).toBe("/requests");
    expect(notificationLink(n("escrow_funded", { deal_id: "deal_1" }))).toBe("/escrow/deal_1");
    expect(notificationLink(n("escrow_arbiter_nominated", { deal_id: "d 2" }))).toBe("/escrow/d%202");
    expect(notificationLink(n("chat.message", { group_id: "g1" }, "chat"))).toBe("/chats/g1");
    expect(notificationLink(n("chat.message", {}, "chat"))).toBe("/chats");
    expect(notificationLink(n("feed.mention", { status_id: "1" }, "feed"))).toBe("/home");
    expect(notificationLink(n("group_invite", { group_id: "g9" }))).toBe("/chats/g9");
    expect(notificationLink(n("secondopinion.answered"))).toMatch(/^\/[a-z-]+$/);
    expect(notificationLink(n("publishing.review_invitation"))).toBe("/publishing");
    expect(notificationLink(n("x", { link: "/vault" }))).toBe("/vault");
    expect(notificationLink(n("nothing_known"))).toBeNull();
  });
});

describe("Blind Spot card (review 736d350 #4)", () => {
  it("renders the report's real item shape", async () => {
    render(<BlindSpotCard />);
    expect(await screen.findByText(/Tracking cells across frames → Economics: "Optimal transport/)).toBeInTheDocument();
    expect(bridgeText({ problem: "p" })).toEqual({ head: "p", detail: "" });
  });
  it("asks for AI opt-in instead of showing blank bullets", async () => {
    vi.spyOn(tools, "get").mockResolvedValue({ items: [], needs_ai_opt_in: true });
    render(<BlindSpotCard />);
    expect(await screen.findByRole("link", { name: "Turn on AI features" })).toHaveAttribute("href", "/settings#ai-h");
  });
});

describe("Home without a linked feed (review 736d350 #11)", () => {
  it("shows Connect your feed, not an error", async () => {
    vi.spyOn(feed, "homeTimeline").mockResolvedValue({ items: [], feed_linked: false });
    render(<HomePage />);
    expect(await screen.findByRole("heading", { name: "Connect your feed" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Home suggested groups (review 736d350 #12)", () => {
  it("offers Join (joins via the post's discussion) instead of a chat link the member cannot open", async () => {
    vi.spyOn(feed, "suggestions").mockResolvedValue({ people: [], groups: [{ group_id: "g_x", name: "Discuss: soil", status_id: "s9" }] });
    const discuss = vi.spyOn(feed, "discuss").mockResolvedValue({ group_id: "g_x" });
    render(<HomePage />);
    const join = await screen.findByRole("button", { name: /^Join\s*Discuss: soil$/ });
    expect(screen.queryByRole("link", { name: "Discuss: soil" })).toBeNull();
    join.click();
    await vi.waitFor(() => expect(discuss).toHaveBeenCalledWith("s9"));
  });
});

describe("onboarding import without ORCID sign-in (review 736d350 #13)", () => {
  it("asks for the ORCID iD instead of sending a request that answers 422", async () => {
    const { Onboarding } = await import("../Onboarding");
    const { account } = await import("@/lib/api/account");
    const { profile, ONBOARDING_STEPS } = await import("@/lib/api/profile");
    const { integrations } = await import("@/lib/api/integrations");
    const me = await account.me();
    vi.spyOn(account, "me").mockResolvedValue({ ...me, orcid: null });
    const steps = vi.spyOn(profile, "onboardingStep");
    const connect = vi.spyOn(integrations, "connect").mockResolvedValue({});
    vi.spyOn(integrations, "sync").mockResolvedValue({ source: "orcid", count: 0 });
    const { fireEvent } = await import("@testing-library/react");
    render(<Onboarding onDone={() => undefined} />);
    for (let k = 0; k < ONBOARDING_STEPS.length - 1; k++) fireEvent.click(await screen.findByRole("button", { name: "Skip" }));
    await screen.findByRole("heading", { name: "Import your papers" });
    steps.mockClear();
    fireEvent.click(screen.getByLabelText("Import my works from ORCID"));
    fireEvent.click(screen.getByRole("button", { name: "Finish" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter your ORCID iD");
    expect(connect).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Your ORCID iD"), { target: { value: "0000-0002-1825-0097" } });
    fireEvent.click(screen.getByRole("button", { name: "Finish" }));
    await vi.waitFor(() => expect(connect).toHaveBeenCalledWith("orcid", "0000-0002-1825-0097"));
  });
});

describe("Front Desk public page (review 736d350 #15)", () => {
  it("reads desk_owner and keeps an escalated question's token to check back", async () => {
    const fd = await import("@/lib/api/frontdesk");
    expect(fd.deskOwner({ slug: "s", title: "t", desk_owner: { display_name: "Ada", verified: true } })).toEqual({ name: "Ada", verified: true });
    const { AskDesk } = await import("@/app/desk/[slug]/AskDesk");
    const { fireEvent } = await import("@testing-library/react");
    const base = { question_id: "q1", answered_by: null, label: "", answer: "" };
    vi.spyOn(fd.frontdesk, "ask").mockResolvedValue({ ...base, status: "escalated", answered: false, message: "Passed to the author.", asker_token: "tok" });
    const poll = vi.spyOn(fd.frontdesk, "poll").mockResolvedValue({ ...base, status: "answered", answered: true, answer: "Yes, 15N.", answered_by: "author", label: "Answered by the author", message: "" });
    render(<AskDesk slug="s1" />);
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Labelled?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Passed to the author.");
    fireEvent.click(screen.getByRole("button", { name: "Check for an answer" }));
    await vi.waitFor(() => expect(poll).toHaveBeenCalledWith("s1", "q1", "tok"));
    expect(await screen.findByText("Yes, 15N.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Check for an answer" })).toBeNull();
  });
});

describe("profile pages (review 736d350 #19)", () => {
  it("your own profile offers Edit, not Connect/Block/Report", async () => {
    const { default: UserProfilePage } = await import("@/app/(app)/profile/[userId]/page");
    params.userId = "u_ada";
    render(<UserProfilePage />);
    expect(await screen.findByRole("link", { name: "Edit profile" })).toHaveAttribute("href", "/profile");
    expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
  });
  it("someone else's profile offers Connect", async () => {
    const { default: UserProfilePage } = await import("@/app/(app)/profile/[userId]/page");
    params.userId = "u_sofia";
    render(<UserProfilePage />);
    expect(await screen.findByRole("button", { name: "Connect" })).toBeInTheDocument();
  });
});

describe("Discover saved list (review 736d350 #19)", () => {
  it("shows people saved for later, with their headline", async () => {
    const { default: DiscoverPage } = await import("@/app/(app)/discover/page");
    const { fireEvent, within } = await import("@testing-library/react");
    render(<DiscoverPage />);
    const save = (await screen.findAllByRole("button", { name: /^Save/ }))[0]!;
    fireEvent.click(save);
    const list = await screen.findByRole("region", { name: "Saved for later" });
    expect(await within(list).findByRole("link", { name: "Lin Haoran" })).toBeInTheDocument();
    expect(within(list).getByText(/Applied mathematician/)).toBeInTheDocument();
  });
});

describe("registry item actions (review 736d350 #7)", async () => {
  const { itemId, sectionItems, actionVisible } = await import("../FeatureScreen");
  it("takes {id} from the section's itemKey", () => {
    expect(itemId({ itemKey: "invite_id" }, { invite_id: "inv_1", id: undefined })).toBe("inv_1");
    expect(itemId({}, { id: "7" })).toBe("7");
    expect(itemId({ itemKey: "plan_id" }, { id: "x" })).toBe("");
  });
  it("reads an object response through itemsKey", () => {
    expect(sectionItems({ itemsKey: "workspace" }, { workspace: { id: "w1" }, purchase: {} })).toEqual([{ id: "w1" }]);
    expect(sectionItems({ itemsKey: "workspace" }, { workspace: null })).toEqual([]);
    expect(sectionItems({}, { rooms: [{ id: "r" }] })).toEqual([{ id: "r" }]);
  });
  it("hides buttons that do not apply to the item's state", () => {
    const a = { label: "Resume", path: "/x/{id}", showIf: { key: "state", values: ["paused"] } };
    expect(actionVisible(a, { state: "paused" })).toBe(true);
    expect(actionVisible(a, { state: "active" })).toBe(false);
    expect(actionVisible({ label: "x", path: "/x" }, {})).toBe(true);
  });
});

describe("escrow web flow (review 736d350 #3)", async () => {
  const { escrow } = await import("@/lib/api/escrow");
  const { DealCard } = await import("../escrow/DealCard");
  const EscrowPage = (await import("@/app/(app)/escrow/page")).default;
  const userEvent = (await import("@testing-library/user-event")).default;

  it("creates card deals in an accepted currency (USD default) and crypto deals in satoshis", async () => {
    const create = vi.spyOn(escrow, "create");
    const user = userEvent.setup();
    render(<EscrowPage />);
    await user.click(await screen.findByRole("button", { name: "New deal" }));
    expect(screen.getByLabelText("Currency")).toHaveValue("USD");
    expect([...screen.getByLabelText("Currency").querySelectorAll("option")].map((o) => o.textContent)).not.toContain("CAD");
    await user.type(screen.getByLabelText("Title"), "Re-run");
    await user.type(screen.getByLabelText("Seller (user id)"), "u_grace");
    await user.type(screen.getByLabelText("Deliverable"), "notebook");
    await user.selectOptions(screen.getByLabelText("Payment"), "crypto");
    await user.click(screen.getByRole("button", { name: "Create draft deal" }));
    await vi.waitFor(() => expect(create).toHaveBeenCalled());
    const body = create.mock.calls[0]![0];
    expect(body.rail).toBe("crypto");
    expect(body.currency).toBe("BTC");
    expect(body.milestones.map((m) => m.amount_minor)).toEqual([100_000, 200_000]);
  });

  it("card buyer funds and gets the payment page link", async () => {
    const d = await escrow.create({ seller_id: "u_grace", title: "T", currency: "USD", milestones: [{ description: "a", amount_minor: 1000 }] });
    await escrow.propose(d.id);
    await escrow.sign(d.id);
    const deal = { ...(await escrow.get(d.id)), state: "accepted" };
    render(<DealCard deal={deal} onChange={() => undefined} />);
    await userEvent.click(screen.getByRole("button", { name: "Pay by card" }));
    expect(await screen.findByRole("link", { name: "Open the payment page" })).toHaveAttribute("href", expect.stringMatching(/^https:\/\//));
  });

  it("the named arbiter sees the deal and can accept with a key; parties register keys", async () => {
    const respond = vi.spyOn(escrow, "arbiterRespond").mockResolvedValue({});
    const base = await escrow.get("deal_1");
    const asArb = { ...base, rail: "crypto", currency: "BTC", your_role: "arbiter", arbiter: { user_id: "u_ada", status: "nominated" } };
    const { unmount } = render(<DealCard deal={asArb} onChange={() => undefined} />);
    await userEvent.type(screen.getByLabelText(/Your public key/), "02" + "ab".repeat(32));
    await userEvent.click(screen.getByRole("button", { name: "Accept the arbiter role" }));
    await vi.waitFor(() => expect(respond).toHaveBeenCalledWith("deal_1", true, "02" + "ab".repeat(32)));
    expect(screen.queryByRole("button", { name: "Sign the Deal Card" })).toBeNull();
    unmount();
    const setKey = vi.spyOn(escrow, "setPubkey").mockResolvedValue(base);
    render(<DealCard deal={{ ...base, rail: "crypto", currency: "BTC", your_role: "seller" }} onChange={() => undefined} />);
    await userEvent.type(screen.getByLabelText(/Public key/), "03" + "cd".repeat(32));
    await userEvent.type(screen.getByLabelText("Payout address"), "bcrt1qxyz");
    await userEvent.click(screen.getByRole("button", { name: "Register key" }));
    await vi.waitFor(() => expect(setKey).toHaveBeenCalledWith("deal_1", "03" + "cd".repeat(32), "bcrt1qxyz"));
  });

  it("a crypto milestone waiting for signatures offers the PSBT and takes the signed one back", async () => {
    const cosign = vi.spyOn(escrow, "cosign").mockResolvedValue(await escrow.get("deal_1"));
    const base = await escrow.get("deal_1");
    const ms = base.milestones!.map((m, i) => (i === 0 ? { ...m, state: "releasing", payout: { psbt_id: "p1", outcome: "release" } } : m));
    render(<DealCard deal={{ ...base, rail: "crypto", currency: "BTC", state: "in_progress", milestones: ms }} onChange={() => undefined} />);
    expect(screen.getByRole("button", { name: "Download PSBT" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Signed PSBT (base64)"), "cHNidP8BAA==");
    await userEvent.click(screen.getByRole("button", { name: "Send my signature" }));
    await vi.waitFor(() => expect(cosign).toHaveBeenCalledWith("deal_1", ms[0]!.id, "cHNidP8BAA=="));
  });
});
