import { describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { ColdReadInvitations, Reader } from "../ColdRead";
import { tools } from "@/lib/api/tools";

describe("Cold Read 60-second reader", () => {
  it("shows the text with a countdown, then hides it and shows the questions", () => {
    vi.useFakeTimers();
    let t = 0;
    const now = () => t;
    render(<Reader read={{ assignment_id: "a1", title: "T", text: "Secret abstract", window_seconds: 60, questions: { about: "What is this about?", found: "What did they find?" } }} onDone={() => {}} now={now} />);
    expect(screen.getByText("Secret abstract")).toBeInTheDocument();
    expect(screen.getByRole("timer")).toHaveTextContent("60s");
    act(() => { t = 30_000; vi.advanceTimersByTime(300); });
    expect(screen.getByRole("timer")).toHaveTextContent("30s");
    act(() => { t = 61_000; vi.advanceTimersByTime(300); });
    expect(screen.queryByText("Secret abstract")).not.toBeInTheDocument();
    expect(screen.getByLabelText("What is this about?")).toBeInTheDocument();
    vi.useRealTimers();
  });
});

describe("Cold Read after a reload (review 736d350 #19)", () => {
  it("an already opened read offers the questions again, never the text", async () => {
    vi.spyOn(tools, "get").mockResolvedValue([{ assignment_id: "a2", status: "opened", window_seconds: 60, questions: { about: "What is this about?" } }]);
    const send = vi.spyOn(tools, "send");
    render(<ColdReadInvitations />);
    (await screen.findByRole("button", { name: "Answer from memory" })).click();
    expect(await screen.findByLabelText("What is this about?")).toBeInTheDocument();
    expect(send).not.toHaveBeenCalled();  // no second /open (409)
  });
});
