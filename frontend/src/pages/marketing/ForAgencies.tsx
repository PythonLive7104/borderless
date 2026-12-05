import { useSeo } from "../../lib/seo";
import FeaturePage from "../../components/marketing/FeaturePage";
import { IShield, IRadar, IGauge, IBolt, IGlobe, ITarget } from "../../components/ui/icons";

// Every claim below maps to something that exists today: workspaces
// (apps/organizations), roles and invitations, CSV report export
// (analytics report view), API keys, webhooks. White-label reports and
// per-client billing are NOT claimed because they are not built.
export default function ForAgencies() {
  useSeo("For marketing agencies", "Check the quality of your clients' paid traffic. Separate workspaces per client, team roles, CSV reports, API and webhooks. Free to start.");
  return <FeaturePage eyebrow="For agencies"
    title="Protect your clients' ad budgets with explainable traffic scoring"
    sub="Give each client a separate workspace, see which of their visitors look automated and why, and bring evidence to the next review instead of a hunch."
    ctaTitle="Try it on one client's traffic"
    blocks={[
      { icon: IGlobe, title: "A workspace per client", desc: "Keep each client's sites, campaigns and traffic data separate, and switch between them from one login." },
      { icon: IShield, title: "Team roles", desc: "Invite colleagues or client contacts to a workspace with a role that fits what they need to see and change." },
      { icon: IRadar, title: "Evidence, not guesses", desc: "Every visitor gets a score and the signals behind it, so you can tell confirmed bots from uncertain traffic when you talk to a client." },
      { icon: IGauge, title: "Campaign traffic quality", desc: "Compare traffic by campaign, source, country and risk level to see where the suspicious visits cluster." },
      { icon: ITarget, title: "Reports you can send", desc: "Export report data as CSV by campaign, source or country for your own client decks." },
      { icon: IBolt, title: "API and webhooks", desc: "Pull data into your reporting stack or trigger your own alerts when traffic looks wrong." },
    ]}
    bullets={["Separate data per client workspace","Role-based team access","Per-visitor score with signals","Monitoring-first rules before any blocking","CSV report export","REST API","Webhooks","Free trial, no card needed"]}
  />;
}
