import { afterEach, describe, expect, it } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { en } from "../en";
import { fr } from "../fr";
import { I18nProvider, useT, pickLang, setLang, translate, currentLang, LANG_KEY } from "..";
import { LANG_BOOT_SCRIPT } from "../lang";
import { LanguageSection } from "@/components/a11y/LanguageSection";
import { LanguageSwitch } from "@/components/a11y/LanguageSwitch";

afterEach(() => { document.documentElement.lang = "en"; });

describe("dictionaries", () => {
  it("French has every English key, no extras, and no empty value", () => {
    expect(Object.keys(fr).sort()).toEqual(Object.keys(en).sort());
    for (const [k, v] of Object.entries(fr)) expect(v.trim(), k).not.toBe("");
  });

  it("keeps the same {placeholders} in both languages", () => {
    const ph = (s: string) => (s.match(/\{\w+\}/g) ?? []).sort();
    for (const k of Object.keys(en) as (keyof typeof en)[]) expect(ph(fr[k]), k).toEqual(ph(en[k]));
  });

  it("never names an age and keeps Agora untranslated", () => {
    for (const d of [en, fr]) {
      for (const [k, v] of Object.entries(d)) {
        expect(v, k).not.toMatch(/\b1[38]\b|\badult|\bmajeur|\bâge\b/i);
      }
    }
    expect(fr["signin.footer"]).toMatch(/^Agora/);
  });

  it("uses Canadian French vocabulary", () => {
    expect(fr["nav./chats"]).toMatch(/Clavardage/);
    expect(fr["settings.notif.ch.email_digest"]).toMatch(/courriel/);
  });
});

describe("language choice", () => {
  it("prefers a stored choice, else the browser (fr* -> fr), else English", () => {
    expect(pickLang("fr", "en-US")).toBe("fr");
    expect(pickLang("en", "fr-CA")).toBe("en");
    expect(pickLang(null, "fr-CA")).toBe("fr");
    expect(pickLang("de", "FR")).toBe("fr");
    expect(pickLang(null, "en-CA")).toBe("en");
    expect(pickLang(null, undefined)).toBe("en");
    expect(currentLang()).toBe("en"); // jsdom: en-US, nothing stored
  });

  it("the before-paint script sets <html lang> from the stored choice", () => {
    window.localStorage.setItem(LANG_KEY, "fr");
    new Function(LANG_BOOT_SCRIPT)();
    expect(document.documentElement.lang).toBe("fr");
  });

  it("fills placeholders", () => {
    expect(translate("en", "shell.signedInAs", { name: "Ada" })).toBe("Signed in as Ada");
    expect(translate("fr", "ob.step", { i: 2, n: 10 })).toBe("Étape 2 sur 10");
  });
});

function Probe() {
  const t = useT();
  return <p>{t("shell.signOut")}</p>;
}

describe("I18nProvider and useT", () => {
  it("switches every mounted component and <html lang> when the language changes", async () => {
    render(<I18nProvider><Probe /><LanguageSection /></I18nProvider>);
    expect(screen.getByText("Sign out")).toBeInTheDocument();
    await userEvent.setup().selectOptions(screen.getByLabelText("Interface language"), "fr");
    expect(screen.getByText("Se déconnecter")).toBeInTheDocument();
    expect(screen.getByLabelText("Langue de l'interface")).toHaveValue("fr");
    expect(document.documentElement.lang).toBe("fr");
    expect(window.localStorage.getItem(LANG_KEY)).toBe("fr");
  });

  it("starts in French when French was stored, and works without a provider", () => {
    window.localStorage.setItem(LANG_KEY, "fr");
    render(<Probe />);
    expect(screen.getByText("Se déconnecter")).toBeInTheDocument();
    act(() => setLang("en"));
    expect(screen.getByText("Sign out")).toBeInTheDocument();
  });

  it("the sign-in switch names the other language in that language", async () => {
    render(<><LanguageSwitch /><Probe /></>);
    const btn = screen.getByRole("button", { name: "Français" });
    expect(btn).toHaveAttribute("lang", "fr");
    await userEvent.setup().click(btn);
    expect(screen.getByRole("button", { name: "English" })).toBeInTheDocument();
    expect(screen.getByText("Se déconnecter")).toBeInTheDocument();
  });
});
