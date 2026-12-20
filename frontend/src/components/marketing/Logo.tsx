import { Link } from "react-router-dom";
import { BRAND } from "../../lib/brand";

/** The TryNoBot mark: dark tile, blue→violet glowing border, bold "TN".
 *  Same geometry as frontend/scripts/brand-assets.py (which also generates the
 *  favicon, app icons and the social card) — change both together. */
export function LogoMark({ size = 36 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 512 512" role="img" aria-label={BRAND.name}
         className="shrink-0 drop-shadow-[0_6px_16px_rgba(79,70,229,.45)]">
      <defs>
        <linearGradient id="tnb-ring" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#2563eb" /><stop offset=".55" stopColor="#7c3aed" />
          <stop offset="1" stopColor="#06b6d4" />
        </linearGradient>
        <linearGradient id="tnb-bg" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#111a30" /><stop offset="1" stopColor="#080c1a" />
        </linearGradient>
        <linearGradient id="tnb-mono" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#ffffff" /><stop offset="1" stopColor="#a5b4fc" />
        </linearGradient>
      </defs>
      <rect x="14" y="14" width="484" height="484" rx="120" fill="url(#tnb-ring)" />
      <rect x="26" y="26" width="460" height="460" rx="108" fill="url(#tnb-bg)" />
      <g fill="url(#tnb-mono)" stroke="url(#tnb-mono)" strokeWidth="3" strokeLinejoin="round">
        <polygon points="88,152 244,152 244,204 88,204" />
        <polygon points="142,152 190,152 190,360 142,360" />
        <polygon points="272,152 322,152 322,360 272,360" />
        <polygon points="370,152 420,152 420,360 370,360" />
        <polygon points="272,152 322,152 420,360 370,360" />
      </g>
    </svg>
  );
}

export default function Logo({ light = false, className = "" }: { light?: boolean; className?: string }) {
  return (
    <Link to="/" className={`inline-flex items-center gap-2.5 ${className}`}>
      <LogoMark size={36} />
      <span className={`text-lg font-extrabold tracking-tight ${light ? "text-white" : "text-fg"}`}>{BRAND.name}</span>
    </Link>
  );
}
