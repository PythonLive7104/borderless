import { useEffect, useState } from "react";
import Button from "../ui/Button";
import { referralApi } from "../../lib/api";

/**
 * "Add funds". Two shapes, decided by what the server is configured with:
 *
 *   - fixed amounts: one button per amount ($10, $25, ...). The click only
 *     chooses which Bachs product to open; what lands in the wallet is whatever
 *     Bachs confirms was paid.
 *   - a single product: one "Add funds" button, with the amount confirmed on the
 *     checkout page.
 *
 * Renders nothing useful if top-ups aren't configured, rather than a button that
 * can only fail.
 */
export default function AddFunds({ orgId, returnTo, size = "md" }: {
  orgId?: number; returnTo: string; size?: "md" | "lg";
}) {
  const [amounts, setAmounts] = useState<number[]>([]);
  const [available, setAvailable] = useState(true);
  const [busy, setBusy] = useState<number | "single" | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    referralApi.topupOptions()
      .then((o) => { setAmounts(o.amounts); setAvailable(o.available); })
      .catch(() => { /* leave the single button; the click reports any real error */ });
  }, []);

  async function go(amount?: number) {
    setBusy(amount ?? "single"); setErr("");
    try {
      const r = await referralApi.topup(orgId, returnTo, amount);
      window.location.href = r.checkout_url;
    } catch (e: any) {
      setErr(e?.data?.detail || "Could not start the top-up.");
      setBusy(null);
    }
  }

  if (!available) {
    return <p className="text-xs text-fg-dim">Adding funds isn&apos;t available just yet.</p>;
  }

  return (
    <div>
      {amounts.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {amounts.map((a) => (
            <Button key={a} size={size} variant="primary" disabled={busy !== null} onClick={() => go(a)}>
              {busy === a ? "Opening…" : `Add $${a}`}
            </Button>
          ))}
        </div>
      ) : (
        <Button size={size} disabled={busy !== null} onClick={() => go()}>
          {busy === "single" ? "Opening…" : "Add funds"}
        </Button>
      )}
      {err && <p className="mt-2 text-xs text-red-600">{err}</p>}
    </div>
  );
}

/** One line of help under the buttons, matching whichever shape is in use. */
export function addFundsHint(amounts: number[]) {
  return amounts.length > 0 ? "Pick an amount. You'll pay on a secure checkout page." : "You'll confirm the amount on the secure checkout page.";
}
