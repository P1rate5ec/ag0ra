"use client";
/** View-only rendering with the watermark id and viewer name tiled over the content; copy and context menu disabled
 * (honest-client enforcement only: a recipient can always take a screenshot). */
export function Watermarked({ text, watermark, viewer, onClose }: { text: string; watermark: string; viewer: string; onClose: () => void }) {
  const mark = `${viewer} · ${watermark}`;
  return (
    <div className="card" style={{ position: "relative", overflow: "hidden", userSelect: "none" }}
      onCopy={(e) => e.preventDefault()} onContextMenu={(e) => e.preventDefault()} aria-label="View-only content">
      <div aria-hidden="true" style={{ position: "absolute", inset: 0, pointerEvents: "none", opacity: 0.13, fontSize: 13, lineHeight: "48px", transform: "rotate(-18deg) scale(1.4)", whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
        {Array.from({ length: 40 }, () => mark).join("      ")}
      </div>
      <p className="small muted" data-testid="watermark">View-only · watermark {watermark} · {viewer}</p>
      <pre style={{ whiteSpace: "pre-wrap", fontFamily: "inherit", margin: 0 }}>{text}</pre>
      <button type="button" className="btn btn-sm" style={{ marginTop: 12 }} onClick={onClose}>Close (clears it from memory)</button>
    </div>
  );
}
