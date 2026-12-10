import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { ProfileView } from "../ProfileView";
import type { Profile } from "@/lib/api/profile";

const p = { user_id: "u1", display_name: "Ada", bio: "", fields: ["Ecology"], methods: [], topics: [], goals: [], career_stage: "postdoc",
  open_questions: [], languages: [], links: {}, visibility: {} } as unknown as Profile;

describe("ProfileView", () => {
  it("shows the career stage by its label, not the stored value", () => {
    render(<ProfileView p={p} />);
    expect(screen.getByText("Postdoc · Ecology")).toBeInTheDocument();
  });
  it("keeps a value it has no label for", () => {
    render(<ProfileView p={{ ...p, career_stage: "Research fellow", fields: [] }} />);
    expect(screen.getByText("Research fellow")).toBeInTheDocument();
  });
});
