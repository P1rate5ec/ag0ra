"use client";
import { useEffect, useState } from "react";
import { integrations, type VerifiedImport } from "@/lib/api/integrations";
import { profile, type Audience, type ProfileField, type ProfileIn } from "@/lib/api/profile";
import { useApi } from "@/lib/useApi";
import { invalidate } from "@/lib/queryCache";
import { useT, type MessageKey } from "@/lib/i18n";

const AUDIENCES: Audience[] = ["signed_out", "member", "group_member", "follower", "connection"];
const SHOWN: ProfileField[] = ["bio", "fields", "methods", "topics", "career_stage", "goals", "open_questions", "availability", "languages"];

function show(v: unknown): string {
  if (Array.isArray(v)) return v.join(", ");
  if (v && typeof v === "object") return Object.values(v as Record<string, string>).join(", ");
  return String(v ?? "");
}

/** "What others see": the member's saved profile as each kind of viewer sees it, with the visibility choices on
 * screen applied (the server filters with the same code as the real profile page; nothing is saved here). */
export function VisibilityPreview({ visibility }: { visibility: ProfileIn["visibility"] }) {
  const t = useT();
  const key = JSON.stringify(visibility ?? {});
  const [debounced, setDebounced] = useState(key);
  useEffect(() => {
    const id = setTimeout(() => setDebounced(key), 250);
    return () => clearTimeout(id);
  }, [key]);
  const prev = useApi(() => profile.preview(JSON.parse(debounced) as ProfileIn["visibility"]), [debounced]);
  return (
    <section className="card stack" aria-labelledby="ob-preview-h" aria-busy={prev.isFetching}>
      <h2 id="ob-preview-h">{t("ob.preview.title")}</h2>
      <p className="small muted">{t("ob.preview.intro")}</p>
      <p className="small muted">{t("ob.preview.groupNote")}</p>
      {prev.error && <p role="alert" className="alert alert-error">{t("ob.preview.failed")}</p>}
      {prev.data && (
        <div className="grid preview-grid">
          {AUDIENCES.map((a) => {
            const p = prev.data!.audiences.find((x) => x.audience === a)?.profile ?? null;
            const fields = p ? SHOWN.filter((f) => p[f] !== undefined && show(p[f]) !== "") : [];
            return (
              <article key={a} className="card stack" aria-label={t(`ob.preview.${a}` as MessageKey)} data-audience={a}>
                <strong>{t(`ob.preview.${a}` as MessageKey)}</strong>
                {p === null ? <span className="small muted">{t("ob.preview.hidden")}</span> : (
                  <>
                    <span>{p.display_name}</span>
                    {fields.length === 0 ? <span className="small muted">{t("ob.preview.nothing")}</span> : (
                      <dl className="small" style={{ margin: 0 }}>
                        {fields.map((f) => (
                          <div key={f}><dt className="lbl">{t(`field.${f}` as MessageKey)}</dt><dd style={{ margin: 0 }}>{show(p[f])}</dd></div>
                        ))}
                      </dl>
                    )}
                  </>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

/** Optional works import, verified only: it uses the ORCID iD from the member's ORCID sign-in. Without one the
 * member is told so and can skip; manual entry stays in Profile. */
export function VerifiedImportCard() {
  const t = useT();
  const avail = useApi(() => integrations.verified());
  const [openalex, setOpenalex] = useState(true);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<VerifiedImport | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function run() {
    setBusy(true);
    setError(null);
    try {
      const r = await integrations.verifiedImport(openalex ? ["orcid", "openalex"] : ["orcid"]);
      setResult(r);
      invalidate(["works"]);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("ob.saveFailed"));
    } finally {
      setBusy(false);
    }
  }
  const total = result ? Object.values(result.imported).reduce((a, b) => a + b, 0) : 0;
  return (
    <section className="card stack" aria-labelledby="ob-import-h">
      <h2 id="ob-import-h">{t("ob.import.title")}</h2>
      <p className="small muted">{t("ob.importNote")}</p>
      {avail.data && !avail.data.available && <p className="small">{t("ob.import.noOrcid")}</p>}
      {avail.data?.available && (
        <>
          <p className="small">{t("ob.import.verified", { orcid: avail.data.orcid ?? "" })}</p>
          <label className="check">
            <input type="checkbox" checked={openalex} onChange={(e) => setOpenalex(e.target.checked)} />
            <span>{t("ob.import.openalex")}</span>
          </label>
          <div className="row">
            <button type="button" className="btn" onClick={() => void run()} disabled={busy}>
              {busy ? t("ob.import.busy") : t("ob.import.button")}
            </button>
          </div>
        </>
      )}
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      {result && (
        <div role="status" className="stack">
          <p className="small" style={{ margin: 0 }}>{t("ob.import.done", { n: total })}</p>
          {Object.keys(result.errors).length > 0 && (
            <p className="small muted" style={{ margin: 0 }}>{t("ob.import.partial", { sources: Object.keys(result.errors).join(", ") })}</p>
          )}
          <ul className="small" style={{ margin: 0 }}>
            {result.works.slice(0, 5).map((w) => <li key={`${w.doi ?? w.title}`}>{w.title}{w.year ? ` (${w.year})` : ""}</li>)}
          </ul>
        </div>
      )}
    </section>
  );
}
