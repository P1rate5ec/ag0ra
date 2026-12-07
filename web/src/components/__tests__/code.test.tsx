import { render, screen, waitFor, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CodeBlock, CodeText, splitFences, loadHighlighter, highlightToHtml } from "@/components/CodeBlock";
import { CodePrefsSection } from "@/components/CodePrefs";
import { DEFAULT_CODE_PREFS, getCodePrefs, setCodePrefs } from "@/lib/codePrefs";

describe("codePrefs", () => {
  it("defaults to Agora Dusk and JetBrains Mono, and ignores unknown or broken values", () => {
    expect(getCodePrefs()).toEqual(DEFAULT_CODE_PREFS);
    window.localStorage.setItem("agora.code", JSON.stringify({ scheme: "nope", font: "comic-sans" }));
    expect(getCodePrefs()).toEqual(DEFAULT_CODE_PREFS);
    window.localStorage.setItem("agora.code", "{not json");
    expect(getCodePrefs()).toEqual(DEFAULT_CODE_PREFS);
  });

  it("saves to localStorage", () => {
    setCodePrefs({ scheme: "gruvbox-dark" });
    expect(JSON.parse(window.localStorage.getItem("agora.code")!)).toEqual({ scheme: "gruvbox-dark", font: "jetbrains-mono" });
  });
});

describe("CodeBlock", () => {
  it("highlights Python with token spans and keeps the text intact", async () => {
    const code = 'def f(x):\n    return "hi" + 1  # note';
    const { container } = render(<CodeBlock code={code} language="python" />);
    await waitFor(() => expect(container.querySelector(".hljs-keyword")).not.toBeNull());
    expect(container.querySelector(".hljs-string")?.textContent).toBe('"hi"');
    expect(container.querySelector(".hljs-number")?.textContent).toBe("1");
    expect(container.querySelector(".hljs-comment")?.textContent).toBe("# note");
    expect(container.querySelector("pre")?.textContent).toBe(code);
    expect(screen.getByText("python")).toBeInTheDocument();
  });

  it("never renders the snippet as HTML", async () => {
    const code = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
    const { container } = render(<CodeBlock code={code} language="javascript" />);
    await loadHighlighter();
    await waitFor(() => expect(container.querySelector("code.hljs")).not.toBeNull());
    expect(container.querySelector("img, script")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toBe(code);
  });

  it("leaves plain text unhighlighted", async () => {
    const hljs = await loadHighlighter();
    expect(highlightToHtml(hljs, "just words", "text")).toBeNull();
  });

  it("wears the member's scheme and font, and follows changes live", async () => {
    const { container } = render(<CodeBlock code="let a = 1" language="javascript" />);
    const fig = container.querySelector("figure.agora-code") as HTMLElement;
    expect(fig.hasAttribute("data-code-theme")).toBe(false); // default: Dusk following the site theme
    expect(fig.style.getPropertyValue("--agora-code-font")).toContain("JetBrains Mono");
    act(() => { setCodePrefs({ scheme: "tokyo-night", font: "fira-code" }); });
    expect(fig.getAttribute("data-code-theme")).toBe("tokyo-night");
    expect(fig.style.getPropertyValue("--agora-code-font")).toContain("Fira Code");
  });
});

describe("CodeText", () => {
  it("splits fenced blocks with an optional language", () => {
    expect(splitFences("a\n```py\nx = 1\n```\nb")).toEqual([
      { kind: "text", text: "a\n" }, { kind: "block", code: "x = 1", lang: "py" }, { kind: "text", text: "\nb" },
    ]);
    expect(splitFences("no ``` close")).toEqual([{ kind: "text", text: "no ``` close" }]);
  });

  it("renders fences as code blocks and backticks as inline code", () => {
    const { container } = render(<CodeText text={"Try `npm test`:\n```bash\nnpm test\n```"} />);
    expect(container.querySelector("code.agora-code-inline")?.textContent).toBe("npm test");
    expect(container.querySelector("figure.agora-code pre")?.textContent).toBe("npm test");
  });
});

describe("Settings > Code", () => {
  it("lets a member pick a scheme and a font, previews them, and resets", async () => {
    const user = userEvent.setup();
    const { container } = render(<CodePrefsSection />);
    expect(screen.getByRole("heading", { name: "Code" })).toBeInTheDocument();
    const scheme = screen.getByLabelText("Colour scheme") as HTMLSelectElement;
    const font = screen.getByLabelText("Code font") as HTMLSelectElement;
    expect(scheme.value).toBe("agora-dusk-auto");
    expect(font.value).toBe("jetbrains-mono");

    await user.selectOptions(scheme, "catppuccin-mocha");
    await user.selectOptions(font, "ibm-plex-mono");
    expect(getCodePrefs()).toEqual({ scheme: "catppuccin-mocha", font: "ibm-plex-mono" });
    const preview = container.querySelector("figure.agora-code") as HTMLElement;
    expect(preview.getAttribute("data-code-theme")).toBe("catppuccin-mocha");
    expect(preview.style.getPropertyValue("--agora-code-font")).toContain("IBM Plex Mono");

    await user.click(screen.getByRole("button", { name: "Reset to Agora Dusk" }));
    expect(getCodePrefs()).toEqual(DEFAULT_CODE_PREFS);
    expect(scheme.value).toBe("agora-dusk-auto");
  });
});
