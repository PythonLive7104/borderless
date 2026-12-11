import { useState } from "react";
import { Link } from "react-router-dom";
import { downloadClientReport } from "../../lib/api";

/** Download the white-label PDF for the current workspace. Branding lives in
 *  Settings → Client reports; this is only the button. */
export default function ClientReportCard({ orgId, canBrand }: { orgId: number; canBrand: boolean }) {
  const [busy, setBusy] = useState<"" | "7d" | "30d">("");
  const [err, setErr] = useState("");
  async function get(range: "7d" | "30d") {
    setErr(""); setBusy(range);
    try { if (!(await downloadClientReport(orgId, range))) setErr("Could not create the report. Try again."); }
    catch { setErr("Could not create the report. Try again."); }
    finally { setBusy(""); }
  }
  return (
    <div className="card shadow-soft p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm font-bold">Client report (PDF)</div>
          <p className="mt-1 text-sm text-fg-muted">
            A shareable summary of traffic quality, flagged sources and what to do next, ready to send to a client.
            {canBrand && <> Put your own name and colour on it in <Link to="/dashboard/settings?tab=client-reports" className="font-semibold text-brand hover:underline">Settings</Link>.</>}
          </p>
        </div>
        <div className="flex gap-2">
          {(["7d", "30d"] as const).map((r) => (
            <button key={r} onClick={() => get(r)} disabled={!!busy}
              className="rounded-full border border-line bg-white px-4 py-2 text-sm font-semibold hover:border-brand/40 disabled:opacity-60">
              {busy === r ? "Creating…" : `↓ Last ${r === "7d" ? "7" : "30"} days`}
            </button>
          ))}
        </div>
      </div>
      {err && <div className="mt-2 text-xs text-red-600">{err}</div>}
    </div>
  );
}
