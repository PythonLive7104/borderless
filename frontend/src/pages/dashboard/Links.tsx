import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import PageNote from "../../components/dashboard/PageNote";
import HelpVideo from "../../components/dashboard/HelpVideo";
import CustomDomainPanel from "../../components/dashboard/CustomDomainPanel";
import RequestDomain, { SOURCING_HOURS } from "../../components/dashboard/RequestDomain";
import BtcAddress from "../../components/dashboard/BtcAddress";
import { usePaymentMethods } from "../../lib/usePaymentMethods";
import { useWorkspace } from "../../context/WorkspaceContext";
import { linkApi, websiteApi, billingApi, referralApi, type BtcPayment, type ChallengeStyle, type PrivateDomains, type ShortDomain, type ShortLink, type BotAction, type Website, type Subscription } from "../../lib/api";
import { useLivePoll } from "../../lib/useLivePoll";
import Button from "../../components/ui/Button";
import Modal from "../../components/ui/Modal";
import Field from "../../components/auth/Field";
import NoData from "../../components/dashboard/NoData";
import { useDialog } from "../../context/DialogContext";

const ORIGIN = typeof window !== "undefined" ? window.location.origin : "https://trynobot.com";
const SLUG_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789";
const randSlug = (len = 10) => {
  let s = "";
  for (let i = 0; i < len; i++) s += SLUG_CHARS[Math.floor(Math.random() * SLUG_CHARS.length)];
  return s;
};
const MAX_SLUG = 200;

// Written for people who don't think in "user agents" or "risk scores".
const DEVICE_CHOICES: [string, string][] = [
  ["mobile", "Phones"], ["desktop", "Computers"], ["tablet", "Tablets"],
];
const OS_CHOICES: [string, string][] = [
  ["windows", "Windows"], ["macos", "Mac"], ["ios", "iPhone / iPad"],
  ["android", "Android"], ["linux", "Linux"],
];
const STRICTNESS: { value: number; label: string; desc: string }[] = [
  { value: 0, label: "Normal", desc: "Filter the visitors we're confident are bots." },
  { value: 60, label: "Strict", desc: "Also turn away visitors that look suspicious." },
  { value: 40, label: "Very strict", desc: "Turn away anything questionable. May stop some real people." },
];
const MODE_LABELS: [string, string][] = [
  ["off", "Everyone"], ["allow", "Only these"], ["block", "Everyone except these"],
];

// A row of tick-boxes with a mode in front — same shape for devices and systems,
// so learning one teaches the other.
function ChoiceGate({ title, mode, values, choices, onMode, onValues }: {
  title: string; mode: string; values: string;
  choices: [string, string][];
  onMode: (m: any) => void; onValues: (v: string) => void;
}) {
  const picked = values.split(",").map((v) => v.trim()).filter(Boolean);
  const toggle = (v: string) =>
    onValues((picked.includes(v) ? picked.filter((p) => p !== v) : [...picked, v]).join(","));
  return (
    <div className="rounded-xl border border-line p-3.5">
      <span className="mb-1.5 block text-sm font-semibold">{title}</span>
      <select value={mode} onChange={(e) => onMode(e.target.value)}
        className="w-full rounded-xl border border-line bg-white px-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20">
        {MODE_LABELS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
      {mode !== "off" && (
        <div className="mt-2 flex flex-wrap gap-2">
          {choices.map(([v, l]) => (
            <button key={v} type="button" onClick={() => toggle(v)}
              className={`rounded-full border px-3 py-1.5 text-sm font-medium transition ${
                picked.includes(v) ? "border-brand bg-brand/10 text-brand" : "border-line hover:border-brand/50"}`}>
              {picked.includes(v) ? "✓ " : ""}{l}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
const clampLen = (n: number) => Math.min(MAX_SLUG, Math.max(6, n || 6));

const BOT_OPTIONS: { value: BotAction; label: string; desc: string }[] = [
  { value: "decoy", label: "A decoy page", desc: "Looks like a real page and wastes their time." },
  { value: "notfound", label: "Nothing — a 404", desc: "Looks like the link doesn't exist." },
  { value: "blank", label: "A blank page", desc: "Quietly gives them nothing." },
  { value: "off", label: "Send them through too", desc: "No filtering — bots also reach your destination." },
];
const CHALLENGE_STYLES: { value: ChallengeStyle; label: string; desc: string }[] = [
  { value: "hold", label: "Press and hold",
    desc: "Hold a button for five seconds while a bar fills. The strongest of the three — software won't wait." },
  { value: "checkbox", label: "Tick a box",
    desc: "A single click on an \u201cI am human\u201d box. Fastest for real visitors, and the most familiar." },
  { value: "slide", label: "Slide to continue",
    desc: "Drag a handle across to the end. Nothing to read, so it travels well across languages." },
];

function PrivateDomainPanel({ priv, canManage, orgId, onChanged, perDomainCap }: {
  priv: PrivateDomains; canManage: boolean; orgId: number; onChanged: () => void; perDomainCap: number;
}) {
  const owned = priv.owned.length;
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<number | null>(null);
  const { confirm, notify } = useDialog();
  const payMethods = usePaymentMethods();
  const btcEnabled = !!payMethods?.methods.includes("bitcoin");
  // Direct Bitcoin: `btcView` drives the address modal; `pendingBtc` is the
  // standing reminder that a payment is still awaiting an admin's confirmation.
  const [btcView, setBtcView] = useState<BtcPayment | null>(null);
  const [pendingBtc, setPendingBtc] = useState<BtcPayment | null>(null);
  const [btcBusy, setBtcBusy] = useState(false);
  // Server-served, so the price on the button is always the one on the invoice.
  const price = priv.price ?? 10;
  const stock = priv.stock ?? [];
  // Likewise the term. Derived into words once, so the several places that
  // mention it cannot disagree with each other or with what the server honours.
  const days = priv.period_days ?? 365;
  const per = days >= 360 ? "/yr" : days >= 28 ? "/mo" : `/${days}d`;
  const perLong = days >= 360 ? "year" : days >= 28 ? "month" : `${days} days`;
  const termWords = days >= 360 ? "a year" : days >= 28 ? "a month" : `${days} days`;

  // Renewals target a domain they already own, so there is nothing to choose —
  // they keep the same host. Only a NEW purchase opens the picker.
  async function buy(renewId?: number) {
    if (!renewId) { setPicked(stock[0]?.id ?? null); setMsg(""); setPicking(true); return; }
    if (!(await confirm({
      title: `Renew — $${price}/${perLong}`,
      message: `Extend this private domain by another ${termWords}.`,
      confirmLabel: "Continue to payment",
      cancelLabel: "Not now",
      tone: "brand",
    }))) return;
    await start(renewId);
  }

  // Wallet balance, so a renewal or purchase can be paid from it. Non-critical:
  // if it fails to load the card and crypto buttons still work.
  const [walletCents, setWalletCents] = useState(0);
  useEffect(() => {
    referralApi.me().then((r) => setWalletCents(r.balance_cents)).catch(() => {});
  }, [orgId]);
  const canPayFromWallet = walletCents >= price * 100;

  /** Pay for a purchase or renewal from the wallet. The server debits first and
   *  only then records the order, so a failed debit leaves nothing half-done. */
  async function payFromWallet(opts: { domain?: number; renew_domain?: number }) {
    setBusy(true); setMsg("");
    try {
      await linkApi.privateDomainFromWallet(orgId, opts);
      notify(opts.renew_domain ? "Renewed from your wallet." : "Private domain added from your wallet.");
      setPicking(false); onChanged();
      referralApi.me().then((r) => setWalletCents(r.balance_cents)).catch(() => {});
    } catch (e: any) {
      setMsg(e?.data?.detail || "Could not pay from your wallet.");
    } finally { setBusy(false); }
  }

  async function toggleAuto(domainId: number, enabled: boolean) {
    try {
      await linkApi.setDomainAutoRenew(orgId, domainId, enabled);
      onChanged();
    } catch (e: any) {
      setMsg(e?.data?.detail || "Could not change auto-renew.");
    }
  }

  async function start(renewId?: number, domainId?: number) {
    setBusy(true); setMsg("");
    try {
      const r = await linkApi.buyPrivateDomain(orgId, renewId, domainId);
      if (r.checkout_url) { window.location.href = r.checkout_url; return; }
      notify(renewId ? "Renewed." : "Private domain added."); setPicking(false); onChanged();
    } catch (e: any) {
      setMsg(e?.data?.detail || "Could not start the purchase.");
    } finally { setBusy(false); }
  }

  // An admin confirms receipt and the domain is assigned then — never before.
  // On mount we learn whether one is already in flight, so the reminder shows.
  useEffect(() => {
    if (!btcEnabled) return;
    let alive = true;
    linkApi.btcDomainStatus(orgId)
      .then(({ payment }) => { if (alive) setPendingBtc(payment && payment.status === "pending" ? payment : null); })
      .catch(() => {});
    return () => { alive = false; };
  }, [orgId, btcEnabled]);

  async function startBtc(opts: { domain?: number; renew_domain?: number }) {
    setBtcBusy(true); setMsg("");
    try {
      const p = await linkApi.btcDomainStart(orgId, opts);
      setBtcView(p); setPendingBtc(p); setPicking(false);
    } catch (e: any) {
      setMsg(e?.data?.detail || "Could not start the Bitcoin payment.");
    } finally { setBtcBusy(false); }
  }

  async function refreshBtc() {
    setBtcBusy(true);
    try {
      const { payment } = await linkApi.btcDomainStatus(orgId);
      if (payment && payment.status === "confirmed") {
        setBtcView(null); setPendingBtc(null);
        notify("Bitcoin payment confirmed — your private domain is ready.");
        onChanged();
      } else if (payment && payment.status === "rejected") {
        setBtcView(null); setPendingBtc(null);
        notify("That Bitcoin payment was marked not received. Nothing was charged.", "danger");
      } else {
        setPendingBtc(payment && payment.status === "pending" ? payment : null);
      }
    } catch { /* ignore */ } finally { setBtcBusy(false); }
  }
  return (
    <div className="card shadow-soft mt-5 p-5">
      {pendingBtc && (
        <button type="button" onClick={() => setBtcView(pendingBtc)}
          className="mb-4 flex w-full items-center gap-2 rounded-lg bg-amber-500/10 px-3 py-2 text-left text-xs text-amber-800 hover:bg-amber-500/15">
          <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-amber-500" />
          <span>A <b>${pendingBtc.amount_usd}</b> Bitcoin payment for {pendingBtc.label || "a private domain"} is awaiting confirmation — tap to see the address.</span>
        </button>
      )}
      {owned > 0 ? (
        <>
          <div className="text-sm font-bold">Your private {owned === 1 ? "domain" : "domains"}</div>
          <p className="mt-1 text-sm text-fg-muted">
            Yours alone — nobody else can create links on {owned === 1 ? "it" : "them"}.
            {perDomainCap > 0 ? ` Each one lets you create up to ${perDomainCap} more redirects, on top of the shared domain.` : " Each one gives you a full set of redirects on your plan."}
          </p>
          <div className="mt-3 space-y-2">
            {priv.owned.map((d) => {
              // Days remaining, not a renewal date.
              //
              // On a monthly term "Renews 14 Nov" was useful and a Renew button
              // beside it was reasonable. On a yearly one it reads as a bill due
              // now for something eleven months away, and it buries the thing the
              // owner actually wants to know: how long this domain is theirs.
              const until = d.private_until ? new Date(d.private_until) : null;
              const left = until ? Math.ceil((until.getTime() - Date.now()) / 86_400_000) : null;
              const lapsed = left !== null && left <= 0;
              const soon = left !== null && left > 0 && left <= 30;
              const graceEnds = d.private_grace_ends ? new Date(d.private_grace_ends) : null;
              const tone = lapsed ? "text-red-600" : soon ? "text-amber-700" : "text-fg-dim";
              return (
                <div key={d.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line px-3 py-2">
                  <div className="min-w-0">
                    <div className="font-mono text-sm font-semibold">{d.host}</div>
                    <div className={`text-xs ${tone}`}>
                      {left === null ? "Active" : lapsed ? (
                        graceEnds && graceEnds > new Date()
                          // Say when the links die, not just that it lapsed. The
                          // grace period is the only part that is still urgent.
                          ? `Expired — your links stop working on ${graceEnds.toLocaleDateString()}`
                          : "Expired — renew to start using it again"
                      ) : (
                        <>
                          <b>{left} {left === 1 ? "day" : "days"} left</b>
                          <span className="text-fg-dim"> · expires {until!.toLocaleDateString()}</span>
                        </>
                      )}
                    </div>
                  </div>
                  {canManage && (
                    lapsed || soon ? (
                      <div className="flex items-center gap-2">
                        <Button onClick={() => buy(d.id)} variant="outline" disabled={busy}>
                          {busy ? "…" : `Renew · $${price}${per}`}
                        </Button>
                        {canPayFromWallet && (
                          <Button variant="outline" disabled={busy}
                            onClick={() => payFromWallet({ renew_domain: d.id })}>
                            From wallet
                          </Button>
                        )}
                        {btcEnabled && (
                          <button type="button" onClick={() => startBtc({ renew_domain: d.id })}
                            disabled={btcBusy} title="Renew with Bitcoin"
                            className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-amber-500/40 text-base font-bold text-amber-600 transition hover:bg-amber-500/10 disabled:opacity-60">
                            ₿
                          </button>
                        )}
                      </div>
                    ) : (
                      // Still offered, because renewing early stacks onto the time
                      // already left rather than wasting it — but as a quiet link,
                      // not a button competing for attention a year ahead of time.
                      <div className="flex flex-wrap items-center gap-3">
                        <label className="flex cursor-pointer items-center gap-1.5 text-xs text-fg-dim"
                          title="Renew from your wallet a few days before it ends, if the balance covers it">
                          <input type="checkbox" className="accent-brand" checked={!!d.auto_renew}
                            onChange={() => toggleAuto(d.id, !d.auto_renew)} />
                          Auto-renew
                        </label>
                        <button type="button" onClick={() => buy(d.id)} disabled={busy}
                          className="text-xs font-semibold text-fg-dim hover:text-brand hover:underline">
                          {busy ? "…" : "Renew early"}
                        </button>
                        {canPayFromWallet && (
                          <button type="button" onClick={() => payFromWallet({ renew_domain: d.id })} disabled={busy}
                            className="text-xs font-semibold text-brand hover:underline">
                            Renew from wallet
                          </button>
                        )}
                      </div>
                    )
                  )}
                </div>
              );
            })}
          </div>
          {canManage && (
            <div className="mt-3 flex flex-col items-start gap-1">
              <Button onClick={() => buy()} disabled={busy}>
                {busy ? "Starting…" : `Get another private domain · $${price}${per}`}
              </Button>
              {/* The button above opens the picker, which is where asking for a
                  specific name lives — so this stays a plain statement. */}
              {priv.available === 0 && <span className="text-xs text-fg-dim">None in stock right now — ask and we'll source one.</span>}
              {msg && <span className="text-xs text-red-600">{msg}</span>}
            </div>
          )}
        </>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-sm font-bold">Private domain</div>
            <p className="mt-1 text-sm text-fg-muted">
              Shared domains work well, but you're on them alongside other customers. A private
              domain is used by you and nobody else{perDomainCap > 0 ? ` — and adds ${perDomainCap} more redirects on top of your shared domain` : " — and gives you a full set of redirects on your plan"}.{" "}
              {priv.available > 0
                ? <><b>{priv.available}</b> available right now.</>
                : <>None in stock at the moment — ask and we&apos;ll source one.</>}
            </p>
          </div>
          {canManage && (
            <div className="flex flex-col items-end gap-1">
              <Button onClick={() => buy()} disabled={busy} className={busy ? "" : "cta-glow"}>
                {busy ? "Starting…" : `Get a private domain · $${price}${per}`}
              </Button>
              {msg && <span className="max-w-xs text-right text-xs text-red-600">{msg}</span>}
            </div>
          )}
        </div>
      )}

      <Modal
        open={picking}
        onClose={() => setPicking(false)}
        title={`Choose your private domain \u2014 $${price}/${perLong}`}
      >
        <p className="text-sm text-fg-muted">
          Pick the one you want. It becomes yours alone for {termWords} — nobody else can
          publish links on it — and renews alongside your plan.
        </p>

        {stock.length === 0 ? (
          <div className="mt-4">
            <p className="text-sm text-fg-muted">
              None in stock right now — but tell us the name you want and we&apos;ll register it for
              you, normally within {SOURCING_HOURS} hours. You won&apos;t be charged until it&apos;s ready.
            </p>
            <div className="mt-3">
              <RequestDomain variant="primary" label="Tell us the domain you want →" />
            </div>
          </div>
        ) : (
          <div className="mt-4 max-h-72 space-y-2 overflow-y-auto">
            {stock.map((d) => (
              <label
                key={d.id}
                className={`flex cursor-pointer items-center gap-3 rounded-xl border px-3 py-2.5 transition ${
                  picked === d.id ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"
                }`}
              >
                <input
                  type="radio"
                  name="private-domain-pick"
                  className="accent-brand"
                  checked={picked === d.id}
                  onChange={() => setPicked(d.id)}
                />
                <span className="min-w-0">
                  <span className="block font-mono text-sm font-semibold">{d.host}</span>
                  <span className="block text-xs text-fg-dim">{d.host.length} characters</span>
                </span>
              </label>
            ))}
          </div>
        )}

        {/* The exit for someone who has read the list and wants none of it. It
            belongs here, next to the list that just disappointed them, rather
            than only on the card they have already clicked past. */}
        {stock.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-2 rounded-xl border border-line bg-bg-soft px-3 py-2.5">
            <span className="text-xs text-fg-muted">
              None of these? We&apos;ll register the exact name you want, usually within {SOURCING_HOURS} hours.
            </span>
            <RequestDomain variant="outline" label="Ask for a specific domain" className="!py-1.5 text-xs" />
          </div>
        )}

        {msg && <p className="mt-3 text-xs text-red-600">{msg}</p>}
        <p className="mt-3 text-xs text-fg-dim">
          Wallet balance: ${(walletCents / 100).toFixed(2)}
          {!canPayFromWallet && <> · <a href="/dashboard/billing" className="font-semibold text-brand hover:underline">Add funds</a> to pay from it</>}
        </p>

        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <Button variant="outline" onClick={() => setPicking(false)} disabled={busy}>
            Not now
          </Button>
          {btcEnabled && (
            <button type="button" onClick={() => picked !== null && startBtc({ domain: picked })}
              disabled={btcBusy || picked === null}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/50 px-4 py-2 text-sm font-semibold text-amber-700 transition hover:bg-amber-500/10 disabled:opacity-50">
              <span className="text-base leading-none">₿</span> {btcBusy ? "Starting…" : "Pay with Bitcoin"}
            </button>
          )}
          {canPayFromWallet && (
            <Button variant="outline" disabled={busy || picked === null}
              onClick={() => picked && payFromWallet({ domain: picked })}>
              {busy ? "Paying\u2026" : `Pay $${price} from wallet`}
            </Button>
          )}
          <Button
            onClick={() => picked && start(undefined, picked)}
            disabled={busy || picked === null}
          >
            {busy ? "Starting\u2026" : `Continue to payment \u00b7 $${price}`}
          </Button>
        </div>
      </Modal>

      <Modal open={!!btcView} onClose={() => setBtcView(null)} title="Send your Bitcoin">
        {btcView && (
          <BtcAddress
            address={btcView.address}
            amountUsd={btcView.amount_usd}
            description={<>Send <b className="text-fg">${btcView.amount_usd}</b> in Bitcoin for <b className="text-fg">{btcView.label || "your private domain"}</b>. It is assigned to you once we confirm the payment — usually within a few hours.</>}
            onRefresh={refreshBtc}
            refreshing={btcBusy}
          />
        )}
      </Modal>
    </div>
  );
}

function LockedBanner({ planName, canManage }: { planName?: string; canManage: boolean }) {
  return (
    <div className="card shadow-soft mt-6 flex flex-wrap items-center justify-between gap-3 border-brand/30 bg-brand/5 p-5">
      <div className="min-w-0">
        <div className="text-sm font-bold">🔒 Redirects are on every paid plan</div>
        <p className="mt-1 text-sm text-fg-muted">
          This is what you'd get: bot-filtered campaign links with click analytics
          {planName ? <> — you're on <b>{planName}</b>.</> : "."}
        </p>
      </div>
      {canManage
        ? <Button to="/dashboard/billing">Choose a plan →</Button>
        : <span className="text-xs text-fg-dim">Ask an owner or admin to upgrade.</span>}
    </div>
  );
}

// Plain-word source so a non-technical user still gets the seriousness:
// Google is the strong signal; everything else is a softer safety check.
function threatSource(threats: string[]): string {
  const t = (threats || []).join(" ").toLowerCase();
  if (t.includes("social_engineering") || t.includes("malware") ||
      t.includes("unwanted") || t.includes("harmful")) return "Google";
  return "Our safety check";
}

const BOT_LABEL: Record<BotAction, string> = { decoy: "Decoy page", notfound: "404", blank: "Blank page", off: "No filtering" };

export default function Links() {
  const { confirm, notify } = useDialog();
  const { current } = useWorkspace();
  const navigate = useNavigate();
  const [rows, setRows] = useState<ShortLink[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<ShortLink | null>(null);
  // "" means no short domain is configured — the service is off, and we must
  // never show a trynobot.com link as a stand-in.
  const [linkBase, setLinkBase] = useState("");
  const [domains, setDomains] = useState<ShortDomain[]>([]);
  const [priv, setPriv] = useState<PrivateDomains>({ owned: [], available: 0 });
  const [busy, setBusy] = useState(false);
  const [recheckingId, setRecheckingId] = useState<number | null>(null);
  const [err, setErr] = useState("");
  const [copied, setCopied] = useState<number | null>(null);
  const [sites, setSites] = useState<Website[]>([]);
  const [sub, setSub] = useState<Subscription | null>(null);
  const [form, setForm] = useState<{ destination_url: string; title: string; slug: string; bot_action: BotAction; website: string; challenge: boolean; challenge_style: ChallengeStyle; forward_params: boolean; forward_param_keys: string; block_vpn: boolean; block_datacenter: boolean; deep_check: boolean; domain: string; country_mode: "off" | "allow" | "block"; countries: string; decoy_url: string;
    device_mode: "off" | "allow" | "block"; devices: string;
    os_mode: "off" | "allow" | "block"; operating_systems: string; max_risk: number }>(
    { destination_url: "", title: "", slug: "", bot_action: "decoy", website: "", challenge: false, challenge_style: "hold", forward_params: false, forward_param_keys: "", block_vpn: false, block_datacenter: false, deep_check: false, domain: "", country_mode: "off", countries: "", decoy_url: "", device_mode: "off", devices: "", os_mode: "off", operating_systems: "", max_risk: 0 });
  const canManage = current?.role === "owner" || current?.role === "admin";
  // Mirrors link_shortener_enabled() on the server: every paid tier includes
  // the shortener, but only while the access period is still running.
  const serviceUp = linkBase !== "";
  const linkEnabled = serviceUp && !!sub && sub.status === "active" && !sub.access?.locked;
  // Usage against the plan's cap. Mirrors redirect_limit() on the server, which
  // is what actually refuses the create — 0 means the tier has no allowance.
  const used = rows.length;
  // Per-domain cap for the interval this workspace is billed on. The server
  // enforces it PER DOMAIN, so total capacity grows with each domain the
  // workspace can use (the shared one + every private domain owned).
  const perDomainCap = (sub?.interval === "monthly" && sub?.plan.max_redirects_monthly)
    ? sub.plan.max_redirects_monthly
    : (sub?.plan.max_redirects ?? 0);
  const domainCount = Math.max(1, domains.length);
  const cap = perDomainCap ? perDomainCap * domainCount : 0;
  // "At cap" only when every usable domain is full — the create button stays
  // usable as long as at least one domain has room; the server has the final say.
  const atCap = linkEnabled && cap > 0 && used >= cap;
  const siteName = (id: number | null) => sites.find((s) => s.id === id)?.name;
  // Served by the API (SHORTLINK_BASE) so a brand-new workspace with no links
  // still previews the real short domain instead of the old /l/ form.

  async function load(silent = false) {
    if (!current) return;
    if (!silent) setLoading(true);
    try {
      const [l, w, s] = await Promise.all([linkApi.list(current.id), websiteApi.list(current.id), billingApi.subscription(current.id)]);
      setRows(l.results); setSites(w.results); setSub(s);
      setLinkBase(l.base || ""); setDomains(l.domains || []);
      if (l.private) setPriv(l.private);
    } finally { setLoading(false); }
  }
  useLivePoll(load, [current?.id]);

  // Returning from a private-domain checkout: ask Bachs directly rather than
  // waiting on a webhook, same as plan purchases.
  useEffect(() => {
    if (!current || !window.location.search.includes("purchase=success")) return;
    let tries = 0;
    const iv = setInterval(async () => {
      tries++;
      try {
        const r = await linkApi.verifyPrivateDomain(current.id);
        if (r.paid) {
          clearInterval(iv);
          window.history.replaceState({}, "", "/dashboard/links");
          notify(r.awaiting_stock
            ? "Payment received. We're preparing your domain and will email you shortly."
            : `${r.host} is yours — pick it when you create a redirect.`);
          load();
        }
      } catch { /* keep trying */ }
      if (tries >= 10) clearInterval(iv);
    }, 2000);
    return () => clearInterval(iv);
    /* eslint-disable-next-line */
  }, [current?.id]);

  // Clicking while unpaid explains why, rather than doing nothing. A disabled
  // button looks broken and tells them nothing.
  async function explainLocked() {
    if (await confirm({
      title: "Redirects need a paid plan",
      message: "Every paid plan includes them — bot-filtered links with click analytics, "
             + "VPN blocking and a human check. Your trial covers the antibot side only.",
      confirmLabel: "See plans",
      cancelLabel: "Not now",
      tone: "brand",
    })) navigate("/dashboard/billing");
  }

  function openCreate() {
    setErr(""); setEditing(null);
    const def = domains.find((d) => d.is_default) || domains[0];
    setForm({ destination_url: "", title: "", slug: randSlug(), bot_action: "decoy", website: "", challenge: false, challenge_style: "hold", forward_params: false, forward_param_keys: "", block_vpn: false, block_datacenter: false, deep_check: false, domain: def ? String(def.id) : "", country_mode: "off", countries: "", decoy_url: "", device_mode: "off", devices: "", os_mode: "off", operating_systems: "", max_risk: 0 });
    setOpen(true);
  }
  function openEdit(l: ShortLink) {
    setErr(""); setEditing(l);
    setForm({
      destination_url: l.destination_url, title: l.title || "", slug: l.slug,
      bot_action: l.bot_action, website: l.website ? String(l.website) : "",
      challenge: !!l.challenge && !l.deep_check, challenge_style: l.challenge_style || "hold",
      forward_params: !!l.forward_params,
      forward_param_keys: l.forward_param_keys || "", block_vpn: !!l.block_vpn, block_datacenter: !!l.block_datacenter, deep_check: !!l.deep_check,
      domain: l.domain ? String(l.domain) : "",
      country_mode: l.country_mode || "off", countries: l.countries || "",
      decoy_url: l.decoy_url || "",
      device_mode: (l.device_mode || "off") as "off", devices: l.devices || "",
      os_mode: (l.os_mode || "off") as "off", operating_systems: l.operating_systems || "",
      max_risk: l.max_risk || 0,
    });
    setOpen(true);
  }
  async function makeLiveAnyway(l: ShortLink) {
    if (recheckingId === l.id) return;
    setRecheckingId(l.id);
    try {
      const result = await linkApi.makeLiveAnyway(l.id);
      notify(result.detail);
      load();
    } catch (e: any) {
      notify(e?.data?.detail || "Could not complete the fresh safety check.", "danger");
      load();
    } finally {
      setRecheckingId(null);
    }
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    // Unpaid visitors can open and fill in the form to see how it works; saving
    // is what needs a plan. (The server enforces this too.)
    if (!linkEnabled) { explainLocked(); return; }
    setErr(""); setBusy(true);
    const payload = {
      destination_url: form.destination_url,
      title: form.title || "",
      slug: form.slug || undefined,
      bot_action: form.bot_action,
      challenge: form.challenge && !form.deep_check,
      challenge_style: form.challenge_style,
      block_vpn: form.block_vpn,
      block_datacenter: form.block_datacenter,
      deep_check: form.deep_check,
      country_mode: form.country_mode,
      countries: form.country_mode === "off" ? "" : form.countries.trim(),
      decoy_url: form.bot_action === "decoy" ? form.decoy_url.trim() : "",
      device_mode: form.device_mode, devices: form.device_mode === "off" ? "" : form.devices,
      os_mode: form.os_mode, operating_systems: form.os_mode === "off" ? "" : form.operating_systems,
      max_risk: form.max_risk,
      domain: form.domain ? Number(form.domain) : null,
      forward_params: form.forward_params,
      forward_param_keys: form.forward_params ? form.forward_param_keys.trim() : "",
      website: form.website ? Number(form.website) : null,
    };
    try {
      // Both paths re-scan the destination server-side; a link whose new target
      // comes back unsafe is auto-disabled, so say so rather than let it look
      // like the save silently failed.
      const saved = editing
        ? await linkApi.update(editing.id, payload)
        : await linkApi.create({ organization: current!.id, ...payload });
      setOpen(false);
      if (saved.url_safe === false) {
        notify("Saved, but the destination was flagged as unsafe — the redirect is disabled.", "danger");
      } else {
        notify(editing ? "Redirect updated." : "Redirect created.");
        // Offer rules straight after creating: this is the moment someone is
        // thinking about who should reach the link, and the Rules button on the
        // row was easy to miss otherwise. Skipped for a link we just disabled —
        // filtering rules are beside the point there.
      }
      load();
    } catch (e: any) { setErr(e.data?.slug?.[0] || e.data?.destination_url?.[0] || e.data?.detail || e.message); }
    finally { setBusy(false); }
  }

  async function toggle(l: ShortLink) { await linkApi.update(l.id, { active: !l.active }); load(); }
  async function remove(id: number) {
    if (!(await confirm({
      title: "Delete this redirect?",
      message: "The short link stops working immediately. Anyone who already has it will get a 404. This can't be undone.",
      confirmLabel: "Delete redirect",
    }))) return;
    await linkApi.remove(id);
    notify("Redirect deleted.");
    load();
  }
  function copy(l: ShortLink) {
    navigator.clipboard?.writeText(l.short_url);
    setCopied(l.id); setTimeout(() => setCopied(null), 1500);
  }

  return (
    <div>
      <PageNote id="links">
        Create short, branded links for your ads and campaigns. Every click is <b>screened by the bot engine</b> —
        <b> real people always go to your destination</b>, and you choose what <b>bots</b> get (a decoy page, a 404,
        or nothing). Destinations are <b>scanned for malware/phishing</b> and unsafe links are auto-disabled.
      </PageNote>

      <HelpVideo name="redirection" minutes="2 min"
        title="How to create and protect a redirect" />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-extrabold tracking-tight">Redirection</h1>
            {linkEnabled && (
              <span className={`rounded-full border px-2.5 py-1 text-xs font-semibold ${
                atCap ? "border-danger/30 bg-danger/10 text-danger"
                      : "border-line bg-bg-mute text-fg-muted"}`}>
                {used} of {cap || "∞"} used
              </span>
            )}
            {linkEnabled && perDomainCap > 0 && domainCount > 1 && (
              <span className="text-xs text-fg-dim">({perDomainCap} per domain)</span>
            )}
          </div>
          <p className="mt-1 text-sm text-fg-muted">
            Redirect links with built-in bot filtering &amp; click analytics.
            {perDomainCap > 0 && <> You can create up to <b>{perDomainCap}</b> on each domain — the shared one and every private domain you own.</>}
          </p>
        </div>
        {canManage && serviceUp && (
          <div className="flex flex-col items-end gap-1">
            <Button onClick={openCreate} disabled={atCap}
              variant={linkEnabled ? "primary" : "outline"}>
              {linkEnabled ? "+ New redirect" : "🔒 New redirect"}
            </Button>
            {atCap && (
              <span className="max-w-full text-right text-xs text-fg-muted">
                {sub?.plan.name} includes {cap}. <a href="/dashboard/billing" className="font-semibold text-brand hover:underline">Upgrade</a> for more.
              </span>
            )}
          </div>
        )}
      </div>

      {linkEnabled && current && <PrivateDomainPanel priv={priv} canManage={canManage}
        orgId={current.id} onChanged={load} perDomainCap={perDomainCap} />}
      {linkEnabled && current && <CustomDomainPanel orgId={current.id} canManage={canManage} onChanged={load}
        available={linkEnabled}
        isPro={sub?.plan.slug === "pro" && sub?.status === "active"} />}


      {loading ? <div className="grid place-items-center py-16"><div className="h-8 w-8 animate-spin rounded-full border-2 border-line border-t-brand" /></div>
       : !serviceUp ? (
        <div className="card shadow-soft mt-6 border-warning/40 bg-warning/5 p-8 text-center">
          <div className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-warning/10 text-2xl">⏸️</div>
          <h2 className="mt-3 text-lg font-bold">Redirects are paused</h2>
          <p className="mx-auto mt-2 max-w-md text-sm text-fg-muted">
            The redirect service is temporarily unavailable, so no links are being served and
            none can be created. Your existing links and their stats are safe and will work
            again as soon as it's back.
          </p>
        </div>
       ) : rows.length === 0 ? (
        <>
          {!linkEnabled && <LockedBanner planName={sub?.plan.name} canManage={canManage} />}
          {/* A worked example, clearly labelled. Hiding the page behind an
              upsell told an unpaid visitor nothing about what they'd get. */}
          <div className="card shadow-soft mt-4 p-5 opacity-70">
            <div className="mb-3 inline-block rounded-full bg-bg-mute px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-fg-dim">
              Example — not a real link
            </div>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0 flex-1 basis-64">
                <span className="break-all font-bold">Summer promo</span>
                <div className="mt-1 break-all font-mono text-sm text-fg-dim">
                  {linkBase || "https://trynb.cc"}/<span className="italic">your-link</span>
                </div>
                <div className="mt-1 truncate text-xs text-fg-dim">→ https://your-offer.com/landing</div>
                <div className="mt-1 text-xs text-fg-dim">
                  Bots get: <b className="text-fg-muted">Decoy page</b> · <b className="text-fg-muted">VPN/RDP blocked</b> · <b className="text-fg-muted">Human check: Press and hold</b>
                </div>
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 text-sm">
                <div className="text-center"><div className="font-bold tabular-nums">1,284</div><div className="text-[11px] text-fg-dim">clicks</div></div>
                <div className="text-center"><div className="font-bold tabular-nums text-emerald-600">1,097</div><div className="text-[11px] text-fg-dim">human</div></div>
                <div className="text-center"><div className="font-bold tabular-nums text-red-500">187</div><div className="text-[11px] text-fg-dim">bot</div></div>
              </div>
            </div>
          </div>
          {linkEnabled && <div className="card shadow-soft mt-3"><NoData msg="No links yet. Create one to start filtering clicks." /></div>}
        </>
       )
       : (
        <div className="mt-6 space-y-3">
          {rows.map((l) => (
            <div key={l.id} className="card shadow-soft p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1 basis-64">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="min-w-0 break-all font-bold">{l.title || l.slug}</span>
                    {l.active
                      ? <span className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 text-xs font-semibold text-emerald-700"><span className="h-1.5 w-1.5 rounded-full bg-success" /> Live</span>
                      : l.url_safe === false
                        ? <span className="rounded-full bg-danger/10 px-2 py-0.5 text-xs font-semibold text-red-600">Off · flagged unsafe</span>
                        : <span className="rounded-full bg-bg-mute px-2 py-0.5 text-xs font-semibold text-fg-dim">Paused</span>}
                  </div>
                  <button onClick={() => copy(l)}
                    className="mt-1 flex w-full max-w-full flex-wrap items-center gap-x-2 text-left text-sm text-brand hover:underline">
                    <span className="min-w-0 break-all font-mono">{l.short_url}</span>
                    <span className="shrink-0 text-xs text-fg-dim">{copied === l.id ? "Copied ✓" : "Copy"}</span>
                  </button>
                  <div className="mt-1 min-w-0 truncate text-xs text-fg-dim">→ {l.destination_url}</div>
                  {l.url_safe === false && (
                    <div className={`mt-1 text-xs ${l.active ? "text-fg-muted" : "text-red-600"}`}>
                      {l.scan_locked
                        ? `Google Safe Browsing flagged this destination in the last scan. The fresh safety recheck must clear it before the redirect can go live.`
                        : l.active
                          ? `We flagged this destination as possibly unsafe — this link is live from an earlier override.`
                          : `We flagged this destination as possibly unsafe, so it's switched off.`}
                      <button onClick={() => makeLiveAnyway(l)}
                        disabled={recheckingId === l.id}
                        className="ml-2 font-semibold text-brand underline hover:no-underline">
                        {recheckingId === l.id ? "Checking…" : l.active ? "Recheck safety" : "Make it live anyway"}
                      </button>
                      {canManage && l.active && (
                        <button onClick={() => toggle(l)}
                          className="ml-2 font-semibold text-brand underline hover:no-underline">
                          Turn it off
                        </button>
                      )}
                    </div>
                  )}
                  <div className="mt-2 text-xs text-fg-muted">
                    Real people go to your page · bots get <b className="text-fg">{BOT_LABEL[l.bot_action]}</b>
                  </div>
                  {(() => {
                    const chips: string[] = [];
                    if (domains.length > 1 && l.domain_host) chips.push(l.domain_host);
                    if (l.block_vpn) chips.push("Blocks VPN & proxy");
                    if (l.block_datacenter && !l.block_vpn) chips.push("Blocks datacenter");
                    if (l.deep_check) chips.push("Browser check");
                    if (l.challenge) chips.push(`Human check (${CHALLENGE_STYLES.find((c) => c.value === (l.challenge_style || "hold"))?.label.toLowerCase()})`);
                    if (l.country_mode !== "off" && l.countries) chips.push(`${l.country_mode === "allow" ? "Only" : "Not"} ${l.countries}`);
                    if (l.forward_params) chips.push(l.forward_param_keys ? `Passes ${l.forward_param_keys}` : "Passes link data");
                    if (l.website) chips.push(`Uses ${siteName(l.website) || "a website"}'s rules`);
                    return chips.length ? (
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {chips.map((c) => (
                          <span key={c} className="rounded bg-bg-mute px-1.5 py-0.5 text-[11px] text-fg-muted">{c}</span>
                        ))}
                      </div>
                    ) : null;
                  })()}
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 text-sm">
                  <div className="text-center"><div className="font-bold tabular-nums">{l.clicks}</div><div className="text-[11px] text-fg-dim">clicks</div></div>
                  <div className="text-center"><div className="font-bold tabular-nums text-emerald-600">{l.human_clicks}</div><div className="text-[11px] text-fg-dim">human</div></div>
                  <div className="text-center"><div className="font-bold tabular-nums text-red-500">{l.bot_clicks}</div><div className="text-[11px] text-fg-dim">bot</div></div>
                  {canManage && (
                    <>
                      {/* Labelled with the ACTION, not the state.
                          It used to read "Live" / "Off" — the same words as the
                          status badge at the top of the row — while sitting in a
                          line of counters. People read it as one more statistic
                          and asked where the pause control was. The state is
                          already on the badge; this says what clicking does. */}
                      <div className="flex flex-col items-center gap-0.5 border-l border-line pl-4">
                        <button onClick={() => toggle(l)} role="switch" aria-checked={l.active}
                          aria-label={l.active ? "Pause this redirect" : "Make this redirect live"}
                          title={l.active ? "Pause this redirect" : "Make this redirect live"}
                          className={`h-6 w-11 rounded-full p-0.5 transition ${l.active ? "bg-brand" : "bg-bg-mute"}`}>
                          <span className={`block h-5 w-5 rounded-full bg-white shadow transition ${l.active ? "translate-x-5" : ""}`} />
                        </button>
                        <span className="text-[10px] font-semibold text-brand">{l.active ? "Pause" : "Make live"}</span>
                      </div>
                      <button onClick={() => openEdit(l)} className="text-brand hover:underline">Edit</button>
                      <button onClick={() => remove(l.id)} className="text-red-500 hover:underline">Delete</button>
                    </>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}


      <Modal open={open} onClose={() => setOpen(false)} title={editing ? "Edit redirect" : "Create a redirect"} size="xl">
        <form onSubmit={save} className="space-y-4">
          {/* live preview */}
          <div className="rounded-xl border border-brand/30 bg-brand/5 px-4 py-3">
            <div className="text-xs font-bold uppercase tracking-wide text-fg-dim">Your link</div>
            <div className="mt-0.5 break-all font-mono text-sm font-semibold text-brand">{domains.find((d) => String(d.id) === form.domain)?.base || linkBase}/{form.slug || "…"}</div>
          </div>

          {domains.length > 1 && (
            <label className="block">
              <span className="mb-1.5 block text-sm font-semibold">Domain</span>
              <select value={form.domain} onChange={(e) => setForm({ ...form, domain: e.target.value })}
                className="w-full rounded-xl border border-line bg-white px-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20">
                {domains.map((d) => (
                  <option key={d.id} value={d.id}>{d.host}{d.is_default ? " · default" : ""}</option>
                ))}
              </select>
              <p className="mt-1.5 text-xs text-fg-dim">
                Spreading links across domains means one blocklisting can't take them all down.
                The domain can't be changed after the link is created.
              </p>
            </label>
          )}

          <Field label="Where should it send people?" type="url" value={form.destination_url} onChange={(v) => setForm({ ...form, destination_url: v })} placeholder="https://your-offer.com/landing" />
          <Field label="Title (optional)" required={false} value={form.title} onChange={(v) => setForm({ ...form, title: v })} placeholder="Summer promo" />

          <div>
            <span className="mb-1.5 block text-sm font-semibold">Link ending</span>
            <input value={form.slug} onChange={(e) => setForm({ ...form, slug: e.target.value })} placeholder="offer"
              className="w-full rounded-xl border border-line bg-white px-4 py-2.5 font-mono text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20" />
            <div className="mt-2 flex items-center gap-3">
              <input type="range" min={6} max={MAX_SLUG} value={clampLen(form.slug.length)}
                onChange={(e) => setForm({ ...form, slug: randSlug(Number(e.target.value)) })}
                className="min-w-0 flex-1 accent-brand" />
              <span className="w-12 shrink-0 text-right text-xs tabular-nums text-fg-dim">{form.slug.length}/{MAX_SLUG}</span>
              <Button type="button" variant="outline" onClick={() => setForm({ ...form, slug: randSlug(clampLen(form.slug.length || 10)) })}>Regenerate</Button>
            </div>
            <p className="mt-1 text-xs text-fg-dim">Drag for a random ending, or type your own. Longer is harder to guess.</p>
            {editing && form.slug !== editing.slug && (
              <p className="mt-2 rounded-lg bg-warning/10 px-3 py-2 text-xs text-amber-800">
                Changing the ending breaks the old link
                {editing.clicks > 0 && <> — it already has <b>{editing.clicks}</b> click{editing.clicks === 1 ? "" : "s"}</>}.
                Anyone who already has <span className="break-all font-mono">{editing.slug}</span> will get a 404.
              </p>
            )}
          </div>

          <div>
            <span className="mb-1.5 block text-sm font-semibold">What should bots get instead?</span>
            <p className="mb-2 text-xs text-fg-dim">Real visitors always go to your destination. This only affects traffic we flag as automated.</p>
            <div className="space-y-2">
              {BOT_OPTIONS.map((o) => (
                <label key={o.value} className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition ${form.bot_action === o.value ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"}`}>
                  <input type="radio" name="bot_action" checked={form.bot_action === o.value} onChange={() => setForm({ ...form, bot_action: o.value })} className="mt-0.5" />
                  <span>
                    <span className="block text-sm font-semibold">{o.label}</span>
                    <span className="block text-xs text-fg-muted">{o.desc}</span>
                  </span>
                </label>
              ))}
            </div>
          </div>

          {form.bot_action === "decoy" && (
            <div className="rounded-xl border border-line p-3.5">
              <span className="mb-1.5 block text-sm font-semibold">
                Which decoy page? <span className="font-normal text-fg-dim">(optional)</span>
              </span>
              <input value={form.decoy_url} placeholder="Leave blank to use ours"
                onChange={(e) => setForm({ ...form, decoy_url: e.target.value })}
                className="w-full rounded-xl border border-line bg-white px-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20" />
              <p className="mt-1.5 text-xs text-fg-dim">
                Blank uses our built-in decoy, served from your own short domain. Or paste any
                page of your own — an old offer, a landing page, anywhere you'd rather send
                bots. It's scanned for malware like your destination is.
              </p>
            </div>
          )}

          <div className="rounded-xl border border-line p-3.5">
            <span className="mb-1.5 block text-sm font-semibold">Which countries can use this link?</span>
            <select value={form.country_mode}
              onChange={(e) => setForm({ ...form, country_mode: e.target.value as typeof form.country_mode })}
              className="w-full rounded-xl border border-line bg-white px-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20">
              <option value="off">Everywhere — no country restriction</option>
              <option value="allow">Only these countries</option>
              <option value="block">Everywhere except these</option>
            </select>
            {form.country_mode !== "off" && (
              <>
                <input value={form.countries} placeholder="US, CA, GB"
                  onChange={(e) => setForm({ ...form, countries: e.target.value })}
                  className="mt-2 w-full rounded-xl border border-line bg-white px-4 py-2.5 font-mono text-sm uppercase outline-none focus:border-brand focus:ring-2 focus:ring-brand/20" />
                <p className="mt-1.5 text-xs text-fg-dim">
                  Two-letter country codes, comma separated. Anyone refused gets the bot handling
                  above — they're never told why.
                  {form.country_mode === "allow" && " Visitors whose country we can't determine are refused too."}
                </p>
              </>
            )}
          </div>

          <ChoiceGate title="Which devices can use this link?"
            mode={form.device_mode} values={form.devices} choices={DEVICE_CHOICES}
            onMode={(m) => setForm({ ...form, device_mode: m })}
            onValues={(v) => setForm({ ...form, devices: v })} />

          <ChoiceGate title="Which systems can use this link?"
            mode={form.os_mode} values={form.operating_systems} choices={OS_CHOICES}
            onMode={(m) => setForm({ ...form, os_mode: m })}
            onValues={(v) => setForm({ ...form, operating_systems: v })} />

          <div className="rounded-xl border border-line p-3.5">
            <span className="mb-1.5 block text-sm font-semibold">How strict should we be?</span>
            <div className="grid gap-2">
              {STRICTNESS.map((o) => (
                <label key={o.value} className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition ${form.max_risk === o.value ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"}`}>
                  <input type="radio" name="max_risk" checked={form.max_risk === o.value} className="mt-0.5"
                    onChange={() => setForm({ ...form, max_risk: o.value })} />
                  <span>
                    <span className="block text-sm font-semibold">{o.label}</span>
                    <span className="block text-xs text-fg-muted">{o.desc}</span>
                  </span>
                </label>
              ))}
            </div>
          </div>

          <label className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3.5 transition ${form.block_vpn ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"}`}>
            <input type="checkbox" checked={form.block_vpn} className="mt-0.5"
              onChange={(e) => setForm({ ...form, block_vpn: e.target.checked })} />
            <span>
              <span className="block text-sm font-semibold">Block VPN, proxy and RDP traffic</span>
              <span className="block text-xs text-fg-muted">
                Visitors on a VPN, proxy, Tor, or a datacenter/RDP connection get the bot handling
                above instead of your destination — they're never told why. Useful when you're
                paying for ad clicks and don't want to pay for masked traffic.
              </span>
            </span>
          </label>

          <label className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3.5 transition ${form.block_datacenter ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"}`}>
            <input type="checkbox" checked={form.block_datacenter} className="mt-0.5"
              onChange={(e) => setForm({ ...form, block_datacenter: e.target.checked })} />
            <span>
              <span className="block text-sm font-semibold">Block datacenter &amp; hosting traffic</span>
              <span className="block text-xs text-fg-muted">
                Recommended for paid ads. Turns away visitors coming from servers/hosting
                (AWS, Google Cloud, OVH…), where bots run — while still letting real people on a
                VPN through. Tick the box above instead if you want to block VPNs too.
              </span>
            </span>
          </label>

          <label className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3.5 transition ${form.deep_check ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"}`}>
            <input type="checkbox" checked={form.deep_check} className="mt-0.5"
              onChange={(e) => setForm({ ...form, deep_check: e.target.checked, challenge: e.target.checked ? false : form.challenge })} />
            <span>
              <span className="block text-sm font-semibold">Deep browser check</span>
              <span className="block text-xs text-fg-muted">
                Shows a split-second "checking your browser…" screen before the redirect, to catch
                automated browsers real people never use. No clicking for the visitor. Strongest
                setting — adds about a second, so best for high-value campaigns. It can't be combined
                with the interactive human confirmation below.
              </span>
            </span>
          </label>

          <label className={`flex items-start gap-3 rounded-xl border p-3.5 transition ${form.deep_check ? "cursor-not-allowed border-line opacity-60" : `cursor-pointer ${form.challenge ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"}`}`}>
            <input type="checkbox" checked={form.challenge} disabled={form.deep_check} className="mt-0.5"
              onChange={(e) => setForm({ ...form, challenge: e.target.checked })} />
            <span>
              <span className="block text-sm font-semibold">Ask visitors to confirm they're human</span>
              <span className="block text-xs text-fg-muted">
                {form.deep_check
                  ? "Unavailable while Deep browser check is enabled."
                  : `Shows a "I'm not a robot" button before the redirect. Only people we'd already let
                    through see it — bots still get the handling above — so it catches automation the
                    score missed. Confirmed visitors aren't asked again for 30 minutes.`}
              </span>
            </span>
          </label>

          {form.challenge && (
            <div className="-mt-1 rounded-xl border border-line bg-bg-soft p-3.5">
              <span className="mb-2 block text-sm font-semibold">Which check should they get?</span>
              <div className="space-y-2">
                {CHALLENGE_STYLES.map((o) => (
                  <label key={o.value}
                    className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition ${form.challenge_style === o.value ? "border-brand bg-brand/5" : "border-line bg-white hover:border-brand/40"}`}>
                    <input type="radio" name="challenge_style" className="mt-0.5"
                      checked={form.challenge_style === o.value}
                      onChange={() => setForm({ ...form, challenge_style: o.value })} />
                    <span>
                      <span className="block text-sm font-semibold">{o.label}</span>
                      <span className="block text-xs text-fg-muted">{o.desc}</span>
                    </span>
                  </label>
                ))}
              </div>
            </div>
          )}

          <label className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3.5 transition ${form.forward_params ? "border-brand bg-brand/5" : "border-line hover:border-brand/40"}`}>
            <input type="checkbox" checked={form.forward_params} className="mt-0.5"
              onChange={(e) => setForm({ ...form, forward_params: e.target.checked })} />
            <span>
              <span className="block text-sm font-semibold">Pass the link's query string to the destination</span>
              <span className="block text-xs text-fg-muted">
                For personalised links: <span className="font-mono">?rid=8842</span> on the short link
                arrives on your page. Needed for per-recipient survey and campaign tracking.
                Query values are never written to your click log, so anything personal in them
                isn't stored here.
              </span>
            </span>
          </label>

          {form.forward_params && (
            <div className="-mt-1 rounded-xl border border-line bg-bg-soft p-3.5">
              <span className="mb-1.5 block text-sm font-semibold">Which parameters?</span>
              <input value={form.forward_param_keys} placeholder="email, rid"
                onChange={(e) => setForm({ ...form, forward_param_keys: e.target.value })}
                className="w-full rounded-xl border border-line bg-white px-4 py-2.5 font-mono text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20" />
              <p className="mt-1.5 text-xs text-fg-dim">
                Comma-separated names. Only these are passed on — anything else on the link is
                dropped, so stray trackers picked up in transit don't follow people to your page.
                Leave blank to forward everything.
              </p>
              {form.forward_param_keys.trim() && (
                <p className="mt-2 break-all font-mono text-xs text-fg-muted">
                  {domains.find((d) => String(d.id) === form.domain)?.base || linkBase}/{form.slug || "…"}?
                  {form.forward_param_keys.split(",").map((k) => k.trim()).filter(Boolean)
                    .map((k, i) => <span key={k}>{i > 0 && "&"}<b className="text-brand">{k}</b>=…</span>)}
                </p>
              )}
            </div>
          )}

          <label className="block">
            <span className="mb-1.5 block text-sm font-semibold">Apply a website's Traffic Rules? <span className="font-normal text-fg-dim">(optional, advanced)</span></span>
            <select value={form.website} onChange={(e) => setForm({ ...form, website: e.target.value })}
              className="w-full rounded-xl border border-line bg-white px-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20">
              <option value="">No — just use the bot handling above</option>
              {sites.map((s) => <option key={s.id} value={s.id}>Use {s.name}'s Traffic Rules</option>)}
            </select>
            <p className="mt-1 text-xs text-fg-dim">Most people leave this alone. It reuses the detailed rules from a website you've already set up (IP allow/deny, browser, referrer…) on top of the settings above.</p>
          </label>

          {err && <div className="rounded-lg bg-danger/5 px-3 py-2 text-sm text-red-600">{err}</div>}
          {linkEnabled || editing ? (
            <Button type="submit" className="w-full" disabled={busy}>
              {busy ? "Saving…" : editing ? "Save changes" : "Create redirect"}
            </Button>
          ) : (
            <>
              <Button type="button" variant="outline" className="w-full" onClick={explainLocked}>
                🔒 Create redirect
              </Button>
              <p className="text-center text-xs text-fg-dim">Looking around is free. Saving a redirect needs a paid plan.</p>
            </>
          )}
        </form>
      </Modal>
    </div>
  );
}
