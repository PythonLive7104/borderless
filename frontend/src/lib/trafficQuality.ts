// Pure logic behind the free Traffic Quality Checker. No React, no I/O, no
// network: the visitor's CSV is parsed and scored entirely in their browser.
//
// Everything here produces OBSERVATIONS from the rows provided. A row that
// trips signals is "suspicious" (worth reviewing), never "fraud". We have no IP
// reputation data here, so VPN/datacenter detection is out of scope on purpose.

export const MAX_ROWS = 50_000;
export const MAX_BYTES = 10 * 1024 * 1024;

export type Band = "low" | "moderate" | "high" | "critical";

export interface Parsed { headers: string[]; rows: string[][] }

/** RFC-4180-ish CSV parser: quotes, escaped quotes, CRLF, and , ; tab delimiters. */
export function parseCsv(text: string): Parsed {
  const src = text.replace(/^﻿/, "");
  const firstLine = src.split(/\r?\n/, 1)[0] || "";
  const delim = [",", ";", "\t"].map((d) => [d, firstLine.split(d).length] as const)
    .sort((a, b) => b[1] - a[1])[0][0];
  const out: string[][] = [];
  let row: string[] = [], cell = "", q = false;
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (q) {
      if (c === '"') { if (src[i + 1] === '"') { cell += '"'; i++; } else q = false; }
      else cell += c;
    } else if (c === '"') q = true;
    else if (c === delim) { row.push(cell); cell = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && src[i + 1] === "\n") i++;
      row.push(cell); cell = "";
      if (row.some((x) => x.trim() !== "")) out.push(row);
      row = [];
      if (out.length > MAX_ROWS + 1) break;
    } else cell += c;
  }
  if (cell !== "" || row.length) { row.push(cell); if (row.some((x) => x.trim() !== "")) out.push(row); }
  const headers = (out.shift() || []).map((h) => h.trim());
  return { headers, rows: out.slice(0, MAX_ROWS) };
}

export type Role = "ip" | "ua" | "country" | "source" | "campaign" | "time" | "duration" | "cost";
export type ColumnMap = Partial<Record<Role, number>>;

const ROLE_PATTERNS: Record<Role, RegExp> = {
  ip: /^(client[ _-]?)?ip([ _-]?address)?$|^remote[ _-]?addr/i,
  ua: /user[ _-]?agent|^ua$/i,
  country: /^country([ _-]?(code|name))?$|^geo/i,
  source: /^(utm[ _-]?)?source([ _-]?medium)?$|^referr?er|^traffic[ _-]?source|^channel/i,
  campaign: /campaign/i,
  time: /^(date)?time(stamp)?$|^date$|^(click|visit|created|event)[ _-]?(time|date|at)|^timestamp/i,
  duration: /duration|time[ _-]?on[ _-]?(page|site)|session[ _-]?(length|seconds)|engagement[ _-]?time/i,
  cost: /^(cost|cpc|spend)/i,
};

export function detectColumns(headers: string[]): ColumnMap {
  const map: ColumnMap = {};
  (Object.keys(ROLE_PATTERNS) as Role[]).forEach((role) => {
    const i = headers.findIndex((h, idx) => ROLE_PATTERNS[role].test(h) && !Object.values(map).includes(idx));
    if (i >= 0) map[role] = i;
  });
  return map;
}

// Self-declared automation. A bot that lies about its user agent is invisible
// here, which is one of the stated limits of this tool.
const AUTOMATION_UA = /headless|phantomjs|selenium|puppeteer|playwright|webdriver|python-requests|python-urllib|aiohttp|httpx|curl\/|wget\/|go-http-client|libwww|scrapy|java\/\d|apache-httpclient|node-fetch|axios\/|okhttp\/[0-9.]+ ?$|\b(bot|crawler|spider|scraper)\b/i;
// Crawlers that identify themselves and are normally welcome. Counted as
// "declared crawlers", not as suspicious.
const KNOWN_CRAWLER = /googlebot|adsbot-google|mediapartners-google|google-read-aloud|bingbot|bingpreview|facebookexternalhit|facebot|linkedinbot|twitterbot|slackbot|whatsapp|applebot|duckduckbot/i;

export interface Finding {
  key: string;
  title: string;
  severity: "info" | "notice" | "warning";
  count: number;
  share: number;               // 0-100 of rows analysed
  detail: string;
}

export interface SourceRow { source: string; rows: number; flagged: number; share: number }
export interface RepeatIp { ip: string; rows: number; flagged: boolean }

export interface Analysis {
  rows: number;
  truncated: boolean;
  columns: ColumnMap;
  columnNames: Partial<Record<Role, string>>;
  bands: Record<Band, number>;
  /** 0-100, higher is cleaner. A summary of the rows, not a fraud probability. */
  score: number;
  band: Band;
  suspiciousRows: number;      // high + critical
  reviewRows: number;          // moderate
  findings: Finding[];
  topSources: SourceRow[];
  topCountries: { country: string; rows: number; share: number }[];
  repeatIps: RepeatIp[];
  exposure: { cpc: number; amount: number } | null;
  signalsAvailable: string[];
  signalsMissing: string[];
  recommendations: string[];
}

const bandOf = (pts: number): Band => (pts >= 75 ? "critical" : pts >= 50 ? "high" : pts >= 25 ? "moderate" : "low");
const pct = (n: number, d: number) => (d ? (n / d) * 100 : 0);

function toSeconds(v: string): number | null {
  const s = v.trim();
  if (!s) return null;
  if (/^\d+:\d{1,2}(:\d{1,2})?$/.test(s)) {
    const p = s.split(":").map(Number);
    return p.length === 3 ? p[0] * 3600 + p[1] * 60 + p[2] : p[0] * 60 + p[1];
  }
  const n = parseFloat(s.replace(",", "."));
  return Number.isFinite(n) && n >= 0 ? n : null;
}

export function analyze(p: Parsed, columns: ColumnMap, cpc?: number): Analysis {
  const rows = p.rows;
  const n = rows.length;
  const get = (r: string[], role: Role) => (columns[role] === undefined ? "" : (r[columns[role]!] ?? "").trim());

  // ---- per-key tallies --------------------------------------------------
  const ipCount = new Map<string, number>();
  const uaCount = new Map<string, number>();
  const minuteCount = new Map<string, number>();
  if (columns.ip !== undefined) rows.forEach((r) => { const v = get(r, "ip"); if (v) ipCount.set(v, (ipCount.get(v) || 0) + 1); });
  if (columns.ua !== undefined) rows.forEach((r) => { const v = get(r, "ua"); if (v) uaCount.set(v, (uaCount.get(v) || 0) + 1); });
  if (columns.time !== undefined) rows.forEach((r) => {
    const t = Date.parse(get(r, "time"));
    if (Number.isFinite(t)) { const k = String(Math.floor(t / 60000)); minuteCount.set(k, (minuteCount.get(k) || 0) + 1); }
  });

  const repeatThreshold = Math.max(5, Math.ceil(n * 0.005));
  const burstThreshold = Math.max(20, Math.ceil(n * 0.08));
  const dominantUaThreshold = Math.max(50, Math.ceil(n * 0.3));

  let automation = 0, declaredCrawler = 0, emptyUa = 0, repeat = 0, instant = 0, burst = 0, dominantUa = 0;
  const pts: number[] = new Array(n).fill(0);
  const flaggedRow: boolean[] = new Array(n).fill(false);
  const durations: number[] = [];

  rows.forEach((r, i) => {
    let s = 0;
    const ua = get(r, "ua");
    if (columns.ua !== undefined) {
      if (!ua) { emptyUa++; s += 30; }
      else if (KNOWN_CRAWLER.test(ua)) declaredCrawler++;
      else if (AUTOMATION_UA.test(ua)) { automation++; s += 60; }
      if (ua && (uaCount.get(ua) || 0) >= dominantUaThreshold) { dominantUa++; s += 10; }
    }
    if (columns.ip !== undefined) {
      const ip = get(r, "ip");
      if (ip && (ipCount.get(ip) || 0) >= repeatThreshold) { repeat++; s += 25; }
    }
    if (columns.time !== undefined) {
      const t = Date.parse(get(r, "time"));
      if (Number.isFinite(t) && (minuteCount.get(String(Math.floor(t / 60000))) || 0) >= burstThreshold) { burst++; s += 15; }
    }
    if (columns.duration !== undefined) {
      const d = toSeconds(get(r, "duration"));
      if (d !== null) { durations.push(d); if (d <= 1) { instant++; s += 15; } }
    }
    pts[i] = Math.min(100, s);
    flaggedRow[i] = s >= 25;
  });

  const bands: Record<Band, number> = { low: 0, moderate: 0, high: 0, critical: 0 };
  pts.forEach((s) => { bands[bandOf(s)]++; });
  const suspiciousRows = bands.high + bands.critical;
  const reviewRows = bands.moderate;
  const score = n ? Math.max(0, Math.round(100 - pct(suspiciousRows, n) - 0.5 * pct(reviewRows, n))) : 100;
  const share = pct(suspiciousRows + 0.5 * reviewRows, n);
  const band: Band = share >= 40 ? "critical" : share >= 20 ? "high" : share >= 8 ? "moderate" : "low";

  // ---- findings ---------------------------------------------------------
  const findings: Finding[] = [];
  const add = (f: Omit<Finding, "share">) => findings.push({ ...f, share: pct(f.count, n) });
  if (columns.ua !== undefined) {
    if (automation) add({ key: "automation_ua", title: "Visits that declare automation tools", severity: "warning", count: automation,
      detail: "User agents naming headless browsers, scripting libraries or scrapers (for example HeadlessChrome, python-requests, curl). Genuine visitors do not browse with these." });
    if (emptyUa) add({ key: "empty_ua", title: "Visits with no user agent", severity: "warning", count: emptyUa,
      detail: "Real browsers always send one. A blank value usually means a script or a stripped request." });
    if (dominantUa) add({ key: "dominant_ua", title: "One identical user agent on a large share of visits", severity: "notice", count: dominantUa,
      detail: "Real audiences use many browser and device versions. A single exact string behind a third or more of traffic can mean one tool, though a very popular mobile build can also do this." });
    if (declaredCrawler) add({ key: "crawlers", title: "Self-identified crawlers (not counted as suspicious)", severity: "info", count: declaredCrawler,
      detail: "Search, ad-review and link-preview crawlers that announce themselves. Normally harmless, but they should not be in your paid-click totals." });
  }
  if (columns.ip !== undefined && repeat) add({ key: "repeat_ip", title: `Visits from IPs seen ${repeatThreshold}+ times`, severity: "warning", count: repeat,
    detail: "The same address generating many visits in one export. Offices, schools and mobile carriers can share an IP, so check these before blocking any." });
  if (columns.time !== undefined && burst) add({ key: "burst", title: "Visits arriving in unusually busy minutes", severity: "notice", count: burst,
    detail: `Minutes with ${burstThreshold}+ visits in this file. Real campaigns spike too (an email send, a post going live), so compare against what you launched.` });
  if (columns.duration !== undefined && instant) add({ key: "instant", title: "Sessions of one second or less", severity: "notice", count: instant,
    detail: "Some are mis-clicks or slow pages, but a high share from one source often points to non-human clicks or accidental ad taps." });

  // ---- sources & countries & repeat IPs --------------------------------
  const srcMap = new Map<string, { rows: number; flagged: number }>();
  const srcRole: Role | null = columns.source !== undefined ? "source" : columns.campaign !== undefined ? "campaign" : null;
  if (srcRole) rows.forEach((r, i) => {
    const k = get(r, srcRole) || "(none)";
    const e = srcMap.get(k) || { rows: 0, flagged: 0 };
    e.rows++; if (flaggedRow[i]) e.flagged++;
    srcMap.set(k, e);
  });
  const topSources = [...srcMap.entries()].filter(([, v]) => v.rows >= Math.min(20, Math.max(5, Math.ceil(n * 0.02))))
    .map(([source, v]) => ({ source, rows: v.rows, flagged: v.flagged, share: pct(v.flagged, v.rows) }))
    .sort((a, b) => b.share - a.share || b.rows - a.rows).slice(0, 8);

  const cMap = new Map<string, number>();
  if (columns.country !== undefined) rows.forEach((r) => { const c = get(r, "country").toUpperCase() || "(unknown)"; cMap.set(c, (cMap.get(c) || 0) + 1); });
  const topCountries = [...cMap.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6)
    .map(([country, c]) => ({ country, rows: c, share: pct(c, n) }));
  if (topCountries[0] && topCountries[0].share >= 85 && cMap.size > 1)
    add({ key: "country_concentration", title: `${topCountries[0].share.toFixed(0)}% of visits come from ${topCountries[0].country}`, severity: "info", count: topCountries[0].rows,
      detail: "Only a problem if it is not where you advertise. Compare with your campaign's geo-targeting." });

  const repeatIps: RepeatIp[] = [...ipCount.entries()].filter(([, c]) => c >= repeatThreshold)
    .sort((a, b) => b[1] - a[1]).slice(0, 25).map(([ip, c]) => ({ ip, rows: c, flagged: true }));

  // ---- what we could and could not look at ------------------------------
  const names: Record<Role, string> = { ip: "IP address", ua: "User agent", country: "Country", source: "Source", campaign: "Campaign", time: "Timestamp", duration: "Session duration", cost: "Cost" };
  const signalsAvailable = (Object.keys(columns) as Role[]).filter((r) => r !== "cost" && r !== "campaign" && r !== "source").map((r) => names[r])
    .concat(srcRole ? [names[srcRole]] : []);
  const signalsMissing = (["ip", "ua", "time", "duration", "country"] as Role[]).filter((r) => columns[r] === undefined).map((r) => names[r]);

  const recommendations: string[] = [];
  if (automation || emptyUa) recommendations.push("Exclude traffic that declares automation tools or sends no user agent from your conversion and click reporting, and ask your ad platform to review those clicks.");
  if (repeatIps.length) recommendations.push("Look up the repeat IPs below. If they are not offices, schools or carriers you recognise, consider excluding them in your ad platform (Google Ads allows IP exclusions).");
  if (topSources.some((s) => s.share >= 40 && s.rows >= 20)) recommendations.push("Pause or cap the sources with the highest flagged share and compare their conversion rate with the rest before spending more.");
  if (burst) recommendations.push("Match the busy minutes against what you launched. Spikes with no launch behind them deserve a closer look.");
  if (signalsMissing.length) recommendations.push(`Re-export with ${signalsMissing.join(", ")} included. Each extra column lets this check catch more.`);
  recommendations.push("A file can only show patterns. To see each visit scored live, with the reasons, and block the bad ones automatically, connect the site to TryNoBot.");

  const exposure = cpc && cpc > 0 ? { cpc, amount: suspiciousRows * cpc } : null;

  return {
    rows: n, truncated: p.rows.length >= MAX_ROWS, columns,
    columnNames: Object.fromEntries((Object.entries(columns) as [Role, number][]).map(([r, i]) => [r, p.headers[i]])),
    bands, score, band, suspiciousRows, reviewRows, findings, topSources, topCountries, repeatIps,
    exposure, signalsAvailable, signalsMissing, recommendations,
  };
}

export const BAND_LABEL: Record<Band, string> = { low: "Low risk", moderate: "Moderate risk", high: "High risk", critical: "Critical risk" };

// ---- sample + export -----------------------------------------------------

/** Deterministic SAMPLE data, generated in code. It is not real traffic and is labelled as such in the UI. */
export function sampleCsv(): string {
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const humanUa = ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) Safari/604.1", "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) Safari/605.1.15", "Mozilla/5.0 (Linux; Android 14) Chrome/123.0 Mobile Safari/537.36", "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0"];
  const lines = ["timestamp,ip,user_agent,country,utm_source,session_duration"];
  for (let i = 0; i < 400; i++) {
    const bad = i % 5 === 0;           // 20% of the sample is deliberately bad
    const min = String(Math.floor(rnd() * 59)).padStart(2, "0");
    const t = `2025-03-${String(1 + (i % 7)).padStart(2, "0")}T${String(8 + Math.floor(rnd() * 12)).padStart(2, "0")}:${bad ? "15" : min}:${String(Math.floor(rnd() * 59)).padStart(2, "0")}Z`;
    const ip = bad ? `203.0.113.${1 + (i % 4)}` : `198.51.${i % 200}.${1 + ((i * 7) % 250)}`;
    const ua = bad ? (i % 10 === 0 ? "HeadlessChrome/120.0 Safari/537.36" : "python-requests/2.31") : humanUa[Math.floor(rnd() * humanUa.length)];
    const country = bad ? "XX" : (rnd() < 0.8 ? "US" : "GB");
    const src = bad ? "display-network-x" : (rnd() < 0.6 ? "google-search" : "newsletter");
    const dur = bad ? Math.floor(rnd() * 2) : 8 + Math.floor(rnd() * 160);
    lines.push([t, ip, ua, country, src, dur].join(","));
  }
  return lines.join("\n");
}

const esc = (s: unknown) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]!));

/** A standalone HTML report the visitor can save, print to PDF or send on. */
export function reportHtml(a: Analysis, opts: { fileName: string; generated: Date; sample: boolean; brand: string; ctaUrl: string }): string {
  const rowsHtml = (items: string[][]) => items.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("");
  const colour = { low: "#16a34a", moderate: "#d97706", high: "#ea580c", critical: "#dc2626" }[a.band];
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Traffic quality report</title><style>
body{font:15px/1.55 system-ui,Segoe UI,Arial,sans-serif;color:#0f172a;max-width:820px;margin:32px auto;padding:0 20px}
h1{font-size:26px;margin:0}h2{font-size:15px;text-transform:uppercase;letter-spacing:.05em;color:#475569;margin:28px 0 8px}
.score{display:flex;gap:20px;align-items:center;border:1px solid #e2e8f0;border-radius:14px;padding:18px;margin-top:16px}
.big{font-size:52px;font-weight:800;color:${colour};line-height:1}.muted{color:#64748b;font-size:13px}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #e2e8f0;padding:6px 8px;text-align:left}
.f{border-left:4px solid #cbd5e1;padding:6px 12px;margin:8px 0;background:#f8fafc}.f.warning{border-color:#ea580c}.f.notice{border-color:#d97706}
.cta{margin-top:30px;background:#0f172a;color:#fff;border-radius:14px;padding:20px}.cta a{color:#7dd3fc}
.sample{background:#fef3c7;border:1px solid #fcd34d;padding:8px 12px;border-radius:8px;margin-top:12px;font-size:13px}
@media print{body{margin:0}}</style></head><body>
<div class="muted">${esc(a.rows.toLocaleString())} rows from ${esc(opts.fileName)} · generated ${esc(opts.generated.toISOString().slice(0, 10))} by ${esc(opts.brand)}</div>
<h1>Traffic quality report</h1>
${opts.sample ? '<div class="sample"><b>Sample data.</b> This report was generated from built-in demo rows, not real traffic.</div>' : ""}
<div class="score"><div class="big">${a.score}</div><div><b>${BAND_LABEL[a.band]}</b><br><span class="muted">Quality score out of 100 (higher is cleaner). ${a.suspiciousRows.toLocaleString()} high/critical rows and ${a.reviewRows.toLocaleString()} worth reviewing out of ${a.rows.toLocaleString()}.</span></div></div>
<p class="muted">This is a pattern check on the file you supplied. "Suspicious" means a visit worth reviewing, not confirmed fraud. Bots that disguise themselves, VPNs and datacenter IPs cannot be seen from a file alone.</p>
${a.exposure ? `<h2>Potential exposure (estimate)</h2><p>${a.suspiciousRows.toLocaleString()} high/critical rows × ${esc(a.exposure.cpc)} per click ≈ <b>${esc(a.exposure.amount.toLocaleString(undefined, { maximumFractionDigits: 2 }))}</b>. An illustration from your own cost figure, not a verified loss.</p>` : ""}
<h2>What we found</h2>${a.findings.length ? a.findings.map((f) => `<div class="f ${f.severity}"><b>${esc(f.title)}</b> — ${f.count.toLocaleString()} rows (${f.share.toFixed(1)}%)<br><span class="muted">${esc(f.detail)}</span></div>`).join("") : "<p>No signals tripped in the columns provided.</p>"}
${a.topSources.length ? `<h2>Sources by flagged share</h2><table><tr><th>Source</th><th>Rows</th><th>Flagged</th><th>Share</th></tr>${rowsHtml(a.topSources.map((s) => [s.source, String(s.rows), String(s.flagged), s.share.toFixed(0) + "%"]))}</table>` : ""}
${a.repeatIps.length ? `<h2>Most repeated IPs</h2><table><tr><th>IP</th><th>Rows</th></tr>${rowsHtml(a.repeatIps.slice(0, 10).map((r) => [r.ip, String(r.rows)]))}</table>` : ""}
<h2>Recommended next steps</h2><ul>${a.recommendations.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
<h2>What this check could see</h2><p class="muted">Used: ${esc(a.signalsAvailable.join(", ") || "none detected")}. ${a.signalsMissing.length ? "Not in your file: " + esc(a.signalsMissing.join(", ")) + "." : ""}</p>
<div class="cta"><b>Want this on every visit, automatically?</b><br>${esc(opts.brand)} scores each visitor live, explains why, and can block high-confidence threats. <a href="${esc(opts.ctaUrl)}">Start free</a></div>
</body></html>`;
}
