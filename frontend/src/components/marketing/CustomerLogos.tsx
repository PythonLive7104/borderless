import { Section } from "../ui/Section";
import { CUSTOMER_LOGOS } from "../../data/customerLogos";

/** A "trusted by" logo strip. Renders nothing until logos with permission are
 *  added to data/customerLogos.ts. */
export default function CustomerLogos() {
  if (!CUSTOMER_LOGOS.length) return null;
  return (
    <Section className="!py-10">
      <p className="text-center text-xs font-semibold uppercase tracking-wider text-fg-dim">Used by teams at</p>
      <ul className="mt-6 flex flex-wrap items-center justify-center gap-x-10 gap-y-6">
        {CUSTOMER_LOGOS.map((l) => {
          const img = <img src={l.file} alt={l.name} loading="lazy" className="h-8 w-auto opacity-70 grayscale transition hover:opacity-100 hover:grayscale-0" />;
          return <li key={l.name}>{l.url ? <a href={l.url} rel="noopener noreferrer" target="_blank">{img}</a> : img}</li>;
        })}
      </ul>
    </Section>
  );
}
