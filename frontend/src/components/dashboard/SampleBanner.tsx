/** Always shown while the sample-data preview is on. Deliberately loud: demo
 *  numbers on a fraud dashboard must never be mistaken for a customer's own. */
export function SampleBanner({ onExit }: { onExit: () => void }) {
  return (
    <div role="status" className="mt-4 flex flex-wrap items-center gap-3 rounded-xl border-2 border-dashed border-amber-400 bg-amber-500/10 px-4 py-3">
      <span className="rounded-full bg-amber-400 px-2.5 py-0.5 text-[11px] font-extrabold uppercase tracking-wide text-amber-950">Sample data</span>
      <p className="min-w-0 flex-1 text-sm text-fg">
        You're previewing <b>made-up numbers</b> to show what this page looks like. None of it is your traffic, and
        it isn't saved anywhere. It disappears as soon as your site records its first real visit.
      </p>
      <button type="button" onClick={onExit}
        className="rounded-lg border border-amber-500/50 bg-bg px-3 py-1.5 text-xs font-bold text-amber-800 hover:bg-amber-500/10">
        Exit sample view
      </button>
    </div>
  );
}

/** Offered on an empty dashboard, next to the "waiting for your first visitor" state. */
export function SamplePrompt({ onStart }: { onStart: () => void }) {
  return (
    <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-bg-soft px-4 py-3">
      <p className="text-sm text-fg-muted">
        Nothing to show yet. Want to see what this page looks like with traffic? Preview it with clearly labelled sample data.
      </p>
      <button type="button" onClick={onStart}
        className="rounded-lg bg-brand px-3.5 py-1.5 text-sm font-semibold text-white hover:opacity-90">
        Preview with sample data
      </button>
    </div>
  );
}
