import { useEffect, useState } from "react";
import { publicStatsApi } from "../../lib/api";

/** "20+ customers have paid for TryNoBot", from live data rounded down to ten.
 *  Renders nothing while loading, on error, or while the number is under ten:
 *  an absent claim is better than a wrong or embarrassing one. */
export default function PayingBadge({ className = "" }: { className?: string }) {
  const [n, setN] = useState<number | null>(null);
  useEffect(() => {
    const ac = new AbortController();
    publicStatsApi.get(ac.signal).then((d) => setN(d.customers_paid)).catch(() => {});
    return () => ac.abort();
  }, []);
  if (!n) return null;
  return (
    <p className={className}>
      <span className="mr-2 inline-block h-2 w-2 rounded-full bg-emerald-400 align-middle" aria-hidden="true" />
      <b>{n}+</b> customers have paid for TryNoBot
    </p>
  );
}
