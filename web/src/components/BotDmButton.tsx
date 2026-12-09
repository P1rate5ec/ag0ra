"use client";
import { useState } from "react";
import { bots } from "@/lib/api";
import { dmUrl } from "@/lib/chatLinks";

/** Opens (or reuses) a direct-message conversation with a bot through Agora, then links to it in chat.
 * Members cannot start DMs in the chat engine themselves (only Agora's bridge bot can). */
export function BotDmButton({ botId, botName }: { botId: string; botName: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function open() {
    setBusy(true);
    setErr(null);
    try {
      const dm = await bots.openDm(botId);
      setUrl(dmUrl(dm.conversation_id));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not open the conversation.");
    } finally {
      setBusy(false);
    }
  }

  if (url) {
    return (
      <a className="btn btn-sm" href={url} target="_blank" rel="noreferrer" aria-label={`Open chat with ${botName}`}>
        Open chat
      </a>
    );
  }
  return (
    <span className="row">
      <button type="button" className="btn btn-sm" onClick={open} disabled={busy} aria-label={`Message ${botName}`}>
        {busy ? "Opening…" : "Message"}
      </button>
      {err && <span role="alert" className="small">{err}</span>}
    </span>
  );
}
