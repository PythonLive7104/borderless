import { useEffect, useState } from "react";
import { analyticsApi, type WeeklyReport } from "../../lib/api";
import { Link } from "react-router-dom";

const pct = (n: number | null) => (n === null ? "–" : `${Math.round(n * 100)}%`);

/** Last week's report, in the app, with a button to email it to yourself. */
export default function WeeklyReportCard({ orgId }: { orgId: number }) {
  const [r, setR] = useState<WeeklyReport | null>(null);
  const [state, setState] = useState<"idle" | "sending" | "sent" | "error">("idle");

  useEffect(() => {
    let live = true;
    setR(null);
    analyticsApi.weeklyReport(orgId).then((d) => { if (live) setR(d); }).catch(() => {});
    return () => { live = false; };
  }, [orgId]);

  async function sendTest() {
    setState("sending");
    try { await analyticsApi.sendWeeklyReport(orgId); setState("sent"); } catch { setState("error"); }
  }
  if (!r) return null;
  const t = r.this_week;
  const start = new Date(r.period.start), end = new Date(new Date(r.period.end).getTime() - 864e5);
  const fmt = (d: Date) => d.toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

  return (
    <section className="card shadow-soft p-5" aria-label="Weekly report">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold">Weekly report</h2>
          <p className="text-xs text-fg-muted">{fmt(start)} – {fmt(end)}, the same summary we email every Monday.</p>
        </div>
        <div className="text-right text-xs">
          <button onClick={sendTest} disabled={state === "sending"}
            className="rounded-full border border-line bg-white px-3 py-1.5 font-semibold hover:border-brand/40 disabled:opacity-60">
            {state === "sending" ? "Sending…" : "Email me this report"}
          </button>
          <div role="status" className="mt-1 text-fg-muted">
            {state === "sent" && "Sent. Check your inbox."}
            {state === "error" && <span className="text-red-600">Couldn't send. Try again.</span>}
            {state === "idle" && <Link to="/dashboard/settings?tab=notifications" className="underline">Email settings</Link>}
          </div>
        </div>
      </div>

      {!r.has_traffic ? (
        <p className="mt-4 text-sm text-fg-muted">No traffic analysed in this period yet, so there is nothing to report. Once your snippet is installed and visitors arrive, this fills in.</p>
      ) : (<>
        <div className="mt-4 grid grid-cols-3 gap-3 text-center">
          <div className="rounded-xl bg-bg-soft p-3"><div className="text-2xl font-extrabold">{t.events.toLocaleString()}</div><div className="text-xs text-fg-muted">Visits analysed</div></div>
          <div className="rounded-xl bg-bg-soft p-3"><div className="text-2xl font-extrabold">{pct(t.quality)}</div><div className="text-xs text-fg-muted">Traffic quality{r.last_week.quality !== null && ` (was ${pct(r.last_week.quality)})`}</div></div>
          <div className="rounded-xl bg-bg-soft p-3"><div className="text-2xl font-extrabold">{t.flagged.toLocaleString()}</div><div className="text-xs text-fg-muted">Flagged</div></div>
        </div>
        {r.estimated_exposure !== null && r.invalid_paid_clicks > 0 && (
          <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">Estimated exposure ${r.estimated_exposure.toLocaleString(undefined, { minimumFractionDigits: 2 })} ({r.invalid_paid_clicks.toLocaleString()} flagged paid clicks × your average CPC). An estimate, not a verified loss.</p>
        )}
        <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-fg-muted">{r.recommendations.map((x, i) => <li key={i}>{x}</li>)}</ul>
      </>)}
    </section>
  );
}
