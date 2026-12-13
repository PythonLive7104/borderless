import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { partnerApi, type PartnerKind, type PartnerState } from "../../lib/api";
import Button from "../../components/ui/Button";
import { useDialog } from "../../context/DialogContext";

const usd = (cents: number) => `$${(cents / 100).toFixed(2)}`;
const day = (s: string) => new Date(s).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
const KINDS: { v: PartnerKind; label: string }[] = [
  { v: "agency", label: "Marketing agency" }, { v: "consultant", label: "Consultant / freelancer" },
  { v: "creator", label: "Creator / educator" }, { v: "other", label: "Other" },
];
const field = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-brand";

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="card shadow-soft p-4">
      <div className="text-xs font-semibold uppercase tracking-wide text-fg-dim">{label}</div>
      <div className="mt-1 text-2xl font-extrabold">{value}</div>
      {hint && <div className="mt-0.5 text-xs text-fg-muted">{hint}</div>}
    </div>
  );
}

function PayoutForm({ state, onSaved }: { state: PartnerState; onSaved: (s: PartnerState) => void }) {
  const { notify } = useDialog();
  const [method, setMethod] = useState(state.partner?.payout_method ?? "");
  const [details, setDetails] = useState(state.partner?.payout_details ?? "");
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try { onSaved(await partnerApi.savePayout(method, details)); notify("Payout details saved."); }
    catch (e: any) { notify(e.data?.detail || "Couldn't save."); }
    finally { setBusy(false); }
  }
  return (
    <div className="card shadow-soft p-5">
      <h2 className="font-bold">Where to pay you</h2>
      <p className="mt-1 text-xs text-fg-muted">
        Payouts are sent manually by our team, in the cryptocurrency you choose. Only staff can see your address.
        Pick the exact network: funds sent on the wrong network usually can't be recovered.
      </p>
      <label className="mt-3 block text-sm font-semibold">Cryptocurrency
        <select className={field} value={method} onChange={(e) => setMethod(e.target.value)}>
          <option value="">Choose…</option>
          {state.terms.payout_methods.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
      </label>
      <label className="mt-3 block text-sm font-semibold">Wallet address
        <input className={field + " font-mono"} value={details} onChange={(e) => setDetails(e.target.value.trim())}
          autoComplete="off" spellCheck={false} placeholder="Paste your address for the network above" />
      </label>
      <Button className="mt-3" onClick={save} disabled={busy}>Save</Button>
    </div>
  );
}

function ApplyForm({ state, onDone }: { state: PartnerState; onDone: (s: PartnerState) => void }) {
  const [f, setF] = useState({ display_name: "", kind: "agency" as PartnerKind, website: "", audience: "", payout_method: "", payout_details: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k: string, v: string) => setF((x) => ({ ...x, [k]: v }));
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setErr(""); setBusy(true);
    try { onDone(await partnerApi.apply(f)); }
    catch (e: any) { setErr(e.data?.detail || e.message || "Couldn't send your application."); }
    finally { setBusy(false); }
  }
  const t = state.terms;
  return (
    <form onSubmit={submit} className="card shadow-soft max-w-2xl p-6">
      <h2 className="text-lg font-bold">Apply to become a partner</h2>
      <p className="mt-1 text-sm text-fg-muted">
        Approved partners earn {t.percent}% of every payment their referred customers make, for {t.months ? `${t.months} months` : "as long as they stay"} after signup.
        We review every application by hand.
      </p>
      {state.status === "rejected" && (
        <p className="mt-3 rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-700">
          Your last application wasn't approved. You're welcome to update it and apply again.
        </p>
      )}
      <label className="mt-4 block text-sm font-semibold">Your name or company
        <input required className={field} value={f.display_name} onChange={(e) => set("display_name", e.target.value)} />
      </label>
      <label className="mt-3 block text-sm font-semibold">What best describes you?
        <select className={field} value={f.kind} onChange={(e) => set("kind", e.target.value)}>
          {KINDS.map((k) => <option key={k.v} value={k.v}>{k.label}</option>)}
        </select>
      </label>
      <label className="mt-3 block text-sm font-semibold">Website or channel (optional)
        <input className={field} value={f.website} onChange={(e) => set("website", e.target.value)} placeholder="https://" />
      </label>
      <label className="mt-3 block text-sm font-semibold">How would you introduce TryNoBot, and to whom?
        <textarea required minLength={20} className={field} rows={4} value={f.audience} onChange={(e) => set("audience", e.target.value)}
          placeholder="e.g. We run Google Ads for 20 e-commerce clients and would recommend it to those with wasted spend." />
      </label>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="block text-sm font-semibold">Payout currency (optional now)
          <select className={field} value={f.payout_method} onChange={(e) => set("payout_method", e.target.value)}>
            <option value="">Choose later…</option>
            {state.terms.payout_methods.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
          </select>
        </label>
        <label className="block text-sm font-semibold">Wallet address (optional now)
          <input className={field + " font-mono"} value={f.payout_details} onChange={(e) => set("payout_details", e.target.value.trim())}
            autoComplete="off" spellCheck={false} />
        </label>
      </div>
      {err && <p className="mt-3 text-sm text-red-600">{err}</p>}
      <Button type="submit" className="mt-4" disabled={busy}>Send application</Button>
      <p className="mt-3 text-xs text-fg-dim">
        By applying you agree to the <Link to="/partners" className="underline">partner programme rules</Link>.
      </p>
    </form>
  );
}

export default function Partner() {
  const [state, setState] = useState<PartnerState | null>(null);
  const [err, setErr] = useState("");
  const [copied, setCopied] = useState(false);
  const [tab, setTab] = useState<"commissions" | "referrals" | "payouts">("commissions");

  useEffect(() => {
    let live = true;
    partnerApi.get().then((d) => live && setState(d)).catch(() => live && setErr("Couldn't load the partner programme."));
    return () => { live = false; };
  }, []);

  if (err) return <div className="card shadow-soft p-6 text-sm text-red-600">{err}</div>;
  if (!state) return <div className="card shadow-soft p-6 text-sm text-fg-muted">Loading…</div>;

  const t = state.terms;
  const link = state.code ? `${window.location.origin}/?ref=${state.code}` : "";
  async function copy() {
    try { await navigator.clipboard.writeText(link); setCopied(true); setTimeout(() => setCopied(false), 1800); } catch { /* select by hand */ }
  }

  return (
    <div>
      <h1 className="text-2xl font-extrabold tracking-tight">Partner programme</h1>
      <p className="mt-1 text-sm text-fg-muted">
        For agencies, consultants and creators who introduce TryNoBot to advertisers. Looking for the simple referral link instead? See{" "}
        <Link to="/dashboard/referrals" className="underline">Wallet &amp; referrals</Link>.
      </p>

      <div className="mt-5">
        {(state.status === "none" || state.status === "rejected") && <ApplyForm state={state} onDone={setState} />}

        {state.status === "pending" && (
          <div className="card shadow-soft max-w-2xl p-6">
            <h2 className="font-bold">Application received</h2>
            <p className="mt-2 text-sm text-fg-muted">
              Thanks, {state.partner?.display_name}. We review applications by hand and will approve or decline yours soon.
              Until then, anyone you refer still earns you ordinary referral credit.
            </p>
          </div>
        )}

        {(state.status === "approved" || state.status === "suspended") && state.totals && (
          <div className="space-y-5">
            {state.status === "suspended" && (
              <p className="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-700">
                Your partner account is suspended, so new payments don't earn commission. Contact support if you think this is a mistake. Commission you already earned is still shown below.
              </p>
            )}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Stat label="Payable now" value={usd(state.totals.payable_cents)}
                hint={`Paid out in batches once you reach $${t.min_payout_usd}`} />
              <Stat label="In hold" value={usd(state.totals.holding_cents)} hint={`Each commission is held ${t.hold_days} days`} />
              <Stat label="Paid out" value={usd(state.totals.paid_cents)} />
              <Stat label="Customers" value={`${state.paying_count ?? 0} / ${state.referred_count ?? 0}`} hint="paying / signed up" />
            </div>

            <div className="card shadow-soft p-5">
              <h2 className="font-bold">Your link</h2>
              <p className="mt-1 text-xs text-fg-muted">
                You earn {state.partner?.percent}% of every payment from people who sign up through it, {t.months ? `for ${t.months} months after they sign up` : "for as long as they stay"}.
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <code className="min-w-0 flex-1 truncate rounded-lg bg-bg-soft px-3 py-2 text-sm select-all">{link}</code>
                <Button onClick={copy}>{copied ? "Copied" : "Copy link"}</Button>
              </div>
            </div>

            <div>
              <div className="flex gap-2 border-b border-line">
                {(["commissions", "referrals", "payouts"] as const).map((k) => (
                  <button key={k} onClick={() => setTab(k)}
                    className={`-mb-px border-b-2 px-3 py-2 text-sm font-semibold capitalize ${tab === k ? "border-brand text-brand" : "border-transparent text-fg-muted"}`}>
                    {k}
                  </button>
                ))}
              </div>
              <div className="card shadow-soft mt-3 overflow-x-auto">
                {tab === "commissions" && (
                  <table className="w-full text-sm">
                    <thead className="text-left text-xs uppercase text-fg-dim"><tr>
                      <th className="p-3">Date</th><th className="p-3">Customer paid</th><th className="p-3">Rate</th><th className="p-3">Commission</th><th className="p-3">Status</th></tr></thead>
                    <tbody>
                      {(state.commissions ?? []).map((c, i) => (
                        <tr key={i} className="border-t border-line">
                          <td className="p-3">{day(c.created_at)}</td><td className="p-3">{usd(c.payment_cents)}</td>
                          <td className="p-3">{c.percent}%</td><td className="p-3 font-semibold">{usd(c.commission_cents)}</td>
                          <td className="p-3 capitalize">{c.status === "pending"
                            ? (new Date(c.eligible_at) > new Date() ? `Held until ${day(c.eligible_at)}` : "Payable") : c.status}</td>
                        </tr>
                      ))}
                      {!(state.commissions ?? []).length && <tr><td className="p-4 text-fg-muted" colSpan={5}>No commissions yet. They appear when someone you referred pays.</td></tr>}
                    </tbody>
                  </table>
                )}
                {tab === "referrals" && (
                  <table className="w-full text-sm">
                    <thead className="text-left text-xs uppercase text-fg-dim"><tr><th className="p-3">Customer</th><th className="p-3">Joined</th><th className="p-3">Payments</th></tr></thead>
                    <tbody>
                      {(state.referrals ?? []).map((r, i) => (
                        <tr key={i} className="border-t border-line"><td className="p-3">{r.masked_email}</td><td className="p-3">{day(r.joined_at)}</td>
                          <td className="p-3">{r.has_paid ? r.payments : "Not paid yet"}</td></tr>
                      ))}
                      {!(state.referrals ?? []).length && <tr><td className="p-4 text-fg-muted" colSpan={3}>Nobody has signed up through your link yet.</td></tr>}
                    </tbody>
                  </table>
                )}
                {tab === "payouts" && (
                  <table className="w-full text-sm">
                    <thead className="text-left text-xs uppercase text-fg-dim"><tr><th className="p-3">Date</th><th className="p-3">Amount</th><th className="p-3">Method</th><th className="p-3">Reference</th></tr></thead>
                    <tbody>
                      {(state.payouts ?? []).map((p, i) => (
                        <tr key={i} className="border-t border-line"><td className="p-3">{day(p.created_at)}</td><td className="p-3 font-semibold">{usd(p.amount_cents)}</td>
                          <td className="p-3">{p.method || "—"}</td><td className="p-3">{p.reference || "—"}</td></tr>
                      ))}
                      {!(state.payouts ?? []).length && <tr><td className="p-4 text-fg-muted" colSpan={4}>No payouts yet.</td></tr>}
                    </tbody>
                  </table>
                )}
              </div>
            </div>

            {state.status === "approved" && <PayoutForm state={state} onSaved={setState} />}
          </div>
        )}
      </div>
    </div>
  );
}
