"use client";
// Inline replacements for window.confirm / window.prompt: browser pop-ups block the page, look foreign to Agora's
// style, and some embedded browsers suppress them (the action then silently does nothing).
import { useState, type ReactNode } from "react";

/** A button that asks "are you sure?" in place before running `onConfirm`. */
export function ConfirmButton({ label, question, yesLabel, onConfirm, danger = true, disabled, className = "btn-sm" }: {
  label: ReactNode;
  question: string;
  yesLabel?: string;
  onConfirm: () => void | Promise<void>;
  danger?: boolean;
  disabled?: boolean;
  className?: string;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!asking) {
    return (
      <button type="button" className={`btn ${className}${danger ? " btn-danger" : ""}`} disabled={disabled} onClick={() => setAsking(true)}>
        {label}
      </button>
    );
  }
  return (
    <span className="inline-ask" role="group" aria-label={question}>
      <span className="small">{question}</span>
      <button type="button" className={`btn ${className}${danger ? " btn-danger" : " btn-primary"}`} disabled={busy}
        onClick={async () => {
          setBusy(true);
          try {
            await onConfirm();
            setAsking(false);
          } finally {
            setBusy(false);
          }
        }}>
        {busy ? "Working…" : yesLabel ?? "Yes"}
      </button>
      <button type="button" className={`btn ${className} btn-ghost`} onClick={() => setAsking(false)}>Cancel</button>
    </span>
  );
}

/** A button that opens a one-line text box in place and sends what the member typed. */
export function AskButton({ label, prompt, submitLabel, onSubmit, required = false, danger = false, className = "btn-sm" }: {
  label: ReactNode;
  prompt: string;
  submitLabel?: string;
  onSubmit: (text: string) => void | Promise<void>;
  required?: boolean;
  danger?: boolean;
  className?: string;
}) {
  const [asking, setAsking] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  if (!asking) {
    return (
      <button type="button" className={`btn ${className}${danger ? " btn-danger" : ""}`} onClick={() => setAsking(true)}>{label}</button>
    );
  }
  return (
    <form className="inline-ask" aria-label={prompt} onSubmit={async (e) => {
      e.preventDefault();
      if (required && !text.trim()) return;
      setBusy(true);
      try {
        await onSubmit(text.trim());
        setAsking(false);
        setText("");
      } finally {
        setBusy(false);
      }
    }}>
      <input aria-label={prompt} placeholder={prompt} value={text} onChange={(e) => setText(e.target.value)} required={required} autoFocus />
      <button type="submit" className={`btn ${className}${danger ? " btn-danger" : " btn-primary"}`} disabled={busy}>
        {busy ? "Working…" : submitLabel ?? "Send"}
      </button>
      <button type="button" className={`btn ${className} btn-ghost`} onClick={() => setAsking(false)}>Cancel</button>
    </form>
  );
}
