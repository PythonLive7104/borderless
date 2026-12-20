import { useEffect, useState, type ReactNode } from "react";
import { useSearchParams, Link } from "react-router-dom";
import { useWorkspace } from "../../context/WorkspaceContext";
import { type BillingInterval, billingApi, type Plan, type PromoInfo, type Subscription } from "../../lib/api";
import Button from "../../components/ui/Button";
import Modal from "../../components/ui/Modal";
import IntervalToggle from "../../components/ui/IntervalToggle";
import PageNote from "../../components/dashboard/PageNote";
import { ILink, IGlobe, ITarget } from "../../components/ui/icons";
import { PLAN_ADD, PLAN_BASE, PLAN_ROLLUP } from "../../data/plans";
import { trackPurchase } from "../../lib/analytics";
import { INTERVAL_DAYS, INTERVAL_MONTHS, INTERVAL_NOUN, capFor, priceFor, savingBadges } from "../../lib/billing";
import { referralApi } from "../../lib/api";
import { feeNote, methodPhrase, usePaymentMethods } from "../../lib/usePaymentMethods";
import BtcPayPanel from "../../components/dashboard/BtcPayPanel";
import WalletCard from "../../components/dashboard/WalletCard";
import AgencyPlanCard from "../../components/dashboard/AgencyPlanCard";

const statusTone: Record<string, string> = {
  trialing: "bg-brand/10 text-brand", active: "bg-success/10 text-emerald-700", canceled: "bg-danger/10 text-red-600",
};

// Feature copy comes from data/plans.ts, shared with the marketing pricing
// page. They used to be two hand-maintained lists and had already drifted —
// this page sold TLS fingerprinting and the deep browser check as Plus
// upgrades that Basic customers were in fact already getting.
type Feat = { text: string; muted?: boolean };

function featuresFor(slug: string): Feat[] {
  const rollup = PLAN_ROLLUP[slug];
  const adds = PLAN_ADD[slug] || [];
  // Lower tier: show everything. Higher tiers: roll the rest up in one line,
  // so the card stays scannable next to its neighbours.
  if (!rollup) return PLAN_BASE.map((text) => ({ text }));
  return [{ text: rollup, muted: true }, ...adds.map((text) => ({ text }))];
}

const CheckFull = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" className="mt-0.5 shrink-0 text-brand"><path d="M20 6L9 17l-5-5" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" /></svg>
);
const CheckHollow = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" className="mt-0.5 shrink-0 text-fg-dim"><circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.6" /><path d="M8.5 12l2.4 2.4 4.6-4.8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
);

function Spec({ icon, label, value }: { icon: ReactNode; label: string; value: number }) {
  return (
    <div className="rounded-xl border border-line bg-bg-soft/60 px-3 py-2.5">
      <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-fg-dim">
        <span className="text-fg-muted">{icon}</span>{label}
      </div>
      <div className="mt-1 text-lg font-extrabold tabular-nums">{value ? value.toLocaleString() : "∞"}</div>
    </div>
  );
}

export default function Billing() {
  const { current } = useWorkspace();
  const [sub, setSub] = useState<Subscription | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  // The live Black Friday promo, and the code the buyer types on the Pro card.
  // The server is authoritative — this only previews "2x applied" and carries
  // the code into checkout; validate() on the server re-checks before charging.
  const [promo, setPromo] = useState<PromoInfo | null>(null);
  const [promoCode, setPromoCode] = useState("");
  // Which interval the buy buttons purchase. Defaults to MONTHLY for everyone -
  // it's the standard way buyers think about SaaS pricing and the anchor we
  // want shown first. Anyone can switch with the Weekly/Monthly/Yearly toggle,
  // and the renew/upgrade modal states the chosen interval and price in full
  // ("$199/month ... for 30 days") before any charge, so a weekly subscriber
  // is never silently moved to a monthly bill.
  const [interval, setBillingInterval] = useState<BillingInterval>("monthly");
  const noun = INTERVAL_NOUN[interval];
  const days = INTERVAL_DAYS[interval];
  const priceOf = (p: Plan) => priceFor(p, interval);
  // 0 on a cap means "same as the interval below" — mirrors Plan._cap_for().
  const redirectsOf = (p: Plan) =>
    capFor(interval, p.max_redirects, p.max_redirects_monthly, p.max_redirects_yearly);
  const websitesOf = (p: Plan) =>
    capFor(interval, p.max_websites, p.max_websites_monthly, p.max_websites_yearly);
  // Mirrors Plan.ad_clicks_for() on the server: the cap is stored monthly and
  // scaled by the period. 0 stays 0 — unlimited on every interval.
  const adClicksOf = (p: Plan) =>
    !p.monthly_ad_clicks ? 0 : Math.ceil(p.monthly_ad_clicks * INTERVAL_MONTHS[interval]);
  // Black Friday helpers. The offer applies to one plan (Pro) only; the typed
  // code is matched case/space-insensitively here purely for the inline preview.
  const promoOn = !!promo?.active;
  const promoPlanSlugs = promo?.plans ?? [promo?.plan ?? "pro"];
  const promoMult = promo?.multiplier ?? 1;
  const typedCode = promoCode.trim();
  const codeValid = promoOn && typedCode.toLowerCase() === (promo?.code ?? "").toLowerCase();
  const promoAppliesTo = (p: Plan) =>
    promoOn && promoPlanSlugs.includes(p.slug) &&
    (!promo?.intervals?.[p.slug] || promo.intervals[p.slug].includes(interval));
  // Only ever send the code for the plan the promo is for — the server rejects a
  // code on any other plan with a 400, which would block an ordinary purchase.
  const codeFor = (p: Plan) => (promoAppliesTo(p) ? typedCode : "");
  const [loading, setLoading] = useState(true);
  const [target, setTarget] = useState<Plan | null>(null); // plan being confirmed
  // Referral credit, so the confirm dialog can offer to pay with it.
  const [creditCents, setCreditCents] = useState(0);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [params, setParams] = useSearchParams();
  const [payMsg, setPayMsg] = useState<{ kind: "confirming" | "done" | "cancelled"; text: string } | null>(null);
  const canManage = current?.role === "owner" || current?.role === "admin";

  async function load() {
    if (!current) return;
    setLoading(true);
    try {
      const [s, p] = await Promise.all([billingApi.subscription(current.id), billingApi.plans()]);
      // Deliberately NOT snapping the toggle to the subscriber's own interval:
      // the page always opens on Monthly, the anchor we want everyone to see.
      setSub(s); setPlans(p);
      // Referral credit is a nice-to-have on this page: if it fails to load,
      // the buy buttons must still work, so it is fetched separately.
      referralApi.me().then((r) => setCreditCents(r.balance_cents)).catch(() => {});
      // Promo is also non-critical: if it fails to load the page just shows no
      // Black Friday offer, and buying still works.
      billingApi.promoInfo().then(setPromo).catch(() => {});
    } finally { setLoading(false); }
  }
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [current?.id]);

  // What checkout will actually offer, so the copy below names the real
  // methods instead of hard-coding them and drifting out of date.
  const payMethods = usePaymentMethods();

  // After returning from Bachs checkout we ASK Bachs whether the payment landed
  // rather than waiting for a webhook. Waiting was the old behaviour and it left
  // a paying customer on the free plan when no webhook arrived.
  useEffect(() => {
    const c = params.get("checkout");
    const clear = () => { params.delete("checkout"); setParams(params, { replace: true }); };
    if (!c || !current) return;
    if (c === "cancelled") { setPayMsg({ kind: "cancelled", text: "Checkout was cancelled — you have not been charged." }); clear(); return; }
    if (c !== "success") return;
    setPayMsg({ kind: "confirming", text: "Confirming your payment — this can take a few seconds…" });
    let tries = 0;
    const iv = setInterval(async () => {
      tries++;
      try {
        const s = await billingApi.verifyCheckout(current.id);
        if (s.status === "active") {
          setSub(s);
          // Report the value so Ads can bid toward revenue rather than toward
          // raw signups — the plan price for the interval actually bought.
          trackPurchase(priceFor(s.plan, s.interval), s.plan.slug, s.interval);
          setPayMsg({ kind: "done", text: `Payment confirmed — you're now on the ${s.plan.name} plan. A receipt has been emailed to you.` });
          clearInterval(iv); clear(); return;
        }
      } catch { /* keep polling */ }
      if (tries >= 12) {
        setPayMsg({ kind: "confirming", text: "Payment received. We're still confirming it with the payment provider — your plan will switch on automatically, usually within a few minutes. Nothing else to do." });
        clearInterval(iv); clear();
      }
    }, 2000);
    return () => clearInterval(iv);
  /* eslint-disable-next-line */ }, [current?.id]);

  async function doChange() {
    if (!target) return;
    setBusy(true); setErr("");
    try {
      const res = await billingApi.checkout(current!.id, target.slug, interval, codeFor(target));
      if (res.checkout_url) {
        window.location.href = res.checkout_url;  // redirect to Bachs hosted checkout
        return;
      }
      // activated instantly (no live payment key configured yet)
      setSub(await billingApi.subscription(current!.id));
      setTarget(null);
    } catch (e: any) { setErr(e.data?.detail || e.message || "Could not change plan. Please try again."); }
    finally { setBusy(false); }
  }
  /** Pay for this period with referral credit. No payment provider involved,
   *  so there is no redirect and nothing to verify on return. */
  async function doRedeem() {
    if (!target) return;
    setBusy(true); setErr("");
    try {
      await referralApi.redeem(current!.id, target.slug, interval);
      setSub(await billingApi.subscription(current!.id));
      const r = await referralApi.me();
      setCreditCents(r.balance_cents);
      setTarget(null);
    } catch (e: any) {
      setErr(e.data?.detail || "Could not redeem your credit. Please try again.");
    } finally { setBusy(false); }
  }

  async function doCancel() {
    setBusy(true); setErr("");
    try {
      setSub(await billingApi.cancel(current!.id));
      setCancelOpen(false);
    } catch (e: any) { setErr(e.data?.detail || e.message); } finally { setBusy(false); }
  }

  if (loading || !sub) return <div className="grid place-items-center py-20"><div className="h-8 w-8 animate-spin rounded-full border-2 border-line border-t-brand" /></div>;

  // Every subscription references a plan from the moment the workspace is
  // created, so the plan row alone doesn't mean they bought it. Only an active,
  // in-window subscription counts as "current".
  const onPaidPlan = sub.status === "active" && !sub.access?.locked;
  // Agency is sold separately below the three tiers: it is monthly/yearly only
  // and covers several workspaces, so it does not belong in the tier grid or in
  // the "save up to X%" maths.
  const tiers = plans.filter((p) => p.slug !== "agency");
  const agencyPlan = plans.find((p) => p.slug === "agency");
  const isCurrentPlan = (p: Plan) => onPaidPlan && p.slug === sub.plan.slug && interval === sub.interval;
  const daysLeft = sub.access?.days_left ?? null;

  return (
    <div>
      <PageNote id="billing">
        Choose <b>weekly</b>, <b>monthly</b> or <b>yearly</b> access — renew when it runs out, and any unused days roll over. Pay{methodPhrase(payMethods)} through our secure hosted checkout (Bachs).
      </PageNote>
      <h1 className="text-2xl font-extrabold tracking-tight">Billing</h1>
      <p className="mt-1 text-sm text-fg-muted">
        Days you have left are added to whatever you buy next — you never lose time by renewing early or changing tier.
      </p>

      {payMsg && (
        <div className={`mt-4 flex items-center gap-3 rounded-xl border px-4 py-3 text-sm ${
          payMsg.kind === "done" ? "border-emerald-500/30 bg-emerald-500/5 text-emerald-700"
          : payMsg.kind === "cancelled" ? "border-line bg-bg-soft text-fg-muted"
          : "border-brand/30 bg-brand/5 text-brand"}`}>
          {payMsg.kind === "confirming" && <span className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent" />}
          <span>{payMsg.kind === "done" ? "✅ " : ""}{payMsg.text}</span>
        </div>
      )}

      {/* current-plan summary */}
      <div className="card shadow-soft mt-6 flex flex-wrap items-center justify-between gap-4 p-6">
        <div>
          <div className="text-xs font-semibold uppercase tracking-wide text-fg-dim">Current plan</div>
          <div className="mt-1 flex items-center gap-2">
            <span className="text-2xl font-extrabold">{sub.plan.name}</span>
            <span className={`rounded-full px-2 py-0.5 text-xs font-semibold capitalize ${statusTone[sub.status]}`}>{sub.status}</span>
            <span className="rounded-full bg-bg-mute px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-fg-muted">{sub.interval}</span>
          </div>
          <div className="mt-1 text-sm text-fg-muted">
            ${priceFor(sub.plan, sub.interval).toLocaleString()}/{INTERVAL_NOUN[sub.interval]} · {daysLeft != null ? `${daysLeft} day${daysLeft === 1 ? "" : "s"} of access left` : "renew when it runs out"}
            {sub.period_end && ` · access through ${new Date(sub.period_end).toLocaleDateString()}`}
          </div>
          {sub.covered_by_agency && (
            <div className="mt-2 text-xs text-fg-muted">
              This workspace is covered by your Agency plan. Renew it from the workspace that holds the subscription,
              and this one is extended with it. Buying a plan here instead gives this workspace its own.
            </div>
          )}
        </div>
        {canManage && sub.status !== "canceled" && !sub.covered_by_agency && <Button variant="outline" onClick={() => setCancelOpen(true)}>Cancel subscription</Button>}
      </div>

      {/* Wallet: add funds, renew, and the way into private domains. Sits above
          the pricing table so it is the first thing a returning customer sees. */}
      <WalletCard orgId={current!.id} canManage={canManage} balanceCents={creditCents}
        onBalance={setCreditCents} sub={sub} onPaidPlan={onPaidPlan}
        onRenewed={async () => setSub(await billingApi.subscription(current!.id))} />

      {/* pricing tiers */}
      <div className="mt-8 flex justify-center">
        <IntervalToggle value={interval} onChange={setBillingInterval} savings={savingBadges(tiers)} />
      </div>
      <div className="mt-6 grid gap-5 lg:grid-cols-3">
        {tiers.map((p) => {
          const isCurrent = isCurrentPlan(p);
          const feats = featuresFor(p.slug);
          return (
            <div key={p.id} className={`card relative flex flex-col p-6 ${isCurrent ? "ring-2 ring-brand" : "shadow-soft"}`}>
              {isCurrent && (
                <span className="absolute -top-3 left-1/2 -translate-x-1/2 rounded-full bg-fg px-3 py-1 text-[10px] font-bold uppercase tracking-wide text-bg">Current plan</span>
              )}
              <h3 className="text-lg font-bold">{p.name}</h3>
              <div className="mt-1 flex items-end gap-1">
                <span className="text-3xl font-extrabold">${priceOf(p).toLocaleString()}</span>
                <span className="pb-1 text-sm text-fg-dim">/{noun}</span>
              </div>
              <div className="mt-0.5 text-xs text-fg-dim">{days} days of access</div>

              {/* Ad clicks first — it's what the plan is sold on and what the
                  pricing page leads with, so the two pages agree. */}
              <div className="mt-4 grid gap-3">
                <Spec icon={<ITarget width={13} />} label="Ad clicks protected" value={adClicksOf(p)} />
                <div className="grid grid-cols-2 gap-3">
                  <Spec icon={<ILink width={13} />} label="Redirects" value={redirectsOf(p)} />
                  <Spec icon={<IGlobe width={13} />} label="Antibot sites" value={websitesOf(p)} />
                </div>
              </div>

              {/* features */}
              <ul className="mt-4 flex-1 space-y-2 text-sm">
                {feats.map((f) => (
                  <li key={f.text} className={`flex gap-2 ${f.muted ? "text-fg-dim" : "text-fg-muted"}`}>
                    {f.muted ? <CheckHollow /> : <CheckFull />}<span>{f.text}</span>
                  </li>
                ))}
              </ul>

              {/* Black Friday: the promo banner + code box live on the Pro card
                  only (promoAppliesTo gates it to the promo plan while the
                  campaign is live). The code typed here is carried into
                  checkout; the server re-validates before charging. */}
              {promoAppliesTo(p) && (
                <div className="mt-4 overflow-hidden rounded-xl border border-amber-400/40 bg-gradient-to-br from-amber-500/10 via-orange-500/5 to-rose-500/10 p-3">
                  <div className="flex items-center gap-2">
                    <span className="text-base leading-none">🎁</span>
                    <span className="text-[11px] font-extrabold uppercase tracking-wide text-amber-600">Black Friday</span>
                    {promo?.ends && (
                      <span className="ml-auto rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold text-amber-700">
                        Ends {new Date(`${promo.ends}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" })}
                      </span>
                    )}
                  </div>
                  <p className="mt-1.5 text-xs text-fg-muted">
                    Code <b className="font-mono font-bold text-amber-700">{promo?.code}</b> gets you{" "}
                    <b>{promoMult}× the period</b> — {promoMult} {noun}s for the price of one.
                  </p>
                  <input
                    value={promoCode}
                    onChange={(e) => setPromoCode(e.target.value)}
                    placeholder="Enter promo code"
                    autoCapitalize="characters"
                    spellCheck={false}
                    aria-label="Black Friday promo code"
                    className="mt-2 w-full rounded-lg border border-amber-400/40 bg-bg px-3 py-1.5 text-sm outline-none focus:border-amber-500"
                  />
                  {typedCode && (
                    <p className={`mt-1 text-[11px] font-semibold ${codeValid ? "text-emerald-600" : "text-amber-600"}`}>
                      {codeValid
                        ? `✓ ${promoMult}× applied — ${days * promoMult} days of access for $${priceOf(p).toLocaleString()}`
                        : "That code isn't recognised."}
                    </p>
                  )}
                </div>
              )}

              {isCurrent ? (
                <div className="mt-5">
                  {canManage ? (
                    <Button className="w-full" onClick={() => { setErr(""); setTarget(p); }}>Renew {p.name} ({noun})</Button>
                  ) : (
                    <div className="rounded-full bg-bg-mute py-2 text-center text-sm font-semibold text-fg-muted">Current plan</div>
                  )}
                  <Link to="/dashboard/shield" className="mt-2 block text-center text-xs font-semibold text-fg-muted hover:text-brand">Configure anti-bot</Link>
                </div>
              ) : canManage ? (
                <Button onClick={() => { setErr(""); setTarget(p); }} variant={p.price > sub.plan.price ? "primary" : "outline"}  /* tier order, not interval */ className="mt-5 w-full">
                  {onPaidPlan ? "Switch to" : "Get"} {p.name} ({noun})
                </Button>
              ) : <div className="mt-5 text-center text-xs text-fg-dim">Ask an admin to change plans</div>}
            </div>
          );
        })}
      </div>

      {agencyPlan && (
        <AgencyPlanCard plan={agencyPlan} sub={sub} interval={interval} isOwner={current?.role === "owner"}
          onBuy={(iv) => { setBillingInterval(iv); setErr(""); setTarget(agencyPlan); }} />
      )}


      {current && sub && (
        <BtcPayPanel orgId={current.id} plans={tiers} methods={payMethods}
          defaultPlan={sub.plan.slug} defaultInterval={interval}
          promo={promo} initialCode={promoCode}
          enabled={!!payMethods?.methods.includes("bitcoin")} canManage={canManage} />
      )}

      {/* Plan-switch / renew confirmation */}
      <Modal open={!!target} onClose={() => !busy && setTarget(null)} title={target && isCurrentPlan(target) ? `Renew ${target.name}` : "Choose a plan"}>
        {target && sub && (
          <div className="space-y-4">
            <p className="text-sm text-fg-muted">
              {isCurrentPlan(target) ? "Renew" : "Move to"} the <b>{target.name}</b> plan at <b>${priceOf(target).toLocaleString()}/{noun}</b>
              {" "}({redirectsOf(target) || "∞"} redirects, {websitesOf(target) || "∞"} domains).
            </p>
            {target.slug === "agency" && (
              <p className="rounded-lg border border-brand/30 bg-brand/5 px-3 py-2 text-xs text-fg-muted">
                <b className="text-fg">What Agency covers:</b> this workspace plus up to 9 more that you <b>own</b>, oldest first,
                10 in total. Each gets the limits shown on the card. A workspace that already has its own paid plan keeps it.
                New workspaces you create are covered automatically until you reach 10.
              </p>
            )}
            <p className="rounded-lg bg-bg-soft px-3 py-2 text-xs text-fg-muted">
              You'll be taken to our secure hosted checkout (Bachs) to pay{methodPhrase(payMethods)}
              {feeNote(payMethods) && <>, plus {feeNote(payMethods)}</>}. Access starts as
              soon as payment succeeds, for {days} days. Any days you have left are added on top, so you never lose time.
            </p>
            {/* Black Friday confirmation: only when a valid code is in the box
                and this is the Pro plan, so the buyer sees the doubled period
                before they pay. */}
            {/* Agency has no code box on its card, so offer one here. */}
            {target.slug === "agency" && promoAppliesTo(target) && (
              <div className="rounded-lg border border-amber-400/40 bg-amber-500/10 px-3 py-2.5 text-sm">
                <b className="text-amber-700">🎁 Black Friday</b>
                <div className="mt-0.5 text-xs text-fg-muted">
                  Code <b className="font-mono font-bold text-amber-700 select-all">{promo?.code}</b> gives you {promoMult}× the period for the same price.
                </div>
                <div className="mt-2 flex gap-2">
                  <button type="button"
                    onClick={() => { setPromoCode(promo?.code ?? ""); navigator.clipboard?.writeText(promo?.code ?? "").catch(() => {}); }}
                    className="rounded-lg border border-amber-400/40 px-3 py-1.5 text-xs font-bold text-amber-700 hover:bg-amber-500/10">
                    Copy &amp; apply code
                  </button>
                </div>
                <input
                  value={promoCode}
                  onChange={(e) => setPromoCode(e.target.value)}
                  placeholder="Enter promo code"
                  autoCapitalize="characters"
                  spellCheck={false}
                  aria-label="Black Friday promo code"
                  className="mt-2 w-full rounded-lg border border-amber-400/40 bg-bg px-3 py-1.5 text-sm outline-none focus:border-amber-500"
                />
                {typedCode && !codeValid && (
                  <p className="mt-1 text-[11px] font-semibold text-amber-600">That code isn't recognised.</p>
                )}
              </div>
            )}
            {promoAppliesTo(target) && codeValid && (
              <div className="rounded-lg border border-amber-400/40 bg-amber-500/10 px-3 py-2.5 text-sm">
                <b className="text-amber-700">🎁 Black Friday applied — {promoMult}× period</b>
                <div className="mt-0.5 text-xs text-fg-muted">
                  Code <b className="font-mono">{promo?.code}</b> gives you <b>{days * promoMult} days</b> of access instead of {days}, for the same ${priceOf(target).toLocaleString()}.
                </div>
              </div>
            )}
            {/* Referral credit, offered only when it covers the whole price.
                Partial payment isn't supported: splitting a charge between
                credit and a hosted checkout session means reconciling two
                payments for one period, which is a lot of failure modes for a
                saving of a few dollars. */}
            {creditCents >= priceOf(target) * 100 && (
              <div className="rounded-lg border border-success/30 bg-success/5 px-3 py-2.5 text-sm">
                <b className="text-emerald-700">
                  You have ${(creditCents / 100).toFixed(2)} in your wallet.
                </b>
                <div className="mt-0.5 text-xs text-fg-muted">
                  Enough to cover this {noun} in full — pay from your wallet, no checkout needed.
                </div>
              </div>
            )}
            {err && <div className="rounded-lg bg-danger/5 px-3 py-2 text-sm text-red-600">{err}</div>}
            <div className="flex flex-col gap-2">
              {creditCents >= priceOf(target) * 100 && (
                <Button className="w-full" onClick={doRedeem} disabled={busy}>
                  {busy ? "Applying…" : `Pay $${priceOf(target).toLocaleString()} from wallet`}
                </Button>
              )}
              <div className="flex gap-2">
                <Button variant="outline" className="flex-1" onClick={() => setTarget(null)} disabled={busy}>Cancel</Button>
                <Button
                  variant={creditCents >= priceOf(target) * 100 ? "outline" : "primary"}
                  className="flex-1" onClick={doChange} disabled={busy}>
                  {busy ? "Starting…" : "Continue to payment"}
                </Button>
              </div>
            </div>
          </div>
        )}
      </Modal>

      {/* Cancel-subscription confirmation */}
      <Modal open={cancelOpen} onClose={() => !busy && setCancelOpen(false)} title="Cancel subscription">
        <div className="space-y-4">
          <p className="text-sm text-fg-muted">
            Your workspace keeps access until the end of the period you have paid for, then won't renew. You can resubscribe anytime.
          </p>
          {err && <div className="rounded-lg bg-danger/5 px-3 py-2 text-sm text-red-600">{err}</div>}
          <div className="flex gap-2">
            <Button variant="outline" className="flex-1" onClick={() => setCancelOpen(false)} disabled={busy}>Keep my plan</Button>
            <Button className="flex-1" onClick={doCancel} disabled={busy}>{busy ? "Cancelling…" : "Cancel subscription"}</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
