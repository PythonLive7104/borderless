import { useEffect } from "react";
import { countTool } from "../../lib/toolStats";
import { useMemo, useState } from "react";
import { useSeo } from "../../lib/seo";
import { useCta } from "../../lib/useCta";
import { trackToolCta, trackToolUse } from "../../lib/analytics";
import { calcLeakage, validateLeakage } from "../../lib/toolsCalc";
import Button from "../../components/ui/Button";

const TOOL = "ad-budget-leakage-calculator";
const money = (n: number) => n.toLocaleString(undefined, { maximumFractionDigits: n < 100 ? 2 : 0 });
const input = "w-full rounded-xl border border-line bg-white px-4 py-3 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20";

export default function LeakageCalculator() {
  useEffect(() => { countTool("ad-budget-leakage-calculator", "view"); }, []);
  const cta = useCta();
  useSeo("Ad Budget Leakage Calculator", "Estimate how much of your ad budget could be going to suspicious clicks. Enter spend, CPC, clicks and your own suspicious-click estimate. Free, no signup.");
  const [f, setF] = useState({ spend: "5000", cpc: "2.5", clicks: "2000", pct: "10" });
  const [shown, setShown] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => { setF({ ...f, [k]: e.target.value }); setShown(false); };

  const parsed = { spend: parseFloat(f.spend), cpc: parseFloat(f.cpc), clicks: parseFloat(f.clicks), suspiciousPct: parseFloat(f.pct) };
  const err = validateLeakage(parsed);
  const r = useMemo(() => (err ? null : calcLeakage(parsed)), [f]); // eslint-disable-line react-hooks/exhaustive-deps

  function run(e: React.FormEvent) {
    e.preventDefault();
    if (err) return;
    setShown(true);
    trackToolUse(TOOL);
  }

  return (
    <div className="container-page py-14">
      <div className="mx-auto max-w-2xl text-center">
        <span className="inline-block rounded-full bg-brand/10 px-3 py-1 text-xs font-bold uppercase tracking-wider text-brand">Free calculator</span>
        <h1 className="mt-4 text-4xl font-extrabold tracking-tight sm:text-5xl">Ad budget leakage calculator</h1>
        <p className="mt-4 text-fg-muted">See what your own suspicious-click estimate would mean in money. Nothing is sent anywhere: the maths runs in your browser.</p>
      </div>

      <form onSubmit={run} className="card shadow-soft mx-auto mt-8 grid max-w-2xl gap-4 p-6 sm:grid-cols-2">
        <label className="text-sm font-semibold">Monthly ad spend
          <input className={`${input} mt-1`} inputMode="decimal" value={f.spend} onChange={set("spend")} /></label>
        <label className="text-sm font-semibold">Average cost per click
          <input className={`${input} mt-1`} inputMode="decimal" value={f.cpc} onChange={set("cpc")} /></label>
        <label className="text-sm font-semibold">Paid clicks per month
          <input className={`${input} mt-1`} inputMode="numeric" value={f.clicks} onChange={set("clicks")} /></label>
        <label className="text-sm font-semibold">Suspicious clicks you estimate (%)
          <input className={`${input} mt-1`} inputMode="decimal" value={f.pct} onChange={set("pct")} /></label>
        {err && <p className="text-sm text-red-600 sm:col-span-2">{err}</p>}
        <div className="sm:col-span-2"><Button type="submit" size="lg" disabled={!!err}>Calculate</Button></div>
      </form>

      {shown && r && (
        <div className="mx-auto mt-8 max-w-2xl">
          <div className="card shadow-soft p-6">
            <div className="text-sm text-fg-muted">Potential exposure (an estimate, not a verified loss)</div>
            <div className="mt-1 text-4xl font-extrabold">{money(r.exposureMonthly)} <span className="text-base font-semibold text-fg-muted">per month</span></div>
            <div className="mt-1 text-fg-muted">About {money(r.exposureYearly)} per year, {r.shareOfSpend.toFixed(1)}% of your spend.</div>

            <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">If a filter acted on part of it (illustrative)</h2>
            <ul className="mt-2 divide-y divide-line">
              {r.scenarios.map((s) => (
                <li key={s.actionRate} className="flex justify-between py-2 text-sm"><span>{s.label}</span><b>{money(s.monthly)} / month</b></li>
              ))}
            </ul>

            <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">How this was calculated</h2>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-fg-muted">
              <li>Suspicious clicks = {money(parsed.clicks)} clicks × {parsed.suspiciousPct}% = {money(r.suspiciousClicks)}.</li>
              <li>Exposure = suspicious clicks × {money(parsed.cpc)} cost per click.</li>
              <li>The suspicious share is <b>your</b> assumption. This tool can't tell you the real figure.</li>
              <li>Not every suspicious click is fraud, and platforms may already credit back some invalid clicks.</li>
              {r.spendMismatchPct > 15 && <li className="text-amber-700">Clicks × CPC ({money(r.impliedSpend)}) differs from the spend you entered by {r.spendMismatchPct.toFixed(0)}%. Check your inputs.</li>}
            </ul>
          </div>

          <div className="mt-6 rounded-2xl bg-navy-900 p-7 text-center text-white">
            <h3 className="text-xl font-bold">Replace the guess with measured data</h3>
            <p className="mx-auto mt-2 max-w-md text-sm text-white/70">TryNoBot scores each visit and shows which clicks look automated, with the signals behind each score. Free to start.</p>
            <div className="mt-5 flex justify-center gap-2">
              <span onClick={() => trackToolCta(TOOL, "signup")}><Button to={cta.signupHref} size="lg">{cta.label("Start free")}</Button></span>
              <span onClick={() => trackToolCta(TOOL, "bot-check")}><Button to="/bot-check" variant="light" size="lg">Scan my site</Button></span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
