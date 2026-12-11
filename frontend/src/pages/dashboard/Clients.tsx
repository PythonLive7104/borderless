import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import PageNote from "../../components/dashboard/PageNote";
import { useWorkspace } from "../../context/WorkspaceContext";
import { Link } from "react-router-dom";
import { analyticsApi, downloadClientReport, type AgencyRow, type AgencyStatus } from "../../lib/api";

const pct = (v: number | null) => (v === null ? "—" : `${Math.round(v * 100)}%`);

/** Every workspace the user belongs to, worst first. For agencies and
 *  consultants running several clients; read-only. */
export default function Clients() {
  const { switchTo, reload } = useWorkspace();
  const navigate = useNavigate();
  const [rows, setRows] = useState<AgencyRow[] | null>(null);
  const [period, setPeriod] = useState("");
  const [agency, setAgency] = useState<AgencyStatus | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    const ac = new AbortController();
    analyticsApi.agency(ac.signal)
      .then((r) => { setRows(r.workspaces); setPeriod(r.period); setAgency(r.agency); })
      .catch((e) => { if (e?.name !== "AbortError") setError(true); });
    return () => ac.abort();
  }, []);

  const open = (id: number, to = "/dashboard") => { switchTo(id); reload(); navigate(to); };
  async function pdf(id: number) {
    setBusy(id);
    try { await downloadClientReport(id, "7d"); } finally { setBusy(null); }
  }

  const needs = rows?.filter((r) => r.attention).length ?? 0;

  return (
    <div>
      <PageNote id="clients">
        All the workspaces you belong to, side by side, with the ones that need attention first. Open one to work in it, or download its client report.
      </PageNote>
      <h1 className="text-2xl font-extrabold tracking-tight">Clients</h1>
      <p className="mt-1 text-sm text-fg-muted">
        {rows ? <>{rows.length} workspace{rows.length === 1 ? "" : "s"}{needs > 0 && <> · <b className="text-amber-700">{needs} need{needs === 1 ? "s" : ""} attention</b></>} · {period}</> : "Loading…"}
      </p>

      {agency && (
        <div className="card shadow-soft mt-5 p-4 text-sm">
          {agency.active ? (
            <>
              <b>Agency plan:</b> {agency.covered} of {agency.limit} workspaces covered
              {agency.owned > agency.covered && <span className="text-amber-700"> · {agency.owned - agency.covered} of your {agency.owned} workspaces are not covered (limit reached)</span>}
              {agency.period_end && <span className="text-fg-muted"> · renews by {new Date(agency.period_end).toLocaleDateString()}</span>}
            </>
          ) : (
            <span className="text-fg-muted">
              Running several clients? The <Link to="/dashboard/billing" className="font-semibold text-brand hover:underline">Agency plan</Link> covers up to 10 client workspaces with one subscription.
            </span>
          )}
        </div>
      )}

      {error && <div className="card shadow-soft mt-5 p-5 text-sm text-red-600">Could not load your workspaces. Refresh to try again.</div>}

      {rows && (
        <div className="card shadow-soft mt-5 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-line bg-bg-soft text-left text-xs uppercase tracking-wide text-fg-dim">
                <tr><th className="px-4 py-3">Workspace</th><th className="px-4 py-3">Quality</th><th className="px-4 py-3">Visits</th>
                  <th className="px-4 py-3">Flagged</th><th className="px-4 py-3">Status</th><th className="px-4 py-3"><span className="sr-only">Actions</span></th></tr>
              </thead>
              <tbody className="divide-y divide-line">
                {rows.map((r) => (
                  <tr key={r.id} className="hover:bg-bg-soft align-top">
                    <td className="px-4 py-3">
                      <div className="font-semibold">{r.name}</div>
                      <div className="text-xs capitalize text-fg-dim">{r.role} · {r.sites} site{r.sites === 1 ? "" : "s"}</div>
                      {r.has_traffic && r.headline && <div className="mt-1 max-w-md text-xs text-fg-muted">{r.headline}</div>}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <span className="font-mono font-bold">{pct(r.quality)}</span>
                      {r.quality_change !== null && Math.abs(r.quality_change) >= 0.01 && (
                        <span className={`ml-1.5 text-xs font-semibold ${r.quality_change < 0 ? "text-red-600" : "text-emerald-700"}`}>
                          {r.quality_change < 0 ? "▼" : "▲"} {Math.abs(Math.round(r.quality_change * 100))} pts
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono">{r.events.toLocaleString()}</td>
                    <td className="px-4 py-3 font-mono">{r.flagged.toLocaleString()}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1">
                        {r.access.locked
                          ? <span className="rounded-full bg-warning/10 px-2 py-0.5 text-xs font-semibold text-amber-700">Access ended</span>
                          : <span className="rounded-full bg-success/10 px-2 py-0.5 text-xs font-semibold text-emerald-700">{r.access.days_left}d of access left</span>}
                        {!r.has_traffic && <span className="rounded-full bg-bg-mute px-2 py-0.5 text-xs font-semibold text-fg-muted">No traffic yet</span>}
                        {r.monitor_sites > 0 && <span className="rounded-full bg-brand/10 px-2 py-0.5 text-xs font-semibold text-brand">Monitor-only</span>}
                        {r.attention && !r.access.locked && <span className="rounded-full bg-danger/10 px-2 py-0.5 text-xs font-semibold text-red-600">Needs attention</span>}
                      </div>
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap text-right text-sm">
                      <button onClick={() => open(r.id)} className="font-semibold text-brand hover:underline">Open</button>
                      <button onClick={() => pdf(r.id)} disabled={busy === r.id} className="ml-3 font-semibold text-brand hover:underline disabled:opacity-60">
                        {busy === r.id ? "Creating…" : "Report PDF"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <p className="mt-4 max-w-2xl text-xs text-fg-dim">
        Quality is the share of scored visits that looked like real people over the last 7 full days, compared with the 7 before.
        A low figure means more visits were flagged, not that fraud is proven. Workspaces whose access has ended are listed so you can renew them.
      </p>
    </div>
  );
}
