/**
 * Loads TryNoBot's own tracker on trynobot.com — we should be running the thing
 * we sell, and the live score panel needs the fingerprint and behaviour signals
 * it collects.
 *
 * Inert unless VITE_SELF_SITE_ID is set, so dev and any fork stay clean.
 *
 * Loaded WITHOUT data-strict on purpose. Strict mode hides the page until the
 * verdict arrives; on a marketing site a blank screen, even briefly, costs more
 * visitors than it could ever save. We want observation here, not enforcement.
 *
 * And WITH data-observe: without it the tracker still carries out a "block" or
 * "redirect" verdict, so any traffic rule or risk threshold on our own site
 * record (e.g. "block VPN / datacenter") would replace trynobot.com with an
 * "Access denied" page for people on a VPN, VPS or remote desktop — exactly the
 * people we want to sign up. data-observe makes the tracker record and score
 * them but never turn them away, whatever rules the site record holds.
 */
const SITE_ID = ((import.meta as any).env?.VITE_SELF_SITE_ID as string | undefined) || "";

export function initSelfTracker() {
  if (typeof document === "undefined") return; // SSR/prerender
  if (!SITE_ID) return;
  if (document.querySelector("script[data-site-id]")) return; // already on

  const s = document.createElement("script");
  s.async = true;
  s.src = `${window.location.origin}/bl.js`;
  s.setAttribute("data-site-id", SITE_ID);
  s.setAttribute("data-observe", "1");   // score, never block: see the note above
  document.head.appendChild(s);
}
