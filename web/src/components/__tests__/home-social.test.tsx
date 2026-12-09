import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { mockDb, resetMock } from "@/lib/api/mock/router";
import { failNextFeedAction } from "@/lib/api/mock/feedsocial";
import { feed } from "@/lib/api";
import HomePage from "@/app/(app)/home/page";
import PostPage from "@/app/(app)/home/post/[id]/page";
import { StatusCard } from "../StatusCard";
import { Composer } from "../feed/Composer";

const push = vi.fn();
let params: Record<string, string> = {};
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn() }), usePathname: () => "/home", useSearchParams: () => new URLSearchParams(),
  useParams: () => params,
}));

beforeEach(() => { setMockMode(true); resetMock(); push.mockReset(); window.sessionStorage.clear(); params = {}; });

const firstPost = async () => (await screen.findAllByRole("article"))[0]!;

describe("Home post actions", () => {
  it("likes at once, keeps it after a reload, and unlikes", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<HomePage />);
    const post = await firstPost();
    const like = within(post).getByRole("button", { name: /^Like 37$/ });
    await user.click(like);
    expect(within(post).getByRole("button", { name: /^Liked 38$/ })).toHaveAttribute("aria-pressed", "true");
    unmount();
    render(<HomePage />);  // reload: the state comes from the server, not the component
    const again = await firstPost();
    const liked = await within(again).findByRole("button", { name: /^Liked 38$/ });
    await user.click(liked);
    expect(await within(again).findByRole("button", { name: /^Like 37$/ })).toHaveAttribute("aria-pressed", "false");
  });

  it("rolls back and says so when the server refuses", async () => {
    const user = userEvent.setup();
    render(<HomePage />);
    const post = await firstPost();
    failNextFeedAction("repost");
    await user.click(within(post).getByRole("button", { name: /^Repost 11$/ }));
    expect(await within(post).findByRole("alert")).toHaveTextContent("Could not update the repost.");
    expect(within(post).getByRole("button", { name: /^Repost 11$/ })).toHaveAttribute("aria-pressed", "false");
  });

  it("saves a post privately and lists it under Saved", async () => {
    const user = userEvent.setup();
    render(<HomePage />);
    const post = await firstPost();
    await user.click(within(post).getByRole("button", { name: "Save" }));
    expect(await within(post).findByRole("button", { name: "Saved" })).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("tab", { name: "Saved" }));
    expect(await screen.findByText("Only you can see your saved posts.")).toBeInTheDocument();
    const saved = await screen.findAllByRole("article");
    expect(saved).toHaveLength(1);
    expect(saved[0]).toHaveTextContent("Preprint out!");
  });

  it("replies inline, and the reply shows in the conversation", async () => {
    const user = userEvent.setup();
    render(<HomePage />);
    const post = await firstPost();
    await user.click(within(post).getByRole("button", { name: /^Reply 4$/ }));
    await user.type(within(post).getByLabelText("Your reply"), "Which warming scenario?");
    await user.click(within(post).getByRole("button", { name: "Reply" }));
    expect(await within(post).findByRole("button", { name: /^Reply 5$/ })).toBeInTheDocument();
    params = { id: "s1" };
    render(<PostPage />);
    expect(await screen.findByText("Which warming scenario?")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Replies" })).toHaveTextContent("Which warming scenario?");
  });
});

describe("Home new post", () => {
  it("shows your new post at once, even when the timeline has not caught up yet", async () => {
    const user = userEvent.setup();
    render(<HomePage />);
    await firstPost();
    // The feed engine adds a post to timelines in a background job: the reload right after posting misses it.
    const stale = { items: mockDb().timeline.slice(), feed_linked: true };
    const spy = vi.spyOn(feed, "homeTimeline").mockResolvedValueOnce(stale);
    await user.type(screen.getByLabelText("Your post"), "Posted while the engine is busy");
    await user.click(screen.getByRole("button", { name: /^Post$/ }));
    expect(await screen.findByText("Posted to your feed.")).toBeInTheDocument();
    await vi.waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
    expect((await screen.findAllByRole("article"))[0]).toHaveTextContent("Posted while the engine is busy");
    // The next reload does include it: it is shown once, not twice
    await user.type(screen.getByLabelText("Your post"), "A second post");
    await user.click(screen.getByRole("button", { name: /^Post$/ }));
    await vi.waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
    await screen.findByText("A second post");
    expect(screen.getAllByText("Posted while the engine is busy")).toHaveLength(1);
    expect(screen.getAllByText("A second post")).toHaveLength(1);
    spy.mockRestore();
  });
});

describe("Composer", () => {
  it("needs ALT text for every photo, shows the audience help, and posts with the chosen audience", async () => {
    const user = userEvent.setup();
    const posted = vi.fn();
    render(<Composer onPosted={posted} />);
    await user.type(screen.getByLabelText("Your post"), "Gel image from today");
    const file = new File([new Uint8Array([1, 2, 3])], "IMG_0001.jpg", { type: "image/jpeg" });
    URL.createObjectURL = vi.fn(() => "blob:preview");
    URL.revokeObjectURL = vi.fn();
    await user.upload(screen.getByLabelText("Add photo"), file);
    expect(screen.getByRole("button", { name: "Post" })).toBeDisabled();
    expect(screen.getByText(/Every photo needs a description/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Describe photo 1 (ALT text, required)"), "Agarose gel, six lanes");
    await user.selectOptions(screen.getByLabelText("Who can see this"), "private");
    expect(screen.getByText(/Only your followers and the people you mention/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Post" }));
    await vi.waitFor(() => expect(posted).toHaveBeenCalled());
    const top = mockDb().timeline[0]!;
    expect(top.visibility).toBe("private");
    expect(top.media?.[0]?.description).toBe("Agarose gel, six lanes");
  });

  it("keeps the draft through a reload in this tab, and Discard clears it", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<Composer onPosted={vi.fn()} />);
    await user.type(screen.getByLabelText("Your post"), "half a thought");
    unmount();
    render(<Composer onPosted={vi.fn()} />);
    expect(screen.getByLabelText("Your post")).toHaveValue("half a thought");
    expect(screen.getByText(/draft is back/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Discard draft" }));
    expect(screen.getByLabelText("Your post")).toHaveValue("");
    expect(window.sessionStorage.length).toBe(0);
  });

  it("keeps the text when posting fails", async () => {
    const user = userEvent.setup();
    render(<Composer onPosted={vi.fn()} />);
    await user.type(screen.getByLabelText("Your post"), "do not lose me");
    failNextFeedAction("post");
    await user.click(screen.getByRole("button", { name: "Post" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByLabelText("Your post")).toHaveValue("do not lose me");
  });

  it("a reply cannot pick a wider audience than its parent", () => {
    render(<Composer replyTo="s1" parentAudience="private" onPosted={vi.fn()} />);
    const sel = screen.getByLabelText("Who can see this");
    expect(within(sel).getByRole("option", { name: "Public" })).toBeDisabled();
    expect(sel).toHaveValue("private");
  });
});

describe("StatusCard", () => {
  it("folds a post behind its content warning, and shows photos with their ALT text", async () => {
    const user = userEvent.setup();
    render(<StatusCard s={{ id: "s_cw", account_id: "m1", text: "the hidden result", created_at: new Date().toISOString(),
      author: { user_id: "u_lin", display_name: "Lin" }, spoiler_text: "unpublished data",
      media: [{ id: "m1", type: "image", url: "https://social.example/a.png", preview_url: "https://social.example/a_s.png", description: "A plot" }] }} />);
    expect(screen.getByText("unpublished data")).toBeInTheDocument();
    expect(screen.getByText("the hidden result")).not.toBeVisible();
    await user.click(screen.getByRole("button", { name: "Show post" }));
    expect(screen.getByText("the hidden result")).toBeVisible();
    expect(screen.getByRole("img", { name: "A plot" })).toHaveAttribute("referrerpolicy", "no-referrer");
  });

  it("does not offer repost for a followers-only post, and names who reposted", () => {
    render(<StatusCard s={{ id: "s_p", account_id: "m1", text: "x", created_at: new Date().toISOString(), author: null,
      visibility: "private", boosted_by: { user_id: "u_ada", display_name: "Ada" }, timeline_id: "w1" }} />);
    expect(screen.getByRole("button", { name: /^Repost/ })).toBeDisabled();
    expect(screen.getByText("Reposted by Ada")).toBeInTheDocument();
    expect(screen.getByText("Followers only")).toBeInTheDocument();
  });
});
