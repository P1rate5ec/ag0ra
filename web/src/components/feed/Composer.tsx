"use client";
import { useEffect, useId, useRef, useState } from "react";
import { feed, type Audience, type FeedMedia, type FeedStatus } from "@/lib/api/feed";
import { useT } from "@/lib/i18n";
import { Glyph } from "@/components/Glyph";

const MAX_TEXT = 500;
const MAX_PHOTOS = 4;
const MAX_BYTES = 8 * 1024 * 1024;
const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp", "image/gif"];
export const AUDIENCES: Audience[] = ["public", "unlisted", "private", "direct"];

/** One photo in the composer: chosen, then described (ALT is required), then uploaded. */
interface Photo {
  key: string;
  file: File;
  preview: string;
  alt: string;
  progress: number | null;
  error: string | null;
  uploaded: FeedMedia | null;
}

interface Draft { text: string; visibility: Audience; cw: string; cwOn: boolean }

/** Drafts live in this tab's session storage: they survive a reload but not closing the tab, and never leave the
 * device (a shared computer does not keep an unsent post). Photos are not kept in drafts. */
function draftKey(replyTo?: string) {
  return `agora.draft.${replyTo ? `reply.${replyTo}` : "post"}`;
}
function loadDraft(key: string): Draft | null {
  try {
    const raw = typeof window === "undefined" ? null : window.sessionStorage.getItem(key);
    return raw ? (JSON.parse(raw) as Draft) : null;
  } catch {
    return null;
  }
}
function saveDraft(key: string, d: Draft | null) {
  try {
    if (d && (d.text.trim() || d.cw.trim())) window.sessionStorage.setItem(key, JSON.stringify(d));
    else window.sessionStorage.removeItem(key);
  } catch {
    /* storage full or blocked: drafts are a convenience */
  }
}

/** Write a post or a reply: text, audience, content warning and up to four photos with ALT text. */
export function Composer({ replyTo, parentAudience, onPosted, onCancel, autoFocus = false }: {
  replyTo?: string;
  /** A reply starts with its parent's audience and cannot be wider (the API enforces it too). */
  parentAudience?: Audience;
  onPosted: (statusId: string, status: FeedStatus | null) => void;
  onCancel?: () => void;
  autoFocus?: boolean;
}) {
  const t = useT();
  const uid = useId();
  const key = draftKey(replyTo);
  const minAudience = replyTo ? AUDIENCES.indexOf(parentAudience ?? "public") : 0;
  const [initial] = useState<Draft>(() => loadDraft(key) ?? { text: "", visibility: AUDIENCES[minAudience]!, cw: "", cwOn: false });
  const [restored, setRestored] = useState(() => loadDraft(key) !== null);
  const [text, setText] = useState(initial.text);
  // A stored audience narrower than allowed is kept; a wider one (should not happen) falls back to the minimum.
  const [visibility, setVisibility] = useState<Audience>(
    AUDIENCES.indexOf(initial.visibility) >= minAudience ? initial.visibility : AUDIENCES[minAudience]!);
  const [cwOn, setCwOn] = useState(initial.cwOn);
  const [cw, setCw] = useState(initial.cw);
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => { saveDraft(key, { text, visibility, cw, cwOn }); }, [key, text, visibility, cw, cwOn]);
  useEffect(() => () => { for (const p of photos) URL.revokeObjectURL(p.preview); }, [photos]);

  function addFiles(list: FileList | null) {
    setMsg(null);
    const next = [...photos];
    for (const f of Array.from(list ?? [])) {
      if (next.length >= MAX_PHOTOS) { setMsg({ ok: false, text: t("post.photoLimit", { n: MAX_PHOTOS }) }); break; }
      if (!PHOTO_TYPES.includes(f.type)) { setMsg({ ok: false, text: t("post.photoType") }); continue; }
      if (f.size > MAX_BYTES) { setMsg({ ok: false, text: t("post.photoSize") }); continue; }
      next.push({ key: `${f.name}-${f.size}-${Math.random()}`, file: f, preview: URL.createObjectURL(f), alt: "", progress: null, error: null, uploaded: null });
    }
    setPhotos(next);
    if (fileRef.current) fileRef.current.value = "";
  }
  const patch = (k: string, p: Partial<Photo>) => setPhotos((xs) => xs.map((x) => (x.key === k ? { ...x, ...p } : x)));
  function removePhoto(k: string) {
    setPhotos((xs) => {
      const gone = xs.find((x) => x.key === k);
      if (gone) URL.revokeObjectURL(gone.preview);
      return xs.filter((x) => x.key !== k);
    });
  }

  async function uploadAll(): Promise<string[] | null> {
    const ids: string[] = [];
    for (const p of photos) {
      if (p.uploaded) { ids.push(p.uploaded.id); continue; }
      patch(p.key, { progress: 0, error: null });
      try {
        const m = await feed.uploadPhoto(p.file, p.alt.trim(), (f) => patch(p.key, { progress: f }));
        patch(p.key, { uploaded: m, progress: 1 });
        ids.push(m.id);
      } catch (e) {
        patch(p.key, { progress: null, error: e instanceof Error ? e.message : t("post.uploadFailed") });
        return null;
      }
    }
    return ids;
  }

  const missingAlt = photos.some((p) => !p.alt.trim());
  const empty = !text.trim() && photos.length === 0;
  const tooLong = text.length > MAX_TEXT;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (empty || tooLong || missingAlt || busy) return;
    setBusy(true);
    setMsg(null);
    try {
      const media_ids = await uploadAll();
      if (media_ids === null) { setMsg({ ok: false, text: t("post.uploadFailedRetry") }); return; }
      const body = { text: text.trim(), visibility, media_ids, spoiler_text: cwOn ? cw.trim() : "", sensitive: cwOn };
      const r = replyTo ? await feed.reply(replyTo, body) : await feed.compose(body);
      saveDraft(key, null);
      setText(""); setCw(""); setCwOn(false); setPhotos([]);
      setVisibility(AUDIENCES[minAudience]!);
      setMsg({ ok: true, text: replyTo ? t("post.replied") : t("home.posted") });
      onPosted(r.status_id, r.status ?? null);
    } catch (err) {
      // The text, photos and choices stay as they were, so nothing is lost: fix or retry.
      setMsg({ ok: false, text: err instanceof Error ? err.message : t("home.postFailed") });
    } finally {
      setBusy(false);
    }
  }

  function discard() {
    saveDraft(key, null);
    setText(""); setCw(""); setCwOn(false); setPhotos([]); setMsg(null);
    setVisibility(AUDIENCES[minAudience]!);
    setRestored(false);
    onCancel?.();
  }

  const headId = `${uid}-h`;
  return (
    <form className={replyTo ? "composer composer-reply stack" : "card composer stack"} onSubmit={submit} aria-labelledby={headId} aria-busy={busy}>
      <h2 id={headId} className={replyTo ? "sr-only" : "gh flush"}>{!replyTo && <Glyph k="write" />}{replyTo ? t("post.replyHeading") : t("home.compose")}</h2>
      {restored && (text || cw) && <p className="small muted" role="status">{t("post.draftRestored")}</p>}
      {cwOn && (
        <div className="field">
          <label htmlFor={`${uid}-cw`}>{t("post.cwLabel")}</label>
          <input id={`${uid}-cw`} maxLength={200} value={cw} onChange={(e) => setCw(e.target.value)} placeholder={t("post.cwPlaceholder")} />
        </div>
      )}
      <label htmlFor={`${uid}-text`} className="sr-only">{replyTo ? t("post.yourReply") : t("home.yourPost")}</label>
      <textarea id={`${uid}-text`} value={text} onChange={(e) => setText(e.target.value)} autoFocus={autoFocus}
        placeholder={replyTo ? t("post.replyPlaceholder") : t("home.placeholder")} aria-invalid={tooLong}
        aria-describedby={`${uid}-count`} />
      {photos.length > 0 && (
        <ul className="composer-photos" aria-label={t("post.photos")}>
          {photos.map((p, i) => (
            <li key={p.key} className="composer-photo">
              {/* eslint-disable-next-line @next/next/no-img-element -- a local preview (blob:), not a remote image */}
              <img src={p.preview} alt="" />
              <div className="stack" style={{ gap: 4, flex: 1, minWidth: 0 }}>
                <label htmlFor={`${uid}-alt-${i}`} className="small">{t("post.altLabel", { n: i + 1 })}</label>
                <textarea id={`${uid}-alt-${i}`} className="alt-input" maxLength={1500} value={p.alt} required aria-required="true"
                  aria-invalid={!p.alt.trim()} onChange={(e) => patch(p.key, { alt: e.target.value, uploaded: p.uploaded && p.uploaded.description === e.target.value ? p.uploaded : null })}
                  placeholder={t("post.altPlaceholder")} />
                {p.progress !== null && p.progress < 1 && (
                  <progress max={1} value={p.progress} aria-label={t("post.uploading", { n: i + 1 })} />
                )}
                {p.error && <span role="alert" className="small alert-error-text">{p.error}</span>}
              </div>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => removePhoto(p.key)}
                aria-label={t("post.removePhoto", { n: i + 1 })} disabled={busy}>{t("post.remove")}</button>
            </li>
          ))}
        </ul>
      )}
      <div className="composer-tools">
        <span className="row">
          <label htmlFor={`${uid}-aud`} className="sr-only">{t("post.audience")}</label>
          <select id={`${uid}-aud`} value={visibility} onChange={(e) => setVisibility(e.target.value as Audience)} className="audience">
            {AUDIENCES.map((a, i) => (
              <option key={a} value={a} disabled={i < minAudience}>{t(`post.aud.${a}`)}</option>
            ))}
          </select>
          <input ref={fileRef} id={`${uid}-file`} type="file" accept={PHOTO_TYPES.join(",")} multiple className="sr-only"
            onChange={(e) => addFiles(e.target.files)} disabled={busy || photos.length >= MAX_PHOTOS} />
          <label htmlFor={`${uid}-file`} className={`btn btn-sm btn-ghost${photos.length >= MAX_PHOTOS ? " disabled" : ""}`}
            aria-disabled={photos.length >= MAX_PHOTOS}>{t("post.addPhoto")}</label>
          <button type="button" className="btn btn-sm btn-ghost" aria-pressed={cwOn} onClick={() => setCwOn((v) => !v)}>{t("post.cw")}</button>
        </span>
        <span className="row">
          <span id={`${uid}-count`} className={`small ${tooLong ? "alert-error-text" : "muted"}`}>{t("post.charsLeft", { n: MAX_TEXT - text.length })}</span>
          {(text || cw || photos.length > 0 || onCancel) && (
            <button type="button" className="btn btn-sm btn-ghost" onClick={discard} disabled={busy}>{onCancel ? t("post.cancel") : t("post.discard")}</button>
          )}
          <button className="btn btn-primary btn-sm" type="submit" disabled={busy || empty || tooLong || missingAlt}>
            {busy ? (photos.some((p) => !p.uploaded) ? t("post.uploadingAll") : t("home.posting")) : replyTo ? t("post.reply") : t("home.post")}
          </button>
        </span>
      </div>
      <p className="small muted">{t(`post.audHelp.${visibility}`)}{missingAlt ? ` ${t("post.altNeeded")}` : ""}</p>
      {msg && <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "small muted" : "alert alert-error"}>{msg.text}</p>}
    </form>
  );
}
