/** Sample data for the dashboard preview.
 *
 *  This exists so a brand-new workspace can see what the dashboard looks like
 *  before real traffic arrives. Rules it follows, because fake analytics in a
 *  fraud product is the fastest way to lose trust:
 *
 *   - It lives ONLY in the browser. Nothing is written to the database, so it
 *     can never reach real analytics, usage meters, reports, exports or billing.
 *   - It is always labelled (see SampleBanner) and switches itself off the
 *     moment the workspace has real traffic.
 *   - Everything in it is unmistakably invented: IPs are from the reserved
 *     documentation ranges (RFC 5737), URLs are example.com, and the "site" is
 *     called "Sample site".
 *   - It makes no claim about results. It shows the SHAPE of the dashboard,
 *     not what TryNoBot will find on anyone's traffic.
 */
import type { EventRow, Overview } from "./api";

/** Deterministic pseudo-random numbers, so the sample looks the same every visit. */
function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

const DAYS: Record<string, number> = { today: 1, "7d": 7, "30d": 30, "90d": 90 };

export function sampleOverview(range: string): Overview {
  const days = DAYS[range] ?? 7;
  const r = rng(7 + days);
  const visitors: { date: string; count: number }[] = [];
  const quality: { date: string; pct: number }[] = [];
  let events = 0;
  const today = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(today.getDate() - i);
    const date = d.toISOString().slice(0, 10);
    const count = Math.round(70 + r() * 60);
    visitors.push({ date, count });
    quality.push({ date, pct: 0.78 + r() * 0.12 });
    events += Math.round(count * 1.6);
  }
  const visitorTotal = visitors.reduce((a, v) => a + v.count, 0);
  const crawlers = Math.round(events * 0.03);
  const scored = events - crawlers;
  const suspicious = Math.round(scored * 0.1);
  const bot = Math.round(scored * 0.07);
  const fraud = Math.round(scored * 0.02);
  const human = scored - suspicious - bot - fraud;
  const conversions = Math.round(visitorTotal * 0.031);
  return {
    range: { days },
    totals: {
      events, visitors: visitorTotal, sessions: Math.round(visitorTotal * 1.2),
      quality: human / scored, human, suspicious, bot, fraud,
      flagged: suspicious + bot + fraud, crawlers, scored_events: scored,
      conversions, conversion_rate: conversions / visitorTotal,
    },
    timeseries: { visitors, quality },
    breakdowns: {
      countries: [
        { key: "US", count: Math.round(events * 0.34) }, { key: "GB", count: Math.round(events * 0.17) },
        { key: "DE", count: Math.round(events * 0.11) }, { key: "CA", count: Math.round(events * 0.09) },
        { key: "AU", count: Math.round(events * 0.06) },
      ],
      devices: [
        { key: "mobile", count: Math.round(events * 0.54) }, { key: "desktop", count: Math.round(events * 0.41) },
        { key: "tablet", count: Math.round(events * 0.05) },
      ],
      classifications: [
        { key: "human", count: human }, { key: "suspicious", count: suspicious },
        { key: "bot", count: bot }, { key: "fraud", count: fraud },
      ],
      sources: [
        { key: "google / cpc", count: Math.round(events * 0.42) }, { key: "direct", count: Math.round(events * 0.23) },
        { key: "facebook / paid_social", count: Math.round(events * 0.19) }, { key: "newsletter", count: Math.round(events * 0.09) },
      ],
    },
  };
}

type Row = Pick<EventRow, "country" | "device" | "browser" | "os" | "risk_score" | "classification" | "action" | "signals" | "ip" | "utm_campaign">;

// Each row's score matches the band cut-offs in lib/signals.ts, and the signal
// codes are real engine codes, so the "Why?" panel reads exactly as it will on
// real traffic.
const ROWS: Row[] = [
  { ip: "203.0.113.24", country: "US", device: "mobile", browser: "Safari", os: "iOS", risk_score: 6, classification: "human", action: "allow", signals: ["human_interaction"], utm_campaign: "spring-sale" },
  { ip: "198.51.100.77", country: "GB", device: "desktop", browser: "Chrome", os: "Windows", risk_score: 9, classification: "human", action: "allow", signals: ["human_interaction"], utm_campaign: "spring-sale" },
  { ip: "192.0.2.15", country: "US", device: "desktop", browser: "Chrome", os: "Linux", risk_score: 92, classification: "bot", action: "block", signals: ["datacenter_ip", "headless_fingerprint", "webdriver_detected"], utm_campaign: "spring-sale" },
  { ip: "203.0.113.130", country: "DE", device: "mobile", browser: "Chrome", os: "Android", risk_score: 31, classification: "suspicious", action: "review", signals: ["proxy_detected", "timezone_country_mismatch"], utm_campaign: "brand-search" },
  { ip: "198.51.100.9", country: "CA", device: "desktop", browser: "Firefox", os: "macOS", risk_score: 12, classification: "human", action: "allow", signals: ["human_interaction"], utm_campaign: "brand-search" },
  { ip: "192.0.2.201", country: "NL", device: "desktop", browser: "Chrome", os: "Linux", risk_score: 81, classification: "fraud", action: "block", signals: ["datacenter_ip", "abnormal_request_rate", "repeat_offender"], utm_campaign: "spring-sale" },
  { ip: "203.0.113.58", country: "US", device: "mobile", browser: "Safari", os: "iOS", risk_score: 54, classification: "suspicious", action: "review", signals: ["proxy_detected", "no_js_fingerprint"], utm_campaign: "retargeting" },
  { ip: "198.51.100.140", country: "AU", device: "tablet", browser: "Safari", os: "iPadOS", risk_score: 4, classification: "human", action: "allow", signals: ["human_interaction"], utm_campaign: "newsletter" },
  { ip: "192.0.2.88", country: "US", device: "desktop", browser: "Chrome", os: "Windows", risk_score: 50, classification: "suspicious", action: "review", signals: ["elevated_fraud_ip", "synthetic_events"], utm_campaign: "retargeting" },
  { ip: "203.0.113.3", country: "GB", device: "desktop", browser: "Edge", os: "Windows", risk_score: 8, classification: "human", action: "allow", signals: ["human_interaction"], utm_campaign: "brand-search" },
  { ip: "198.51.100.211", country: "US", device: "desktop", browser: "Chrome", os: "Linux", risk_score: 50, classification: "suspicious", action: "allow", signals: ["verified_crawler"], utm_campaign: "" },
  { ip: "192.0.2.119", country: "BR", device: "mobile", browser: "Chrome", os: "Android", risk_score: 88, classification: "bot", action: "block", signals: ["known_bot", "datacenter_ip"], utm_campaign: "spring-sale" },
];

export function sampleEvents(): EventRow[] {
  const now = Date.now();
  return ROWS.map((r, i) => ({
    id: -(i + 1),                           // negative: can never collide with a real event id
    type: i % 7 === 6 ? "conversion" : "pageview",
    visitor_ref: `sample-${i + 1}`,
    url: "https://example.com/landing",
    referrer: "", tag: "", fingerprint: "", fp_signals: [], ja3: "", ja4: "",
    website_name: "Sample site",
    created_at: new Date(now - i * 7 * 60_000).toISOString(),
    ...r,
  }));
}
