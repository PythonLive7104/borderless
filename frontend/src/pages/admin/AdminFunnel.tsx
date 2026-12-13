import { useEffect, useState } from "react";
import { adminApi, type AdminFunnel as Funnel, type AdminTools } from "../../lib/api";

const RANGES = [7, 30, 90, 365];

const pct = (n: number, d: number) => (d > 0 ? `${Math.round((n / d) * 100)}%` : "—");

const STAGES: { key: "signups" | "website_added" | "traffic_received" | "paying"; label: string }[] = [
  { key: "signups", label: "Signed up" },
  { key: "website_added", label: "Added a website" },
  { key: "traffic_received", label: "Traffic received" },
  { key: "paying", label: "Paying" },
];

/**
 * Where paying customers come from. Each row is an acquisition channel taken
 * from the first-touch attribution saved at signup, so free-tool visitors,
 * ad clicks and referrals can be compared on the only number that matters:
 * how many became customers.
 *
 * Counts are accounts created in the window, as they stand today: "Paying" is a
 * live active subscription, so a free trial is never counted as a customer.
 */
export default function AdminFunnel() {
  const [days, setDays] = useState(30);
  const [data, setData] = useState<Funnel | null>(null);
  const [err, setErr] = useState("");
  const [tools, setTools] = useState<AdminTools | null>(null);

  useEffect(() => {
    let alive = true;
    setData(null); setErr("");
    adminApi.funnel(days)
      .then((d) => { if (alive) setData(d); })
      .catch(() => { if (alive) setErr("Could not load the funnel."); });
    adminApi.tools(days).then((d) => { if (alive) setTools(d); }).catch(() => { if (alive) setTools(null); });
    return () => { alive = false; };
  }, [days]);

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight">Growth funnel</h1>
          <p className="mt-1 text-sm text-fg-muted">
            Accounts created in the last {days} days, by acquisition channel, and how far each got.
          </p>
        </div>
        <div className="flex gap-1 rounded-lg border border-line bg-bg p-1">
          {RANGES.map((r) => (
            <button key={r} onClick={() => setDays(r)}
              className={`rounded-md px-3 py-1 text-sm font-semibold transition ${days === r ? "bg-brand text-white" : "text-fg-muted hover:text-fg"}`}>
              {r === 365 ? "1y" : `${r}d`}
            </button>
          ))}
        </div>
      </div>

      {err && <div className="card mt-6 p-5 text-sm text-red-600">{err}</div>}
      {!data && !err && <div className="card mt-6 p-5 text-sm text-fg-muted">Loading…</div>}

      {data && (
        <>
          <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {STAGES.map((s, i) => {
              const prev = i === 0 ? null : data.total[STAGES[i - 1].key];
              return (
                <div key={s.key} className="card shadow-soft p-5">
                  <div className="text-xs font-semibold uppercase tracking-wide text-fg-dim">{s.label}</div>
                  <div className="mt-1 text-3xl font-extrabold tabular-nums">{data.total[s.key].toLocaleString()}</div>
                  <div className="mt-1 text-xs text-fg-dim">
                    {prev === null ? "all new accounts" : `${pct(data.total[s.key], prev)} of previous step`}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="card shadow-soft mt-6 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b border-line bg-bg-soft text-left text-xs uppercase tracking-wide text-fg-dim">
                  <tr>
                    <th className="px-4 py-3">Channel</th>
                    <th className="px-4 py-3 text-right">Signups</th>
                    <th className="px-4 py-3 text-right">Added a site</th>
                    <th className="px-4 py-3 text-right">Got traffic</th>
                    <th className="px-4 py-3 text-right">Paying</th>
                    <th className="px-4 py-3 text-right">Signup → paying</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {data.channels.length === 0 && (
                    <tr><td colSpan={6} className="px-4 py-8 text-center text-fg-muted">No signups in this period.</td></tr>
                  )}
                  {data.channels.map((c) => (
                    <tr key={c.channel} className="hover:bg-bg-soft">
                      <td className="px-4 py-3 font-semibold">{c.channel}</td>
                      <td className="px-4 py-3 text-right tabular-nums">{c.signups}</td>
                      <td className="px-4 py-3 text-right tabular-nums">{c.website_added} <span className="text-xs text-fg-dim">({pct(c.website_added, c.signups)})</span></td>
                      <td className="px-4 py-3 text-right tabular-nums">{c.traffic_received} <span className="text-xs text-fg-dim">({pct(c.traffic_received, c.signups)})</span></td>
                      <td className="px-4 py-3 text-right tabular-nums">{c.paying}</td>
                      <td className="px-4 py-3 text-right font-semibold tabular-nums">{pct(c.paying, c.signups)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <p className="mt-4 text-xs leading-relaxed text-fg-dim">
            A channel is the first-touch source saved when the person signed up (campaign names are grouped
            together). A channel of "—" means the account has no saved attribution, usually an older account. Small channels can look extreme: 1 of 2 is 50%, so judge a channel on volume as well
            as rate. "Paying" counts active subscriptions only, not trials.
          </p>

          {tools && (
            <>
              <h2 className="mt-10 text-lg font-extrabold tracking-tight">Free tools</h2>
              <p className="mt-1 text-sm text-fg-muted">
                Which free tools get used, and which bring in customers. Last {tools.days} days.
              </p>
              <div className="card shadow-soft mt-3 overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="border-b border-line bg-bg-soft text-left text-xs uppercase tracking-wide text-fg-dim">
                      <tr>
                        <th className="px-4 py-3">Tool</th>
                        <th className="px-4 py-3 text-right">Opened</th>
                        <th className="px-4 py-3 text-right">Completed</th>
                        <th className="px-4 py-3 text-right">Completion</th>
                        <th className="px-4 py-3 text-right">Signups</th>
                        <th className="px-4 py-3 text-right">Paying</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {tools.tools.map((t) => (
                        <tr key={t.tool} className="hover:bg-bg-soft">
                          <td className="px-4 py-3 font-semibold">{t.tool}</td>
                          <td className="px-4 py-3 text-right tabular-nums">{t.views}</td>
                          <td className="px-4 py-3 text-right tabular-nums">{t.completions}</td>
                          <td className="px-4 py-3 text-right tabular-nums">{pct(t.completions, t.views)}</td>
                          <td className="px-4 py-3 text-right tabular-nums">{t.signups}</td>
                          <td className="px-4 py-3 text-right tabular-nums">{t.paying}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
              <p className="mt-4 text-xs leading-relaxed text-fg-dim">
                "Opened" and "Completed" are page loads and finished uses, counted without cookies or any visitor
                identity, so they are not unique people and bots can inflate them. Treat the completion rate as a guide, not a precise figure.
                "Signups" are accounts whose first visit to the site was that tool; someone who used a tool partway through their
                journey is credited to the page they arrived on, so this understates a tool's influence.
              </p>
            </>
          )}
        </>
      )}
    </div>
  );
}
