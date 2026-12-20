// Typed API client for the Django DRF backend.
import { getAttribution, getReferralCode } from "./attribution";
const ACCESS = "bl_access";
const REFRESH = "bl_refresh";

export const tokens = {
  get access() { return localStorage.getItem(ACCESS); },
  get refresh() { return localStorage.getItem(REFRESH); },
  set({ access, refresh }: { access?: string; refresh?: string }) {
    if (access) localStorage.setItem(ACCESS, access);
    if (refresh) localStorage.setItem(REFRESH, refresh);
  },
  clear() { localStorage.removeItem(ACCESS); localStorage.removeItem(REFRESH); },
};

// Pull a human message out of whatever shape DRF returned: a plain string,
// {detail: "..."}, a bare list ["..."] (ValidationError with a string), or
// field errors {field: ["..."]} / {non_field_errors: ["..."]}.
export function errText(data: any, fallback = "Something went wrong. Please try again."): string {
  if (data == null) return fallback;
  if (typeof data === "string") {
    // A gateway, proxy or CDN failure answers with an HTML page, not JSON. The
    // JSON parse fails, the raw markup arrives here as a string, and returning
    // it verbatim rendered an entire Cloudflare 502 page inside the "Choose a
    // plan" dialog a customer was reading. Anything that looks like markup, or
    // is far too long to be a message, is an infrastructure error rather than
    // something we meant to say.
    const s = data.trim();
    if (!s) return fallback;
    if (/^\s*(<!doctype|<html|<\?xml)/i.test(s) || /<\/(html|body|head)>/i.test(s)) return fallback;
    if (s.length > 300) return fallback;
    return s;
  }
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data)) return typeof data[0] === "string" ? data[0] : fallback;
  for (const k of Object.keys(data)) {
    const v = data[k];
    if (typeof v === "string") return v;
    if (Array.isArray(v) && typeof v[0] === "string") return v[0];
  }
  return fallback;
}

export class ApiError extends Error {
  status: number;
  data: any;
  constructor(status: number, data: any) {
    super(errText(data, "Request failed"));
    this.status = status;
    this.data = data;
  }
}

async function raw(path: string, opts: RequestInit & { auth?: boolean } = {}): Promise<Response> {
  const headers: Record<string, string> = { "Content-Type": "application/json", ...(opts.headers as any) };
  if (opts.auth !== false && tokens.access) headers.Authorization = `Bearer ${tokens.access}`;
  return fetch(`/api${path}`, { ...opts, headers });
}

async function timeoutFetch<T>(promise: Promise<T>, signal: AbortSignal, timeoutMs = 2500): Promise<T> {
  if (signal.aborted) throw new DOMException("Aborted", "AbortError");
  return await new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      signal.throwIfAborted?.();
      reject(new DOMException("Timed out", "TimeoutError"));
    }, timeoutMs);

    promise.then(
      (value) => {
        window.clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        window.clearTimeout(timer);
        reject(error);
      },
    );

    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    }, { once: true });
  });
}

// Single-flight refresh: many requests can 401 at once (e.g. on a hard
// refresh that fires several calls in parallel). We coalesce them into ONE
// refresh call and share its result, so we never stampede the endpoint.
let refreshInFlight: Promise<boolean> | null = null;
function refreshAccess(): Promise<boolean> {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      try {
        const r = await raw("/auth/token/refresh/", {
          method: "POST", auth: false, body: JSON.stringify({ refresh: tokens.refresh }),
        });
        if (r.ok) {
          const { access } = await r.json();
          tokens.set({ access });
          return true;
        }
        // Only a definitive auth rejection means the session is truly gone.
        // A 5xx / timeout / network blip (common on a busy server) must NOT
        // wipe the tokens, or a transient error logs the user out.
        if (r.status === 401) tokens.clear();
        return false;
      } catch {
        return false; // network error — keep tokens, let the caller fail/retry
      } finally {
        refreshInFlight = null;
      }
    })();
  }
  return refreshInFlight;
}

async function request<T = any>(path: string, opts: RequestInit & { auth?: boolean } = {}): Promise<T> {
  let res = await raw(path, { ...opts, signal: opts.signal });
  // transparent refresh on 401
  if (res.status === 401 && tokens.refresh && opts.auth !== false) {
    if (await refreshAccess()) {
      res = await raw(path, { ...opts, signal: opts.signal });
    }
  }
  const text = await res.text();
  const data = text ? (() => { try { return JSON.parse(text); } catch { return text; } })() : null;
  if (!res.ok) {
    // A locked workspace can still browse (reads are open server-side); only a
    // write is refused, with this message from billing/permissions.py. Rather
    // than each button showing a raw error, broadcast it so one place can offer
    // to renew. We still throw, so callers' own error handling runs too.
    if (res.status === 403 && ACCESS_EXPIRED_RE.test(errText(data, "")) &&
        typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("tnb:access-blocked"));
    }
    throw new ApiError(res.status, data);
  }
  return data as T;
}

// Matches HasWorkspaceAccess.MESSAGE in backend/apps/billing/permissions.py.
// Keep in sync if that wording changes.
const ACCESS_EXPIRED_RE = /access period has ended/i;

export const http = {
  get: <T = any>(p: string, signal?: AbortSignal) => request<T>(p, { signal }),
  post: <T = any>(p: string, body?: any, auth = true, signal?: AbortSignal) =>
    request<T>(p, { method: "POST", body: body ? JSON.stringify(body) : undefined, auth, signal }),
  patch: <T = any>(p: string, body?: any, signal?: AbortSignal) => request<T>(p, { method: "PATCH", body: JSON.stringify(body), signal }),
  del: <T = any>(p: string, signal?: AbortSignal) => request<T>(p, { method: "DELETE", signal }),
};

// ---- typed auth calls ----
export interface NotificationPrefs { email: boolean; high_risk: boolean; usage: boolean; conversions: boolean; weekly_report: boolean; monthly_report?: boolean; alert_frequency?: "immediate" | "daily"; }
export type NotificationToggle = Exclude<keyof NotificationPrefs, "alert_frequency">;
export interface User { id: number; email: string; first_name: string; last_name: string; is_verified: boolean; is_staff: boolean; timezone: string; language: string; notification_prefs: NotificationPrefs; }

// ---- referrals ----
export interface ReferralRow {
  masked_email: string; joined_at: string; has_paid: boolean; rewards: number;
}
export interface ReferralSummary {
  code: string;
  balance_cents: number;
  earned_cents: number;
  /** Share of each real-money payment a referrer earns, e.g. 10. */
  reward_percent: number;
  referred_count: number;
  paying_count: number;
  referrals: ReferralRow[];
}
export interface CreditEntryRow {
  amount_cents: number; kind: "earned" | "redeemed" | "adjustment" | "topup" | "spent" | "refund";
  note: string; created_at: string;
}

// ---- partner programme ----
export interface PartnerTerms {
  percent: number; months: number; hold_days: number; min_payout_usd: number;
  payout_methods: { value: string; label: string }[];
}
export type PartnerKind = "agency" | "consultant" | "creator" | "other";
export interface PartnerState {
  status: "none" | "pending" | "approved" | "rejected" | "suspended";
  terms: PartnerTerms;
  partner?: {
    display_name: string; kind: PartnerKind; website: string; audience: string;
    payout_method: string; payout_method_label?: string; payout_details: string; percent: number; applied_at: string;
  };
  code?: string;
  totals?: { earned_cents: number; holding_cents: number; payable_cents: number; paid_cents: number };
  referred_count?: number;
  paying_count?: number;
  referrals?: { masked_email: string; joined_at: string; has_paid: boolean; payments: number }[];
  commissions?: { created_at: string; payment_cents: number; percent: number; commission_cents: number;
                  status: "pending" | "paid" | "void"; eligible_at: string }[];
  payouts?: { created_at: string; amount_cents: number; method: string; reference: string }[];
}
export interface PartnerApplication {
  display_name: string; kind: PartnerKind; website: string; audience: string;
  payout_method: string; payout_details: string;
}
export const partnerApi = {
  get: (signal?: AbortSignal) => http.get<PartnerState>("/referrals/partner/", signal),
  terms: (signal?: AbortSignal) => http.get<PartnerTerms>("/referrals/partner/terms/", signal),
  apply: (body: PartnerApplication) => http.post<PartnerState>("/referrals/partner/apply/", body),
  savePayout: (payout_method: string, payout_details: string) =>
    http.patch<PartnerState>("/referrals/partner/payout-details/", { payout_method, payout_details }),
};

export const referralApi = {
  me: (signal?: AbortSignal) => http.get<ReferralSummary>("/referrals/me/", signal),
  ledger: (signal?: AbortSignal) => http.get<CreditEntryRow[]>("/referrals/ledger/", signal),
  /** Spend credit on a plan period. No payment provider involved. */
  redeem: (orgId: number, plan: string, interval: BillingInterval, signal?: AbortSignal) =>
    http.post<Subscription & { paid_with_credit: boolean }>(
      "/billing/redeem/", { organization: orgId, plan, interval }, true, signal),
  /** Start a top-up. The AMOUNT is chosen on Bachs's own checkout page, because
   *  the product is "pay what you want" — we never assume a figure, and only
   *  the one Bachs confirms reaches the balance. */
  topup: (orgId?: number, returnTo?: string, amount?: number) =>
    http.post<{ checkout_url: string }>("/referrals/topup/",
      { organization: orgId ?? null, return_to: returnTo ?? null, amount: amount ?? null }),
  /** Fixed top-up amounts on offer, if any. Empty with available=true means a
   *  single product whose amount is confirmed at checkout. */
  topupOptions: () =>
    http.get<{ amounts: number[]; available: boolean }>("/referrals/topup/options/"),
  /** Settle on return from checkout. The webhook cannot be the only path: one
   *  that never arrives would mean money taken and no balance. */
  topupVerify: () =>
    http.post<{ paid: boolean; amount_cents: number; balance_cents: number }>(
      "/referrals/topup/verify/", {}),
};

// ---- testimonials ----
export interface MyTestimonial {
  id: number; quote: string; author_name: string; author_role: string;
  author_company: string; country: string; rating: number; consent: boolean;
  status: "pending" | "approved" | "rejected"; created_at: string;
}
export interface AdminTestimonial extends MyTestimonial {
  consent_text: string; consent_at: string | null; featured: boolean; sort: number;
  review_note: string; reviewed_at: string | null;
  organization_name: string; author_email: string;
}
export type TestimonialDraft = Pick<MyTestimonial,
  "quote" | "author_name" | "author_role" | "author_company" | "country" | "rating" | "consent">;

export interface PublicTestimonial {
  quote: string; name: string; role: string; company: string; rating: number;
}

export const publicStatsApi = {
  /** Public: customers who have paid, rounded down to ten, or null when switched off or too small to publish. */
  get: (signal?: AbortSignal) => http.get<{ customers_paid: number | null }>("/billing/public-stats/", signal),
};

export const testimonialApi = {
  /** Public: featured, approved testimonials for the marketing site. */
  published: (signal?: AbortSignal) =>
    http.get<PublicTestimonial[]>("/testimonials/", signal),
  mine: (orgId: number, signal?: AbortSignal) =>
    http.get<{ testimonial: MyTestimonial | null }>(`/testimonials/mine/?organization=${orgId}`, signal),
  submit: (orgId: number, body: TestimonialDraft, signal?: AbortSignal) =>
    http.post<MyTestimonial>("/testimonials/mine/", { ...body, organization: orgId }, true, signal),
  adminList: (status?: string, signal?: AbortSignal) =>
    http.get<AdminTestimonial[]>(`/testimonials/admin/${status ? `?status=${status}` : ""}`, signal),
  adminAct: (id: number, body: { action: "approve" | "reject" | "feature"; featured?: boolean; sort?: number; review_note?: string }, signal?: AbortSignal) =>
    http.patch<AdminTestimonial>(`/testimonials/admin/${id}/`, body, signal),
};

export const authApi = {
  login: (email: string, password: string, signal?: AbortSignal) =>
    http.post<{ access: string; refresh: string }>("/auth/token/", { email, password }, false, signal),
  // Attribution is attached here rather than passed down through the signup
  // form, so every caller gets it and no new call site can forget to. The
  // server treats it as optional, so a visitor with blocked storage still
  // registers normally.
  register: (payload: { first_name: string; last_name: string; email: string; password: string }, signal?: AbortSignal) =>
    http.post<User>("/auth/register/", { ...payload, attribution: getAttribution() || undefined, referral_code: getReferralCode() || undefined }, false, signal),
  me: (signal?: AbortSignal) => http.get<User>("/auth/me/", signal),
  forgotPassword: (email: string, signal?: AbortSignal) => http.post("/auth/password/forgot/", { email }, false, signal),
  resetPassword: (token: string, password: string, signal?: AbortSignal) => http.post("/auth/password/reset/", { token, password }, false, signal),
  verifyEmail: (token: string, signal?: AbortSignal) => http.post("/auth/email/verify/", { token }, false, signal),
  resendVerification: (signal?: AbortSignal) => http.post<{ detail: string }>("/auth/email/resend/", {}, true, signal),
  updateProfile: (patch: Partial<User>, signal?: AbortSignal) => http.patch<User>("/auth/me/", patch, signal),
  changePassword: (current_password: string, new_password: string, signal?: AbortSignal) =>
    http.post("/auth/password/change/", { current_password, new_password }, true, signal),
};

// ---- organizations ----
export type Role = "owner" | "admin" | "analyst";
export interface Organization { id: number; name: string; slug: string; role: Role; member_count: number; link_scan_optout: boolean; created_at: string;
  /** Client-report branding (agencies). */
  report_brand_name?: string; report_accent?: string; report_note?: string; report_hide_attribution?: boolean; }
export interface AgencyRow {
  id: number; name: string; role: Role; sites: number; has_traffic: boolean;
  events: number; flagged: number; quality: number | null; quality_change: number | null;
  would_have_acted: number; monitor_sites: number; estimated_exposure: number | null;
  access: { locked: boolean; reason: string; days_left: number };
  headline: string; attention: boolean;
}
export interface AgencyStatus { active: boolean; covered: number; limit: number; owned: number; period_end: string | null; }
export interface Member { id: number; email: string; first_name: string; last_name: string; role: Role; created_at: string; }

/** One setup milestone. `at` is when it happened, null if it has not. */
export interface ActivationStep {
  key: "target" | "install" | "traffic" | "detection" | "protection" | "shield";
  title: string;
  detail: string;
  done: boolean;
  at: string | null;
  optional: boolean;
  cta_label: string;
  cta_path: string;
  meta: Record<string, unknown>;
}

export interface ActivationState {
  steps: ActivationStep[];
  completed: number;
  total: number;
  percent: number;
  complete: boolean;
  next: ActivationStep | null;
  has_website: boolean;
  has_link: boolean;
}

export interface GoogleAdsStatus {
  enabled: boolean;
  live_push: boolean;
  connected: boolean;
  customer_id: string;
  status: string;
  connected_at: string | null;
}

export const googleAdsApi = {
  status: (orgId: number, signal?: AbortSignal) =>
    http.get<GoogleAdsStatus>(`/integrations/google-ads/status/?organization=${orgId}`, signal),
  connectUrl: (orgId: number, signal?: AbortSignal) =>
    http.get<{ authorize_url: string }>(`/integrations/google-ads/connect/?organization=${orgId}`, signal),
  disconnect: (orgId: number, signal?: AbortSignal) =>
    http.post(`/integrations/google-ads/disconnect/`, { organization: orgId }, true, signal),
};

export const orgApi = {
  list: (signal?: AbortSignal) => http.get<{ results: Organization[] } | Organization[]>("/organizations/", signal),
  create: (name: string, signal?: AbortSignal) => http.post<Organization>("/organizations/", { name }, true, signal),
  update: (id: number, patch: Partial<Organization>, signal?: AbortSignal) => http.patch<Organization>(`/organizations/${id}/`, patch, signal),
  members: (orgId: number, signal?: AbortSignal) => http.get<{ results: Member[] }>(`/organizations/${orgId}/members/`, signal),
  activation: (orgId: number, signal?: AbortSignal) =>
    http.get<ActivationState>(`/organizations/${orgId}/activation/`, signal),
  invite: (orgId: number, email: string, role: Role, signal?: AbortSignal) =>
    http.post(`/organizations/${orgId}/invitations/`, { email, role }, true, signal),
  changeRole: (orgId: number, memberId: number, role: Role, signal?: AbortSignal) =>
    http.patch(`/organizations/${orgId}/members/${memberId}/`, { role }, signal),
  removeMember: (orgId: number, memberId: number, signal?: AbortSignal) =>
    http.del(`/organizations/${orgId}/members/${memberId}/`, signal),
  acceptInvite: (token: string, signal?: AbortSignal) => http.post("/organizations/invitations/accept/", { token }, true, signal),
  invitations: (orgId: number, signal?: AbortSignal) => http.get<{ results: Invitation[] } | Invitation[]>(`/organizations/${orgId}/invitations/`, signal),
};
export interface Invitation { id: number; email: string; role: Role; created_at: string; accepted_at: string | null; pending: boolean; }

// ---- websites ----
export type WebsiteStatus = "not_installed" | "detected" | "active" | "error";
// What the badge shows: derived from when we last heard from the site, so a
// site that goes quiet stops claiming to be protected.
// "installed" = we have read our tag out of the page the site serves, but no
// visitor has arrived yet. Distinct from "waiting", which means we have no
// evidence at all and the customer still has something to do.
export type WebsiteState = "waiting" | "installed" | "active" | "idle" | "error";
export interface Website {
  id: number; organization: number; name: string; domain: string; url: string;
  tracking_id: string; status: WebsiteStatus; live_state: WebsiteState;
  last_event_at: string | null;
  /** Hide the page until the verdict lands, so a blocked visitor never sees
   *  content. Emits data-strict="1" in the snippet. */
  strict_mode: boolean;
  protection_mode: "protect" | "monitor";
  would_block_7d: number;
  safe_browsing_flagged: boolean; safe_browsing_threats: string[];
  safe_browsing_checked_at: string | null;
  /** When we last saw our tag in the site's served HTML. Set on its own
   *  proves the install, with or without traffic. */
  snippet_seen_at: string | null;
  created_at: string; snippet: string;
}

export const websiteApi = {
  list: (orgId: number) => http.get<{ results: Website[] }>(`/websites/?organization=${orgId}`),
  get: (id: number) => http.get<Website>(`/websites/${id}/`),
  create: (payload: { organization: number; name: string; domain: string; url?: string }) =>
    http.post<Website>("/websites/", payload),
  update: (id: number, payload: Partial<Website>) => http.patch<Website>(`/websites/${id}/`, payload),
  remove: (id: number) => http.del(`/websites/${id}/`),
  verify: (id: number) => http.post<{ status: WebsiteStatus; live_state: WebsiteState; installed: boolean; snippet_state?: "found" | "missing" | "unreachable" | "no_url"; checked_url?: string; message: string; last_event_at: string | null }>(`/websites/${id}/verify/`),
  checkSafeBrowsing: (id: number) => http.post<{ enabled: boolean; flagged?: boolean; threats?: string[]; checked_at?: string | null; message: string }>(`/websites/${id}/check-safebrowsing/`),
  /** `expecting` says which install the user is looking at: the server-side
   *  Shield, or the browser tracker (the only option on a static host). Without
   *  it a correct single-HTML install is reported as a failure. */
  verifyShield: (id: number, expecting: "server" | "browser" = "server") =>
    http.post<{ active: boolean; mode: "server" | "browser" | "none"; server_active: boolean;
                browser_active: boolean; last_check_at: string | null; message: string }>(
      `/websites/${id}/verify-shield/`, { expecting }),
};

// ---- short links ----
export type BotAction = "off" | "decoy" | "notfound" | "blank";
export interface ShortDomain {
  id: number; host: string; base: string; is_default: boolean; is_shared: boolean;
  private_until: string | null;
  /** When the links stop resolving — later than private_until, because a
   *  lapsed domain keeps serving through a grace period. */
  private_grace_ends?: string | null;
  /** Renews from the owner's wallet a few days before it lapses. Opt-in. */
  auto_renew?: boolean;
}
export interface PrivateDomains {
  owned: ShortDomain[];
  available: number;
  /** Unsold stock the buyer picks from at checkout. */
  stock?: ShortDomain[];
  /** USD per term, served so the price shown can’t drift from the one charged. */
  price?: number;
  /** Length of that term in days — 365 since October 2026, was 30. Served for
   *  the same reason as the price: it appears in several strings and must not
   *  be hard-coded in any of them. */
  period_days?: number;
}
export type ChallengeStyle = "hold" | "checkbox" | "slide";
export interface ShortLink {
  domain: number | null;
  challenge_style: ChallengeStyle;
  domain_host: string;
  challenge: boolean;
  forward_params: boolean;
  forward_param_keys: string;
  block_vpn: boolean;
  block_datacenter: boolean;
  deep_check: boolean;
  country_mode: "off" | "allow" | "block";
  countries: string;
  decoy_url: string;
  device_mode: "off" | "allow" | "block";
  devices: string;
  os_mode: "off" | "allow" | "block";
  operating_systems: string;
  max_risk: number; scan_optout: boolean;
  id: number; organization: number; website: number | null; slug: string;
  destination_url: string; title: string; active: boolean; bot_action: BotAction;
  clicks: number; human_clicks: number; bot_clicks: number;
  url_safe: boolean | null; url_threats: string[]; url_scanned_at: string | null; scan_locked: boolean;
  short_url: string; quality: number; created_at: string;
}
export const linkApi = {
  list: (orgId: number) => http.get<{ results: ShortLink[]; base: string; domains: ShortDomain[]; private: PrivateDomains }>(`/links/?organization=${orgId}`),
  create: (p: { organization: number; destination_url: string; title?: string; slug?: string; domain?: number | null; bot_action?: BotAction; website?: number | null }) =>
    http.post<ShortLink>("/links/", p),
  update: (id: number, p: Partial<ShortLink>) => http.patch<ShortLink>(`/links/${id}/`, p),
  makeLiveAnyway: (id: number) =>
    http.post<{ active: boolean; detail: string }>(`/links/${id}/make-live-anyway/`, {}),
  /** Buy, renew or ORDER a private domain from the wallet balance.
   *  `requested_host` orders a name we do not stock yet — paid up front, which
   *  is the whole point: requests used to be an email and people walked. */
  setDomainAutoRenew: (orgId: number, domain: number, enabled: boolean) =>
    http.post<{ domain: number; auto_renew: boolean }>(
      "/links/private-domain/auto-renew/", { organization: orgId, domain, enabled }),
  privateDomainFromWallet: (orgId: number, opts: {
    domain?: number; renew_domain?: number; requested_host?: string;
  }) => http.post<{ paid: boolean; host: string; awaiting_stock: boolean; requested_host: string }>(
    "/links/private-domain/wallet/", { organization: orgId, ...opts }),
  /** Start a direct Bitcoin payment for a private domain. Records intent and
   *  returns the address + amount; an admin confirms receipt and the domain is
   *  assigned then. Same three shapes as the wallet call. */
  btcDomainStart: (orgId: number, opts: { domain?: number; renew_domain?: number; requested_host?: string }) =>
    http.post<BtcPayment>("/links/private-domain/btc/", { organization: orgId, ...opts }),
  btcDomainStatus: (orgId: number) =>
    http.get<{ payment: BtcPayment | null }>(`/links/private-domain/btc/status/?organization=${orgId}`),
  remove: (id: number) => http.del(`/links/${id}/`),
  buyPrivateDomain: (orgId: number, renewDomain?: number, domain?: number) =>
    http.post<{ checkout_url?: string; activated?: boolean }>("/links/private-domain/checkout/",
      renewDomain
        ? { organization: orgId, renew_domain: renewDomain }
        : domain
          ? { organization: orgId, domain }
          : { organization: orgId }),
  verifyPrivateDomain: (orgId: number) =>
    http.post<{ paid: boolean; host: string; awaiting_stock: boolean }>("/links/private-domain/verify/", { organization: orgId }),
};

// ---- campaigns ----
export type CampaignStatus = "active" | "paused";
export type TrafficSource = "facebook" | "google" | "tiktok" | "bing" | "native" | "organic" | "direct" | "other";
export interface Campaign {
  id: number; website: number; website_name: string; organization: number;
  name: string; destination_url: string; traffic_source: TrafficSource; country: string;
  utm_source: string; utm_medium: string; utm_campaign: string;
  risk_threshold: number; status: CampaignStatus; created_at: string; updated_at: string;
  url_safe: boolean | null; url_threats: string[]; url_scanned_at: string | null;
}
export interface CampaignStats {
  events: number; visitors: number; conversions: number;
  by_classification: Record<string, number>; quality: number; flagged: number;
}

export interface CampaignVariant {
  id: number; campaign: number; label: string; destination_url: string;
  weight: number; active: boolean; created_at: string;
}
export interface VariantStatRow {
  id: number; label: string; weight: number; active: boolean;
  visitors: number; conversions: number; cvr: number;
}
export interface VariantStats { variants: VariantStatRow[]; total_visitors: number; }

export const campaignApi = {
  list: (orgId: number) => http.get<{ results: Campaign[] }>(`/campaigns/?organization=${orgId}`),
  get: (id: number) => http.get<Campaign>(`/campaigns/${id}/`),
  create: (p: Partial<Campaign>) => http.post<Campaign>("/campaigns/", p),
  update: (id: number, p: Partial<Campaign>) => http.patch<Campaign>(`/campaigns/${id}/`, p),
  remove: (id: number) => http.del(`/campaigns/${id}/`),
  stats: (id: number) => http.get<CampaignStats>(`/campaigns/${id}/stats/`),
  funnel: (id: number, range = "7d") => http.get<Funnel>(`/campaigns/${id}/funnel/?range=${range}`),
  variantStats: (id: number) => http.get<VariantStats>(`/campaigns/${id}/variant-stats/`),
  scanUrl: (id: number) =>
    http.post<{ safe: boolean | null; flagged_by: string[]; threats: string[]; checked: boolean; detail?: string }>(`/campaigns/${id}/scan-url/`, {}),
};

export const variantApi = {
  list: (campaignId: number) =>
    http.get<{ results: CampaignVariant[] }>(`/campaigns/variants/?campaign=${campaignId}`),
  create: (p: Partial<CampaignVariant>) => http.post<CampaignVariant>("/campaigns/variants/", p),
  update: (id: number, p: Partial<CampaignVariant>) =>
    http.patch<CampaignVariant>(`/campaigns/variants/${id}/`, p),
  remove: (id: number) => http.del(`/campaigns/variants/${id}/`),
};

// ---- traffic rules ----
export type RuleAction = "allow" | "redirect" | "block" | "review" | "tag";
/** How a rule's conditions combine. "all" = AND (narrow), "any" = OR (broaden). */
export type RuleMatch = "all" | "any";
export interface RuleCondition { id?: number; field: string; operator: string; value: string; }
export interface TrafficRule {
  id: number; organization: number; website: number | null; short_link: number | null; name: string; priority: number;
  match: RuleMatch;
  action: RuleAction; tag: string; redirect_url: string; active: boolean;
  conditions: RuleCondition[]; created_at: string;
}
export const RULE_FIELDS = [
  ["risk_score", "Risk score"], ["requests_per_min", "Requests per minute"], ["classification", "Classification"], ["country", "Country"],
  ["device", "Device"], ["browser", "Browser"], ["os", "OS"], ["is_bot", "Bot detected"],
  ["is_proxy", "Proxy / VPN / Datacenter (any)"], ["is_vpn", "VPN or Tor"],
  ["is_datacenter", "Datacenter / RDP"], ["tz_mismatch", "Timezone doesn't match IP country"],
  ["connection_type", "Connection type"], ["isp", "ISP"], ["asn", "ASN"],
  ["is_mobile", "Mobile connection"], ["browser_version", "Browser version"],
  ["os_version", "OS version"], ["language", "Browser language"],
  ["utm_source", "UTM source"], ["utm_medium", "UTM medium"],
  ["utm_campaign", "UTM campaign"], ["referrer", "Referrer"], ["ja3", "TLS/JA3 hash"], ["ja4", "TLS/JA4 hash"],
  ["path", "URL path"],
] as const;
// Plain-English operator labels (values stay the same for the engine).
export const RULE_OPS = [
  ["eq", "is"], ["ne", "is not"], ["gt", "is more than"], ["gte", "is at least"],
  ["lt", "is less than"], ["lte", "is at most"], ["contains", "contains"], ["in", "is any of"],
] as const;

// Preset value choices per field, so common restrictions are a dropdown, not free text.
export const FIELD_VALUE_OPTIONS: Record<string, [string, string][]> = {
  device: [["mobile", "Mobile"], ["desktop", "Desktop"], ["tablet", "Tablet"]],
  os: [["windows", "Windows"], ["macos", "macOS"], ["ios", "iOS"], ["android", "Android"], ["linux", "Linux"]],
  browser: [["chrome", "Chrome"], ["safari", "Safari"], ["firefox", "Firefox"], ["edge", "Edge"], ["opera", "Opera"]],
  classification: [["human", "Human"], ["suspicious", "Suspicious"], ["bot", "Bot"], ["fraud", "Fraud"]],
  is_bot: [["1", "Yes"], ["0", "No"]],
  is_proxy: [["1", "Yes"], ["0", "No"]],
  is_vpn: [["1", "Yes"], ["0", "No"]],
  is_datacenter: [["1", "Yes"], ["0", "No"]],
  tz_mismatch: [["1", "Yes"], ["0", "No"]],
  is_mobile: [["1", "Yes"], ["0", "No"]],
  // IPQualityScore's connection_type values, verbatim, so an equals match works.
  connection_type: [
    ["Residential", "Residential"], ["Corporate", "Corporate"], ["Mobile", "Mobile"],
    ["Data Center", "Data Center"], ["Education", "Education"],
  ],
};

// A short list of common countries (ISO-2) for the country restriction picker.
export const COUNTRIES: [string, string][] = [
  ["US", "United States"], ["GB", "United Kingdom"], ["CA", "Canada"], ["AU", "Australia"],
  ["DE", "Germany"], ["FR", "France"], ["NL", "Netherlands"], ["ES", "Spain"], ["IT", "Italy"],
  ["BR", "Brazil"], ["MX", "Mexico"], ["IN", "India"], ["NG", "Nigeria"], ["ZA", "South Africa"],
  ["RU", "Russia"], ["UA", "Ukraine"], ["CN", "China"], ["JP", "Japan"], ["KR", "South Korea"],
  ["ID", "Indonesia"], ["PH", "Philippines"], ["TR", "Turkey"], ["PL", "Poland"], ["SE", "Sweden"],
];

export type IPKind = "allow" | "deny";
export interface IPListEntry {
  id: number; organization: number; value: string; kind: IPKind;
  note: string; active: boolean; created_at: string;
}
export const ipFilterApi = {
  list: (orgId: number) => http.get<{ results: IPListEntry[] }>(`/rules/ip-filters/?organization=${orgId}`),
  create: (p: { organization: number; value: string; kind: IPKind; note?: string }) =>
    http.post<IPListEntry>("/rules/ip-filters/", p),
  update: (id: number, p: Partial<IPListEntry>) => http.patch<IPListEntry>(`/rules/ip-filters/${id}/`, p),
  remove: (id: number) => http.del(`/rules/ip-filters/${id}/`),
};

export const ruleApi = {
  list: (orgId: number, shortLink?: number) =>
    http.get<{ results: TrafficRule[] }>(`/rules/?${qs({ organization: orgId, short_link: shortLink })}`),
  create: (p: Partial<TrafficRule> & { organization: number }) => http.post<TrafficRule>("/rules/", p),
  update: (id: number, p: Partial<TrafficRule>) => http.patch<TrafficRule>(`/rules/${id}/`, p),
  remove: (id: number) => http.del(`/rules/${id}/`),
};

// ---- analytics ----
export interface KV { key: string; count: number; }
export interface Overview {
  range: { days: number };
  totals: {
    events: number; visitors: number; sessions: number; quality: number; human: number;
    suspicious: number; bot: number; fraud: number; flagged: number;
    /** Verified search crawlers, held out of quality/flagged so the percentage
     *  means "of the traffic you can actually act on". Reported, not hidden. */
    crawlers: number; scored_events: number;
    conversions: number; conversion_rate: number;
  };
  timeseries: { visitors: { date: string; count: number }[]; quality: { date: string; pct: number }[] };
  breakdowns: { countries: KV[]; devices: KV[]; classifications: KV[]; sources: KV[] };
}
export interface VisitorRow {
  id: number; visitor_id: string; ip: string | null; country: string; device: string; browser: string; os: string;
  first_seen: string; last_seen: string; events: number; max_risk: number | null; fingerprint: string;
  website_name: string;
  ip_rule: { id: number; kind: IPKind; value: string } | null;
}
export interface EventRow {
  id: number; type: string; visitor_ref: string; ip: string | null; country: string;
  device: string; browser: string; os: string; url: string; referrer: string;
  risk_score: number | null; classification: string; action: string; would_action?: string; tag: string;
  fingerprint: string; fp_signals: string[]; ja3: string; ja4: string; utm_campaign: string; website_name: string;
  signals: string[]; created_at: string;
}
export interface SourceRow { key: string; events: number; human: number; quality: number; }

const qs = (o: Record<string, any>) =>
  Object.entries(o).filter(([, v]) => v !== "" && v != null).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");

export interface Savings {
  days: number;
  paid_clicks: number;
  invalid_paid_clicks: number;
  blocked_paid_clicks: number;
  invalid_rate: number;
  avg_cpc: number | null;
  estimated_savings: number | null;
  basis: string;
  has_cpc: boolean;
}

export interface WeeklyTotals { events: number; visitors: number; human: number; flagged: number; quality: number | null; blocked: number; redirected: number; would_have_acted: number }
export interface WeeklyGroup { key: string; total: number; flagged: number; share: number }
export interface WeeklyReport {
  organization: { id: number; name: string }; period: { start: string; end: string }; has_traffic: boolean;
  this_week: WeeklyTotals; last_week: WeeklyTotals; invalid_paid_clicks: number; avg_cpc: number | null;
  estimated_exposure: number | null; top_sources: WeeklyGroup[]; top_campaigns: WeeklyGroup[]; top_countries: WeeklyGroup[];
  sites: number; monitor_sites: number; recommendations: string[];
}

export const analyticsApi = {
  agency: (signal?: AbortSignal) =>
    http.get<{ period: string; workspaces: AgencyRow[]; agency: AgencyStatus }>("/analytics/agency/", signal),
  /** "This was a real person". Feedback only: changes no score, rule or block. */
  reportFalsePositive: (eventId: number, note = "") =>
    http.post<{ reported: boolean; created: boolean }>(`/analytics/events/${eventId}/report/`, { note }),
  weeklyReport: (orgId: number) => http.get<WeeklyReport>(`/analytics/weekly-report/?${qs({ organization: orgId })}`),
  sendWeeklyReport: (orgId: number) => http.post<{ sent_to: string }>("/analytics/weekly-report/", { organization: orgId }),
  overview: (orgId: number, range = "7d", website = "") =>
    http.get<Overview>(`/analytics/overview/?${qs({ organization: orgId, range, website })}`),
  savings: (orgId: number, range = "30d", website = "") =>
    http.get<Savings>(`/analytics/savings/?${qs({ organization: orgId, range, website })}`),
  visitors: (orgId: number, params: Record<string, any> = {}) =>
    http.get<{ count: number; results: VisitorRow[] }>(`/analytics/visitors/?${qs({ organization: orgId, ...params })}`),
  visitor: (id: number) => http.get<{ visitor: VisitorRow; sessions: number; events: EventRow[] }>(`/analytics/visitors/${id}/`),
  events: (orgId: number, params: Record<string, any> = {}) =>
    http.get<{ count: number; results: EventRow[] }>(`/analytics/events/?${qs({ organization: orgId, ...params })}`),
  sources: (orgId: number, range = "7d", website = "") =>
    http.get<{ sources: SourceRow[] }>(`/analytics/sources/?${qs({ organization: orgId, range, website })}`),
  report: (orgId: number, dimension: string, range = "7d", website = "") =>
    http.get<{ dimension: string; rows: ReportRow[]; dimensions: string[] }>(`/analytics/report/?${qs({ organization: orgId, dimension, range, website })}`),
  funnel: (orgId: number, range = "7d", website = "") =>
    http.get<Funnel>(`/analytics/funnel/?${qs({ organization: orgId, range, website })}`),
};

export interface FunnelStage { key: string; label: string; count: number; }
export interface Funnel {
  range: { days: number };
  total: number; passed: number; turned_away: number; flagged: number;
  pass_rate: number; filter_rate: number;
  stages: FunnelStage[];
  by_classification: { key: string; count: number }[];
  reasons: { key: string; label: string; count: number }[];
}
export interface ReportRow { key: string; events: number; visitors: number; human: number; conversions: number; quality: number; }

// CSV download (uses the stored token; browser saves the file)
export async function downloadReportCsv(orgId: number, dimension: string, range: string, website = "") {
  // Exports what's on screen: a CSV covering the whole workspace while the page
  // shows one site would be quietly wrong.
  const res = await fetch(`/api/analytics/report/?${qs({ organization: orgId, dimension, range, website, export: "csv" })}`, {
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
  });
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = `report-${dimension}.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

/** White-label client report as a PDF. Uses the stored token, like the CSV export. */
export async function downloadClientReport(orgId: number, range: "7d" | "30d"): Promise<boolean> {
  const res = await fetch(`/api/analytics/client-report/?${qs({ organization: orgId, range })}`, {
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
  });
  if (!res.ok) return false;
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const cd = res.headers.get("Content-Disposition") || "";
  a.href = url; a.download = /filename="([^"]+)"/.exec(cd)?.[1] || `traffic-report-${range}.pdf`;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
  return true;
}

// ---- conversions ----
export interface ConvRow { key: string; count: number; revenue: number; }
export interface ConversionRecent {
  id: number; event_name: string; revenue: number; currency: string;
  utm_source: string; utm_campaign: string; visitor_ref: string; created_at: string;
}
export interface Conversions {
  totals: { conversions: number; revenue: number; revenue_per_visitor: number; avg_order_value: number };
  by_campaign: ConvRow[]; by_source: ConvRow[]; recent: ConversionRecent[];
}
export const conversionsApi = {
  get: (orgId: number, range = "7d") =>
    http.get<Conversions>(`/analytics/conversions/?${qs({ organization: orgId, range })}`),
};

// ---- developer: api keys & webhooks ----
export interface ApiKey { id: number; organization: number; name: string; prefix: string; last_used: string | null; revoked: boolean; created_at: string; }
export interface ApiKeyCreated extends ApiKey { key: string; }
export interface Webhook { id: number; organization: number; url: string; events: string[]; active: boolean; secret?: string; created_at: string; }
export interface Delivery { id: number; event: string; success: boolean; status_code: number | null; attempts: number; created_at: string; }

export const keysApi = {
  list: (orgId: number) => http.get<{ results: ApiKey[] }>(`/integrations/keys/?organization=${orgId}`),
  create: (orgId: number, name: string) => http.post<ApiKeyCreated>("/integrations/keys/", { organization: orgId, name }),
  revoke: (id: number) => http.del(`/integrations/keys/${id}/`),
};
export const webhookApi = {
  list: (orgId: number) => http.get<{ results: Webhook[] }>(`/integrations/webhooks/?organization=${orgId}`),
  create: (p: { organization: number; url: string; events: string[] }) => http.post<Webhook>("/integrations/webhooks/", p),
  update: (id: number, p: Partial<Webhook>) => http.patch<Webhook>(`/integrations/webhooks/${id}/`, p),
  remove: (id: number) => http.del(`/integrations/webhooks/${id}/`),
  test: (id: number) => http.post(`/integrations/webhooks/${id}/test/`),
  deliveries: (id: number) => http.get<Delivery[]>(`/integrations/webhooks/${id}/deliveries/`),
  events: () => http.get<{ events: string[] }>("/integrations/events/"),
};

// ---- billing ----
export type BillingInterval = "weekly" | "monthly" | "yearly";
export interface Plan { id: number; slug: string; name: string; price: number; price_monthly: number; price_yearly: number; monthly_events: number; monthly_ad_clicks: number; retention_days: number; team_members: number; max_websites: number; max_redirects: number; max_websites_monthly: number; max_redirects_monthly: number; max_websites_yearly: number; max_redirects_yearly: number;
  /** Billing periods that can really be bought right now (priced AND payable). */
  available_intervals?: BillingInterval[]; }
export interface AccessState {
  locked: boolean;
  reason: "active" | "trialing" | "trial_expired" | "period_ended" | "canceled";
  deadline?: string | null;
  trial_end: string | null;
  days_left: number | null;
}
export interface Subscription { id: number; plan: Plan; status: "trialing" | "active" | "canceled"; interval: BillingInterval; period_start: string; period_end: string; trial_end: string | null; access: AccessState; created_at: string; auto_renew?: boolean;
  /** Mirrored from the owner's Agency subscription held on another workspace. */
  covered_by_agency?: boolean; }
export type UsageLevel = "ok" | "notice" | "warning" | "critical";
export interface Usage {
  period: { start: string; end: string };
  events: { used: number; limit: number; pct: number; remaining: number; level: UsageLevel };
  /** The meter customers are sold on: one per session that began with a paid ad click. */
  ad_clicks: { used: number; limit: number; pct: number; remaining: number; level: UsageLevel };
  team: { used: number; limit: number };
  websites: { used: number; limit: number };
  campaigns: { used: number; limit: number };
  on_trial: boolean;
  retention_days: number; plan: Plan;
}
export interface TelegramStatus { enabled: boolean; connected: boolean; username: string; }
export const telegramApi = {
  status: (orgId: number) => http.get<TelegramStatus>(`/telegram/connect/?organization=${orgId}`),
  connect: (orgId: number) =>
    http.post<{ token: string; deep_link: string; expires_in_minutes: number }>("/telegram/connect/", { organization: orgId }),
  disconnect: (orgId: number) => http.del(`/telegram/connect/?organization=${orgId}`),
};

export interface PaymentMethods {
  methods: ("card" | "crypto" | "bitcoin")[]; card: boolean; crypto: boolean;
  /** Processing fee added on top at checkout: percentage component... */
  fee_pct: number;
  /** ...plus this fixed amount in USD. Both 0 = nothing to disclose. */
  fee_fixed: number;
}

/** The running promo campaign (Black Friday "double period" on the Pro plan),
 *  as told to the pricing UI. Public — the pricing page asks before login. When
 *  `active` is false the promo is off and the other fields should be ignored.
 *  `ends` is the ISO date it stops (valid through that day), or "" open-ended. */
export interface PromoInfo {
  active: boolean;
  code: string;
  multiplier: number;
  plan: string;
  /** Every plan slug the code works on (Pro and Agency). */
  plans?: string[];
  /** Plans whose code only works on some intervals, e.g. { agency: ["monthly"] }. */
  intervals?: Record<string, string[]>;
  ends: string;
}

export const billingApi = {
  plans: () => http.get<Plan[]>("/billing/plans/"),
  // Public — the marketing pricing page asks before anyone has logged in.
  paymentMethods: () => http.get<PaymentMethods>("/billing/payment-methods/"),
  /** Public: the live promo, for the banner and the Pro checkout to display. */
  promoInfo: () => http.get<PromoInfo>("/billing/promo/"),
  subscription: (orgId: number) => http.get<Subscription>(`/billing/subscription/?organization=${orgId}`),
  changePlan: (orgId: number, plan: string, interval?: BillingInterval) =>
    http.post<Subscription>("/billing/subscription/change/", { organization: orgId, plan, interval }),
  checkout: (orgId: number, plan: string, interval: BillingInterval = "weekly", promoCode = "") =>
    http.post<{ checkout_url?: string; activated?: boolean } & Partial<Subscription>>(
      "/billing/checkout/", { organization: orgId, plan, interval, promo_code: promoCode }),
  verifyCheckout: (orgId: number) =>
    http.post<{ activated: boolean } & Subscription>("/billing/checkout/verify/", { organization: orgId }),
  cancel: (orgId: number) => http.post<Subscription>("/billing/subscription/cancel/", { organization: orgId }),
  /** Opt in or out of renewing from the wallet. Never touches a card. */
  setAutoRenew: (orgId: number, enabled: boolean) =>
    http.post<Subscription>("/billing/auto-renew/", { organization: orgId, enabled }),
  usage: (orgId: number) => http.get<Usage>(`/billing/usage/?organization=${orgId}`),
  btcStart: (orgId: number, plan: string, interval: BillingInterval = "weekly", promoCode = "") =>
    http.post<BtcPayment>("/billing/btc/start/",
      { organization: orgId, plan, interval, ...(promoCode ? { promo_code: promoCode } : {}) }),
  btcStatus: (orgId: number) =>
    http.get<{ payment: BtcPayment | null }>(`/billing/btc/status/?organization=${orgId}`),
};

export interface BtcPayment {
  id: number;
  kind: "plan" | "private_domain";
  plan_slug: string;
  plan_name: string;
  label: string;
  interval: BillingInterval;
  amount_usd: string;
  address: string;
  status: "pending" | "confirmed" | "rejected";
  tx_reference: string;
  promo_code?: string;
  created_at: string;
  reviewed_at: string | null;
}


// ---- staff admin ----
export interface AdminOverview {
  days: number;
  users: { total: number; verified: number; new: number };
  workspaces: { total: number; with_traffic: number };
  paying: { customers: number; mrr: number; avg_per_customer: number;
            by_plan: Record<string, number>; by_interval: Record<string, number> };
  cash: { collected: number; payments: number };
  trials: { running: number; ended: number; converted: number };
  renewals: { had_access_at_start: number; did_not_renew: number };
  agency: { accounts: number; covered_workspaces: number };
  websites: { total: number; with_traffic: number };
  traffic: { events: number; flagged: number; blocked: number };
  referrals: {
    signups: number; credit_earned: number; partners_approved: number; partners_pending: number;
    partner_commission_in_period: number; partner_payable_now: number; partner_paid_in_period: number;
  };
  notes: Record<string, string>;
}

/** Download the overview metrics as CSV (staff only). */
export async function downloadAdminMetrics(days: number): Promise<boolean> {
  const res = await fetch(`/api/admin/overview/?days=${days}&export=csv`, {
    headers: tokens.access ? { Authorization: `Bearer ${tokens.access}` } : {},
  });
  if (!res.ok) return false;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url; a.download = `trynobot-metrics-${days}d.csv`;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
  return true;
}
export interface AdminUser { id: number; email: string; name: string; is_verified: boolean; is_staff: boolean; orgs: number; date_joined: string; source: string; paid: boolean; }
export interface AdminOrg { id: number; name: string; owner: string; members: number; websites: number; plan: string; status: string; created_at: string; }
export interface AdminSub {
  id: number; organization: string; organization_id: number; owner: string; plan: string; price: number;
  status: string; locked: boolean; reason: string; trial_end: string | null; created_at: string;
}
export interface AdminFraudAlert {
  id: number; organization: string; website: string; visitor: string; ip: string; country: string;
  classification: string; risk_score: number | null; action: string; signals: string[]; created_at: string;
}
export interface AdminFunnel {
  days: number;
  total: { signups: number; website_added: number; traffic_received: number; paying: number };
  channels: { channel: string; signups: number; website_added: number; traffic_received: number; paying: number }[];
}

export interface AdminToolRow { tool: string; views: number; completions: number; signups: number; paying: number; }
export interface AdminTools { days: number; tools: AdminToolRow[]; }

export const adminApi = {
  tools: (days = 30) => http.get<AdminTools>(`/admin/tools/?days=${days}`),
  funnel: (days = 30) => http.get<AdminFunnel>(`/admin/funnel/?days=${days}`),
  overview: (days = 30) => http.get<AdminOverview>(`/admin/overview/?days=${days}`),
  users: () => http.get<AdminUser[]>("/admin/users/"),
  organizations: () => http.get<AdminOrg[]>("/admin/organizations/"),
  subscriptions: () => http.get<AdminSub[]>("/admin/subscriptions/"),
  fraudAlerts: () => http.get<AdminFraudAlert[]>("/admin/fraud-alerts/"),
  grantPlan: (organization: number, plan: string) =>
    http.post<{ detail: string; plan: string; status: string }>("/admin/grant-plan/", { organization, plan }),
  emailPreview: (subject: string, body_html: string) =>
    http.post<{ html: string; text: string }>("/admin/email/preview/", { subject, body_html }),
  sendEmail: (p: { subject: string; body_html: string; mode: string; emails?: string }) =>
    http.post<{ ok: boolean; sent: number; recipients: number }>("/admin/email/send/", p),
};


// ---- public bot-exposure check (no auth) ----
export interface BotFinding { status: "good" | "warn" | "bad"; label: string; detail: string; }
export interface BotCheckResult {
  ok: boolean; error?: string; url?: string; exposure?: number; grade?: string;
  findings?: BotFinding[]; summary?: string;
}
export const botCheckApi = {
  run: (url: string) => http.post<BotCheckResult>("/v1/bot-check/", { url }, false),
  lead: (p: { email: string; url: string; grade?: string; exposure?: number }) =>
    http.post<{ ok: boolean; error?: string }>("/v1/bot-check/lead/", p, false),
};

// ---- live visitor preview (the "score me" demo) ----
// Served by the Go engine at the ORIGIN ROOT, not under /api like Django's
// endpoints — so it deliberately bypasses the http client's /api prefix.
export interface PreviewSignal { code: string; label: string; good: boolean; }
export interface PreviewVisitor {
  ip: string; country: string; device: string;
  browser: string; browser_version: string; os: string; os_version: string;
  language: string; connection: string; isp: string; asn: string;
  is_vpn: boolean; is_proxy: boolean; is_datacenter: boolean;
  is_crawler: boolean; crawler_kind: string; has_ja3: boolean;
}
export interface PreviewResult {
  score: number;
  classification: "human" | "suspicious" | "bot" | "fraud";
  confidence: number;
  signals: PreviewSignal[];
  visitor: PreviewVisitor;
  took_ms: number;
}

export const previewApi = {
  /** Score the current visitor. `fp`/`bh` are optional client signals; without
   *  a fingerprint the engine correctly treats the caller as "no JS", so the
   *  panel always sends one. */
  me: async (body?: { fp?: unknown; bh?: unknown }, signal?: AbortSignal): Promise<PreviewResult> => {
    const res = await fetch("/v1/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
      signal,
    });
    if (!res.ok) throw new ApiError(res.status, await res.text());
    return res.json();
  },
};

export type FeedbackCategory = "usefulness" | "accuracy" | "false_positive" | "missing_feature" | "integration" | "other";
export const feedbackApi = {
  send: (p: { category: FeedbackCategory; rating: number | null; message: string; page: string; organization: number | null }) =>
    http.post<{ ok: boolean }>("/v1/feedback/", p),
};

export const contactApi = {
  send: (p: { name: string; email: string; company?: string; message: string }) =>
    http.post<{ ok: boolean; error?: string }>("/v1/contact/", p, false),
};

export interface SystemStatus {
  overall: "operational" | "degraded" | "down";
  components: { name: string; state: "operational" | "degraded" | "down" }[];
}
export const statusApi = {
  get: () => http.get<SystemStatus>("/v1/status/"),
};

// --- Inbound notifications (ntfy-style) ---
export interface NotifyChannel {
  id: number; organization: number; name: string; prefix: string;
  active: boolean; last_used: string | null; created_at: string;
}
export interface NotifyQuota {
  mode: "daily" | "credits"; limit: number; used: number;
  remaining: number | null; unlimited: boolean;
}
export interface NotifyItem {
  id: number; channel: number; channel_name: string; title: string;
  message: string; read: boolean; created_at: string;
}
export interface NotifyFeed {
  results: NotifyItem[]; unread: number; quota: NotifyQuota;
  page: number; page_size: number; total: number; has_next: boolean; has_prev: boolean;
}

export const notifyApi = {
  channels: (orgId: number) =>
    http.get<NotifyChannel[]>(`/notifications/channels/?organization=${orgId}`),
  createChannel: (orgId: number, name: string) =>
    http.post<NotifyChannel & { key: string }>("/notifications/channels/",
      { organization: orgId, name }),
  setActive: (id: number, active: boolean) =>
    request<NotifyChannel>(`/notifications/channels/${id}/`,
      { method: "PATCH", body: JSON.stringify({ active }) }),
  deleteChannel: (id: number) =>
    request(`/notifications/channels/${id}/`, { method: "DELETE" }),
  feed: (orgId: number, page = 1) => http.get<NotifyFeed>(`/notifications/feed/?organization=${orgId}&page=${page}`),
  unreadCount: (orgId: number) => http.get<{ unread: number }>(`/notifications/unread-count/?organization=${orgId}`),
  markRead: (orgId: number, ids?: number[]) =>
    http.post<{ marked: number }>("/notifications/feed/read/",
      { organization: orgId, ...(ids ? { ids } : {}) }),
  deleteNote: (id: number) => request(`/notifications/feed/${id}/`, { method: "DELETE" }),
  // The publish URL a user pastes into a form/survey. Same origin as the app.
  publishUrl: (key: string) => `${location.origin}/api/v1/notify/${key}/`,
};
