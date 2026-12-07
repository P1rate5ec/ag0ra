import type { CSSProperties } from "react";

export type AgoraMarkProps = {
  /** Height in px (the mark is 80 x 92, so width is 80/92 of this). */
  size?: number;
  /** Accessible name. Pass "" to mark the mark decorative (e.g. next to the "Agora" text). */
  title?: string;
  /** dusk: lavender strokes, pink dots. mono: everything follows the text colour. */
  variant?: "dusk" | "mono";
  className?: string;
  style?: CSSProperties;
};

/** The Agora mark: the Eridian glyph for "stars". Vector master: infra/branding/logo/. */
export function AgoraMark({ size = 32, title = "Agora", variant = "dusk", className, style }: AgoraMarkProps) {
  const stroke = variant === "dusk" ? "#bb9af7" : "currentColor";
  const dots = variant === "dusk" ? "#f479b8" : "currentColor";
  const decorative = title === "";
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 80 92"
      height={size}
      width={(size * 80) / 92}
      className={className}
      style={style}
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : title}
      aria-hidden={decorative ? true : undefined}
      focusable="false"
    >
      <g fill="none" stroke={stroke} strokeWidth={8} strokeLinecap="round" strokeLinejoin="round">
        <path d="M24.5 28 L45.5 85 L53 6" />
        <path d="M6 51.5 L32 53" />
      </g>
      <g fill={dots}>
        <circle cx="69" cy="34.5" r="5.2" />
        <circle cx="67" cy="54.5" r="5.2" />
      </g>
    </svg>
  );
}
