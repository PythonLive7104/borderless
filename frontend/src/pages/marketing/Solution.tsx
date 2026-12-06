import { Link, useParams } from "react-router-dom";
import { useSeo } from "../../lib/seo";
import { useCta } from "../../lib/useCta";
import Button from "../../components/ui/Button";
import Badge from "../../components/ui/Badge";
import { Section, SectionHead } from "../../components/ui/Section";
import { ICheck, IArrow } from "../../components/ui/icons";
import JsonLd from "../../components/marketing/JsonLd";
import Breadcrumbs from "../../components/marketing/Breadcrumbs";
import { breadcrumbs, faqPage, graph } from "../../lib/schema";
import { solutionBySlug } from "../../data/solutions";

/** One template for every /for-… audience page. Content lives in
 *  data/solutions.ts; the "What it does not do" section is mandatory there. */
export default function Solution({ slug: fixed }: { slug?: string }) {
  const params = useParams();
  const s = solutionBySlug(fixed ?? params.slug ?? "");
  const cta = useCta();
  useSeo(s ? s.title : "Page not found", s ? s.description : "That page does not exist.");

  if (!s) {
    return (
      <Section>
        <div className="mx-auto max-w-lg text-center">
          <h1 className="text-3xl font-extrabold tracking-tight">Page not found</h1>
          <Button to="/" className="mt-6">Back to home</Button>
        </div>
      </Section>
    );
  }

  const trail = [
    { name: "Home", path: "/" },
    { name: s.name, path: `/${s.slug}` },
  ];

  return (
    <>
      <JsonLd data={graph(breadcrumbs(trail), faqPage(s.faqs))} />
      <section className="hero-band relative overflow-hidden">
        <div className="binary-grid absolute inset-0 opacity-70" />
        <div className="container-page relative py-16 text-center">
          <div className="mb-6 flex justify-center [&_*]:!text-slate-300"><Breadcrumbs trail={trail} /></div>
          <Badge tone="light">{s.eyebrow}</Badge>
          <h1 className="mx-auto mt-5 max-w-3xl text-4xl font-extrabold tracking-tight text-white sm:text-5xl">{s.h1}</h1>
          <p className="mx-auto mt-4 max-w-2xl text-slate-300">{s.sub}</p>
          <div className="mt-8 flex justify-center gap-3">
            <Button to={cta.signupHref} size="lg">{cta.label("Start Free")} <IArrow width={18} /></Button>
            <Button to="/pricing" variant="light" size="lg">View pricing</Button>
          </div>
        </div>
      </section>

      <Section>
        <SectionHead eyebrow="The problem" title="Where the money leaks" />
        <div className="mt-10 grid gap-5 sm:grid-cols-3">
          {s.problems.map((p) => (
            <div key={p.title} className="card shadow-soft p-6">
              <h3 className="text-lg font-bold">{p.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-muted">{p.desc}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section className="bg-bg-soft rounded-none">
        <SectionHead eyebrow="What it does" title="What you get today" />
        <div className="mt-10 grid gap-4 sm:grid-cols-2">
          {s.helps.map((h) => (
            <div key={h.title} className="flex items-start gap-3 rounded-xl border border-line bg-white p-5 shadow-soft">
              <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-brand/10 text-brand"><ICheck width={13} /></span>
              <div>
                <h3 className="font-bold text-fg">{h.title}</h3>
                <p className="mt-1 text-sm leading-relaxed text-fg-muted">{h.desc}</p>
              </div>
            </div>
          ))}
        </div>
      </Section>

      <Section>
        <SectionHead eyebrow="Honest limits" title="What it does not do" />
        <ul className="mx-auto mt-8 max-w-3xl space-y-3">
          {s.limits.map((l) => (
            <li key={l} className="flex gap-3 text-[16px] leading-relaxed text-fg-muted">
              <span className="mt-[0.6em] h-1.5 w-1.5 shrink-0 rounded-full bg-fg-dim" />
              <span>{l}</span>
            </li>
          ))}
        </ul>
      </Section>

      <Section className="bg-bg-soft rounded-none">
        <SectionHead eyebrow="Getting started" title="How to set it up" />
        <ol className="mx-auto mt-8 max-w-3xl space-y-3">
          {s.steps.map((t, n) => (
            <li key={t} className="flex gap-3 text-[16px] leading-relaxed text-fg-muted">
              <span className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full bg-brand/10 text-xs font-bold text-brand">{n + 1}</span>
              <span>{t}</span>
            </li>
          ))}
        </ol>
      </Section>

      <Section>
        <SectionHead eyebrow="FAQ" title="Common questions" />
        <div className="mx-auto mt-8 max-w-3xl divide-y divide-line rounded-2xl border border-line bg-white shadow-soft">
          {s.faqs.map((f) => (
            <div key={f.q} className="p-6">
              <h3 className="font-bold text-fg">{f.q}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-muted">{f.a}</p>
            </div>
          ))}
        </div>
        <div className="mx-auto mt-8 max-w-3xl rounded-2xl border border-line bg-bg-soft p-6">
          <h2 className="text-sm font-bold uppercase tracking-wider text-fg-dim">Read next</h2>
          <ul className="mt-3 space-y-2">
            {s.related.map((r) => (
              <li key={r.to}>
                <Link to={r.to} className="inline-flex items-center gap-1.5 font-semibold text-brand hover:underline">
                  {r.label} <IArrow width={14} />
                </Link>
              </li>
            ))}
          </ul>
        </div>
      </Section>

      <Section>
        <div className="hero-band relative overflow-hidden rounded-3xl px-8 py-14 text-center">
          <div className="binary-grid absolute inset-0 opacity-60" />
          <div className="relative">
            <h2 className="mx-auto max-w-2xl text-3xl font-extrabold tracking-tight text-white sm:text-4xl">Try it on your own traffic</h2>
            <p className="mx-auto mt-3 max-w-xl text-slate-300">7-day trial, no card needed.</p>
            <div className="mt-8 flex justify-center gap-3">
              <Button to={cta.signupHref} size="lg">{cta.label("Get started free")} <IArrow width={18} /></Button>
            </div>
          </div>
        </div>
      </Section>
    </>
  );
}
