import { useEffect, useState } from "react";
import PageNote from "../../components/dashboard/PageNote";
import { Link, useParams } from "react-router-dom";
import { websiteApi, type Website } from "../../lib/api";
import Button from "../../components/ui/Button";
import StatusBadge from "../../components/ui/StatusBadge";

// Turn the absence of a warning into an actual answer: clean / flagged / not
// yet checked, rather than leaving silence to be read as "fine".
function SafeBrowsing({ site, onChecked }: { site: Website; onChecked: () => void }) {
  const [checking, setChecking] = useState(false);
  const [note, setNote] = useState("");

  async function check() {
    setChecking(true); setNote("");
    try {
      const r = await websiteApi.checkSafeBrowsing(site.id);
      setNote(r.message);
      onChecked();
    } catch {
      setNote("Couldn't run the check just now — try again shortly.");
    } finally { setChecking(false); }
  }

  const when = site.safe_browsing_checked_at
    ? new Date(site.safe_browsing_checked_at).toLocaleString()
    : null;

  const checkBtn = (
    <button type="button" onClick={check} disabled={checking}
      className="mt-1 block text-xs font-semibold text-brand hover:underline disabled:opacity-60">
      {checking ? "Checking…" : "Check now"}
    </button>
  );

  if (site.safe_browsing_flagged) {
    const threats = (site.safe_browsing_threats || [])
      .map((t) => t.replace(/_/g, " ").toLowerCase()).join(", ");
    return (
      <span className="inline-block max-w-[16rem]">
        <span className="font-semibold text-red-600">⚠ Flagged by Google</span>
        {threats && <span className="block text-xs text-fg-muted">{threats}</span>}
        <a href="https://search.google.com/search-console" target="_blank" rel="noopener noreferrer"
          className="mt-0.5 block text-xs text-brand underline">Request a review →</a>
        {checkBtn}
        {note && <span className="block text-xs text-fg-muted">{note}</span>}
      </span>
    );
  }
  if (!when) {
    return (
      <span className="inline-block">
        <span className="text-fg-muted">Not checked yet</span>
        {checkBtn}
        {note && <span className="block text-xs text-fg-muted">{note}</span>}
      </span>
    );
  }
  return (
    <span className="inline-block">
      <span className="font-semibold text-emerald-700">✓ Clean</span>
      <span className="block text-xs text-fg-muted">checked {when}</span>
      {checkBtn}
      {note && <span className="block text-xs text-fg-muted">{note}</span>}
    </span>
  );
}

export default function WebsiteDetail() {
  const { id } = useParams();
  const [site, setSite] = useState<Website | null>(null);
  const [copied, setCopied] = useState(false);
  const [verifyMsg, setVerifyMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [savingStrict, setSavingStrict] = useState(false);
  const [savingMode, setSavingMode] = useState(false);

  async function load() { setSite(await websiteApi.get(Number(id))); }
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [id]);

  function copy() {
    if (!site) return;
    navigator.clipboard?.writeText(site.snippet);
    setCopied(true); setTimeout(() => setCopied(false), 1800);
  }

  // The snippet itself changes with this setting (strict drops `async`, adds
  // data-strict), so reload from the server rather than patching it locally —
  // the server is what decides what the snippet says.
  async function toggleStrict() {
    if (!site || savingStrict) return;
    setSavingStrict(true);
    try {
      await websiteApi.update(site.id, { strict_mode: !site.strict_mode });
      await load();
    } finally { setSavingStrict(false); }
  }

  async function setMode(mode: "protect" | "monitor") {
    if (!site || savingMode || site.protection_mode === mode) return;
    setSavingMode(true);
    try {
      await websiteApi.update(site.id, { protection_mode: mode });
      await load();
    } finally { setSavingMode(false); }
  }

  async function verify() {
    setVerifying(true); setVerifyMsg(null);
    try {
      const r = await websiteApi.verify(Number(id));
      // "found" (snippet on the page, just no visit yet) is good news too, not
      // just a live event — so it shows green rather than a warning amber.
      const ok = r.installed || r.snippet_state === "found";
      setVerifyMsg({ ok, text: r.message });
      load();
    } finally { setVerifying(false); }
  }

  if (!site) return <div className="grid place-items-center py-20"><div className="h-8 w-8 animate-spin rounded-full border-2 border-line border-t-brand" /></div>;

  return (
    <div>
      <PageNote id="website-detail">Copy the snippet below and paste it into your website (just before the <code className="rounded bg-white px-1">&lt;/head&gt;</code> tag), then click <b>Verify installation</b>. Not sure how? Send this page to whoever manages your site.</PageNote>
      <Link to="/dashboard/websites" className="text-sm text-fg-muted hover:text-brand">← Websites</Link>
      <div className="mt-3 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight">{site.name}</h1>
          <p className="text-sm text-fg-muted">{site.domain}</p>
        </div>
        <StatusBadge status={site.live_state} />
      </div>

      <div className="mt-6 grid gap-5 lg:grid-cols-3">
        {/* install */}
        <div className="card shadow-soft p-6 lg:col-span-2">
          <h2 className="text-lg font-bold">Install tracking</h2>
          <p className="mt-1 text-sm text-fg-muted">Paste this snippet before the closing <code>&lt;/head&gt;</code> tag on every page.</p>
          <div className="mt-4 overflow-hidden rounded-xl border border-navy-800 bg-navy-900">
            <div className="flex items-center justify-between border-b border-white/10 px-4 py-2.5">
              <span className="text-xs text-slate-400">tracking snippet</span>
              <button onClick={copy} className="rounded-md bg-white/10 px-2.5 py-1 text-xs font-semibold text-white hover:bg-white/20">
                {copied ? "Copied ✓" : "Copy"}
              </button>
            </div>
            <pre className="overflow-x-auto p-4 text-[13px] leading-relaxed text-slate-200"><code>{site.snippet}</code></pre>
          </div>

          {/* Monitor-only: lets a customer check for false positives before any
              visitor is actually blocked or redirected. */}
          <div className="mt-4 rounded-xl border border-line bg-bg-soft p-4">
            <div className="text-sm font-semibold">Protection mode</div>
            <div className="mt-2 inline-flex rounded-lg border border-line bg-white p-0.5 text-sm" role="group" aria-label="Protection mode">
              {(["monitor", "protect"] as const).map((m) => (
                <button key={m} type="button" disabled={savingMode} onClick={() => setMode(m)}
                  aria-pressed={site.protection_mode === m}
                  className={`rounded-md px-3 py-1.5 font-semibold ${site.protection_mode === m ? "bg-brand text-white" : "text-fg-muted hover:text-fg"}`}>
                  {m === "monitor" ? "Monitor only" : "Protect"}
                </button>
              ))}
              {savingMode && <span className="ml-2 self-center pr-2 text-xs text-fg-muted">saving…</span>}
            </div>
            <p className="mt-2 text-xs text-fg-muted">
              {site.protection_mode === "monitor"
                ? <>Every visitor is let through. We still score them and record what your rules <em>would</em> have blocked or redirected, so you can check for false positives first.{" "}
                    <strong>{site.would_block_7d.toLocaleString()}</strong> visitor{site.would_block_7d === 1 ? "" : "s"} would have been blocked or redirected in the last 7 days
                    (<Link to="/dashboard/click-log" className="font-semibold underline">review them</Link>). Switch to Protect when you are happy.</>
                : <>Your block and redirect rules are enforced. Switch to Monitor only to test rule changes without turning anyone away.</>}
            </p>
          </div>

          {/* Strict mode. Matters most for a plain HTML page on a host that
              can't run the server-side Shield: this is the only thing standing
              between a blocked visitor and the content. */}
          <label className="mt-4 flex cursor-pointer items-start gap-3 rounded-xl border border-line bg-bg-soft p-4">
            <input type="checkbox" checked={site.strict_mode} onChange={toggleStrict}
              disabled={savingStrict} className="mt-0.5 h-4 w-4 accent-brand" />
            <span className="min-w-0">
              <span className="block text-sm font-semibold">
                Show a loader until the visitor is checked
                {savingStrict && <span className="ml-2 text-xs font-normal text-fg-muted">saving…</span>}
              </span>
              <span className="mt-1 block text-xs text-fg-muted">
                Without this, a blocked visitor sees your content for a moment before the check finishes.
                With it they see a brief loading spinner instead, and the page appears only once the check
                clears — always within 1.8 seconds, so a slow check can never leave a real visitor waiting.
                {" "}Especially worth keeping on if you can't install the{" "}
                <Link to="/dashboard/shield" className="font-semibold underline">Shield</Link>{" "}
                on your server. Note it runs in the browser, so it can't stop a scraper that ignores JavaScript.
              </span>
            </span>
          </label>

          {/* Turning this on REWRITES the snippet — it drops `async`, because an
              async script cannot hide the page before the browser paints it.
              Nothing used to say so, so customers toggled strict mode, kept the
              old async tag on their site, and got the worst of both: the loader
              appeared, but only after the content had already flashed. That is
              the exact complaint this notice exists to prevent. */}
          {site.strict_mode && (
            <div className="mt-3 rounded-xl border border-amber-400/40 bg-amber-400/10 p-4 text-xs leading-relaxed text-fg">
              <b>Re-copy your snippet after turning this on.</b> The tag above changed —
              strict mode removes <code className="rounded bg-bg-mute px-1 py-0.5">async</code>,
              because an async script can't hide the page before the browser draws it.
              If the old tag is still on your site, visitors will see your content flash
              <i> before</i> the loader appears.
              <br />
              Paste it as the <b>first thing inside <code className="rounded bg-bg-mute px-1 py-0.5">&lt;head&gt;</code></b>,
              above every stylesheet and script. Loading it through Google Tag Manager or a
              plugin that defers scripts will always flash, whatever this setting says —
              those inject it after the page has drawn.
            </div>
          )}

          <div className="mt-4 flex items-center gap-3">
            <Button onClick={verify}>{verifying ? "Checking…" : "Verify installation"}</Button>
            {verifyMsg && (
              <span className={`text-sm ${verifyMsg.ok ? "text-emerald-700" : "text-amber-700"}`}>{verifyMsg.text}</span>
            )}
          </div>
        </div>

        {/* details */}
        <div className="card shadow-soft p-6">
          <h2 className="text-sm font-bold uppercase tracking-wide text-fg-dim">Details</h2>
          <dl className="mt-3 space-y-3 text-sm">
            <div className="flex justify-between"><dt className="text-fg-muted">Tracking ID</dt><dd><code className="rounded bg-bg-mute px-1.5 py-0.5">{site.tracking_id}</code></dd></div>
            <div className="flex justify-between"><dt className="text-fg-muted">Status</dt><dd><StatusBadge status={site.live_state} /></dd></div>
            <div className="flex justify-between"><dt className="text-fg-muted">Last event</dt><dd>{site.last_event_at ? new Date(site.last_event_at).toLocaleString() : "—"}</dd></div>
            <div className="flex justify-between"><dt className="text-fg-muted">Created</dt><dd>{new Date(site.created_at).toLocaleDateString()}</dd></div>
            <div className="flex items-start justify-between gap-3">
              <dt className="text-fg-muted">Google Safe Browsing</dt>
              <dd className="text-right"><SafeBrowsing site={site} onChecked={load} /></dd>
            </div>
          </dl>
        </div>
      </div>

      {/* Step 2: nudge new sites to set up protection so bad traffic doesn't just flood in. */}
      <div className="card shadow-soft mt-5 flex flex-wrap items-center justify-between gap-3 border-brand/30 bg-brand/5 p-5">
        <div>
          <h2 className="font-bold">Next: protect this traffic</h2>
          <p className="mt-1 max-w-xl text-sm text-fg-muted">Detection alone won't turn bad visitors away. Set up Traffic Rules to redirect fraud &amp; bots and flag suspicious visitors — one click applies our recommended protection.</p>
        </div>
        <Button to="/dashboard/traffic-rules">Set up protection →</Button>
      </div>
    </div>
  );
}
