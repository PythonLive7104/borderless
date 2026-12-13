import { useEffect } from "react";
import { countTool } from "../../lib/toolStats";
import { useState } from "react";
import { useSeo } from "../../lib/seo";
import { useCta } from "../../lib/useCta";
import { trackToolCta, trackToolUse } from "../../lib/analytics";
import { calcRisk, type RiskInput, type RiskResult } from "../../lib/toolsCalc";
import Button from "../../components/ui/Button";

const TOOL = "click-fraud-risk-checker";
const sel = "w-full rounded-xl border border-line bg-white px-4 py-3 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20";
const tone = { Low: "bg-emerald-500", Moderate: "bg-amber-500", High: "bg-red-500" } as const;

const initial: RiskInput = { clickToSessionLossPct: 10, bounceUnder2sPct: 25, convRatio: 1, repeatIps: "unknown", offTargetGeo: "unknown", spikes: "unknown", partnerNetworks: "unknown" };

export default function FraudRiskChecker() {
  useEffect(() => { countTool("click-fraud-risk-checker", "view"); }, []);
  const cta = useCta();
  useSeo("Click Fraud Risk Checker", "Answer a few questions about your paid traffic and see how much it resembles invalid or automated traffic, with the reasons shown. Free, no signup.");
  const [f, setF] = useState<RiskInput>(initial);
  const [res, setRes] = useState<RiskResult | null>(null);
  const num = (k: "clickToSessionLossPct" | "bounceUnder2sPct") => (e: React.ChangeEvent<HTMLInputElement>) =>
    setF({ ...f, [k]: Math.min(100, Math.max(0, Number(e.target.value) || 0)) });
  const pick = (k: keyof RiskInput) => (e: React.ChangeEvent<HTMLSelectElement>) => setF({ ...f, [k]: e.target.value } as RiskInput);

  function run(e: React.FormEvent) {
    e.preventDefault();
    const r = calcRisk(f);
    setRes(r);
    trackToolUse(TOOL, r.band);
  }

  return (
    <div className="container-page py-14">
      <div className="mx-auto max-w-2xl text-center">
        <span className="inline-block rounded-full bg-brand/10 px-3 py-1 text-xs font-bold uppercase tracking-wider text-brand">Free checker</span>
        <h1 className="mt-4 text-4xl font-extrabold tracking-tight sm:text-5xl">Click fraud risk checker</h1>
        <p className="mt-4 text-fg-muted">A quick self-assessment of whether your paid traffic shows patterns associated with invalid clicks. It points to where to look. It can't confirm fraud.</p>
      </div>

      <form onSubmit={run} className="card shadow-soft mx-auto mt-8 grid max-w-2xl gap-4 p-6 sm:grid-cols-2">
        <label className="text-sm font-semibold">Paid clicks that never become a session (%)
          <input type="number" min={0} max={100} className={`${sel} mt-1`} value={f.clickToSessionLossPct} onChange={num("clickToSessionLossPct")} /></label>
        <label className="text-sm font-semibold">Sessions shorter than 2 seconds (%)
          <input type="number" min={0} max={100} className={`${sel} mt-1`} value={f.bounceUnder2sPct} onChange={num("bounceUnder2sPct")} /></label>
        <label className="text-sm font-semibold">Paid conversion rate vs other traffic
          <select className={`${sel} mt-1`} value={f.convRatio} onChange={(e) => setF({ ...f, convRatio: Number(e.target.value) })}>
            <option value={1}>About the same or better</option><option value={0.75}>Somewhat lower (~75%)</option>
            <option value={0.5}>Half as good</option><option value={0.25}>A quarter or less</option></select></label>
        <label className="text-sm font-semibold">A few IPs account for many clicks?
          <select className={`${sel} mt-1`} value={f.repeatIps} onChange={pick("repeatIps")}>
            <option value="unknown">I haven't checked</option><option value="no">No</option><option value="some">Some</option><option value="yes">Yes, clearly</option></select></label>
        <label className="text-sm font-semibold">Clicks from countries you don't target?
          <select className={`${sel} mt-1`} value={f.offTargetGeo} onChange={pick("offTargetGeo")}>
            <option value="unknown">I haven't checked</option><option value="no">No</option><option value="some">Some</option><option value="yes">Many</option></select></label>
        <label className="text-sm font-semibold">Click spikes without conversions?
          <select className={`${sel} mt-1`} value={f.spikes} onChange={pick("spikes")}>
            <option value="unknown">I haven't checked</option><option value="no">No</option><option value="once">Once</option><option value="often">Often</option></select></label>
        <label className="text-sm font-semibold sm:col-span-2">Display or partner networks enabled?
          <select className={`${sel} mt-1`} value={f.partnerNetworks} onChange={pick("partnerNetworks")}>
            <option value="unknown">Not sure</option><option value="no">No</option><option value="yes">Yes</option></select></label>
        <div className="sm:col-span-2"><Button type="submit" size="lg">Check my risk</Button></div>
      </form>

      {res && (
        <div className="mx-auto mt-8 max-w-2xl">
          <div className="card shadow-soft p-6">
            <div className="flex items-center gap-5">
              <div className={`grid h-20 w-20 shrink-0 place-items-center rounded-2xl text-2xl font-black text-white ${tone[res.band]}`}>{res.score}</div>
              <div>
                <div className="text-lg font-bold">{res.band} risk of invalid traffic</div>
                <div className="text-sm text-fg-muted">Confidence: {res.confidence}{res.unknowns.length > 0 && ` (not checked: ${res.unknowns.join(", ")})`}</div>
              </div>
            </div>
            <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">Why</h2>
            {res.reasons.length === 0
              ? <p className="mt-2 text-sm text-fg-muted">None of the signals you entered stands out.</p>
              : <ul className="mt-2 space-y-2 text-sm">{res.reasons.map((x, i) => <li key={i} className="flex gap-2"><b className="shrink-0 text-brand">+{x.points}</b><span className="text-fg-muted">{x.text}</span></li>)}</ul>}
            <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">What to check next</h2>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-fg-muted">{res.recommendations.map((x, i) => <li key={i}>{x}</li>)}</ul>
            <p className="mt-5 rounded-lg bg-bg-mute p-3 text-xs text-fg-muted">Suspicious is not the same as confirmed fraud. This score comes from your own answers and is a guide, not a finding about any specific click.</p>
          </div>
          <div className="mt-6 rounded-2xl bg-navy-900 p-7 text-center text-white">
            <h3 className="text-xl font-bold">Get visit-level evidence</h3>
            <p className="mx-auto mt-2 max-w-md text-sm text-white/70">TryNoBot scores each visitor and shows which signals triggered, so you can separate confirmed bots from uncertain traffic.</p>
            <div className="mt-5 flex justify-center gap-2">
              <span onClick={() => trackToolCta(TOOL, "signup")}><Button to={cta.signupHref} size="lg">{cta.label("Start free")}</Button></span>
              <span onClick={() => trackToolCta(TOOL, "calculator")}><Button to="/tools/ad-budget-leakage-calculator" variant="light" size="lg">Estimate the cost</Button></span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
