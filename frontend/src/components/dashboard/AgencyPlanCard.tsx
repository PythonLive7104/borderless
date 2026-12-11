import { Link } from "react-router-dom";
import Button from "../ui/Button";
import type { BillingInterval, Plan, Subscription } from "../../lib/api";

/** The Agency plan, offered under the three tiers. Monthly or yearly only.
 *  One subscription covers up to 10 workspaces the buyer OWNS, each with
 *  Basic-level limits. Only the workspace owner can buy it. */
export default function AgencyPlanCard({ plan, sub, interval, isOwner, onBuy }: {
  plan: Plan; sub: Subscription; interval: BillingInterval; isOwner: boolean;
  onBuy: (interval: BillingInterval) => void;
}) {
  const shown: BillingInterval = interval === "yearly" ? "yearly" : "monthly";
  const price = shown === "yearly" ? plan.price_yearly : plan.price_monthly;
  const available = (plan.available_intervals || []).includes(shown);
  const isCurrent = sub.plan.slug === plan.slug && !sub.covered_by_agency;
  const covered = !!sub.covered_by_agency;

  return (
    <div className={`card mt-6 p-6 ${isCurrent ? "ring-2 ring-brand" : "shadow-soft"}`}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 max-w-xl">
          <div className="flex items-center gap-2">
            <h3 className="text-lg font-bold">{plan.name}</h3>
            <span className="rounded-full bg-brand/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-brand">For agencies</span>
            {isCurrent && <span className="rounded-full bg-fg px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-bg">Current plan</span>}
          </div>
          <p className="mt-2 text-sm text-fg-muted">
            One subscription for up to <b>10 client workspaces</b> you own, each with the limits below. Agency is billed
            monthly or yearly, not weekly.
          </p>
          <ul className="mt-3 grid gap-x-6 gap-y-1 text-sm text-fg-muted sm:grid-cols-2">
            <li>{plan.monthly_ad_clicks.toLocaleString()} ad clicks / month <span className="text-fg-dim">per workspace</span></li>
            <li>{plan.max_websites_monthly} antibot sites <span className="text-fg-dim">per workspace</span></li>
            <li>{plan.max_redirects_monthly} redirects <span className="text-fg-dim">per domain</span></li>
            <li>{plan.retention_days}-day data retention</li>
            <li>Up to {plan.team_members} team members</li>
            <li>Cross-client overview and branded PDF reports</li>
          </ul>
          <p className="mt-3 text-xs text-fg-dim">
            Covers workspaces you <b>own</b>, oldest first, up to 10 in total including this one. A workspace that already
            has its own paid plan keeps it. A client that outgrows these limits should have its own Plus or Pro workspace.
          </p>
        </div>
        <div className="text-right">
          <div className="flex items-end justify-end gap-1">
            <span className="text-3xl font-extrabold">${price.toLocaleString()}</span>
            <span className="pb-1 text-sm text-fg-dim">/{shown === "yearly" ? "year" : "month"}</span>
          </div>
          <div className="text-xs text-fg-dim">{shown === "yearly" ? "about $249 a month" : "about $30 per client workspace"}</div>
          <div className="mt-4">
            {covered ? (
              <div className="rounded-full bg-bg-mute px-4 py-2 text-center text-sm font-semibold text-fg-muted">Covered by your Agency plan</div>
            ) : !isOwner ? (
              <div className="max-w-[14rem] text-xs text-fg-dim">Only the workspace owner can buy Agency.</div>
            ) : !available ? (
              <div className="rounded-full bg-bg-mute px-4 py-2 text-center text-sm font-semibold text-fg-muted" title="Not on sale yet">Available soon</div>
            ) : (
              <Button onClick={() => onBuy(shown)}>{isCurrent ? "Renew" : "Get"} Agency ({shown === "yearly" ? "year" : "month"})</Button>
            )}
          </div>
          {isCurrent && <Link to="/dashboard/clients" className="mt-2 block text-xs font-semibold text-brand hover:underline">See your clients →</Link>}
        </div>
      </div>
    </div>
  );
}
