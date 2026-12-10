import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { failNextFeedAction, setMockRanker } from "@/lib/api/mock/feedsocial";
import { feed } from "@/lib/api";
import { clearSeen, markSeen, readSeen } from "@/lib/feed/seen";
import HomePage from "@/app/(app)/home/page";
import { FeedSettingsSection } from "../feed/FeedSettings";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/home", useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

beforeEach(() => { setMockMode(true); resetMock(); window.sessionStorage.clear(); });

async function openForYou(user: ReturnType<typeof userEvent.setup>) {
  render(<HomePage />);
  await user.click(await screen.findByRole("tab", { name: "For you" }));
  return screen.findAllByRole("article");
}

describe("Home tabs", () => {
  it("opens on Following, newest first, and says it is not ranked", async () => {
    render(<HomePage />);
    expect(await screen.findByRole("tab", { name: "Following" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText("Newest first, from people you follow. Nothing here is ranked.")).toBeInTheDocument();
    await screen.findAllByRole("article");
    expect(screen.queryByText("Why this post?")).not.toBeInTheDocument();  // no ranking, nothing to explain
  });

  it("opens on For you once the member chooses it, and Following stays one tap away", async () => {
    await feed.setPreferences({ home_default: "for_you" });
    const user = userEvent.setup();
    render(<HomePage />);
    expect(await screen.findByRole("tab", { name: "For you" })).toHaveAttribute("aria-selected", "true");
    await user.click(screen.getByRole("tab", { name: "Following" }));
    expect(screen.getByRole("tab", { name: "Following" })).toHaveAttribute("aria-selected", "true");
  });
});

describe("Why this post?", () => {
  it("gives the reason in a sentence and the details on request", async () => {
    const user = userEvent.setup();
    const [first, second] = await openForYou(user);
    expect(within(first!).getByText("Sofía Ramírez is a strong research match for you.")).toBeInTheDocument();
    expect(within(second!).getByText(/^You follow [^.]+\.$/)).toBeInTheDocument();
    await user.click(within(first!).getByText("Why this post?"));
    const reasons = within(first!).getByRole("list", { name: "What counted for this post" });
    expect(within(reasons).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "You and the author match as researchers34% of its score",
      "Close to your research profile31% of its score",
      "Shared field: Statistics10% of its score",
    ]);
    expect(within(first!).getByText("From someone you don't follow, so it ranks a little lower.")).toBeInTheDocument();
    expect(within(first!).getByText(/Your feedback is private: the author is never told\./)).toBeInTheDocument();
    expect(within(first!).getByRole("link", { name: "How For you works" })).toHaveAttribute("href", "/settings#feed");
  });

  it("Show less hides the post at once, can be undone, and stays hidden after a reload", async () => {
    const user = userEvent.setup();
    const [first] = await openForYou(user);
    await user.click(within(first!).getByText("Why this post?"));
    await user.click(within(first!).getByRole("button", { name: "Show less like this" }));
    expect(await screen.findByText(/Hidden\. You'll see less like this\./)).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect((await feed.forYouTimeline()).items.map((s) => s.id)).toEqual(["s2"]);
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findAllByRole("article")).toHaveLength(2);
    expect((await feed.forYouTimeline()).items.map((s) => s.id)).toEqual(["s3", "s2"]);
  });

  it("Show more is a toggle and failures are said, not swallowed", async () => {
    const user = userEvent.setup();
    const [first] = await openForYou(user);
    await user.click(within(first!).getByText("Why this post?"));
    const more = within(first!).getByRole("button", { name: "Show more like this" });
    await user.click(more);
    expect(await within(first!).findByText(/You'll see more like this\./)).toBeInTheDocument();
    expect(more).toHaveAttribute("aria-pressed", "true");
    expect((await feed.preferences()).signals.more).toBe(1);
    await user.click(more);
    expect(more).toHaveAttribute("aria-pressed", "false");
    failNextFeedAction("feedback");
    await user.click(within(first!).getByRole("button", { name: "Show less like this" }));
    expect(await within(first!).findByRole("alert")).toHaveTextContent("Could not save that.");
    expect(screen.getAllByRole("article")).toHaveLength(2);
  });

  it("shows no explanations when the server runs the launch ranker", async () => {
    setMockRanker("classic");
    const user = userEvent.setup();
    await openForYou(user);
    expect(screen.queryByText("Why this post?")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Feed settings" })).not.toBeInTheDocument();
  });

  it("says when personalisation is off", async () => {
    await feed.setPreferences({ personalize: false });
    const user = userEvent.setup();
    const [first] = await openForYou(user);
    expect(await screen.findByText(/Personalisation is off/)).toBeInTheDocument();
    expect(within(first!).getByText("Recent on Agora.")).toBeInTheDocument();
  });
});

describe("Seen posts stay in the browser tab", () => {
  it("keeps a bounded list in sessionStorage and sends it in the request body, never the URL", async () => {
    for (let i = 0; i < 320; i++) markSeen(`p${i}`);
    markSeen("p319");
    expect(readSeen()).toHaveLength(300);
    expect(readSeen().at(-1)).toBe("p319");
    expect(window.localStorage.length).toBe(0);
    clearSeen();
    markSeen("s3");
    const out = await feed.forYouTimeline(40, readSeen());
    expect(out.items.map((s) => s.id)).toEqual(["s2", "s3"]);  // the seen post sinks
    window.sessionStorage.setItem("agora.forYou.seen", "{broken");
    expect(readSeen()).toEqual([]);
  });
});

describe("Settings: Home feed", () => {
  it("changes the default tab and the personalisation choices, and reverts when the server refuses", async () => {
    const user = userEvent.setup();
    render(<FeedSettingsSection />);
    const forYou = await screen.findByRole("radio", { name: /^For you/ });
    await user.click(forYou);
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect((await feed.preferences()).home_default).toBe("for_you");
    const learn = screen.getByRole("checkbox", { name: /Learn from my likes and saves/ });
    expect(learn).not.toBeChecked();  // opt-in
    await user.click(learn);
    expect((await feed.preferences()).learn_from_activity).toBe(true);
    failNextFeedAction("preferences");
    const suggest = screen.getByRole("checkbox", { name: /Let For you suggest my public posts/ });
    await user.click(suggest);
    expect(await screen.findByText(/Agora had a problem/)).toBeInTheDocument();
    expect(suggest).toBeChecked();
  });

  it("forgets what For you learned, after asking", async () => {
    await feed.feedback("s3", "less");
    const user = userEvent.setup();
    render(<FeedSettingsSection />);
    expect(await screen.findByText("Notes For you keeps from your feedback: 1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Forget them" }));
    const buttons = await screen.findAllByRole("button", { name: "Forget them" });
    await user.click(buttons.at(-1)!);
    expect(await screen.findByText("Forgotten.")).toBeInTheDocument();
    expect((await feed.preferences()).signals.less).toBe(0);
  });

  it("explains how For you works, with weights and what is never used", async () => {
    const user = userEvent.setup();
    render(<FeedSettingsSection />);
    await user.click(await screen.findByText("How For you works"));
    const table = await screen.findByRole("table");
    expect(within(table).getAllByRole("row")[1]).toHaveTextContent("Close to your research profile3");
    expect(screen.getByText("What you look at, click or how long you read. Agora does not track that.")).toBeInTheDocument();
  });

  it("offers only the default tab and the author choice on the launch ranker", async () => {
    setMockRanker("classic");
    render(<FeedSettingsSection />);
    expect(await screen.findByRole("radio", { name: /^Following/ })).toBeChecked();
    expect(screen.queryByRole("checkbox", { name: /Learn from my likes/ })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Let For you suggest/ })).toBeInTheDocument();
  });
});
