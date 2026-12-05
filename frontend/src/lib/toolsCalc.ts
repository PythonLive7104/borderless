// Pure maths behind the free tools. No React, no I/O, so it can be checked in
// isolation. Everything here produces an ESTIMATE from numbers the visitor
// typed in; none of it is verified loss, verified fraud or verified savings.

export interface LeakageInput {
  /** Monthly ad spend (any currency). */
  spend: number;
  /** Average cost per click. */
  cpc: number;
  /** Total paid clicks per month. */
  clicks: number;
  /** The visitor's own estimate of the suspicious share of clicks, 0-100. */
  suspiciousPct: number;
}

export interface LeakageResult {
  suspiciousClicks: number;
  /** Clicks x CPC. Used instead of spend so the three inputs can't disagree silently. */
  exposureMonthly: number;
  exposureYearly: number;
  /** Share of total spend that exposure represents, 0-100. */
  shareOfSpend: number;
  /** Spend implied by clicks x CPC, and how far it is from the spend typed in. */
  impliedSpend: number;
  spendMismatchPct: number;
  /** Illustrative: exposure that a filter would touch if it acted on X% of suspicious clicks. */
  scenarios: { label: string; actionRate: number; monthly: number }[];
}

export function validateLeakage(i: LeakageInput): string | null {
  const nums = [i.spend, i.cpc, i.clicks, i.suspiciousPct];
  if (nums.some((n) => !Number.isFinite(n))) return "Enter a number in every field.";
  if (i.spend < 0 || i.cpc < 0 || i.clicks < 0) return "Values can't be negative.";
  if (i.suspiciousPct < 0 || i.suspiciousPct > 100) return "Suspicious share must be between 0 and 100.";
  if (i.clicks === 0 || i.cpc === 0) return "Clicks and cost per click must be above zero.";
  return null;
}

export function calcLeakage(i: LeakageInput): LeakageResult {
  const suspiciousClicks = i.clicks * (i.suspiciousPct / 100);
  const exposureMonthly = suspiciousClicks * i.cpc;
  const impliedSpend = i.clicks * i.cpc;
  const spendMismatchPct = i.spend > 0 ? Math.abs(impliedSpend - i.spend) / i.spend * 100 : 0;
  const base = i.spend > 0 ? i.spend : impliedSpend;
  return {
    suspiciousClicks,
    exposureMonthly,
    exposureYearly: exposureMonthly * 12,
    shareOfSpend: base > 0 ? (exposureMonthly / base) * 100 : 0,
    impliedSpend,
    spendMismatchPct,
    scenarios: [0.25, 0.5, 0.75].map((r) => ({
      label: `${r * 100}% of suspicious clicks filtered out`,
      actionRate: r,
      monthly: exposureMonthly * r,
    })),
  };
}

// ---- Click fraud risk checker -------------------------------------------

export interface RiskInput {
  /** Share of paid clicks that never produce a session / pageview, 0-100. */
  clickToSessionLossPct: number;
  /** Share of sessions under ~2 seconds, 0-100. */
  bounceUnder2sPct: number;
  /** Conversion rate of the paid traffic vs the site's other traffic, as a ratio (0.5 = half as good). */
  convRatio: number;
  /** Do a few IPs / ranges account for a visibly large share of clicks? */
  repeatIps: "no" | "some" | "yes" | "unknown";
  /** Are clicks coming from countries you don't target or serve? */
  offTargetGeo: "no" | "some" | "yes" | "unknown";
  /** Sudden unexplained spikes in clicks without matching conversions? */
  spikes: "no" | "once" | "often" | "unknown";
  /** Are Display / Search Partner / Audience Network placements enabled? */
  partnerNetworks: "no" | "yes" | "unknown";
}

export type RiskBand = "Low" | "Moderate" | "High";

export interface RiskResult {
  score: number; // 0-100
  band: RiskBand;
  /** Every point added, with the reason, so the result can be inspected. */
  reasons: { points: number; text: string }[];
  /** Signals the visitor didn't know — they lower confidence, not the score. */
  unknowns: string[];
  confidence: "Low" | "Medium" | "High";
  recommendations: string[];
}

export function calcRisk(i: RiskInput): RiskResult {
  const reasons: { points: number; text: string }[] = [];
  const unknowns: string[] = [];
  const add = (points: number, text: string) => { if (points > 0) reasons.push({ points, text }); };

  const lossPts = i.clickToSessionLossPct >= 30 ? 20 : i.clickToSessionLossPct >= 15 ? 12 : i.clickToSessionLossPct >= 8 ? 5 : 0;
  add(lossPts, `${i.clickToSessionLossPct}% of paid clicks never register as a session. Some loss is normal (slow pages, ad-blockers), but a large gap is worth investigating.`);

  const bouncePts = i.bounceUnder2sPct >= 50 ? 20 : i.bounceUnder2sPct >= 35 ? 12 : i.bounceUnder2sPct >= 25 ? 5 : 0;
  add(bouncePts, `${i.bounceUnder2sPct}% of sessions end in under 2 seconds. Automated visits and accidental clicks both look like this.`);

  const convPts = i.convRatio <= 0.25 ? 15 : i.convRatio <= 0.5 ? 9 : i.convRatio <= 0.75 ? 4 : 0;
  add(convPts, `Paid traffic converts at ${Math.round(i.convRatio * 100)}% of the rate of your other traffic. Weak ad targeting can cause this too.`);

  const tri = (v: string, label: string, yes: number, some: number, text: string) => {
    if (v === "unknown") unknowns.push(label);
    else add(v === "yes" || v === "often" ? yes : v === "some" || v === "once" ? some : 0, text);
  };
  tri(i.repeatIps, "repeat IPs", 15, 7, "A few IPs or ranges account for many clicks.");
  tri(i.offTargetGeo, "off-target countries", 15, 7, "Clicks arrive from countries you don't target or serve.");
  tri(i.spikes, "click spikes", 10, 5, "Click spikes without matching conversions.");
  if (i.partnerNetworks === "unknown") unknowns.push("partner/display network exposure");
  else if (i.partnerNetworks === "yes") add(5, "Display or partner-network placements are enabled; these generally carry lower-quality traffic than search alone.");

  const score = Math.min(100, reasons.reduce((s, r) => s + r.points, 0));
  const band: RiskBand = score >= 55 ? "High" : score >= 25 ? "Moderate" : "Low";
  const confidence = unknowns.length >= 3 ? "Low" : unknowns.length >= 1 ? "Medium" : "High";

  const recommendations: string[] = [];
  if (i.offTargetGeo !== "no") recommendations.push("Check the location report in your ad platform and exclude countries you don't serve.");
  if (i.repeatIps !== "no") recommendations.push("Export click or session logs with IPs and look for repeated addresses or ranges. Repetition alone isn't proof of fraud: offices and mobile carriers share IPs.");
  if (i.partnerNetworks !== "no") recommendations.push("Review placement reports and consider turning off partner networks for a test period.");
  if (i.clickToSessionLossPct >= 15) recommendations.push("Compare ad-platform clicks with sessions on your site. Fix page speed and tracking before blaming bots.");
  if (i.bounceUnder2sPct >= 35) recommendations.push("Segment sub-2-second sessions by source, device and country to see whether they cluster.");
  recommendations.push("To separate suspicious from confirmed, you need visit-level data (IP, fingerprint, behaviour). A self-reported checklist can't provide it.");

  return { score, band, reasons, unknowns, confidence, recommendations };
}
