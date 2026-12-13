import { Fragment, useEffect, useState } from "react";
import PageNote from "../../components/dashboard/PageNote";
import { useWorkspace } from "../../context/WorkspaceContext";
import { analyticsApi, ipFilterApi, type EventRow } from "../../lib/api";
import ClassBadge from "../../components/ui/ClassBadge";
import NoData from "../../components/dashboard/NoData";
import Pager from "../../components/ui/Pager";
import WebsitePicker from "../../components/dashboard/WebsitePicker";
import { BAND_STYLE, explainSignals, riskBand } from "../../lib/signals";
import { SampleBanner, SamplePrompt } from "../../components/dashboard/SampleBanner";
import { useSampleMode } from "../../lib/useSampleMode";
import { sampleEvents } from "../../lib/sampleData";

const PAGE_SIZE = 25;

const actionTone: Record<string, string> = {
  allow: "bg-success/10 text-emerald-700", review: "bg-warning/10 text-amber-700",
  block: "bg-danger/10 text-red-600", tag: "bg-brand/10 text-brand",
};

/** Why a decision ignored the customer's rules.
 *
 *  Four signals override rule evaluation outright. Without saying so, the row
 *  reads as the engine malfunctioning: a verified Googlebot is scored 50 and
 *  classified Suspicious, exactly what a "block suspicious" rule targets, and
 *  then allowed anyway. It is allowed on purpose — serving a crawler something
 *  different from what people get is cloaking, and Google penalises sites for
 *  it — but nothing on screen said that, so it looked like the rule was broken.
 */
const OVERRIDES: { signal: string; label: string; why: string; tone: string }[] = [
  { signal: "verified_crawler", label: "Search crawler", tone: "bg-brand/10 text-brand",
    why: "A real search-engine crawler, confirmed by reverse DNS rather than its user-agent. "
       + "Rules are skipped for these on purpose: showing a crawler something different from "
       + "what visitors see is cloaking, and it can get the site removed from search results." },
  { signal: "ad_reviewer", label: "Ad reviewer", tone: "bg-brand/10 text-brand",
    why: "An ad platform reviewing your landing page. It gets exactly the page real visitors "
       + "get — it is only labelled here so your click numbers can exclude it." },
  { signal: "ip_allowlisted", label: "On your allow list", tone: "bg-success/10 text-emerald-700",
    why: "This address is on your IP allow list, which takes precedence over every rule. "
       + "Remove it under Traffic Rules if you want your rules to apply here." },
  { signal: "ip_blocklisted", label: "On your block list", tone: "bg-danger/10 text-red-600",
    why: "This address is on your IP block list, which takes precedence over every rule." },
];

function overrideFor(signals: string[] | undefined) {
  if (!signals?.length) return null;
  return OVERRIDES.find((o) => signals.includes(o.signal)) || null;
}

function Why({ event, orgId, sample }: { event: EventRow; orgId: number | undefined; sample?: boolean }) {
  const { signals, risk_score: score } = event;
  const [state, setState] = useState<"idle" | "busy" | "reported" | "error">("idle");
  const [allowed, setAllowed] = useState<"idle" | "busy" | "done" | "error">("idle");
  const flagged = event.classification !== "human" && !signals?.some((s) => ["verified_crawler", "ad_reviewer"].includes(s));
  async function report() {
    setState("busy");
    try { await analyticsApi.reportFalsePositive(event.id); setState("reported"); }
    catch { setState("error"); }
  }
  async function allowIp() {
    if (!orgId || !event.ip) return;
    setAllowed("busy");
    try { await ipFilterApi.create({ organization: orgId, value: event.ip, kind: "allow", note: "Added from Click Log: reported as a real visitor" }); setAllowed("done"); }
    catch { setAllowed("error"); }
  }
  const list = explainSignals(signals);
  const band = riskBand(score);
  const risky = list.filter((s) => !s.good);
  const good = list.filter((s) => s.good);
  return (
    <div className="max-w-2xl text-sm">
      {band && <p className="text-fg-muted"><b className="text-fg">{BAND_STYLE[band].label} risk ({score}/100).</b> {BAND_STYLE[band].hint}</p>}
      {list.length === 0 ? (
        <p className="mt-2 text-fg-muted">No specific signals were recorded for this visit.</p>
      ) : (
        <ul className="mt-3 space-y-1.5">
          {risky.map((s) => (
            <li key={s.code} className="flex gap-2 text-fg-muted">
              <span className="mt-[0.5em] h-1.5 w-1.5 shrink-0 rounded-full bg-danger" />
              <span>{s.label}{s.weak && <span className="ml-1.5 text-xs text-fg-dim">(weaker signal — common among real people)</span>}</span>
            </li>
          ))}
          {good.map((s) => (
            <li key={s.code} className="flex gap-2 text-emerald-700">
              <span className="mt-[0.5em] h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500" />
              <span>{s.label}</span>
            </li>
          ))}
        </ul>
      )}
      {flagged && sample && (
        <p className="mt-4 rounded-xl border border-line bg-white p-4 text-fg-muted">
          This is a sample row, so there is nothing to report here. On real traffic you will be able to tell us when a flagged visit was a real person.
        </p>
      )}
      {flagged && !sample && (
        <div className="mt-4 rounded-xl border border-line bg-white p-4">
          {state !== "reported" ? (
            <>
              <p className="text-fg-muted">Think this was a real person? Tell us. It changes nothing about your rules or blocking, but it helps us find signals that flag real visitors by mistake.</p>
              <button type="button" onClick={report} disabled={state === "busy"}
                className="mt-2 rounded-lg border border-line px-3 py-1.5 text-xs font-semibold hover:bg-bg-soft disabled:opacity-60">
                {state === "busy" ? "Sending…" : "This was a real person"}
              </button>
              {state === "error" && <span className="ml-2 text-xs text-red-600">Could not send. Try again.</span>}
            </>
          ) : (
            <>
              <p className="font-semibold text-emerald-700">Thanks, reported. Nothing else has changed.</p>
              {event.ip && allowed !== "done" && (
                <div className="mt-2">
                  <p className="text-xs text-fg-muted">To stop your rules applying to this address, add it to your IP allow list. An allow-listed address skips every rule, so only do this for an address you trust.</p>
                  <button type="button" onClick={allowIp} disabled={allowed === "busy"}
                    className="mt-2 rounded-lg border border-line px-3 py-1.5 text-xs font-semibold hover:bg-bg-soft disabled:opacity-60">
                    {allowed === "busy" ? "Adding…" : `Allow ${event.ip}`}
                  </button>
                  {allowed === "error" && <span className="ml-2 text-xs text-red-600">Could not add it. It may already be on a list.</span>}
                </div>
              )}
              {allowed === "done" && <p className="mt-2 text-xs text-fg-muted">Added to your allow list. You can remove it under Traffic Rules.</p>}
            </>
          )}
        </div>
      )}
      <p className="mt-3 text-xs text-fg-dim">A score is a likelihood based on these signals. It is not proof that a visit was fraud, and some automated visits look human.</p>
    </div>
  );
}

export default function ClickLog() {
  const { current } = useWorkspace();
  const [rows, setRows] = useState<EventRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [f, setF] = useState({ search: "", website: "", classification: "", action: "", type: "", min_risk: "" });
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const [total, setTotal] = useState(0);
  const set = (k: keyof typeof f) => (e: any) => setF({ ...f, [k]: e.target.value });
  // Only worth a column when several sites are mixed together in the list.
  const [multiSite, setMultiSite] = useState(false);
  const showSite = multiSite && !f.website;
  // Sample preview: only for a workspace with no real events at all. `empty` is
  // learned from an UNFILTERED load, so filtering the sample rows can't make the
  // preview switch itself off. See lib/sampleData.ts for the rules.
  const [empty, setEmpty] = useState(false);
  useEffect(() => { setEmpty(false); }, [current?.id]);   // never carry one workspace's answer to another
  const { on: sample, setOn: setSample } = useSampleMode(current?.id, empty);
  const q = f.search.toLowerCase();
  const sampleRows = sample
    ? sampleEvents().filter((e) =>
        (!f.classification || e.classification === f.classification) &&
        (!f.action || e.action === f.action) && (!f.type || e.type === f.type) &&
        (!f.min_risk || (e.risk_score ?? 0) >= Number(f.min_risk)) &&
        (!q || (e.ip ?? "").includes(q) || e.url.includes(q) || e.visitor_ref.includes(q)))
    : null;
  const list = sampleRows ?? rows;
  const count = sampleRows ? sampleRows.length : total;

  async function load() {
    if (!current) return;
    setLoading(true);
    try {
      const res = await analyticsApi.events(current.id, { ...f, limit: PAGE_SIZE, offset: page * PAGE_SIZE });
      setRows(res.results); setTotal(res.count);
      if (Object.values(f).every((v) => v === "")) setEmpty(res.count === 0);
    } finally { setLoading(false); }
  }
  // Jump back to the first page whenever a filter changes.
  useEffect(() => { setPage(0); /* eslint-disable-next-line */ }, [JSON.stringify(f)]);
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t); /* eslint-disable-next-line */ }, [current?.id, JSON.stringify(f), page]);

  return (
    <div>
      <PageNote id="click-log">A live list of <b>every visit</b>, newest first. Use the filters to find things like all blocked bots, or all visits from one country.</PageNote>
      <h1 className="text-2xl font-extrabold tracking-tight">Click Log</h1>
      <p className="mt-1 text-sm text-fg-muted">Every classified event, newest first.</p>
      {sample && <SampleBanner onExit={() => setSample(false)} />}
      {empty && !sample && !loading && <SamplePrompt onStart={() => setSample(true)} />}

      <div className="mt-5 flex flex-wrap gap-2">
        <input value={f.search} onChange={set("search")} placeholder="Search IP, URL, visitor…" className="w-56 rounded-xl border border-line bg-white px-4 py-2 text-sm outline-none focus:border-brand" />
        {current && <WebsitePicker orgId={current.id} value={f.website}
          onChange={(website) => setF({ ...f, website })} onMulti={setMultiSite} />}
        <select value={f.classification} onChange={set("classification")} className="rounded-xl border border-line bg-white px-3 py-2 text-sm">
          <option value="">All classes</option><option value="human">Human</option><option value="suspicious">Suspicious</option><option value="bot">Bot</option><option value="fraud">Fraud</option>
        </select>
        <select value={f.action} onChange={set("action")} className="rounded-xl border border-line bg-white px-3 py-2 text-sm">
          <option value="">All actions</option><option value="allow">Allow</option><option value="review">Review</option><option value="block">Block</option><option value="tag">Tag</option>
        </select>
        <select value={f.type} onChange={set("type")} className="rounded-xl border border-line bg-white px-3 py-2 text-sm">
          <option value="">All types</option><option value="pageview">Pageview</option><option value="event">Event</option><option value="conversion">Conversion</option>
        </select>
        <input value={f.min_risk} onChange={set("min_risk")} type="number" placeholder="min risk" className="w-24 rounded-xl border border-line bg-white px-3 py-2 text-sm outline-none focus:border-brand" />
      </div>

      {loading && !sample ? <div className="grid place-items-center py-16"><div className="h-8 w-8 animate-spin rounded-full border-2 border-line border-t-brand" /></div>
       : list.length === 0 ? <div className="card shadow-soft mt-5"><NoData msg="No events match." /></div>
       : (
        <>
        <div className="card shadow-soft mt-5 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-line bg-bg-soft text-left text-xs uppercase tracking-wide text-fg-dim">
                <tr><th className="px-4 py-3">Time</th><th className="px-4 py-3">Type</th>{showSite && <th className="px-4 py-3">Site</th>}<th className="px-4 py-3">Country</th><th className="px-4 py-3">Device</th><th className="px-4 py-3">Risk</th><th className="px-4 py-3">Class</th><th className="px-4 py-3">Action</th><th className="px-4 py-3"><span className="sr-only">Why</span></th></tr>
              </thead>
              <tbody className="divide-y divide-line">
                {list.map((e) => (
                  <Fragment key={e.id}>
                  <tr className="hover:bg-bg-soft">
                    <td className="px-4 py-3 whitespace-nowrap text-fg-muted">{new Date(e.created_at).toLocaleString()}</td>
                    <td className="px-4 py-3 capitalize">{e.type}</td>
                    {showSite && <td className="px-4 py-3 text-fg-muted">{e.website_name || "—"}</td>}
                    <td className="px-4 py-3">{e.country || "—"}</td>
                    <td className="px-4 py-3 capitalize">{e.device || "—"}</td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <span className="font-mono font-bold">{e.risk_score ?? "—"}</span>
                      {(() => { const b = riskBand(e.risk_score); return b ? (
                        <span title={BAND_STYLE[b].hint} className={`ml-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${BAND_STYLE[b].tone}`}>{BAND_STYLE[b].label}</span>
                      ) : null; })()}
                    </td>
                    <td className="px-4 py-3"><ClassBadge value={e.classification} /></td>
                    <td className="px-4 py-3">
                      <span className={`rounded-full px-2 py-0.5 text-xs font-semibold capitalize ${actionTone[e.action] || "bg-bg-mute"}`}>{e.action}{e.tag ? `:${e.tag}` : ""}</span>
                      {e.would_action && <span className="ml-1 rounded-full bg-amber-100 px-2 py-0.5 text-xs font-semibold capitalize text-amber-800" title="Monitor-only site: this visitor was let through">would {e.would_action}</span>}
                      {(() => {
                        const o = overrideFor(e.signals);
                        return o ? (
                          <span title={o.why}
                            className={`mt-1 block w-fit cursor-help rounded-full px-2 py-0.5 text-[10px] font-semibold ${o.tone}`}>
                            {o.label}
                          </span>
                        ) : null;
                      })()}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button type="button" onClick={() => setOpen(open === e.id ? null : e.id)}
                        aria-expanded={open === e.id}
                        className="text-xs font-semibold text-brand hover:underline">
                        {open === e.id ? "Hide" : "Why?"}
                      </button>
                    </td>
                  </tr>
                  {open === e.id && (
                    <tr className="bg-bg-soft">
                      <td colSpan={showSite ? 9 : 8} className="px-4 py-4">
                        <Why event={e} orgId={current?.id} sample={!!sampleRows} />
                      </td>
                    </tr>
                  )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <Pager page={page} pageSize={PAGE_SIZE} total={count} onPage={setPage} />
        </>
      )}
    </div>
  );
}
