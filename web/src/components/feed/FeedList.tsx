"use client";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { FeedStatus, Timeline } from "@/lib/api/feed";
import type { ApiState } from "@/lib/useApi";
import { useT } from "@/lib/i18n";
import { markSeen } from "@/lib/feed/seen";
import { StatusCard } from "../StatusCard";

/** True while the browser says it is offline. */
export function useOnline(): boolean {
  const [online, setOnline] = useState(true);
  useEffect(() => {
    const sync = () => setOnline(navigator.onLine);
    sync();
    window.addEventListener("online", sync);
    window.addEventListener("offline", sync);
    return () => { window.removeEventListener("online", sync); window.removeEventListener("offline", sync); };
  }, []);
  return online;
}

export function OfflineNote() {
  const t = useT();
  const online = useOnline();
  if (online) return null;
  return <p role="status" className="alert small">{t("post.offline")}</p>;
}

/** Placeholder cards while a list loads (announced once, not per card). */
export function FeedSkeleton({ n = 3 }: { n?: number }) {
  const t = useT();
  return (
    <div aria-busy="true">
      <p className="sr-only" aria-live="polite">{t("post.loading")}</p>
      {Array.from({ length: n }, (_, i) => (
        <div key={i} className="card post skeleton" aria-hidden="true">
          <span className="sk sk-line w30" /><span className="sk sk-line w90" /><span className="sk sk-line w70" />
        </div>
      ))}
    </div>
  );
}

/** Notes that a For you post was on screen for a moment, in this browser tab only (lib/feed/seen.ts), so the next
 * For you load can rank it lower. Nothing is sent when it happens. */
function SeenMark({ id, children }: { id: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const io = new IntersectionObserver(([e]) => {
      if (e?.isIntersecting && !timer) timer = setTimeout(() => { markSeen(id); io.disconnect(); }, 1500);
      else if (!e?.isIntersecting && timer) { clearTimeout(timer); timer = null; }
    }, { threshold: 0.6 });
    io.observe(el);
    return () => { io.disconnect(); if (timer) clearTimeout(timer); };
  }, [id]);
  return <div ref={ref}>{children}</div>;
}

/** A timeline with loading, empty, error-with-retry states. Removing your own post takes it out of the list. */
export function FeedList({ state, empty, onReplied, fresh = [], trackSeen = false }: {
  state: ApiState<Timeline>; empty: string; onReplied?: () => void;
  /** For you: remember (in this tab only) which posts were shown. */
  trackSeen?: boolean;
  /** Posts you just wrote, shown on top until the timeline itself includes them (the engine adds them a moment later). */
  fresh?: FeedStatus[];
}) {
  const t = useT();
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  if (state.error && !state.data) {
    return (
      <div className="stack">
        <p role="alert" className="alert alert-error">{state.error}</p>
        <button type="button" className="btn btn-sm" onClick={state.reload}>{t("post.retry")}</button>
      </div>
    );
  }
  if (state.loading && !state.data && fresh.length === 0) return <FeedSkeleton />;
  const loaded = state.data?.items ?? [];
  const known = new Set(loaded.map((s) => s.id));
  const items = [...fresh.filter((s) => !known.has(s.id)), ...loaded].filter((s: FeedStatus) => !removed.has(s.id));
  if (items.length === 0) return <p className="muted">{empty}</p>;
  return (
    <>
      {state.error && (
        <p role="alert" className="alert alert-error small">{state.error}{" "}
          <button type="button" className="btn btn-sm btn-ghost" onClick={state.reload}>{t("post.retry")}</button></p>
      )}
      {items.map((s) => {
        const card = <StatusCard key={s.timeline_id ?? s.id} s={s} onReplied={onReplied}
          onRemoved={(id) => setRemoved((r) => new Set(r).add(id))} />;
        return trackSeen ? <SeenMark key={s.timeline_id ?? s.id} id={s.id}>{card}</SeenMark> : card;
      })}
    </>
  );
}
