/** Plain-English text for the engine's signal codes, and the per-visit risk band.
 *
 *  Labels mirror `signalLabels` in decision/preview.go. If you add a signal in
 *  the engine, add it in both; an unmapped code falls back to its raw name so
 *  nothing is ever hidden.
 *
 *  Wording rule: a signal is evidence, not a verdict. VPN, proxy and timezone
 *  signals in particular are common among real people, so they are labelled as
 *  "weaker" and the UI says a score is a likelihood, never proof of fraud.
 */
export type RiskBand = "low" | "moderate" | "high" | "critical";

/** Same cut-offs as the Traffic Quality Checker, so the two tools agree. */
export const riskBand = (score: number | null | undefined): RiskBand | null =>
  score == null ? null : score >= 75 ? "critical" : score >= 50 ? "high" : score >= 25 ? "moderate" : "low";

export const BAND_STYLE: Record<RiskBand, { label: string; tone: string; hint: string }> = {
  low: { label: "Low", tone: "bg-success/10 text-emerald-700", hint: "Nothing notable. Most visitors land here." },
  moderate: { label: "Moderate", tone: "bg-warning/10 text-amber-700", hint: "Some signals worth a look. Not enough to act on by itself." },
  high: { label: "High", tone: "bg-danger/10 text-red-600", hint: "Several signals point to automation or abuse." },
  critical: { label: "Critical", tone: "bg-danger/15 text-red-700", hint: "Strong, consistent signals of automation or abuse." },
};

interface SignalInfo { label: string; good?: boolean; weak?: boolean }

const SIGNALS: Record<string, SignalInfo> = {
  known_bot: { label: "Known bot user-agent" },
  webdriver_detected: { label: "Browser automation flag (navigator.webdriver)" },
  headless_fingerprint: { label: "Fingerprint looks like a headless browser" },
  automation_signal: { label: "Automation framework detected" },
  datacenter_ip: { label: "Datacenter IP — where bots usually run" },
  proxy_detected: { label: "VPN or proxy", weak: true },
  timezone_country_mismatch: { label: "Browser clock is in a different country from the IP", weak: true },
  no_js_fingerprint: { label: "No browser fingerprint (not a real browser)" },
  abnormal_request_rate: { label: "Unusually fast request rate" },
  known_bad_ja3: { label: "Known-bad TLS fingerprint (JA3)" },
  known_bad_ja4: { label: "Known-bad TLS fingerprint (JA4)" },
  ip_reported_bot: { label: "IP reported as a bot by our intelligence provider" },
  recent_abuse_ip: { label: "Recent abuse reported from this IP" },
  high_fraud_ip: { label: "IP has a very high fraud score" },
  elevated_fraud_ip: { label: "IP has an elevated fraud score", weak: true },
  repeat_offender: { label: "This IP was caught as a bot recently" },
  known_bad_fingerprint_network: { label: "Fingerprint seen across many confirmed-bad IPs" },
  synthetic_events: { label: "Script-generated clicks (isTrusted = false)" },
  human_interaction: { label: "Genuine human interaction observed", good: true },
  verified_crawler: { label: "Verified search crawler — always allowed through", good: true },
  ad_reviewer: { label: "Verified ad-network reviewer — always sees the real page", good: true },
  ip_allowlisted: { label: "On your IP allow list", good: true },
  ip_blocklisted: { label: "On your IP block list" },
};

export interface ExplainedSignal { code: string; label: string; good: boolean; weak: boolean }

export function explainSignals(codes: string[] | undefined): ExplainedSignal[] {
  return (codes ?? []).map((code) => {
    const s = SIGNALS[code];
    return { code, label: s?.label ?? code.replace(/_/g, " "), good: !!s?.good, weak: !!s?.weak };
  });
}
