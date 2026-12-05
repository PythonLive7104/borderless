import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import Button from "../ui/Button";
import { useDialog } from "../../context/DialogContext";
import { billingApi, referralApi, type Subscription } from "../../lib/api";
import { priceFor } from "../../lib/billing";

const usd = (cents: number) => `$${(cents / 100).toFixed(2)}`;

/**
 * Wallet panel for the Billing page, above the pricing table.
 *
 * One balance, three ways in and two ways out: it is topped up with money, and
 * credited by referral earnings (10% of what referred users pay); it is spent on
 * renewing the current plan, on any plan below, or on a private domain. The
 * whole price must be covered, since credit is never split with a card payment.
 *
 * Returning from a top-up, it asks the server to confirm with Bachs rather than
 * waiting for a webhook that may never arrive — money taken with no balance
 * added is the worst outcome this feature has.
 */
export default function WalletCard({ orgId, canManage, balanceCents, onBalance, sub, onPaidPlan, onRenewed }: {
  orgId: number;
  canManage: boolean;
  balanceCents: number;
  onBalance: (cents: number) => void;
  sub: Subscription;
  /** True when the workspace is on a live paid plan, so "renew" makes sense. */
  onPaidPlan: boolean;
  onRenewed: () => void;
}) {
  const { notify } = useDialog();
  const [topping, setTopping] = useState(false);
  const [renewing, setRenewing] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!window.location.search.includes("topup=success")) return;
    let tries = 0;
    const iv = setInterval(async () => {
      tries++;
      try {
        const r = await referralApi.topupVerify();
        if (r.paid) {
          clearInterval(iv);
          window.history.replaceState({}, "", "/dashboard/billing");
          onBalance(r.balance_cents);
          notify(`${usd(r.amount_cents)} added to your wallet.`);
        }
      } catch { /* keep trying */ }
      if (tries >= 10) clearInterval(iv);
    }, 2000);
    return () => clearInterval(iv);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function addFunds() {
    setTopping(true); setErr("");
    try {
      const r = await referralApi.topup(orgId, "/dashboard/billing");
      window.location.href = r.checkout_url;
    } catch (e: any) {
      setErr(e?.data?.detail || "Could not start the top-up.");
      setTopping(false);
    }
  }

  const [autoBusy, setAutoBusy] = useState(false);
  async function toggleAuto() {
    setAutoBusy(true); setErr("");
    try {
      await billingApi.setAutoRenew(orgId, !sub.auto_renew);
      onRenewed();   // reload the subscription so the switch reflects the server
    } catch (e: any) {
      setErr(e?.data?.detail || "Could not change auto-renew.");
    } finally { setAutoBusy(false); }
  }

  const renewCost = priceFor(sub.plan, sub.interval) * 100;
  const canRenew = onPaidPlan && canManage && renewCost > 0;
  const covers = balanceCents >= renewCost;

  async function renew() {
    setRenewing(true); setErr("");
    try {
      await referralApi.redeem(orgId, sub.plan.slug, sub.interval);
      onRenewed();
      const r = await referralApi.me();
      onBalance(r.balance_cents);
      notify(`${sub.plan.name} renewed from your wallet.`);
    } catch (e: any) {
      setErr(e?.data?.detail || "Could not renew from your wallet.");
    } finally { setRenewing(false); }
  }

  return (
    <div className="card shadow-soft mt-6 p-6">
      <div className="flex flex-wrap items-start justify-between gap-5">
        <div>
          <div className="text-xs font-semibold uppercase tracking-wide text-fg-dim">Wallet balance</div>
          <div className="mt-1 text-4xl font-extrabold tracking-tight text-brand">{usd(balanceCents)}</div>
          <p className="mt-2 max-w-md text-xs leading-relaxed text-fg-dim">
            Add funds once, then pay for plans, renewals and private domains from your balance — no
            checkout each time. Referral earnings (10% of what people you refer pay) land here too.
          </p>
        </div>

        <div className="flex flex-col items-start gap-2 sm:items-end">
          <Button size="lg" onClick={addFunds} disabled={topping}>
            {topping ? "Opening…" : "Add funds"}
          </Button>
          <span className="text-xs text-fg-dim">From $10. Choose the amount at checkout.</span>
        </div>
      </div>

      {canRenew && (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-bg-soft px-4 py-3">
          <div className="text-sm">
            <b>Renew {sub.plan.name}</b> ({sub.interval}) for {usd(renewCost)}
            {!covers && (
              <span className="ml-2 text-xs text-fg-dim">
                — you need {usd(renewCost - balanceCents)} more
              </span>
            )}
          </div>
          <Button variant={covers ? "primary" : "outline"} onClick={renew} disabled={!covers || renewing}>
            {renewing ? "Renewing…" : "Renew from wallet"}
          </Button>
        </div>
      )}

      {canRenew && (
        <label className="mt-3 flex cursor-pointer flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-bg-soft px-4 py-3">
          <span className="text-sm">
            <b>Auto-renew from wallet</b>
            <span className="mt-0.5 block text-xs text-fg-dim">
              Renews {sub.plan.name} about a day before it ends, but only if your balance covers the
              whole {sub.interval} price. Never charges a card. Switch it off any time.
            </span>
          </span>
          <input type="checkbox" role="switch" className="h-5 w-5 accent-brand"
            checked={!!sub.auto_renew} disabled={autoBusy} onChange={toggleAuto}
            aria-label="Auto-renew from wallet" />
        </label>
      )}

      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-bg-soft px-4 py-3">
        <div className="text-sm">
          <b>Private domains</b> — buy or renew one from your wallet balance.
        </div>
        <Link to="/dashboard/links" className="text-sm font-semibold text-brand hover:underline">
          Go to Redirection →
        </Link>
      </div>

      {err && <p className="mt-3 text-sm text-red-600">{err}</p>}
      <p className="mt-3 text-xs text-fg-dim">
        Choosing a different plan? Pick it below — if your balance covers it you can pay from the wallet in the next step.
      </p>
    </div>
  );
}
