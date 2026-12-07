import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { InstallsPicker, choiceOf, visibleBundles, type InstallsCatalog } from "../WorkspaceInstalls";
import { collectValues } from "../FormFields";
import { buildBody } from "@/lib/api/tools";
import { featureBySlug, type Field } from "@/lib/features";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";

beforeEach(() => { setMockMode(true); resetMock(); });
afterEach(() => setMockMode(null));

const field: Field = { name: "installs", label: "Tool bundles", type: "installs" };

describe("workspace tool bundles", () => {
  it("filters bundles by field and sends only ticked optional tools", async () => {
    const { container } = render(<form aria-label="f"><InstallsPicker name="installs" id="i" /></form>);
    await userEvent.click(await screen.findByLabelText("Field biology"));
    expect(screen.getByText("Bioimage analysis")).toBeInTheDocument();
    expect(screen.getByText("Essentials")).toBeInTheDocument(); // general bundles always listed
    expect(screen.queryByText("Formal maths")).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Bundle Bioimage analysis"));
    expect(screen.getByText(/Every tool here is optional/)).toBeInTheDocument();
    expect(screen.getByText(/Fiji checks for updates/)).toBeInTheDocument(); // caveat before install
    await userEvent.click(screen.getByLabelText("Bioimage analysis: Fiji"));
    await userEvent.click(screen.getByLabelText("Allow paid"));
    const form = container.querySelector("form")!;
    const { values } = await collectValues([field], form);
    expect(values.installs).toEqual({ fields: ["biology"], bundles: ["bioimage"], tools: ["fiji"], with_optional: false, tiers: ["open", "paid"] });
    expect(buildBody([field], values, {})).toEqual(values.installs); // spread into the create body
  });

  it("sends nothing when nothing is picked", async () => {
    const { container } = render(<form><InstallsPicker name="installs" id="i" /></form>);
    await screen.findByLabelText("Field biology");
    const { values } = await collectValues([field], container.querySelector("form")!);
    expect(values.installs).toBeUndefined();
    expect(buildBody([field], values, {})).toEqual({});
  });

  it("helpers: show all fields when none chosen, drop tools of unticked bundles", () => {
    const cat = { base_fields: ["general"], bundles: [{ id: "a", label: "A", field: "general", tools: [] }, { id: "b", label: "B", field: "math", tools: [] }] } as unknown as InstallsCatalog;
    expect(visibleBundles(cat, []).length).toBe(2);
    expect(visibleBundles(cat, ["biology"]).map((b) => b.id)).toEqual(["a"]);
    expect(choiceOf([], new Set(["a"]), { a: new Set(["x"]), b: new Set(["y"]) }, false, new Set()).tools).toEqual(["x"]);
  });

  it("is on the workspace create form", () => {
    const create = featureBySlug("workspaces")!.sections.find((s) => s.create)!.create!;
    expect(create.fields.some((f) => f.type === "installs")).toBe(true);
  });
});
