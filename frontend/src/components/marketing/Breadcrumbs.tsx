import { Link } from "react-router-dom";
import type { Crumb } from "../../lib/schema";

/** Visible trail. The matching BreadcrumbList JSON-LD is emitted by the page
 *  from the same array, so what people see and what crawlers read can't drift. */
export default function Breadcrumbs({ trail }: { trail: Crumb[] }) {
  return (
    <nav aria-label="Breadcrumb" className="text-sm text-fg-dim">
      <ol className="flex flex-wrap items-center gap-1.5">
        {trail.map((c, i) => {
          const last = i === trail.length - 1;
          return (
            <li key={c.path} className="flex items-center gap-1.5">
              {last ? (
                <span aria-current="page" className="text-fg-muted">{c.name}</span>
              ) : (
                <Link to={c.path} className="hover:text-brand hover:underline">{c.name}</Link>
              )}
              {!last && <span aria-hidden>/</span>}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
