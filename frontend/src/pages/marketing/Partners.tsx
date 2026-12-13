import { useEffect, useState } from "react";
import { useSeo } from "../../lib/seo";
import Button from "../../components/ui/Button";
import Badge from "../../components/ui/Badge";
import { Section, SectionHead } from "../../components/ui/Section";
import { ICheck, IArrow } from "../../components/ui/icons";
import { useCta } from "../../lib/useCta";
import { partnerApi, type PartnerTerms } from "../../lib/api";

// The programme's numbers come from the server (settings.PARTNER_*), so this
// page can never quote a rate the backend does not actually pay. Until they
// load we show the structure without numbers rather than guessing them.
const RULES = [
  "Commission is paid on money customers actually pay. It is not paid on wallet credit, free trials or comped accounts.",
  "Commissions are held for a short period, which covers the refund window. A refunded or fraudulent payment's commission is cancelled.",
  "No self-referral: you earn nothing on customers who share a workspace with you.",
  "Describe TryNoBot honestly. Don't invent reviews, results or savings, and don't claim it blocks traffic it doesn't. Flagged traffic is suspicious, not proven fraud.",
  "No spam, no fake or misleading ads, and no bidding on TryNoBot's brand name in paid search.",
  "We review every application and can end a partnership that breaks these rules.",
];

export default function Partners() {
  useSeo("Partner programme", "Earn recurring commission introducing TryNoBot to advertisers. For agencies, consultants and creators. Applications are reviewed by hand.");
  const cta = useCta();
  const [t, setT] = useState<PartnerTerms | null>(null);
  useEffect(() => { partnerApi.terms().then(setT).catch(() => setT(null)); }, []);
  const applyHref = cta.authed ? "/dashboard/partner" : cta.signupHref;

  const steps = [
    ["Apply", "Tell us who you are and how you'd introduce TryNoBot. We review every application by hand."],
    ["Share your link", "Once approved you get a personal link and a dashboard showing signups, paying customers and every commission."],
    ["Get paid", t ? `You earn ${t.percent}% of what your customers pay${t.months ? `, for ${t.months} months after they sign up` : ""}. Payouts are sent manually in cryptocurrency (${t.payout_methods.map((m) => m.label).join(", ")}) once you reach $${t.min_payout_usd}.` : "Commissions are tracked per payment and paid out manually once you reach the minimum."],
  ];

  return (
    <>
      <section className="hero-band relative overflow-hidden">
        <div className="binary-grid absolute inset-0 opacity-70" />
        <div className="container-page relative py-16 text-center">
          <Badge tone="light">Partner programme</Badge>
          <h1 className="mx-auto mt-5 max-w-3xl text-4xl font-extrabold tracking-tight text-white sm:text-5xl">
            Earn recurring commission introducing TryNoBot to advertisers
          </h1>
          <p className="mx-auto mt-4 max-w-2xl text-slate-300">
            For agencies, consultants and creators who already advise people running paid ads. Honest demos, a transparent dashboard, no tricks.
          </p>
          <div className="mt-8 flex justify-center gap-3">
            <Button to={applyHref} size="lg">Apply to become a partner <IArrow width={18} /></Button>
          </div>
        </div>
      </section>

      <Section>
        <SectionHead eyebrow="How it works" title="Three steps" />
        <div className="mt-10 grid gap-5 sm:grid-cols-3">
          {steps.map(([title, desc], i) => (
            <div key={title} className="card shadow-soft p-6">
              <div className="grid h-9 w-9 place-items-center rounded-full bg-brand/10 font-bold text-brand">{i + 1}</div>
              <h3 className="mt-4 text-lg font-bold">{title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-muted">{desc}</p>
            </div>
          ))}
        </div>
      </Section>

      {t && (
        <Section className="bg-bg-soft rounded-none">
          <SectionHead eyebrow="The terms" title="What you earn, in plain numbers" />
          <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[
              [`${t.percent}%`, "of every payment your customers make"],
              [t.months ? `${t.months} months` : "No limit", "of earning after each customer signs up"],
              [`${t.hold_days} days`, "hold on each commission before it's payable"],
              [`$${t.min_payout_usd}`, "minimum before a payout is sent"],
            ].map(([big, small]) => (
              <div key={small} className="card shadow-soft p-5 text-center">
                <div className="text-3xl font-extrabold text-brand">{big}</div>
                <div className="mt-1 text-sm text-fg-muted">{small}</div>
              </div>
            ))}
          </div>
          <p className="mt-4 text-center text-xs text-fg-dim">
            Individual rates can differ for specific partners. Commission is calculated on the amount a customer actually pays, not on wallet credit.
          </p>
        </Section>
      )}

      <Section>
        <SectionHead eyebrow="The rules" title="Keeping it honest" />
        <div className="mx-auto mt-10 grid max-w-3xl gap-3">
          {RULES.map((r) => (
            <div key={r} className="flex items-start gap-3 rounded-xl border border-line bg-white p-4 shadow-soft">
              <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-brand/10 text-brand"><ICheck width={13} /></span>
              <span className="text-sm text-fg">{r}</span>
            </div>
          ))}
        </div>
        <p className="mt-8 text-center text-sm text-fg-muted">
          Want to refer a friend without applying? Every account already has a referral link that earns wallet credit.
        </p>
      </Section>
    </>
  );
}
