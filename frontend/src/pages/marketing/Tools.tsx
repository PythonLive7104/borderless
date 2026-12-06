import { Link } from "react-router-dom";
import { useSeo } from "../../lib/seo";

export const TOOLS = [
  { slug: "ad-budget-leakage-calculator", name: "Ad budget leakage calculator", blurb: "Turn your spend, CPC and suspicious-click estimate into a monthly and yearly exposure figure, with every assumption shown." },
  { slug: "click-fraud-risk-checker", name: "Click fraud risk checker", blurb: "Answer seven questions about your paid traffic and get a risk band, the reasons behind it, and what to check next." },
  { slug: "traffic-quality-checker", name: "Traffic quality checker", blurb: "Upload a CSV of visits or clicks and see which rows look automated or low quality, with the reasons. Runs in your browser; nothing is uploaded." },
  { slug: "bot-check", name: "Website bot exposure scanner", blurb: "Scan any public site for the signals that make it easy or hard for automated traffic to reach it.", path: "/bot-check" },
];

export default function Tools() {
  useSeo("Free ad traffic tools", "Free tools for advertisers: an ad budget leakage calculator, a click fraud risk checker, a CSV traffic quality checker and a website bot exposure scanner. No signup needed.");
  return (
    <div className="container-page py-14">
      <div className="mx-auto max-w-2xl text-center">
        <h1 className="text-4xl font-extrabold tracking-tight sm:text-5xl">Free tools for advertisers</h1>
        <p className="mt-4 text-fg-muted">Estimate how much of your ad budget might be exposed to invalid traffic, and where to look first. No signup needed. Results are estimates, not proof of fraud.</p>
      </div>
      <div className="mx-auto mt-10 grid max-w-4xl gap-4 sm:grid-cols-2">
        {TOOLS.map((t) => (
          <Link key={t.slug} to={t.path || `/tools/${t.slug}`} className="card shadow-soft block p-6 transition hover:border-brand/50">
            <h2 className="text-lg font-bold">{t.name}</h2>
            <p className="mt-2 text-sm text-fg-muted">{t.blurb}</p>
            <span className="mt-4 inline-block text-sm font-semibold text-brand">Open tool →</span>
          </Link>
        ))}
      </div>
    </div>
  );
}
