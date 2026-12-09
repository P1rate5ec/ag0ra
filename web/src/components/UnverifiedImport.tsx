"use client";
// Works import WITHOUT an ORCID sign-in: paste an ORCID iD or search OpenAlex authors by name and pick a page.
// Nobody proved the member owns that identity, so everything is labelled "unverified". All author text comes from
// OpenAlex and is untrusted: it is rendered as plain React text (escaped), never as HTML.
import { useId, useState, type FormEvent } from "react";
import { ApiError } from "@/lib/api/http";
import { integrations, type AuthorHit } from "@/lib/api/integrations";
import { normalizeAuthorId, normalizeOrcid } from "@/lib/orcid";
import { useApi } from "@/lib/useApi";
import { invalidate } from "@/lib/queryCache";
import { useT } from "@/lib/i18n";
import { ConfirmButton } from "./Confirm";

const TARGET = { minHeight: 44 } as const;
type Mode = "orcid" | "search";

export function UnverifiedImportCard() {
  const t = useT();
  const uid = useId();
  const claim = useApi(() => integrations.myIdentity(), [], { key: ["integrations", "identity"] });
  const [mode, setMode] = useState<Mode>("search");
  const [orcid, setOrcid] = useState("");
  const [touched, setTouched] = useState(false);
  const [name, setName] = useState("");
  const [hits, setHits] = useState<AuthorHit[] | null>(null);
  const [busy, setBusy] = useState<"search" | "import" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState<(() => void) | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const orcidOk = normalizeOrcid(orcid) !== null || normalizeAuthorId(orcid) !== null;
  const orcidInvalid = touched && orcid.trim() !== "" && !orcidOk;

  function fail(e: unknown, again: () => void) {
    const status = e instanceof ApiError ? e.status : 0;
    setError(status === 429 ? t("oi.tooMany") : status === 409 ? t("oi.oneAtATime") : t("oi.failed"));
    setRetry(() => again);
  }

  async function doImport(identity: string, display = "") {
    setBusy("import"); setError(null); setRetry(null); setDone(null);
    try {
      const r = await integrations.claimIdentity(identity, display);
      setDone(t("oi.done", { n: r.imported }));
      setHits(null);
      claim.setData({ claim: r.claim });
      invalidate(["works"]);
    } catch (e) {
      fail(e, () => void doImport(identity, display));
    } finally {
      setBusy(null);
    }
  }

  async function doSearch() {
    setBusy("search"); setError(null); setRetry(null); setDone(null); setHits(null);
    try {
      setHits((await integrations.searchAuthors(name.trim())).results);
    } catch (e) {
      fail(e, () => void doSearch());
    } finally {
      setBusy(null);
    }
  }

  async function remove() {
    setError(null); setRetry(null);
    try {
      await integrations.removeIdentity();
      setDone(t("oi.removed"));
      claim.setData({ claim: null });
      invalidate(["works"]);
    } catch (e) {
      fail(e, () => void remove());
    }
  }

  function onSubmit(ev: FormEvent) {
    ev.preventDefault();
    if (mode === "orcid") {
      setTouched(true);
      const id = normalizeOrcid(orcid) ?? normalizeAuthorId(orcid);
      if (id) void doImport(id);
    } else if (name.trim().length >= 2) void doSearch();
  }

  const linked = claim.data?.claim;
  return (
    <section className="card stack" aria-labelledby={`${uid}-h`}>
      <h2 id={`${uid}-h`}>{t("oi.title")}</h2>
      <p className="small muted">{t("oi.note")}</p>
      {claim.error && !claim.data && (
        <div role="alert" className="alert alert-error stack">
          <span>{claim.error}</span>
          <div className="row"><button type="button" className="btn" style={TARGET} onClick={claim.reload}>{t("oi.retry")}</button></div>
        </div>
      )}
      {claim.loading && <p role="status" className="small muted">{t("oi.searching")}</p>}
      {!claim.loading && (linked ? (
        <div className="stack">
          <p style={{ margin: 0 }}>
            <strong>{t("oi.linked")}</strong>{" "}
            <span className="tag">{t("oi.unverified")}</span>
          </p>
          <p style={{ margin: 0 }}>{linked.display_name ? `${linked.display_name} · ` : ""}{linked.account_id}</p>
          <p className="small muted" style={{ margin: 0 }}>{t("oi.linkedNote")}</p>
          <div className="row">
            <ConfirmButton label={t("oi.remove")} question={t("oi.removeQ")} yesLabel={t("oi.removeYes")} onConfirm={remove} className="btn-lg" />
          </div>
        </div>
      ) : (
        <form className="stack" onSubmit={onSubmit} aria-busy={busy !== null}>
          <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
            <legend className="small">{t("oi.mode")}</legend>
            <label className="check" style={{ ...TARGET, display: "flex", alignItems: "center" }}>
              <input type="radio" name={`${uid}-mode`} checked={mode === "search"} onChange={() => { setMode("search"); setError(null); }} />
              <span>{t("oi.modeSearch")}</span>
            </label>
            <label className="check" style={{ ...TARGET, display: "flex", alignItems: "center" }}>
              <input type="radio" name={`${uid}-mode`} checked={mode === "orcid"} onChange={() => { setMode("orcid"); setError(null); }} />
              <span>{t("oi.modeOrcid")}</span>
            </label>
          </fieldset>
          {mode === "orcid" ? (
            <div className="stack">
              <label htmlFor={`${uid}-orcid`}>{t("oi.orcidLabel")}</label>
              <input id={`${uid}-orcid`} style={TARGET} value={orcid} inputMode="text" autoComplete="off" spellCheck={false}
                maxLength={60} aria-invalid={orcidInvalid} aria-describedby={`${uid}-orcid-d`}
                onChange={(e) => { setOrcid(e.target.value); setError(null); }} onBlur={() => setTouched(true)} />
              <p id={`${uid}-orcid-d`} className={orcidInvalid ? "small alert alert-error" : "small muted"} style={{ margin: 0 }}>
                {orcidInvalid ? t("oi.orcidBad") : t("oi.orcidHint")}
              </p>
              <div className="row">
                <button type="submit" className="btn btn-lg" style={TARGET} disabled={busy !== null || !orcidOk}>
                  {busy === "import" ? t("oi.importing") : t("oi.importOrcid")}
                </button>
              </div>
            </div>
          ) : (
            <div className="stack">
              <label htmlFor={`${uid}-name`}>{t("oi.nameLabel")}</label>
              <input id={`${uid}-name`} style={TARGET} value={name} autoComplete="off" maxLength={100}
                onChange={(e) => { setName(e.target.value); setError(null); }} />
              <div className="row">
                <button type="submit" className="btn btn-lg" style={TARGET} disabled={busy !== null || name.trim().length < 2}>
                  {busy === "search" ? t("oi.searching") : t("oi.search")}
                </button>
              </div>
              {busy === "search" && <p role="status" className="small muted">{t("oi.searching")}</p>}
              {hits && hits.length === 0 && <p role="status" className="small">{t("oi.empty")}</p>}
              {hits && hits.length > 0 && (
                <>
                  <p role="status" className="small muted" id={`${uid}-res`}>{t("oi.results")}</p>
                  <ul className="stack" aria-labelledby={`${uid}-res`} style={{ listStyle: "none", padding: 0, margin: 0 }}>
                    {hits.map((h) => (
                      <li key={h.id} className="card stack">
                        <strong>{h.display_name || h.id}</strong>
                        <span className="small muted">
                          {[h.institution, t("oi.works", { n: h.works_count }), h.orcid].filter(Boolean).join(" · ")}
                        </span>
                        {h.topics.length > 0 && <span className="small">{h.topics.join(", ")}</span>}
                        <div className="row">
                          <button type="button" className="btn" style={TARGET} disabled={busy !== null}
                            aria-label={`${t("oi.pick")}: ${h.display_name || h.id}`}
                            onClick={() => void doImport(h.id, h.display_name)}>
                            {busy === "import" ? t("oi.importing") : t("oi.pick")}
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}
        </form>
      ))}
      {error && (
        <div role="alert" className="alert alert-error stack">
          <span>{error}</span>
          {retry && <div className="row"><button type="button" className="btn" style={TARGET} onClick={retry}>{t("oi.retry")}</button></div>}
        </div>
      )}
      {done && <p role="status" className="small">{done}</p>}
    </section>
  );
}
