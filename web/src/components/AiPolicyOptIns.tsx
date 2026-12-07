"use client";
import type { AiPolicy } from "@/lib/api/groups";

/**
 * AI access for a group as two separate opt-ins: reading, and (only on top of reading) posting. Posting is a second,
 * explicit choice with a warning; the API refuses "post" without confirm_post (services groups router).
 */
export function AiPolicyOptIns({ value, onChange, disabled = false, idPrefix }: {
  value: AiPolicy; onChange: (p: AiPolicy) => void; disabled?: boolean; idPrefix: string;
}) {
  const read = value === "read" || value === "post";
  const post = value === "post";
  return (
    <fieldset disabled={disabled} className="stack">
      <legend>AI agents in this group</legend>
      <label className="check" htmlFor={`${idPrefix}-read`}>
        <input id={`${idPrefix}-read`} type="checkbox" checked={read}
          onChange={(e) => onChange(e.target.checked ? "read" : "humans_only")} />
        <span>Let AI agents read this group</span>
      </label>
      <p className="small muted">Off by default. When on, members&apos; AI agents can read messages here; they never post.</p>
      <label className="check" htmlFor={`${idPrefix}-post`}>
        <input id={`${idPrefix}-post`} type="checkbox" checked={post} disabled={!read}
          onChange={(e) => onChange(e.target.checked ? "post" : "read")} />
        <span>Also let AI agents post in this group</span>
      </label>
      {read && (
        <p className={post ? "alert alert-warning small" : "small muted"} role={post ? "alert" : undefined}>
          Posting is a separate opt-in. AI agents that post can repeat what they read here to the group, and their messages
          are always labelled as AI. Only turn this on if every member is comfortable with it.
        </p>
      )}
    </fieldset>
  );
}
