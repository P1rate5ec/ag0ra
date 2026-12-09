"use client";
import { useEffect, useRef, useState } from "react";
import { chat, CHAT_READ_EVENT } from "@/lib/api/chat";

const MIN_GAP_MS = 30_000;

/** Unread chat messages for the navigation badge. Refreshes on sign-in, on navigation at most every 30 s (each
 * refresh reads the chat engine), every 2 minutes, and at once when the member reads a conversation in Agora. */
export function useChatUnread(userId: string | null | undefined, pathname: string): number {
  const [n, setN] = useState(0);
  const [tick, setTick] = useState(0);
  const last = useRef({ at: 0, tick: 0, userId: "" as string | null | undefined });
  useEffect(() => {
    const bump = () => setTick((t) => t + 1);
    window.addEventListener(CHAT_READ_EVENT, bump);
    const id = window.setInterval(bump, 120_000);
    return () => { window.removeEventListener(CHAT_READ_EVENT, bump); window.clearInterval(id); };
  }, []);
  useEffect(() => {
    if (!userId) return;
    const now = Date.now();
    const prev = last.current;
    if (prev.tick === tick && prev.userId === userId && now - prev.at < MIN_GAP_MS) return;
    last.current = { at: now, tick, userId };
    // Not cancelled on navigation: a skipped (throttled) run must not drop the answer of the run before it.
    chat.unread().then((r) => setN(r.total)).catch(() => { /* badge only: keep the last value */ });
  }, [userId, pathname, tick]);
  return userId ? n : 0;
}
