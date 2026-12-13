import { useCallback, useEffect, useState } from "react";

const key = (orgId: number | undefined) => `tnb_sample_${orgId ?? 0}`;

/** Whether the sample-data preview is on for a workspace.
 *
 *  `eligible` must be true only when the workspace genuinely has no real data:
 *  the preview is for an empty dashboard, and it must never replace or mix with
 *  real numbers. The moment real data exists the preview is off, whatever was
 *  stored. The choice is remembered per workspace so Overview and Click Log
 *  agree. */
export function useSampleMode(orgId: number | undefined, eligible: boolean) {
  const [stored, setStored] = useState(false);

  useEffect(() => {
    try { setStored(localStorage.getItem(key(orgId)) === "1"); } catch { setStored(false); }
  }, [orgId]);

  const set = useCallback((on: boolean) => {
    setStored(on);
    try { on ? localStorage.setItem(key(orgId), "1") : localStorage.removeItem(key(orgId)); } catch { /* ignore */ }
  }, [orgId]);

  return { on: stored && eligible, setOn: set };
}
