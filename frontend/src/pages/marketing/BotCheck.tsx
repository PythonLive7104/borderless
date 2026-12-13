import { useEffect } from "react";
import { countTool } from "../../lib/toolStats";
import { useSeo } from "../../lib/seo";
import { trackLead, trackScan } from "../../lib/analytics";
import { useCta } from "../../lib/useCta";
import { useState } from "react";
import { botCheckApi, type BotCheckResult } from "../../lib/api";
import Button from "../../components/ui/Button";

const gradeTone: Record<string, string> = {
  A: "bg-emerald-500", B: "bg-emerald-500", C: "bg-amber-500", D: "bg-orange-500", F: "bg-red-500",
};
const findTone: Record<string, { ring: string; icon: string }> = {
  good: { ring: "text-emerald-600", icon: "M20 6L9 17l-5-5" },
  warn: { ring: "text-amber-600", icon: "M12 9v4m0 4h.01" },
  bad: { ring: "text-red-600", icon: "M18 6L6 18M6 6l12 12" },
};

export default function BotCheck() {
  useEffect(() => { countTool("bot-check", "view"); }, []);
  const cta = useCta();
  // The free tool is the one asset competitors can't easily copy and a strong
  // link magnet, so its title carries the keywords people actually search for.
  useSeo("Free Click Fraud & Bot Traffic Checker",
    "Check any website for click-fraud and bot-traffic exposure in 10 seconds - free, no signup. See how exposed your site is to invalid traffic and automated bots.");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<BotCheckResult | null>(null);
  const [err, setErr] = useState("");
  const [email, setEmail] = useState("");
  const [leadBusy, setLeadBusy] = useState(false);
  const [leadDone, setLeadDone] = useState(false);
  const [leadErr, setLeadErr] = useState("");

  async function captureLead(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim() || !res?.url) return;
    setLeadBusy(true); setLeadErr("");
    try {
      const r = await botCheckApi.lead({ email: email.trim(), url: res.url, grade: res.grade, exposure: res.exposure });
      if (r.ok) {
        setLeadDone(true);
        // The conversion ad campaigns should bid on: the scan is free and
        // anonymous, so this email is the first thing worth money.
        trackLead();
      }
      else setLeadErr(r.error || "Couldn't send the report. Try again.");
    } catch (e: any) {
      setLeadErr(e?.data?.error || "Couldn't send the report. Try again.");
    } finally { setLeadBusy(false); }
  }

  async function scan(e: React.FormEvent) {
    e.preventDefault();
    if (!url.trim()) return;
    setBusy(true); setErr(""); setRes(null); setLeadDone(false); setLeadErr(""); setEmail("");
    try {
      const r = await botCheckApi.run(url.trim());
      if (!r.ok) setErr(r.error || "Something went wrong.");
      else { setRes(r); trackScan(r.grade); }
    } catch (e: any) {
      setErr(e?.data?.error || "That check couldn't be completed. Please try again.");
    } finally { setBusy(false); }
  }

  return (
    <div className="container-page py-14">
      <div className="mx-auto max-w-2xl text-center">
        <span className="inline-block rounded-full bg-brand/10 px-3 py-1 text-xs font-bold uppercase tracking-wider text-brand">Free bot exposure check</span>
        <h1 className="mt-4 text-4xl font-extrabold tracking-tight sm:text-5xl">How many <span className="text-brand">bots</span> can reach your site?</h1>
        <p className="mx-auto mt-4 max-w-xl text-fg-muted">Run a free 10-second scan and see how exposed your site is to automated traffic — and how to close the gaps. We only read what's publicly visible; no signup needed.</p>

        <form onSubmit={scan} className="mx-auto mt-8 flex max-w-xl flex-col gap-2 sm:flex-row">
          <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="yourwebsite.com"
            className="flex-1 rounded-full border border-line bg-white px-5 py-3.5 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20" />
          <Button type="submit" size="lg" disabled={busy}>{busy ? "Scanning…" : "Scan my site"}</Button>
        </form>
        {err && <p className="mt-4 rounded-lg bg-danger/5 px-4 py-2 text-sm text-red-600">{err}</p>}
      </div>

      {res?.ok && (
        <div className="mx-auto mt-12 max-w-2xl">
          <div className="card shadow-soft overflow-hidden">
            <div className="flex flex-wrap items-center gap-5 border-b border-line p-6">
              <div className={`grid h-20 w-20 shrink-0 place-items-center rounded-2xl text-4xl font-black text-white ${gradeTone[res.grade!]}`}>{res.grade}</div>
              <div className="min-w-0 flex-1">
                <div className="text-sm text-fg-muted">Scanned <span className="font-mono text-fg">{res.url}</span></div>
                <div className="mt-1 text-lg font-bold">{res.summary}</div>
                <div className="mt-3">
                  <div className="mb-1 flex justify-between text-xs font-semibold text-fg-dim"><span>Bot exposure</span><span>{res.exposure}%</span></div>
                  <div className="h-2 overflow-hidden rounded-full bg-bg-mute">
                    <div className={`h-full rounded-full ${gradeTone[res.grade!]}`} style={{ width: `${res.exposure}%` }} />
                  </div>
                </div>
              </div>
            </div>

            <ul className="divide-y divide-line">
              {res.findings!.map((f, i) => {
                const t = findTone[f.status];
                return (
                  <li key={i} className="flex gap-3 p-4">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" className={`mt-0.5 shrink-0 ${t.ring}`}><path d={t.icon} strokeLinecap="round" strokeLinejoin="round" /></svg>
                    <div>
                      <div className="text-sm font-semibold">{f.label}</div>
                      <div className="text-sm text-fg-muted">{f.detail}</div>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>

          {/* Lead capture — the visitor has just seen their exposure; offer the
              full report + free monitoring in exchange for an email. */}
          <div className="mt-6 rounded-2xl border border-brand/30 bg-brand/5 p-7">
            {leadDone ? (
              <div className="text-center">
                <div className="mx-auto grid h-12 w-12 place-items-center rounded-full bg-brand/15 text-brand">
                  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"><path d="M20 6L9 17l-5-5" strokeLinecap="round" strokeLinejoin="round" /></svg>
                </div>
                <h3 className="mt-3 text-lg font-bold">Report on its way</h3>
                <p className="mx-auto mt-1 max-w-md text-sm text-fg-muted">We've emailed your full report. To see your bot exposure <b>live</b> — the real bots and ad clicks hitting your site right now — add the free tracker.</p>
                <Button to={cta.signupHref} size="lg" className="mt-4">{cta.label("Start monitoring free")}</Button>
              </div>
            ) : (
              <div className="text-center">
                <h3 className="text-lg font-bold">Get the full report + free monitoring</h3>
                <p className="mx-auto mt-1 max-w-md text-sm text-fg-muted">We'll email your detailed exposure report and show you how to watch bots hitting <span className="font-mono">{res.url}</span> in real time — free.</p>
                <form onSubmit={captureLead} className="mx-auto mt-4 flex max-w-md flex-col gap-2 sm:flex-row">
                  <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com"
                    className="flex-1 rounded-full border border-line bg-white px-5 py-3 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20" />
                  <Button type="submit" size="lg" disabled={leadBusy}>{leadBusy ? "Sending…" : "Email me the report"}</Button>
                </form>
                {leadErr && <p className="mt-3 text-sm text-red-600">{leadErr}</p>}
                <p className="mt-3 text-xs text-fg-dim">No spam. Your report and setup steps, nothing else.</p>
              </div>
            )}
          </div>

          <div className="mt-6 rounded-2xl bg-navy-900 p-7 text-center text-white">
            <h3 className="text-xl font-bold">Close these gaps with TryNoBot</h3>
            <p className="mx-auto mt-2 max-w-md text-sm text-white/70">TryNoBot scores every visitor in real time, blocks bots and fraud, and shows you exactly what's hitting your site — free to start.</p>
            <div className="mt-5 flex justify-center gap-2">
              <Button to={cta.signupHref} size="lg">{cta.label("Start free")}</Button>
              <Button to="/pricing" variant="light" size="lg">View pricing</Button>
            </div>
          </div>
        </div>
      )}

      <p className="mx-auto mt-10 max-w-2xl text-center text-xs text-fg-dim">This check reads only publicly available information (response headers, homepage HTML and robots.txt). It does not log in, probe private endpoints, or store your site's content.</p>
    </div>
  );
}
