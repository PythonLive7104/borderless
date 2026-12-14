import { useEffect, useState } from "react";
import { adminApi, downloadAdminMetrics, type AdminOverview as T } from "../../lib/api";

const RANGES = [7, 30, 90, 365];
const usd = (n: number) => `$${n.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
const pct = (n: number, d: number) => (d > 0 ? `${Math.round((n / d) * 100)}%` : "n/a");

function Tile({ label, value, sub, note }: { label: string; value: string | number; sub?: string; note?: string }) {
  return (
    <div className="card shadow-soft p-5" title={note}>
      <div className="text-xs font-semibold uppercase tracking-wide text-fg-dim">{label}</div>
      <div className="mt-2 text-2xl font-extrabold tabular-nums">{value}</div>
      {sub && <div className="mt-1 text-xs text-fg-muted">{sub}</div>}
    </div>
  );
}

function Group({ title, note, children }: { title: string; note?: string; children: React.ReactNode }) {
  return (
    <section className="mt-8">
      <h2 className="text-sm font-bold uppercase tracking-wide text-fg-dim">{title}</h2>
      {note && <p className="mt-1 max-w-3xl text-xs leading-relaxed text-fg-dim">{note}</p>}
      <div className="mt-3 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">{children}</div>
    </section>
  );
}

const INTERVAL_LABEL: Record<string, string> = { weekly: "weekly", monthly: "monthly", yearly: "yearly" };

/** Business metrics. Every definition is in backend apps/staff/metrics.py and
 *  summarised under each heading: read those before quoting a figure. */
export default function AdminOverview() {
  const [days, setDays] = useState(30);
  const [d, setD] = useState<T | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    setErr("");
    adminApi.overview(days).then((x) => live && setD(x)).catch(() => live && setErr("Couldn't load the metrics."));
    return () => { live = false; };
  }, [days]);

  async function exportCsv() {
    setBusy(true);
    try { if (!(await downloadAdminMetrics(days))) setErr("Couldn't export."); } finally { setBusy(false); }
  }

  if (err && !d) return <div className="card shadow-soft p-6 text-sm text-red-600">{err}</div>;
  if (!d) return <div className="grid place-items-center py-20"><div className="h-8 w-8 animate-spin rounded-full border-2 border-line border-t-brand" /></div>;

  const n = d.notes;
  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight">Platform overview</h1>
          <p className="mt-1 text-sm text-fg-muted">Business metrics across all workspaces. Period: last {d.days} days.</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex gap-1 rounded-lg border border-line bg-bg p-1">
            {RANGES.map((r) => (
              <button key={r} onClick={() => setDays(r)}
                className={`rounded-md px-3 py-1 text-sm font-semibold transition ${days === r ? "bg-brand text-white" : "text-fg-muted hover:text-fg"}`}>
                {r === 365 ? "1y" : `${r}d`}
              </button>
            ))}
          </div>
          <button onClick={exportCsv} disabled={busy}
            className="rounded-lg border border-line px-3 py-1.5 text-sm font-semibold text-fg-muted hover:text-fg disabled:opacity-60">
            Export CSV
          </button>
        </div>
      </div>
      {err && <p className="mt-3 text-sm text-red-600">{err}</p>}

      <Group title="Revenue" note={`${n.paying} ${n.mrr}`}>
        <Tile label="MRR" value={usd(d.paying.mrr)} sub="monthly run-rate" note={n.mrr} />
        <Tile label="Paying customers" value={d.paying.customers}
          sub={d.paying.customers ? `${usd(d.paying.avg_per_customer)} average each per month` : undefined} note={n.paying} />
        <Tile label="Cash collected" value={usd(d.cash.collected)} sub={`${d.cash.payments} payment${d.cash.payments === 1 ? "" : "s"} in period`} note={n.cash} />
        <Tile label="Agency accounts" value={d.agency.accounts} sub={`${d.agency.covered_workspaces} workspaces covered`} />
      </Group>

      {d.paying.customers > 0 && (
        <div className="card shadow-soft mt-4 p-5">
          <div className="grid gap-6 sm:grid-cols-2">
            <div>
              <h3 className="text-xs font-bold uppercase tracking-wide text-fg-dim">Paying by plan</h3>
              <div className="mt-3 flex flex-wrap gap-3">
                {Object.entries(d.paying.by_plan).map(([k, v]) => (
                  <div key={k} className="rounded-xl border border-line px-4 py-2"><div className="text-sm font-semibold">{k}</div><div className="text-xl font-extrabold">{v}</div></div>
                ))}
              </div>
            </div>
            <div>
              <h3 className="text-xs font-bold uppercase tracking-wide text-fg-dim">Paying by billing period</h3>
              <div className="mt-3 flex flex-wrap gap-3">
                {Object.entries(d.paying.by_interval).map(([k, v]) => (
                  <div key={k} className="rounded-xl border border-line px-4 py-2"><div className="text-sm font-semibold capitalize">{INTERVAL_LABEL[k] ?? k}</div><div className="text-xl font-extrabold">{v}</div></div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      <Group title="Trials and renewals" note={`${n.trials} ${n.renewals}`}>
        <Tile label="Trials running" value={d.trials.running} />
        <Tile label="Trials that ended" value={d.trials.ended} sub="in period" />
        <Tile label="Trial → paid" value={pct(d.trials.converted, d.trials.ended)} sub={`${d.trials.converted} of ${d.trials.ended}`} note={n.trials} />
        <Tile label="Did not renew" value={pct(d.renewals.did_not_renew, d.renewals.had_access_at_start)}
          sub={`${d.renewals.did_not_renew} of ${d.renewals.had_access_at_start} paid workspaces`} note={n.renewals} />
      </Group>

      <Group title="Usage">
        <Tile label="Users" value={d.users.total} sub={`${d.users.new} new, ${d.users.verified} verified`} />
        <Tile label="Workspaces" value={d.workspaces.total} sub={`${d.workspaces.with_traffic} with traffic in period`} />
        <Tile label="Websites" value={d.websites.total} sub={`${d.websites.with_traffic} with traffic in period`} />
        <Tile label="Events analysed" value={d.traffic.events.toLocaleString()}
          sub={`${d.traffic.flagged.toLocaleString()} flagged, ${d.traffic.blocked.toLocaleString()} blocked`} note={n.traffic} />
      </Group>

      <Group title="Referrals and partners">
        <Tile label="Referral signups" value={d.referrals.signups} sub={`${usd(d.referrals.credit_earned)} wallet credit earned`} />
        <Tile label="Partners" value={d.referrals.partners_approved} sub={`${d.referrals.partners_pending} awaiting review`} />
        <Tile label="Partner commission" value={usd(d.referrals.partner_commission_in_period)} sub="earned in period" />
        <Tile label="Owed to partners now" value={usd(d.referrals.partner_payable_now)} sub={`${usd(d.referrals.partner_paid_in_period)} paid in period`} />
      </Group>

      <p className="mt-8 max-w-3xl text-xs leading-relaxed text-fg-dim">
        Hover a figure for its definition. Trial conversion and "did not renew" are approximate: plans are prepaid and never
        auto-charged, so there is no cancellation event, only a paid period that ends. Cash comes from real payment records, so
        payments made before those records existed are not included unless they were added by hand.
      </p>
    </div>
  );
}
