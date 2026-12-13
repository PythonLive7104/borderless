import { useEffect } from "react";
import { countTool } from "../../lib/toolStats";
import { useMemo, useRef, useState } from "react";
import { useSeo } from "../../lib/seo";
import { useCta } from "../../lib/useCta";
import { trackToolCta, trackToolUse } from "../../lib/analytics";
import {
  analyze, BAND_LABEL, detectColumns, MAX_BYTES, MAX_ROWS, parseCsv, reportHtml, sampleCsv,
  type Band, type ColumnMap, type Parsed, type Role,
} from "../../lib/trafficQuality";
import Button from "../../components/ui/Button";

const TOOL = "traffic-quality-checker";
const input = "w-full rounded-xl border border-line bg-white px-3 py-2 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20";
const tone: Record<Band, string> = {
  low: "text-emerald-600", moderate: "text-amber-600", high: "text-orange-600", critical: "text-red-600",
};
const ROLES: [Role, string][] = [
  ["ip", "IP address"], ["ua", "User agent"], ["time", "Timestamp"], ["duration", "Session duration (seconds)"],
  ["country", "Country"], ["source", "Traffic source"], ["campaign", "Campaign"],
];

function download(name: string, mime: string, body: string) {
  const url = URL.createObjectURL(new Blob([body], { type: mime }));
  const a = document.createElement("a");
  a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function TrafficQualityChecker() {
  useEffect(() => { countTool("traffic-quality-checker", "view"); }, []);
  const cta = useCta();
  useSeo("Traffic Quality Checker", "Upload a CSV of your visits and see which traffic looks automated or low quality, with the reasons shown. Runs in your browser, nothing is uploaded. Free, no signup.");
  const [parsed, setParsed] = useState<Parsed | null>(null);
  const [cols, setCols] = useState<ColumnMap>({});
  const [fileName, setFileName] = useState("");
  const [isSample, setIsSample] = useState(false);
  const [cpc, setCpc] = useState("");
  const [error, setError] = useState("");
  const [drag, setDrag] = useState(false);
  const ref = useRef<HTMLInputElement>(null);

  function load(text: string, name: string, sample: boolean) {
    setError("");
    const p = parseCsv(text);
    if (p.headers.length < 2 || p.rows.length === 0) {
      setParsed(null);
      setError("We couldn't find a header row and data rows. Export your visits as CSV with column names in the first row.");
      return;
    }
    const map = detectColumns(p.headers);
    if (map.ip === undefined && map.ua === undefined && map.time === undefined && map.duration === undefined) {
      setParsed(p); setCols(map); setFileName(name); setIsSample(sample);
      setError("We couldn't recognise an IP, user agent, timestamp or duration column. Pick them below.");
      return;
    }
    setParsed(p); setCols(map); setFileName(name); setIsSample(sample);
    trackToolUse(TOOL, sample ? "sample" : "file");
  }

  async function onFile(f?: File | null) {
    if (!f) return;
    if (f.size > MAX_BYTES) { setError(`That file is ${(f.size / 1048576).toFixed(1)} MB. The limit is ${MAX_BYTES / 1048576} MB; export a shorter date range.`); return; }
    load(await f.text(), f.name, false);
  }

  const cpcNum = parseFloat(cpc);
  const result = useMemo(
    () => (parsed && Object.values(cols).some((v) => v !== undefined) ? analyze(parsed, cols, Number.isFinite(cpcNum) ? cpcNum : undefined) : null),
    [parsed, cols, cpcNum],
  );

  const setCol = (role: Role) => (e: React.ChangeEvent<HTMLSelectElement>) => {
    const v = e.target.value === "" ? undefined : Number(e.target.value);
    setCols((c) => { const n = { ...c }; if (v === undefined) delete n[role]; else n[role] = v; return n; });
  };

  function saveReport() {
    if (!result) return;
    trackToolCta(TOOL, "download-report");
    download("traffic-quality-report.html", "text/html",
      reportHtml(result, { fileName, generated: new Date(), sample: isSample, brand: "TryNoBot", ctaUrl: `${location.origin}/signup` }));
  }
  function saveIps() {
    if (!result) return;
    trackToolCta(TOOL, "download-ips");
    download("repeated-ips.csv", "text/csv", "ip,rows\n" + result.repeatIps.map((r) => `${r.ip},${r.rows}`).join("\n"));
  }

  return (
    <div className="container-page py-14">
      <div className="mx-auto max-w-2xl text-center">
        <span className="inline-block rounded-full bg-brand/10 px-3 py-1 text-xs font-bold uppercase tracking-wider text-brand">Free tool</span>
        <h1 className="mt-4 text-4xl font-extrabold tracking-tight sm:text-5xl">Traffic quality checker</h1>
        <p className="mt-4 text-fg-muted">Upload a CSV export of your visits or ad clicks and see which rows look automated or low quality, and why. <b>Your file never leaves your browser.</b> No signup.</p>
      </div>

      <div className="mx-auto mt-8 max-w-2xl">
        <div
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); onFile(e.dataTransfer.files?.[0]); }}
          className={`card shadow-soft p-8 text-center ${drag ? "border-brand bg-brand/5" : ""}`}>
          <p className="font-semibold">Drop a CSV here, or</p>
          <div className="mt-3 flex flex-wrap justify-center gap-2">
            <Button size="lg" onClick={() => ref.current?.click()}>Choose a CSV file</Button>
            <Button size="lg" variant="light" onClick={() => load(sampleCsv(), "sample-data.csv", true)}>Try with sample data</Button>
          </div>
          <input ref={ref} type="file" accept=".csv,text/csv,text/plain" className="sr-only" aria-label="CSV file"
            onChange={(e) => { onFile(e.target.files?.[0]); e.target.value = ""; }} />
          <p className="mt-4 text-xs text-fg-muted">
            Useful columns: IP address, user agent, timestamp, session duration, country, source or campaign. We find them by name; the more you include, the more we can check.
            Up to {MAX_ROWS.toLocaleString()} rows / {MAX_BYTES / 1048576} MB. Sample data is generated in your browser and is not real traffic.
          </p>
        </div>
        {error && <p role="alert" className="mt-3 text-sm text-red-600">{error}</p>}
      </div>

      {parsed && (
        <div className="mx-auto mt-6 max-w-2xl">
          <details className="card p-4 text-sm" open={!result}>
            <summary className="cursor-pointer font-semibold">Columns we'll use <span className="font-normal text-fg-muted">(change if we guessed wrong)</span></summary>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              {ROLES.map(([role, label]) => (
                <label key={role} className="text-xs font-semibold">{label}
                  <select className={`${input} mt-1`} value={cols[role] ?? ""} onChange={setCol(role)}>
                    <option value="">Not in my file</option>
                    {parsed.headers.map((h, i) => <option key={i} value={i}>{h || `(column ${i + 1})`}</option>)}
                  </select>
                </label>
              ))}
              <label className="text-xs font-semibold">Average cost per click (optional)
                <input className={`${input} mt-1`} inputMode="decimal" placeholder="e.g. 1.80" value={cpc} onChange={(e) => setCpc(e.target.value)} />
              </label>
            </div>
          </details>
        </div>
      )}

      {result && (
        <div className="mx-auto mt-6 max-w-2xl">
          {isSample && <p className="mb-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900"><b>Sample data.</b> These results come from built-in demo rows, not real traffic.</p>}
          {result.truncated && <p className="mb-3 text-sm text-amber-700">Only the first {MAX_ROWS.toLocaleString()} rows were analysed.</p>}
          <div className="card shadow-soft p-6">
            <div className="flex items-center gap-5">
              <div className={`text-6xl font-extrabold leading-none ${tone[result.band]}`}>{result.score}</div>
              <div>
                <div className="text-lg font-bold">{BAND_LABEL[result.band]}</div>
                <div className="text-sm text-fg-muted">Quality score out of 100, higher is cleaner. {result.rows.toLocaleString()} rows from {fileName}.</div>
              </div>
            </div>
            <div className="mt-5 grid grid-cols-4 gap-2 text-center text-xs">
              {(["low", "moderate", "high", "critical"] as Band[]).map((b) => (
                <div key={b} className="rounded-lg bg-bg-soft p-2"><div className={`text-xl font-bold ${tone[b]}`}>{result.bands[b].toLocaleString()}</div>{BAND_LABEL[b]}</div>
              ))}
            </div>
            <p className="mt-4 text-xs text-fg-muted">"Suspicious" means worth reviewing, not confirmed fraud. A file can't reveal bots that disguise themselves, or VPN and datacenter traffic.</p>
            {result.exposure && (
              <p className="mt-3 text-sm">Potential exposure (estimate): {result.suspiciousRows.toLocaleString()} high/critical rows × {result.exposure.cpc} ≈ <b>{result.exposure.amount.toLocaleString(undefined, { maximumFractionDigits: 2 })}</b>. Built from your own cost figure; not a verified loss.</p>
            )}

            <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">What we found</h2>
            {result.findings.length === 0 && <p className="mt-2 text-sm text-fg-muted">No signals tripped in the columns provided.</p>}
            <ul className="mt-2 space-y-2">
              {result.findings.map((f) => (
                <li key={f.key} className={`rounded-lg border-l-4 bg-bg-soft px-3 py-2 text-sm ${f.severity === "warning" ? "border-orange-500" : f.severity === "notice" ? "border-amber-400" : "border-slate-300"}`}>
                  <b>{f.title}</b> <span className="text-fg-muted">· {f.count.toLocaleString()} rows ({f.share.toFixed(1)}%)</span>
                  <div className="mt-0.5 text-xs text-fg-muted">{f.detail}</div>
                </li>
              ))}
            </ul>

            {result.topSources.length > 0 && (<>
              <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">Sources by flagged share</h2>
              <table className="mt-2 w-full text-sm"><thead className="text-left text-xs text-fg-muted"><tr><th className="py-1">Source</th><th>Rows</th><th>Flagged</th></tr></thead>
                <tbody>{result.topSources.map((s) => (
                  <tr key={s.source} className="border-t border-line"><td className="py-1.5 break-all">{s.source}</td><td>{s.rows.toLocaleString()}</td><td className={s.share >= 40 ? "font-semibold text-red-600" : ""}>{s.share.toFixed(0)}%</td></tr>
                ))}</tbody></table>
            </>)}

            {result.topCountries.length > 0 && (<>
              <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">Where visits come from</h2>
              <p className="mt-1 text-sm text-fg-muted">{result.topCountries.map((c) => `${c.country} ${c.share.toFixed(0)}%`).join(" · ")}. Compare with where you actually advertise.</p>
            </>)}

            <h2 className="mt-6 text-sm font-bold uppercase tracking-wide text-fg-dim">Next steps</h2>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-fg-muted">{result.recommendations.map((r, i) => <li key={i}>{r}</li>)}</ul>

            <p className="mt-5 text-xs text-fg-muted">Checked: {result.signalsAvailable.join(", ") || "nothing recognised"}.{result.signalsMissing.length ? ` Not in your file: ${result.signalsMissing.join(", ")}.` : ""}</p>

            <div className="mt-5 flex flex-wrap gap-2">
              <Button variant="light" onClick={saveReport}>Download report (HTML)</Button>
              <Button variant="light" onClick={() => { trackToolCta(TOOL, "print"); window.print(); }}>Print / save as PDF</Button>
              {result.repeatIps.length > 0 && <Button variant="light" onClick={saveIps}>Download repeated IPs (CSV)</Button>}
            </div>
          </div>

          <div className="mt-6 rounded-2xl bg-navy-900 p-7 text-center text-white">
            <h3 className="text-xl font-bold">Stop checking files. Watch it live.</h3>
            <p className="mx-auto mt-2 max-w-md text-sm text-white/70">TryNoBot scores every visit as it arrives, shows the signals behind each score, and can block high-confidence threats automatically. Start in monitor-only mode to see what it would catch.</p>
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
