import { useEffect, useRef } from "react";

// Keeps a page's data fresh without a manual refresh: runs `load(false)` on mount
// and on dependency change (may show a spinner), then `load(true)` on an interval
// and whenever the tab regains focus — a silent refresh that updates data in place.
// Pass the same deps you'd give a load useEffect.
export function useLivePoll(load: (silent: boolean) => void, deps: any[], intervalMs = 30000) {
  const saved = useRef(load);
  saved.current = load;
  useEffect(() => {
    saved.current(false);
    // Skip ticks while the tab is hidden: a background tab polling every few
    // seconds costs the server real queries for a page nobody is looking at, and
    // the focus/visibility handler below refreshes the moment it is shown again.
    const iv = setInterval(() => {
      if (document.visibilityState === "visible") saved.current(true);
    }, intervalMs);
    const onVisible = () => { if (document.visibilityState === "visible") saved.current(true); };
    window.addEventListener("focus", onVisible);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(iv);
      window.removeEventListener("focus", onVisible);
      document.removeEventListener("visibilitychange", onVisible);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}
