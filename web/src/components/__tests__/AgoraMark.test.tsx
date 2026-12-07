import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { AgoraMark } from "../AgoraMark";

describe("AgoraMark", () => {
  it("is an image named Agora by default, with dusk colours", () => {
    const { container } = render(<AgoraMark />);
    expect(screen.getByRole("img", { name: "Agora" })).toBeTruthy();
    expect(container.querySelector('[stroke="#bb9af7"]')).not.toBeNull();
    expect(container.querySelector('[fill="#f479b8"]')).not.toBeNull();
  });

  it("mono follows the text colour and honours size and title", () => {
    const { container } = render(<AgoraMark variant="mono" size={46} title="Agora home" />);
    expect(screen.getByRole("img", { name: "Agora home" })).toBeTruthy();
    expect(container.querySelector('[stroke="currentColor"]')).not.toBeNull();
    expect(container.querySelector('[stroke="#bb9af7"]')).toBeNull();
    const svg = container.querySelector("svg")!;
    expect(svg.getAttribute("height")).toBe("46");
    expect(svg.getAttribute("width")).toBe(String((46 * 80) / 92));
  });

  it("is hidden from assistive tech when decorative", () => {
    const { container } = render(<AgoraMark title="" />);
    expect(screen.queryByRole("img")).toBeNull();
    expect(container.querySelector("svg")!.getAttribute("aria-hidden")).toBe("true");
  });
});
