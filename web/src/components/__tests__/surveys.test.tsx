import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError, setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { surveys, surveyBody, type OwnedSurvey } from "@/lib/api/surveys";
import { SurveyBuilder } from "../surveys/SurveyBuilder";
import { ResultsView } from "../surveys/ResultsView";
import { TakeSurvey } from "../surveys/TakeSurvey";
import { AnswerTab, ReviewQueue } from "../surveys/SurveyLists";
import { SurveyManage } from "../surveys/SurveyManage";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: vi.fn() }), usePathname: () => "/surveys", useSearchParams: () => new URLSearchParams() }));
beforeEach(() => { vi.restoreAllMocks(); setMockMode(true); resetMock(); });

describe("Survey builder", () => {
  it("builds a free group poll with typed questions and only group fields", async () => {
    const create = vi.spyOn(surveys, "create");
    const onCreated = vi.fn();
    const user = userEvent.setup();
    render(<SurveyBuilder onCreated={onCreated} />);
    await screen.findByRole("option", { name: "Bayesian Methods Reading Group" });
    await user.type(screen.getByLabelText("Title"), "Which paper next?");
    const q1 = screen.getByRole("group", { name: "Question 1" });
    await user.type(within(q1).getByLabelText("Question text"), "Pick one");
    await user.type(within(q1).getByLabelText(/Options/), "Paper A\nPaper B");
    await user.click(screen.getByRole("button", { name: /Add a question/ }));
    const q2 = screen.getByRole("group", { name: "Question 2" });
    await user.selectOptions(within(q2).getByLabelText("Type"), "scale");
    await user.type(within(q2).getByLabelText("Question text"), "How keen are you?");
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    await vi.waitFor(() => expect(onCreated).toHaveBeenCalled());
    const sent = create.mock.calls[0]![0];
    expect(surveyBody(sent)).toEqual({
      audience: "group", group_id: "g_bayes", title: "Which paper next?", description: "",
      questions: [
        { id: "q1", type: "single", text: "Pick one", required: true, options: ["Paper A", "Paper B"] },
        { id: "q2", type: "scale", text: "How keen are you?", required: true, min: 1, max: 5, labels: [] },
      ],
    });
  });

  it("asks Agora-wide surveys for consent, shows the price and names the sponsor of an ad", async () => {
    const create = vi.spyOn(surveys, "create");
    const user = userEvent.setup();
    render(<SurveyBuilder onCreated={vi.fn()} />);
    await user.selectOptions(screen.getByLabelText("Who answers"), "agora");
    expect(await screen.findByRole("option", { name: /CAD 5\.00/ })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Title"), "Null results");
    await user.type(within(screen.getByRole("group", { name: "Question 1" })).getByLabelText("Question text"), "Ever published one?");
    await user.type(within(screen.getByRole("group", { name: "Question 1" })).getByLabelText(/Options/), "Yes\nNo");
    await user.type(screen.getByLabelText(/Consent text/), "This study asks about null results. Answers are anonymous; withdraw any time before close.");
    await user.type(screen.getByLabelText(/Fields/), "ecology, statistics");
    await user.click(screen.getByLabelText(/This is sponsored/));
    expect(screen.getByText(/reviewed by Agora before they go live/)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Sponsor name/), "Notebook Co.");
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    await vi.waitFor(() => expect(create).toHaveBeenCalled());
    expect(surveyBody(create.mock.calls[0]![0])).toMatchObject({ audience: "agora", sponsored: true, sponsor_name: "Notebook Co.", min_k: 10,
      targeting: { fields: ["ecology", "statistics"], topics: [] }, ethics: { approved: false } });
  });
});

describe("Answering", () => {
  it("needs opt-in, then consent; records anonymously and lets the member withdraw", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<AnswerTab />);
    expect(await screen.findByText("No surveys for you right now.")).toBeInTheDocument();
    await user.click(screen.getByLabelText(/Show me Agora-wide surveys/));
    await user.click(screen.getByRole("button", { name: "Save" }));
    const link = await screen.findByRole("link", { name: "How do you share negative results?" });
    unmount();
    const s = await surveys.take(link.getAttribute("href")!.split("/")[2]!);
    const answer = vi.spyOn(surveys, "answer");
    render(<TakeSurvey survey={s} />);
    expect(screen.getByText(/stored without your name/)).toBeInTheDocument();
    await user.click(screen.getByLabelText("Tried, rejected"));
    await user.click(screen.getByLabelText("4"));
    const send = screen.getByRole("button", { name: "Send answers" });
    expect(send).toBeDisabled();
    await user.click(screen.getByLabelText(/agree to take part/));
    await user.click(send);
    expect(await screen.findByText(/recorded anonymously/)).toBeInTheDocument();
    expect(answer).toHaveBeenCalledWith(s.id, true, { q1: "Tried, rejected", q2: 4 });
    await user.click(screen.getByRole("button", { name: "Withdraw my answers" }));
    expect(await screen.findByText(/withdrawn and deleted/)).toBeInTheDocument();
  });
});

describe("Results", () => {
  it("shows nothing below the minimum and hides small cells", () => {
    const { rerender } = render(<ResultsView results={{ survey_id: "s", status: "live", min_k: 10, released: false, message: "Results appear once at least 10 people have answered" }} />);
    expect(screen.getByText(/at least 10 people/)).toBeInTheDocument();
    rerender(<ResultsView results={{ survey_id: "s", status: "live", min_k: 10, released: true, responses: 10, updates_in_batches_of: 5, questions: [
      { id: "q1", type: "single", text: "Pick", answered: 10, options: [{ option: "A", count: 8 }, { option: "B", count: null, label: "fewer than 3" }, { option: "C", count: 0 }] },
      { id: "q2", type: "number", text: "Age", answered: 10, mean: 41.2, median: 40, q1: 33, q3: 50 },
    ] }} />);
    expect(screen.getByText("fewer than 3")).toBeInTheDocument();
    expect(screen.getByText(/batches of 5/)).toBeInTheDocument();
    expect(screen.getByText("33 to 50")).toBeInTheDocument();
  });
});

describe("Owner view", () => {
  const draft = { id: "sv_x", audience: "agora", group_id: null, title: "Null results", description: "", questions: [{ id: "q1", type: "single", text: "Q", required: true, options: ["a", "b"] }],
    targeting: {}, consent_text: "", ethics: {}, raw_export: false, retention_days: 365, min_k: 10, status: "draft", max_responses: 300, duration_days: 30, paid: false,
    price_minor: 0, currency: "CAD", sponsored: false, sponsor_name: "", review_status: null, review_reason: null, review_note: null, likes: 0, dislikes: 0, closes_at: null } as OwnedSurvey;

  it("shows the hosted top-up when publishing needs payment (402)", async () => {
    vi.spyOn(surveys, "reach").mockResolvedValue({ survey_id: "sv_x", reach: "25 to 100" });
    vi.spyOn(surveys, "publish").mockRejectedValue(new ApiError(402, "Request failed (402)", { status: "payment_required", survey_id: "sv_x", message: "top up",
      price_minor: 500, currency: "CAD", shortfall_minor: 300, checkout: { checkout_id: "co_1", url: "https://pay.example/co_1" } }));
    render(<SurveyManage survey={draft} onChange={vi.fn()} />);
    expect(screen.getByText("Not paid yet")).toBeInTheDocument();
    expect(await screen.findByText(/25 to 100 opted-in members/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Pay and publish" }));
    expect(await screen.findByText(/short by CAD 3\.00/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Top up wallet" })).toHaveAttribute("href", "https://pay.example/co_1");
  });
});

describe("Ad review queue", () => {
  it("lets a moderator refuse only for the allowed reasons with a note", async () => {
    const review = vi.spyOn(surveys, "review");
    const user = userEvent.setup();
    render(<ReviewQueue />);
    expect(await screen.findByText("Lab notebook software in 2027")).toBeInTheDocument();
    expect(screen.getByText(/not a reason to refuse/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Refuse…" }));
    expect(within(screen.getByLabelText("Reason")).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["incites_violence", "illegal"]);
    await user.type(screen.getByLabelText(/breaks the rule/), "Calls for attacks on a named lab.");
    await user.click(screen.getByRole("button", { name: "Refuse and refund" }));
    await vi.waitFor(() => expect(review).toHaveBeenCalledWith(expect.any(String), "reject", "incites_violence", "Calls for attacks on a named lab."));
    expect(await screen.findByText(/No sponsored surveys are waiting/)).toBeInTheDocument();
  });
});
