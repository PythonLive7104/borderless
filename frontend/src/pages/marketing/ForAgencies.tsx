import { useSeo } from "../../lib/seo";
import FeaturePage from "../../components/marketing/FeaturePage";
import { IShield, IRadar, IGauge, IBolt, IGlobe, ITarget } from "../../components/ui/icons";

// Every claim below maps to something that exists today: workspaces
// (apps/organizations), roles and invitations, CSV report export
// (analytics report view), API keys, webhooks, the cross-client Clients page
// (analytics AgencyOverviewView) and the branded PDF client report
// (analytics client_report.py: name, colour, note; no logo upload).
// The Agency plan (billing/agency.py): $299/mo or $2,990/yr, up to 10 owned
// workspaces, Basic-level limits each. Invoicing each CLIENT separately is NOT
// claimed because it is not built.
export default function ForAgencies() {
  useSeo("For marketing agencies", "Check the quality of your clients' paid traffic. An Agency plan covers up to 10 client workspaces, with a cross-client overview and branded PDF reports. Free to start.");
  return <FeaturePage eyebrow="For agencies"
    title="Protect your clients' ad budgets with explainable traffic scoring"
    sub="Give each client a separate workspace, see which of their visitors look automated and why, and bring evidence to the next review instead of a hunch."
    ctaTitle="Try it on one client's traffic"
    blocks={[
      { icon: IGlobe, title: "A workspace per client", desc: "Keep each client's sites, campaigns and traffic data separate, and switch between them from one login." },
      { icon: IShield, title: "Team roles", desc: "Invite colleagues or client contacts to a workspace with a role that fits what they need to see and change." },
      { icon: IRadar, title: "Evidence, not guesses", desc: "Every visitor gets a score and the signals behind it, so you can tell confirmed bots from uncertain traffic when you talk to a client." },
      { icon: IGauge, title: "All your clients at a glance", desc: "One page lists every client workspace with traffic quality, week-on-week change and access status, worst first, so you know who needs a call before they ask." },
      { icon: ITarget, title: "Client reports under your name", desc: "Download a PDF for any client with your agency name, colour and a note of your own. Flagged sources, campaigns and what to do next. CSV export is there too." },
      { icon: IBolt, title: "API and webhooks", desc: "Pull data into your reporting stack or trigger your own alerts when traffic looks wrong." },
    ]}
    bullets={["Agency plan: up to 10 client workspaces, one subscription","Separate data per client workspace","Role-based team access","Per-visitor score with signals","Monitoring-first rules before any blocking","Branded PDF client reports",
"Cross-client overview",
"CSV report export","REST API","Webhooks","Free trial, no card needed"]}
  />;
}
