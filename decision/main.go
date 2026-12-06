package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"html/template"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"borderless/decision/internal/crawler"
	"borderless/decision/internal/fingerprint"
	"borderless/decision/internal/geo"
	"borderless/decision/internal/ipfilter"
	"borderless/decision/internal/risk"
	"borderless/decision/internal/rules"
	"borderless/decision/internal/store"
)

//go:embed tracker.js
var trackerJS []byte

type CollectPayload struct {
	SiteID      string  `json:"site_id"`
	VisitorID   string  `json:"visitor_id"`
	SessionID   string  `json:"session_id"`
	Type        string  `json:"type"`
	URL         string  `json:"url"`
	Referrer    string  `json:"referrer"`
	UTMSource   string  `json:"utm_source"`
	UTMMedium   string  `json:"utm_medium"`
	UTMCampaign string  `json:"utm_campaign"`
	EventName   string  `json:"event_name"`
	Revenue     float64 `json:"revenue"`
	Currency    string  `json:"currency"`
	FP          *FP     `json:"fp"`
	BH          *BH     `json:"bh"`
	// The browser's own timezone. The tracker has always sent this and the
	// engine has always ignored it, folding it into the fingerprint hash and
	// nothing more — see tzMismatch below for why that was a waste.
	TZ          string  `json:"tz"`
}

// BH is the passive behaviour block from the JS tracker. It is absent on the
// initial pageview (no interaction has happened yet), so a nil BH must read as
// "unknown", never as "no human" — see the risk wiring in the collect handler.
type BH struct {
	Mouse     int    `json:"mm"`    // pointermove samples
	DirChg    int    `json:"md"`    // heading changes (movement-entropy proxy)
	Scroll    int    `json:"sc"`    // max scroll depth %
	Keys      int    `json:"kd"`    // keydown count
	Pointer   string `json:"tp"`    // pointer type first seen
	TTFI      int    `json:"ttfi"`  // ms to first interaction (-1 = none)
	Synthetic bool   `json:"syn"`   // an isTrusted=false event was observed
	Human     bool   `json:"human"` // tracker's own "a human was here" verdict
}

type FP struct {
	Hash       string   `json:"hash"`
	Platform   string   `json:"platform"`
	Webdriver  bool     `json:"webdriver"`
	Plugins    int      `json:"plugins"`
	HW         int      `json:"hw"`
	GLRenderer string   `json:"glrenderer"`
	Flags      []string `json:"flags"`
}

// DecidePayload is the server-side shield request: a customer's server sends the
// visitor's IP/UA (and optional JA3/country) and gets a synchronous verdict so
// it can block bots BEFORE rendering the page.
type DecidePayload struct {
	SiteID   string `json:"site_id"`
	IP       string `json:"ip"`
	UA       string `json:"ua"`
	JA3      string `json:"ja3"`
	JA4      string `json:"ja4"`
	Country  string `json:"country"`
	Referrer string `json:"referrer"`
	Path     string `json:"path"`
}

func main() {
	redisURL := env("REDIS_URL", "redis://localhost:6379/0")
	port := env("DECISION_PORT", "8080")

	st, err := store.New(redisURL)
	if err != nil {
		log.Fatalf("redis init: %v", err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	if err := st.Ping(ctx); err != nil {
		log.Printf("warning: redis ping failed: %v", err)
	}

	go geo.Init(env("GEOIP_DB", "")) // real-time IP->country (free DB-IP lite)

	h := &handler{
		st:             st,
		allowCrawlers:  env("ALLOW_VERIFIED_CRAWLERS", "1") != "0",
		allowScanners:  env("ALLOW_LINK_SCANNERS", "1") != "0",
		trustScannerUA: env("ALLOW_LINK_SCANNER_UA", "1") != "0",
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, _ *http.Request) { w.Write([]byte("ok")) })
	mux.HandleFunc("/bl.js", serveTracker)
	mux.HandleFunc("/v1/collect", h.collect)
	mux.HandleFunc("/v1/decide", h.decide)
	mux.HandleFunc("/v1/preview", h.preview)
	mux.HandleFunc("/v1/guard", h.guard)
	mux.HandleFunc("/v1/edge-click", h.edgeClick)
	mux.HandleFunc("/v1/challenge", h.challenge)
	mux.HandleFunc("/v1/lcheck", h.lcheck)
	mux.HandleFunc("/l/", h.shortlink) // legacy /l/<slug>
	mux.HandleFunc("/", h.shortlink)   // bare /<slug> (short domain)

	srv := &http.Server{
		Addr:         ":" + port,
		Handler:      mux,
		ReadTimeout:  5 * time.Second,
		WriteTimeout: 10 * time.Second,
	}
	// Say out loud whether IP intelligence is switched on.
	//
	// Both ways it can be off are silent: resolveIntel returns early when no
	// provider is configured, and lookupIP's provider switch has a bare
	// `default: return out`. A misspelt or missing IP_INTEL_PROVIDER therefore
	// disables every VPN, proxy and datacenter rule on every site, writes
	// nothing to the cache and logs nothing at all — the rules simply never
	// match and the dashboard looks perfectly healthy. One line at boot turns
	// that into something anyone can see in `docker compose logs decision`.
	if prov := strings.ToLower(env("IP_INTEL_PROVIDER", "")); prov == "" {
		log.Printf("ipintel: DISABLED — IP_INTEL_PROVIDER is not set. " +
			"VPN / proxy / datacenter rules cannot match on any site.")
	} else if !intelProviderConfigured() {
		log.Printf("ipintel: DISABLED — IP_INTEL_PROVIDER=%q but its API key is "+
			"missing or the name is not recognised (expected \"proxycheck\" or "+
			"\"ipqualityscore\"). VPN / proxy / datacenter rules cannot match.", prov)
	} else {
		log.Printf("ipintel: enabled, provider=%s", prov)
	}
	log.Printf("Borderless traffic engine listening on :%s", port)
	log.Fatal(srv.ListenAndServe())
}

type handler struct {
	st *store.Store
	// Let forward-confirmed search/safety crawlers see what real visitors see,
	// instead of a decoy/block/redirect — serving Googlebot different content is
	// cloaking and gets sites flagged by Safe Browsing. On unless explicitly
	// disabled (ALLOW_VERIFIED_CRAWLERS=0).
	allowCrawlers bool
	// Let email-security scanners and link-preview fetchers see what real
	// visitors see. Serving them a decoy/404/403/interstitial is cloaking in
	// exactly the sense a mail gateway tests for, and the message carrying the
	// link is then refused at SMTP — so the recipient never receives it at all,
	// not even in junk, while the same letter with the customer's own long URL
	// arrives normally. On unless explicitly disabled (ALLOW_LINK_SCANNERS=0).
	allowScanners bool
	// Accept a scanner that only names itself in its user-agent, with no DNS
	// proof. Required for the vendors that publish no stable PTR records
	// (Mimecast, Barracuda); the cost is that a spoofed user-agent reaches the
	// real destination. On unless disabled (ALLOW_LINK_SCANNER_UA=0).
	trustScannerUA bool
}

func serveTracker(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("Content-Type", "application/javascript; charset=utf-8")
	w.Header().Set("Cache-Control", "public, max-age=300")
	w.Header().Set("Access-Control-Allow-Origin", "*")
	w.Write(trackerJS)
}

func cors(w http.ResponseWriter) {
	w.Header().Set("Access-Control-Allow-Origin", "*")
	w.Header().Set("Access-Control-Allow-Methods", "POST, OPTIONS")
	w.Header().Set("Access-Control-Allow-Headers", "Content-Type")
}

// POST /v1/collect — ingest one tracker event.
func (h *handler) collect(w http.ResponseWriter, r *http.Request) {
	cors(w)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	body, err := io.ReadAll(io.LimitReader(r.Body, 64*1024))
	if err != nil {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	var p CollectPayload
	if err := json.Unmarshal(body, &p); err != nil || p.SiteID == "" {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	if p.Type == "" {
		p.Type = "pageview"
	}

	fp := fingerprint.Extract(r)
	if fp.Country == "" {
		fp.Country = geo.Country(fp.IP) // engine-side GeoIP when no edge header
	}

	// TLS/JA3 fingerprint is supplied by a TLS-terminating upstream (Cloudflare,
	// or an Nginx/HAProxy JA3 module). Empty in plain-HTTP dev unless injected.
	ja3 := firstHeader(r, "CF-JA3-Hash", "X-JA3-Hash", "X-JA3")
	ja4 := firstHeader(r, "CF-JA4", "X-JA4-Hash", "X-JA4")

	// --- risk scoring (Phase 6) ---
	rctx, rcancel := context.WithTimeout(context.Background(), 150*time.Millisecond)
	defer rcancel()
	rate := h.st.RateIncr(rctx, "rate:"+p.SiteID+":"+p.VisitorID, time.Minute)
	// derive fingerprint-based signals
	var fpHash, fpFlags string
	webdriver, headlessFP, noFP := false, false, p.FP == nil
	if p.FP != nil {
		fpHash = p.FP.Hash
		fpFlags = strings.Join(p.FP.Flags, ",")
		webdriver = p.FP.Webdriver
		// two or more fingerprint anomalies => headless-like
		if len(p.FP.Flags) >= 2 {
			headlessFP = true
		}
	}

	// Behavioural signals. A nil BH (the pageview case) leaves both false, so a
	// first-time visitor is neither exonerated nor penalised for it.
	syntheticEvents, humanInteraction := false, false
	if p.BH != nil {
		syntheticEvents = p.BH.Synthetic
		humanInteraction = p.BH.Human
	}

	// One intel read feeds both the score and the rule fields (the datacenter/
	// proxy sets used to be checked twice per decision).
	//
	// The rules are loaded here rather than just before evaluation because they
	// decide HOW we fetch intel: a site filtering on VPN/datacenter needs the
	// answer synchronously, or the first request from an unseen IP is judged
	// against an empty cache and allowed through.
	ruleSet := rules.Parse(h.st.GetRules(rctx, p.SiteID))
	intel := h.knownIntel(rctx, fp.IP)
	intel = h.resolveIntel(rctx, fp.IP, intel, ruleSet)
	h.warmIntel(fp.IP, intel.ISP != "") // fill ISP/ASN/conn for next time, off the hot path

	// A browser clock in a different country from the IP is a tunnel the
	// provider has not catalogued yet — the gap that let a VPN visitor through
	// a "block VPN" rule on a freshly rotated exit address. Applied AFTER the
	// lookup, so a positive provider answer is only added to, never weakened.
	// Evidence toward a verdict, never the verdict itself.
	//
	// This used to set intel.VPN and intel.Proxy outright, which quietly
	// redefined what "Proxy / VPN / Datacenter is Yes" means for every customer
	// who had already written that rule — and turned away ordinary people whose
	// laptop clock simply does not match the country they are browsing from.
	// Travellers, expatriates, remote workers and anyone behind a corporate
	// tunnel all trip this honestly.
	//
	// It now feeds the risk score instead, where it is one signal among several
	// and cannot condemn anyone on its own.
	tzMismatch := geo.TZMismatch(p.TZ, fp.Country)
	// NOT folded into intel.VPN / intel.Proxy.
	//
	// It was, briefly, and it redirected real people. Live traffic showed
	// ordinary visitors on no VPN at all scoring exactly 35 — 15 for "proxy"
	// plus 20 for the mismatch — classified Human, and turned away anyway,
	// because setting Proxy satisfied their "Proxy / VPN / Datacenter is Yes"
	// rule. A device whose clock does not match its IP is common and innocent:
	// travellers, expatriates, remote workers, and anyone who simply never set
	// their timezone.
	//
	// The signal is still used — it scores 20 (on its own, "human", so it can
	// never condemn anybody by itself) and is exposed as the `tz_mismatch`
	// rule field for customers who want to act on it knowingly. What it must
	// not do is quietly redefine what another field means.
	iprate := h.st.RateIncr(rctx, "iprate:"+fp.IP, time.Minute)
	repeat := h.isRepeatOffender(rctx, fp.IP)
	badFP := h.corpusKnownBad(rctx, ja3, ja4, fpHash)
	result := risk.Evaluate(risk.Input{
		KnownBot:            fp.IsBot,
		Webdriver:           webdriver,
		HeadlessFP:          headlessFP,
		Automation:          fp.IsHeadless,
		Datacenter:          intel.Datacenter,
		Proxy:               intel.Proxy || intel.VPN,
		NoFingerprint:       noFP,
		AbnormalRate:        rate > 20 || (ipRateLimit() > 0 && iprate > ipRateLimit()),
		BadJA3:              ja3 != "" && h.st.InSet(rctx, "ja3:blocklist", ja3),
		BadJA4:              ja4 != "" && h.st.InSet(rctx, "ja4:blocklist", ja4),
		IPBot:               intel.BotStatus,
		RecentAbuse:         intel.RecentAbuse,
		IPFraudScore:        intel.FraudScore,
		RepeatOffender:      repeat,
		TZMismatch:          tzMismatch,
		SyntheticEvents:     syntheticEvents,
		HumanInteraction:    humanInteraction,
		KnownBadFingerprint: badFP,
	})
	// Identify verified crawlers up front: an ad reviewer or search bot must
	// never be written into the bad-IP/fingerprint corpus (that would poison it
	// with Google's own IPs), and ad reviewers are labeled here for reporting.
	reviewerPlatform, verifiedCrawler := "", false
	if h.allowCrawlers {
		if _, platform, ok := crawler.VerifiedKind(rctx, fp.IP, fp.UserAgent); ok {
			verifiedCrawler = true
			if platform != "" {
				reviewerPlatform = platform
			}
		}
	}
	// Same treatment on the tracker's ingestion path: a scanner that renders the
	// page and runs our script must not be written into the shared bad-IP corpus
	// (these vendors scan from a handful of addresses that every customer's mail
	// passes through, so one poisoned entry degrades every link and site in the
	// platform).
	//
	// String-only tier: /v1/collect takes an event from every pageview on every
	// protected site, so it must not grow a DNS lookup. The reverse-DNS tier
	// stays where it is affordable — on the redirect, and only when the
	// alternative is to cloak.
	if !verifiedCrawler && h.allowScanners && h.trustScannerUA {
		if vendor, ok := crawler.ScannerClaims(fp.UserAgent); ok {
			verifiedCrawler = true
			result.Signals = append(result.Signals, "link_scanner", "scanner:"+vendor)
		}
	}
	// NOT appended here. risk.Evaluate already emits "timezone_country_mismatch"
	// alongside its wTZMismatch points, so adding it again put the signal in
	// every affected event twice — and the funnel's "why traffic was turned
	// away" chart counts signals, so the timezone reason showed at double its
	// real share. The score was never affected; only the explanation was.
	if !verifiedCrawler && (result.Classification == "bot" || result.Classification == "fraud") {
		h.rememberBot(fp.IP)
		h.rememberBadFingerprint(fp.IP, ja3, ja4, fpHash)
	}
	// --- traffic rules (Phase 8): evaluate after scoring ---
	// ruleSet was loaded above, before the intel read it governs.
	action, tag, redirect := rules.Evaluate(ruleSet, rules.Event{
		RiskScore: result.Score,
		Rate:      int(rate),
		Fields: map[string]string{
			"classification":  result.Classification,
			"country":         fp.Country,
			"device":          fp.Device,
			"browser":         fp.Browser,
			"os":              fp.OS,
			"is_bot":          boolStr(fp.IsBot),
			"is_proxy":        boolStr(intel.flagged()),
			"is_vpn":          boolStr(intel.VPN),
			"tz_mismatch":     boolStr(tzMismatch),
			"is_datacenter":   boolStr(intel.Datacenter),
			"isp":             intel.ISP,
			"asn":             intel.ASN,
			"connection_type": intel.ConnType,
			"is_mobile":       boolStr(intel.Mobile || fp.Device == "mobile"),
			"browser_version": fp.BrowserVersion,
			"os_version":      fp.OSVersion,
			"language":        fp.Language,
			"utm_source":      p.UTMSource,
			"utm_medium":      p.UTMMedium,
			"utm_campaign":    p.UTMCampaign,
			"referrer":        p.Referrer,
			"ja3":             ja3,
			"ja4":             ja4,
			"path":            urlPath(p.URL),
		},
	})

	// Verified crawler -> real content (anti-cloaking); see score() for why.
	// Ad-network review bots get the SAME page as everyone (never a different
	// one — that would be cloaking); we only label them so the advertiser's
	// analytics can separate real human clicks from the platform's own reviews.
	redirect = httpURLOnly(redirect)
	if verifiedCrawler {
		action, tag, redirect = "allow", "", ""
		result.Signals = append(result.Signals, "verified_crawler")
		if reviewerPlatform != "" {
			result.Signals = append(result.Signals, "ad_reviewer")
		}
	}
	// --- IP allow/deny lists: whitelist always passes, blacklist blocks;
	// both take precedence over the scored rules above. ---
	switch ipfilter.Match(ipfilter.Parse(h.st.GetIPFilter(rctx, p.SiteID)), fp.IP) {
	case ipfilter.Allow:
		action, tag, redirect = "allow", "", ""
		result.Signals = append(result.Signals, "ip_allowlisted")
	case ipfilter.Deny:
		action, redirect = "block", ""
		result.Signals = append(result.Signals, "ip_blocklisted")
	}
	// Monitor-only site: keep the verdict for the dashboard, but let the visitor
	// through. See monitorVerdict.
	action, redirect, wouldAction := h.monitorVerdict(rctx, p.SiteID, action, redirect)
	signalsJSON, _ := json.Marshal(result.Signals)

	fields := map[string]any{
		"would_action":      wouldAction,
		"site_id":           p.SiteID,
		"visitor_id":        p.VisitorID,
		"session_id":        p.SessionID,
		"type":              p.Type,
		"url":               p.URL,
		"referrer":          p.Referrer,
		"utm_source":        p.UTMSource,
		"utm_medium":        p.UTMMedium,
		"utm_campaign":      p.UTMCampaign,
		"event_name":        p.EventName,
		"revenue":           p.Revenue,
		"currency":          p.Currency,
		"ip":                fp.IP,
		"country":           fp.Country,
		"device":            fp.Device,
		"browser":           fp.Browser,
		"os":                fp.OS,
		"ua":                fp.UserAgent,
		"is_headless":       boolStr(fp.IsHeadless),
		"risk_score":        result.Score,
		"classification":    result.Classification,
		"confidence":        fmt.Sprintf("%.2f", result.Confidence),
		"signals":           string(signalsJSON),
		"fingerprint":       fpHash,
		"fp_flags":          fpFlags,
		"ja3":               ja3,
		"ja4":               ja4,
		"action":            action,
		"tag":               tag,
		"redirect_url":      redirect,
		"bh_mouse":          bhInt(p.BH, func(b *BH) int { return b.Mouse }),
		"bh_dirchg":         bhInt(p.BH, func(b *BH) int { return b.DirChg }),
		"bh_scroll":         bhInt(p.BH, func(b *BH) int { return b.Scroll }),
		"bh_keys":           bhInt(p.BH, func(b *BH) int { return b.Keys }),
		"bh_ttfi":           bhInt(p.BH, func(b *BH) int { return b.TTFI }),
		"bh_pointer":        bhStr(p.BH, func(b *BH) string { return b.Pointer }),
		"bh_synthetic":      boolStr(syntheticEvents),
		"bh_human":          boolStr(humanInteraction),
		"reviewer":          boolStr(reviewerPlatform != ""),
		"reviewer_platform": reviewerPlatform,
	}
	// fire-and-forget; never block the caller
	go h.st.EmitTraffic(context.Background(), fields)

	// Tell the tracker what to do. "block" is returned as well as "redirect":
	// without it a Block rule was silently detect-only on any site running the
	// tracker alone, which is most of them. Enforcement is still best-effort —
	// it happens in the visitor's browser — but a rule that says block should
	// at least try to block.
	switch {
	case action == "redirect" && redirect != "":
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		json.NewEncoder(w).Encode(map[string]string{"action": "redirect", "redirect": redirect})
	case action == "block":
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		json.NewEncoder(w).Encode(map[string]string{"action": "block"})
	default:
		w.WriteHeader(http.StatusNoContent)
	}
}

// httpURLOnly returns u when it is an absolute http(s) URL with a host, and ""
// otherwise. A redirect target comes from Redis, written by the control plane
// after validation; this is the second lock, so a bad value that got into the
// store some other way (an old row, a bug, a manual edit) still cannot send a
// visitor to javascript:, data: or a scheme-relative URL.
func httpURLOnly(u string) string {
	p, err := url.Parse(strings.TrimSpace(u))
	if err != nil || p.Host == "" || p.User != nil {
		return ""
	}
	if p.Scheme != "http" && p.Scheme != "https" {
		return ""
	}
	return u
}

// monitorVerdict implements per-site "monitor only" mode. When the site is in
// monitor mode, a block or redirect verdict is downgraded to allow so no
// visitor is turned away, and the original verdict is returned as wouldAction
// so it can be recorded and shown ("would have blocked 14 visitors").
//
// The mode is read from Redis key mode:{site}. The key exists only for monitor
// sites, so a missing key (or a Redis error) means enforce: this must never
// make a protected site silently stop protecting.
func (h *handler) monitorVerdict(ctx context.Context, siteID, action, redirect string) (string, string, string) {
	if action != "block" && action != "redirect" {
		return action, redirect, ""
	}
	if h.st.GetStr(ctx, "mode:"+siteID) != "monitor" {
		return action, redirect, ""
	}
	return "allow", "", action
}

// scoreResult is a normalized enforcement verdict shared by /v1/decide (JSON)
// and /v1/guard (nginx auth_request, status codes).
type scoreResult struct {
	Action, Redirect, Classification, Reason string
	Score                                    int
}

// orgForKey resolves a raw blk_ API key to its organization id via the Redis
// mapping Django publishes ("" = unknown/invalid).
func (h *handler) orgForKey(ctx context.Context, rawKey string) string {
	if rawKey == "" {
		return ""
	}
	sum := sha256.Sum256([]byte(strings.TrimSpace(rawKey)))
	return h.st.GetStr(ctx, "apikey:"+hex.EncodeToString(sum[:]))
}

// score runs the same risk + rules + IP-filter pipeline the JS path uses, but
// from server-side signals only, and records the check to the traffic stream.
func (h *handler) score(ctx context.Context, siteID, ip, ua, ja3, ja4, country, referrer, path string) scoreResult {
	fp := fingerprint.FromValues(ip, ua, country)
	if fp.Country == "" {
		fp.Country = geo.Country(fp.IP)
	}
	rate := h.st.RateIncr(ctx, "srate:"+siteID+":"+fp.IP, time.Minute)
	// One intel read feeds both the risk score and the rule fields — the
	// datacenter/proxy sets used to be checked twice per decision. Rules are
	// loaded first because they decide whether the intel lookup has to be
	// synchronous; see resolveIntel.
	ruleSet := rules.Parse(h.st.GetRules(ctx, siteID))
	intel := h.knownIntel(ctx, fp.IP)
	intel = h.resolveIntel(ctx, fp.IP, intel, ruleSet)
	h.warmIntel(fp.IP, intel.ISP != "")
	iprate := h.st.RateIncr(ctx, "iprate:"+fp.IP, time.Minute)
	repeat := h.isRepeatOffender(ctx, fp.IP)
	badFP := h.corpusKnownBad(ctx, ja3, ja4, "")
	result := risk.Evaluate(risk.Input{
		KnownBot:            fp.IsBot,
		Automation:          fp.IsHeadless,
		Datacenter:          intel.Datacenter,
		Proxy:               intel.Proxy || intel.VPN,
		NoFingerprint:       false,
		AbnormalRate:        rate > 40 || (ipRateLimit() > 0 && iprate > ipRateLimit()),
		BadJA3:              ja3 != "" && h.st.InSet(ctx, "ja3:blocklist", ja3),
		BadJA4:              ja4 != "" && h.st.InSet(ctx, "ja4:blocklist", ja4),
		IPBot:               intel.BotStatus,
		RecentAbuse:         intel.RecentAbuse,
		IPFraudScore:        intel.FraudScore,
		RepeatOffender:      repeat,
		KnownBadFingerprint: badFP,
	})
	// Verified crawler first, so an ad reviewer / search bot is never written
	// into the bad corpus, and ad reviewers are labeled for reporting.
	reviewerPlatform, verifiedCrawler := "", false
	if h.allowCrawlers {
		if _, platform, ok := crawler.VerifiedKind(ctx, fp.IP, fp.UserAgent); ok {
			verifiedCrawler = true
			if platform != "" {
				reviewerPlatform = platform
			}
		}
	}
	// A mail gateway that follows the link through to the protected page must see
	// what a human sees there too, or it reaches the same verdict one hop later
	// and refuses the message anyway. This is the shared scoring routine behind
	// both /v1/decide and /v1/guard, so setting it here covers the server-side
	// Shield and the nginx auth_request path at once.
	//
	// String-only tier: this runs for every request to a protected site, so it
	// must not grow a DNS lookup.
	if !verifiedCrawler && h.allowScanners && h.trustScannerUA {
		if vendor, ok := crawler.ScannerClaims(fp.UserAgent); ok {
			verifiedCrawler = true
			result.Signals = append(result.Signals, "link_scanner", "scanner:"+vendor)
		}
	}
	if !verifiedCrawler && (result.Classification == "bot" || result.Classification == "fraud") {
		h.rememberBot(fp.IP)
		h.rememberBadFingerprint(fp.IP, ja3, ja4, "")
	}
	action, tag, redirect := rules.Evaluate(ruleSet, rules.Event{
		RiskScore: result.Score,
		Rate:      int(rate),
		Fields: map[string]string{
			"classification":  result.Classification,
			"country":         fp.Country,
			"device":          fp.Device,
			"browser":         fp.Browser,
			"os":              fp.OS,
			"is_bot":          boolStr(fp.IsBot),
			"is_proxy":        boolStr(intel.flagged()),
			"is_vpn":          boolStr(intel.VPN),
			"is_datacenter":   boolStr(intel.Datacenter),
			"isp":             intel.ISP,
			"asn":             intel.ASN,
			"connection_type": intel.ConnType,
			"is_mobile":       boolStr(intel.Mobile || fp.Device == "mobile"),
			"browser_version": fp.BrowserVersion,
			"os_version":      fp.OSVersion,
			"language":        fp.Language,
			"referrer":        referrer,
			"ja3":             ja3,
			"ja4":             ja4,
			"path":            urlPath(path),
		},
	})
	redirect = httpURLOnly(redirect)
	// A forward-confirmed crawler (Googlebot, Safe Browsing, Bing…) sees exactly
	// what a human sees. Overrides a rule-driven block/redirect so the site
	// isn't deceptive to Google; a manual IP denylist below can still stop it.
	if verifiedCrawler {
		action, tag, redirect = "allow", "", ""
		result.Signals = append(result.Signals, "verified_crawler")
		if reviewerPlatform != "" {
			result.Signals = append(result.Signals, "ad_reviewer")
		}
	}
	switch ipfilter.Match(ipfilter.Parse(h.st.GetIPFilter(ctx, siteID)), fp.IP) {
	case ipfilter.Allow:
		action, redirect = "allow", ""
	case ipfilter.Deny:
		action, redirect = "block", ""
	}
	action, redirect, wouldAction := h.monitorVerdict(ctx, siteID, action, redirect)
	sigJSON, _ := json.Marshal(result.Signals)
	go h.st.EmitTraffic(context.Background(), map[string]any{
		"would_action": wouldAction,
		"site_id": siteID, "visitor_id": "server:" + fp.IP, "session_id": "",
		"type": "server_check", "url": path, "referrer": referrer,
		"reviewer": boolStr(reviewerPlatform != ""), "reviewer_platform": reviewerPlatform,
		"ip": fp.IP, "country": fp.Country, "device": fp.Device, "browser": fp.Browser, "os": fp.OS,
		"ua": fp.UserAgent, "is_headless": boolStr(fp.IsHeadless),
		"risk_score": result.Score, "classification": result.Classification,
		"confidence": fmt.Sprintf("%.2f", result.Confidence), "signals": string(sigJSON),
		"ja3": ja3,
		"ja4": ja4, "action": action, "tag": tag, "redirect_url": redirect,
	})
	verdict := "allow"
	if action == "block" {
		verdict = "block"
	} else if action == "redirect" && redirect != "" {
		verdict = "redirect"
	}
	return scoreResult{Action: verdict, Redirect: redirect, Classification: result.Classification,
		Score: result.Score, Reason: strings.Join(result.Signals, ",")}
}

// POST /v1/decide — synchronous JSON verdict for app code (PHP/Django/Node).
// Fails open: any auth/parse problem returns action="allow".
func (h *handler) decide(w http.ResponseWriter, r *http.Request) {
	cors(w)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"action": "allow", "error": "POST only"})
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), shieldTimeout())
	defer cancel()

	body, _ := io.ReadAll(io.LimitReader(r.Body, 16*1024))
	var p DecidePayload
	if err := json.Unmarshal(body, &p); err != nil || p.SiteID == "" {
		writeJSON(w, http.StatusBadRequest, map[string]any{"action": "allow", "error": "site_id required"})
		return
	}
	// Auth: the public site_id alone authorizes (like the tracking snippet) — the
	// site just has to exist. An API key is OPTIONAL and, when present, must own
	// the site (stricter, server-to-server setups).
	siteOrg := h.st.GetStr(ctx, "site:"+p.SiteID)
	if siteOrg == "" {
		writeJSON(w, http.StatusUnauthorized, map[string]any{"action": "allow", "error": "unknown site_id"})
		return
	}
	if auth := r.Header.Get("Authorization"); strings.HasPrefix(auth, "Bearer ") {
		// A VALID key must own the site; an invalid/placeholder key is ignored.
		if keyOrg := h.orgForKey(ctx, auth[len("Bearer "):]); keyOrg != "" && keyOrg != siteOrg {
			writeJSON(w, http.StatusForbidden, map[string]any{"action": "allow", "error": "API key not valid for this site_id"})
			return
		}
	}
	ip := p.IP
	if ip == "" {
		ip = firstHeader(r, "X-Forwarded-For", "X-Real-IP")
	}
	sr := h.score(ctx, p.SiteID, ip, p.UA, p.JA3, p.JA4, p.Country, p.Referrer, p.Path)
	writeJSON(w, http.StatusOK, map[string]any{
		"action": sr.Action, "redirect": sr.Redirect,
		"classification": sr.Classification, "risk_score": sr.Score, "reason": sr.Reason,
	})
}

// GET /v1/guard — nginx auth_request endpoint. Reads the visitor + credentials
// from headers nginx sets and answers with a status code: 204 allow, 403 block
// (with X-TA-Action/X-TA-Redirect headers when a redirect rule matched). Fails
// open (204) on any misconfiguration so a broken setup never blocks the site.
func (h *handler) guard(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(context.Background(), shieldTimeout())
	defer cancel()

	// Public site_id alone authorizes; an X-TA-Key is optional (must own the site
	// when present). Any misconfiguration fails open (204 = allow) so a broken
	// setup never takes the site down.
	site := r.Header.Get("X-TA-Site")
	siteOrg := h.st.GetStr(ctx, "site:"+site)
	if site == "" || siteOrg == "" {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if key := r.Header.Get("X-TA-Key"); key != "" {
		if org := h.orgForKey(ctx, key); org != "" && org != siteOrg {
			w.WriteHeader(http.StatusNoContent)
			return
		}
	}
	sr := h.score(ctx, site,
		firstHeader(r, "X-TA-IP", "X-Real-IP", "X-Forwarded-For"),
		r.Header.Get("X-TA-UA"),
		firstHeader(r, "X-TA-JA3", "CF-JA3-Hash"),
		firstHeader(r, "X-TA-JA4", "CF-JA4"),
		"", r.Header.Get("X-TA-Referrer"), r.Header.Get("X-TA-Path"))
	switch sr.Action {
	case "block":
		w.WriteHeader(http.StatusForbidden)
	case "redirect":
		w.Header().Set("X-TA-Action", "redirect")
		w.Header().Set("X-TA-Redirect", sr.Redirect)
		w.WriteHeader(http.StatusForbidden)
	default:
		w.WriteHeader(http.StatusNoContent) // allow
	}
}

// GET /<slug> (and legacy /l/<slug>) — branded short link. Scores the click
// (using the linked site's rules when set), records it, then sends real humans
// to the destination and bots to the rule's block/redirect. Unknown/inactive
// links 404. Registered as the root catch-all so the short domain can serve
// bare-slug links (nobot.link/<slug>); on the main domain nginx only routes
// /l/, /v1/ and /bl.js here, so this never shadows the SPA.
func (h *handler) shortlink(w http.ResponseWriter, r *http.Request) {
	path := r.URL.Path
	if strings.HasPrefix(path, "/l/") {
		path = path[len("/l"):] // "/l/<slug>" -> "/<slug>"
	}
	slug := strings.Trim(path, "/")
	if slug == "" {
		http.NotFound(w, r)
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 400*time.Millisecond)
	defer cancel()

	// Keyed by host AND slug: the same slug on a different domain is a
	// different link, and a slug must never resolve on a domain it was not
	// created for. Host comes from nginx (proxy_set_header Host $host).
	host := r.Host
	if i := strings.IndexByte(host, ':'); i >= 0 {
		host = host[:i] // strip any :port
	}
	raw := h.st.GetStr(ctx, "shortlink:"+strings.ToLower(host)+":"+slug)
	if raw == "" {
		http.NotFound(w, r)
		return
	}
	var link struct {
		Destination     string   `json:"destination"`
		TID             string   `json:"tid"`
		Org             string   `json:"org"`
		BotAction       string   `json:"bot_action"` // off | decoy | notfound | blank
		DecoyURL        string   `json:"decoy_url"`
		Active          bool     `json:"active"`
		Challenge       bool     `json:"challenge"`
		ChallengeStyle  string   `json:"challenge_style"` // hold | checkbox | slide
		ForwardQS       bool     `json:"forward_params"`
		ForwardKeys     []string `json:"forward_keys"`
		BlockVPN        bool     `json:"block_vpn"`
		BlockDatacenter bool     `json:"block_datacenter"`
		DeepCheck       bool     `json:"deep_check"`
		CountryMode     string   `json:"country_mode"` // off | allow | block
		Countries       []string `json:"countries"`
		DeviceMode      string   `json:"device_mode"`
		Devices         []string `json:"devices"`
		OSMode          string   `json:"os_mode"`
		OSList          []string `json:"operating_systems"`
		MaxRisk         int      `json:"max_risk"`
		Rules           string   `json:"rules"`
	}
	if err := json.Unmarshal([]byte(raw), &link); err != nil || !link.Active || link.Destination == "" {
		http.NotFound(w, r)
		return
	}

	// Score the real visitor (direct hit — read IP/UA from the request).
	fp := fingerprint.Extract(r)
	if fp.Country == "" {
		fp.Country = geo.Country(fp.IP)
	}
	ja3 := firstHeader(r, "CF-JA3-Hash", "X-JA3-Hash", "X-JA3")
	ja4 := firstHeader(r, "CF-JA4", "X-JA4-Hash", "X-JA4")
	rate := h.st.RateIncr(ctx, "lrate:"+slug+":"+fp.IP, time.Minute)
	// A redirect is a single ad click, so accuracy beats shaving a few ms:
	// look the IP up live (cache-first, 24h) rather than only reading the cache,
	// so the provider's fraud score / abuse history is present on the first hit.
	linkIntel := h.lookupIP(ctx, fp.IP)
	iprate := h.st.RateIncr(ctx, "iprate:"+fp.IP, time.Minute) // global per-IP (#5)
	repeat := h.isRepeatOffender(ctx, fp.IP)                   // cross-surface memory (#4)
	badFP := h.corpusKnownBad(ctx, ja3, ja4, "")               // shared fingerprint corpus (#2)
	result := risk.Evaluate(risk.Input{
		KnownBot:            fp.IsBot,
		Automation:          fp.IsHeadless,
		Datacenter:          linkIntel.Datacenter,
		Proxy:               linkIntel.Proxy || linkIntel.VPN,
		NoFingerprint:       false,
		AbnormalRate:        rate > 40 || (ipRateLimit() > 0 && iprate > ipRateLimit()),
		BadJA3:              ja3 != "" && h.st.InSet(ctx, "ja3:blocklist", ja3),
		BadJA4:              ja4 != "" && h.st.InSet(ctx, "ja4:blocklist", ja4),
		IPBot:               linkIntel.BotStatus,
		RecentAbuse:         linkIntel.RecentAbuse,
		IPFraudScore:        linkIntel.FraudScore,
		RepeatOffender:      repeat,
		KnownBadFingerprint: badFP,
	})

	// A verified crawler — including an ad-network reviewer — must reach the
	// real destination, never a decoy: showing a reviewer a different page than
	// a human is textbook cloaking, and on an ad's landing URL it gets the ad
	// disapproved. Detected before the bot-memory write so Google's own IPs are
	// never poisoned into the shared corpus; ad reviewers are labeled to report.
	reviewerPlatform, verifiedCrawler := "", false
	if h.allowCrawlers {
		if _, platform, ok := crawler.VerifiedKind(ctx, fp.IP, fp.UserAgent); ok {
			verifiedCrawler = true
			result.Signals = append(result.Signals, "verified_crawler")
			if platform != "" {
				reviewerPlatform = platform
				result.Signals = append(result.Signals, "ad_reviewer")
			}
		}
	}
	// A link filters more eagerly than a page: known-bot UAs, automation tools,
	// and anything suspicious+ (risk >= 40) — but never a verified crawler.
	isBot := !verifiedCrawler && (fp.IsBot || fp.IsHeadless || result.Score >= 40)
	// A fetcher that names itself an email scanner or a link-preview bot is kept
	// out of the shared corpus, for the same reason Googlebot is: Microsoft,
	// Proofpoint and Mimecast scan from a small number of addresses that every
	// customer's mail passes through, so remembering one as a "bad IP" poisons
	// every other link and site in the platform. This is the string-only tier on
	// purpose — it runs for every click, and must not cost a DNS round trip.
	claimedScanner := false
	if h.allowScanners {
		_, claimedScanner = crawler.ScannerClaims(fp.UserAgent)
	}
	// Remember clear bots so every other link/site sees this IP as suspicious.
	if !verifiedCrawler && !claimedScanner && (result.Classification == "bot" || result.Classification == "fraud") {
		h.rememberBot(fp.IP)
		h.rememberBadFingerprint(fp.IP, ja3, ja4, "")
	}

	// Decide the outcome. Default: humans -> destination; bots -> the link's
	// bot handling (decoy / 404 / blank / through).
	dest := link.Destination
	mode := "allow" // allow | decoy | notfound | blank | redirect | block
	if isBot {
		switch link.BotAction {
		case "decoy", "notfound", "blank":
			mode = link.BotAction
		}
	}
	// Simple gates, all the same shape: an allow-list refuses anyone not named,
	// a block-list refuses anyone named. Kept as plain lists rather than rules
	// because "only mobile" shouldn't need a condition builder.
	listed := func(mode string, list []string, value string) bool {
		if mode != "allow" && mode != "block" {
			return false
		}
		found := false
		for _, v := range list {
			if value != "" && strings.EqualFold(v, value) {
				found = true
				break
			}
		}
		return (mode == "allow" && !found) || (mode == "block" && found)
	}
	refuse := func() {
		isBot = true
		switch link.BotAction {
		case "decoy", "notfound", "blank":
			mode = link.BotAction
		default:
			mode = "notfound"
		}
	}
	if listed(link.DeviceMode, link.Devices, fp.Device) ||
		listed(link.OSMode, link.OSList, fp.OS) ||
		(link.MaxRisk > 0 && result.Score >= link.MaxRisk) {
		refuse()
	}

	// Country gate. Runs before the VPN check and before any rules: if the
	// visitor isn't allowed in from where they are, nothing else matters.
	// An unknown country (no geo match) is treated as "not on the list" for an
	// allow-list, which is the safe reading of "only these countries".
	if listed(link.CountryMode, link.Countries, fp.Country) {
		refuse()
	}

	// VPN / proxy / RDP-datacenter blocking. Treated as bot traffic rather than a
	// hard 403 so the visitor sees the same decoy or 404 as any other bot and
	// isn't told what gave them away. "Send them through too" is not a sensible
	// outcome for someone who explicitly asked to block these, so fall back to a 404.
	if (link.BlockVPN && linkIntel.flagged()) ||
		(link.BlockDatacenter && linkIntel.Datacenter) {
		isBot = true
		switch link.BotAction {
		case "decoy", "notfound", "blank":
			mode = link.BotAction
		default:
			mode = "notfound"
		}
	}

	// If a website is attached, its Traffic Rules + IP allow/deny take precedence
	// — granular control (country/device/OS/risk/JA3). Falls back to bot handling.
	// Rules attached to the redirect itself win over an attached website's,
	// because they were set for this link specifically. A redirect-only user
	// has no website at all, so this is their only way to filter by country,
	// device or OS.
	ruleSrc := link.Rules
	if ruleSrc == "" && link.TID != "" {
		ruleSrc = h.st.GetRules(ctx, link.TID)
	}
	if ruleSrc != "" {
		intel := linkIntel
		action, _, redirect := rules.Evaluate(rules.Parse(ruleSrc), rules.Event{
			RiskScore: result.Score, Rate: int(rate),
			Fields: map[string]string{
				"classification": result.Classification, "country": fp.Country,
				"device": fp.Device, "browser": fp.Browser, "os": fp.OS,
				"is_bot":          boolStr(fp.IsBot),
				"is_proxy":        boolStr(intel.flagged()),
				"is_vpn":          boolStr(intel.VPN),
				"is_datacenter":   boolStr(intel.Datacenter),
				"isp":             intel.ISP,
				"asn":             intel.ASN,
				"connection_type": intel.ConnType,
				"is_mobile":       boolStr(intel.Mobile || fp.Device == "mobile"),
				"browser_version": fp.BrowserVersion,
				"os_version":      fp.OSVersion,
				"language":        fp.Language,
				"ja3":             ja3,
				"ja4":             ja4,
			},
		})
		if link.TID != "" {
			switch ipfilter.Match(ipfilter.Parse(h.st.GetIPFilter(ctx, link.TID)), fp.IP) {
			case ipfilter.Allow:
				action, redirect = "allow", ""
			case ipfilter.Deny:
				action, redirect = "block", ""
			}
		}
		switch action {
		case "block":
			mode = "block"
		case "redirect":
			if redirect = httpURLOnly(redirect); redirect != "" {
				mode, dest = "redirect", redirect
			}
		}
	}

	// Human check. Only stands between a visitor and the destination when we
	// were going to let them through anyway — a bot already has its own
	// outcome, and re-checking it here would just leak that it was detected.
	if (mode == "allow" || mode == "redirect") && !challengePassed(r) {
		if link.DeepCheck {
			mode = "deepcheck" // silent browser check, no user interaction
		} else if link.Challenge {
			mode = "challenge"
		}
	}

	// THE anti-cloaking chokepoint. Applied last, after every gate, rule and
	// check above, because each of them can independently turn a crawler away.
	// Guarding only `isBot` (where verifiedCrawler was first consulted) covers
	// the risk-score path and nothing else: the country gate, the device/OS
	// gate, the risk ceiling, the rules, the challenge — and above all
	// block_datacenter, which matches EVERY crawler there is, since Googlebot
	// and AdsBot all run from datacenter ranges. Any of those could serve a
	// reviewer a decoy while a human got the destination, which is cloaking.
	// Email-security scanners and link-preview fetchers are folded into the same
	// chokepoint, because the failure they cause is worse than a Safe Browsing
	// flag and far faster to arrive.
	//
	// A link that travels in an email is fetched before any human sees it: by
	// the sending platform, by the receiving gateway (Microsoft Defender for
	// Office 365 rewrites and fetches every URL in every message; so do
	// Proofpoint, Mimecast, Barracuda, Cisco and the rest), and by the mail
	// client drawing a preview. None of them is a browser, all of them come from
	// datacenter ranges, and most send no useful user-agent — so by the time
	// execution reaches here the engine has scored them as bots and `mode` is a
	// 404, a 403, a blank body, a decoy or a JavaScript interstitial, while a
	// human gets a 302 to the real destination.
	//
	// A mail gateway does not read that as traffic filtering. A shortened URL
	// that answers the scanner differently from the browser is the textbook
	// signature of a malicious redirect, so the message is refused at SMTP
	// instead of being filed as spam — which is why the recipient sees nothing
	// at all, not even in junk, and why the same letter arrives the moment the
	// customer swaps our short link for their own long URL.
	//
	// Done lazily, and only when the engine was about to serve something other
	// than the real destination: a visitor already being allowed through needs no
	// decision here, so a genuine human click never pays for the DNS lookup.
	if h.allowScanners && !verifiedCrawler && mode != "allow" && mode != "redirect" {
		// Its own context, not the 400ms request budget: this is only reached
		// for traffic that is about to be turned away, nothing latency-sensitive
		// is waiting, and getting the answer wrong costs the customer a whole
		// mailing list.
		sctx, scancel := context.WithTimeout(context.Background(), 900*time.Millisecond)
		if vendor, ok := crawler.VerifiedScanner(sctx, fp.IP, fp.UserAgent,
			h.trustScannerUA, true); ok {
			verifiedCrawler = true
			// Recorded in the click's signals (which are persisted), so a
			// customer looking at an unexpected click can see it was their
			// recipient's mail gateway and not a human opening the link.
			result.Signals = append(result.Signals, "link_scanner", "scanner:"+vendor)
		}
		scancel()
	}

	mode, dest = enforceCrawlerPolicy(verifiedCrawler, mode, dest, link.Destination)

	sigJSON, _ := json.Marshal(result.Signals)
	go h.st.EmitTraffic(context.Background(), map[string]any{
		// org travels alongside site_id: a redirect with no website still has an
		// owner, and its clicks must land somewhere rather than being dropped.
		"site_id": link.TID, "org": link.Org, "visitor_id": "click:" + fp.IP, "session_id": "",
		"type": "click", "slug": slug, "url": link.Destination,
		"ip": fp.IP, "country": fp.Country, "device": fp.Device, "browser": fp.Browser, "os": fp.OS,
		"ua": fp.UserAgent, "is_headless": boolStr(fp.IsHeadless),
		"risk_score": result.Score, "classification": result.Classification,
		"confidence": fmt.Sprintf("%.2f", result.Confidence), "signals": string(sigJSON),
		"ja3": ja3,
		"ja4": ja4, "action": mode, "tag": "", "redirect_url": "",
		"reviewer": boolStr(reviewerPlatform != ""), "reviewer_platform": reviewerPlatform,
	})

	switch mode {
	case "deepcheck":
		writeDeepCheckPage(w, slug)
	case "challenge":
		writeChallengePage(w, slug, r.URL.RawQuery, link.ChallengeStyle)
	case "block":
		w.WriteHeader(http.StatusForbidden)
		w.Write([]byte("Access denied"))
	case "notfound":
		http.NotFound(w, r)
	case "blank":
		w.WriteHeader(http.StatusOK) // quietly nothing
	case "decoy":
		if httpURLOnly(link.DecoyURL) != "" {
			http.Redirect(w, r, link.DecoyURL, http.StatusFound)
		} else {
			http.NotFound(w, r)
		}
	default: // "allow" (human -> destination) or "redirect"
		out := dest
		if link.ForwardQS {
			out = mergeQuery(out, r.URL.RawQuery, link.ForwardKeys)
		}
		// NB: the traffic event above logs link.Destination, never `out` — the
		// forwarded params can carry PII (survey links commonly hold an email)
		// and that has no business sitting in the click log.
		if httpURLOnly(out) == "" {
			http.NotFound(w, r) // never send a visitor anywhere but an http(s) URL
			return
		}
		http.Redirect(w, r, out, http.StatusFound)
	}
}

// enforceCrawlerPolicy applies the one rule that keeps this a traffic-quality
// product rather than a cloaker: a forward-confirmed search or ad-review
// crawler is served exactly what a human is served.
//
// Verification is the hard part and lives in internal/crawler (forward-confirmed
// reverse DNS — a spoofed "Googlebot" user-agent never gets here). By the time
// a decision reaches this function the question is already settled, so the rule
// itself is one line. Keeping it as a named function is the point: the
// invariant has one home, it can be tested exhaustively against every outcome
// the engine can produce, and a new gate added upstream cannot quietly escape
// it as long as this stays the last word.
//
// It returns the real destination as well as the mode, because several paths
// rewrite `dest` on their way to turning a visitor away (a rule's redirect
// target, a decoy URL); restoring the mode without the destination would send
// the crawler to the wrong place.
func enforceCrawlerPolicy(verified bool, mode, dest, destination string) (string, string) {
	if !verified {
		return mode, dest
	}
	return "allow", destination
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func boolStr(b bool) string {
	if b {
		return "1"
	}
	return "0"
}

// bhInt/bhStr read one field from a possibly-nil behaviour block, so the emitted
// event carries explicit "unknown" values (-1 / "") rather than a partial row
// when no behaviour was collected (e.g. on the pageview).
func bhInt(b *BH, get func(*BH) int) int {
	if b == nil {
		return -1
	}
	return get(b)
}

func bhStr(b *BH, get func(*BH) string) string {
	if b == nil {
		return ""
	}
	return get(b)
}

// firstHeader returns the first non-empty value among the given header names.
func firstHeader(r *http.Request, names ...string) string {
	for _, n := range names {
		if v := strings.TrimSpace(r.Header.Get(n)); v != "" {
			return v
		}
	}
	return ""
}

// urlPath extracts just the path ("/admin") from a full URL, for Folder Guard
// rules that match on the URL path. Falls back to the raw value.
func urlPath(raw string) string {
	if raw == "" {
		return ""
	}
	if u, err := url.Parse(raw); err == nil && u.Path != "" {
		return u.Path
	}
	return raw
}

// mergeQuery folds the short link's own query string into the destination, so a
// personalised link (…/abc?rid=8842) lands on the form with its tracking intact.
// Incoming values win over defaults already on the destination. Capped, because
// the query arrives from whoever clicked the link.
// `only` is an allow-list of parameter names; empty forwards everything.
// --- IP intelligence, on demand -----------------------------------------
// The Django worker enriches IPs after the fact, which is fine for page
// traffic but useless for a redirect: most short links see one click per IP,
// so by the time the set is populated the visitor has already been sent
// through. When a link asks for VPN blocking we therefore resolve the IP on
// the spot — cache first (shared with Django), then a short live lookup.

type ipIntel struct {
	Proxy       bool   `json:"proxy"`
	VPN         bool   `json:"vpn"`
	Datacenter  bool   `json:"datacenter"`
	ISP         string `json:"isp,omitempty"`
	ASN         string `json:"asn,omitempty"`
	ConnType    string `json:"conn_type,omitempty"` // Residential | Corporate | Mobile | Data Center | ...
	Mobile      bool   `json:"mobile,omitempty"`
	FraudScore  int    `json:"fraud_score,omitempty"` // provider fraud score 0..100
	RecentAbuse bool   `json:"recent_abuse,omitempty"`
	BotStatus   bool   `json:"bot_status,omitempty"`
}

func (i ipIntel) flagged() bool { return i.Proxy || i.VPN || i.Datacenter }

// intelHTTPTimeout bounds the provider call itself.
//
// This was a flat 700ms. proxycheck with vpn=3&asn=1&risk=1 is a heavy query
// and regularly needs longer than that, and when it did the call returned a
// transport error, lookupIP failed open, and the visitor walked straight
// through a "block VPN" rule. Nothing logged it — the err!=nil branch below
// was silent — so a provider timing out was indistinguishable from a provider
// saying "this address is clean". That is why the rule looked correct and the
// VPN traffic kept arriving.
func intelHTTPTimeout() time.Duration {
	if v := env("IP_INTEL_HTTP_MS", ""); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n > 0 {
			return time.Duration(n) * time.Millisecond
		}
	}
	return 1500 * time.Millisecond
}

var intelClient = &http.Client{Timeout: intelHTTPTimeout()}

// --- Cross-surface bot memory (#4) + per-IP global rate (#5) ------------------

func botmemTTL() time.Duration {
	days := 7
	if v := env("BOTMEM_TTL_DAYS", ""); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n > 0 {
			days = n
		}
	}
	return time.Duration(days) * 24 * time.Hour
}

// rememberBot records an IP that was just classified as a clear bot, so any
// other link or protected site treats it as suspicious next time. Fire-and-
// forget; the memory expires on its own.
func (h *handler) rememberBot(ip string) {
	if ip == "" {
		return
	}
	go h.st.SetEx(context.Background(), "botmem:"+ip, "1", botmemTTL())
}

// isRepeatOffender reports whether this IP was caught as a bot recently.
func (h *handler) isRepeatOffender(ctx context.Context, ip string) bool {
	return ip != "" && h.st.GetStr(ctx, "botmem:"+ip) != ""
}

// corpusBadIPThreshold is how many DISTINCT confirmed-bad IPs must have carried
// a fingerprint before the shared corpus treats it as automation. Above 1 by
// design: a legit fingerprint shared with one unlucky bad IP must never be
// enough to flag every real user who shares it.
func corpusBadIPThreshold() int64 {
	n := int64(3)
	if v := env("CORPUS_BAD_IP_THRESHOLD", ""); v != "" {
		if x, err := strconv.Atoi(v); err == nil && x > 1 {
			n = int64(x)
		}
	}
	return n
}

// rememberBadFingerprint files a confirmed-bad IP under the fingerprints it used,
// feeding the cross-customer corpus. Fire-and-forget, off the hot path.
func (h *handler) rememberBadFingerprint(ip, ja3, ja4, fpHash string) {
	if ip == "" || (ja3 == "" && ja4 == "" && fpHash == "") {
		return
	}
	go h.st.RecordBadFingerprint(context.Background(), ip, ja3, ja4, fpHash, botmemTTL())
}

// corpusKnownBad reports whether any of this visitor's fingerprints has been
// seen across enough distinct confirmed-bad IPs to be corroborated automation.
func (h *handler) corpusKnownBad(ctx context.Context, ja3, ja4, fpHash string) bool {
	if ja3 == "" && ja4 == "" && fpHash == "" {
		return false
	}
	return h.st.FingerprintBadIPs(ctx, ja3, ja4, fpHash) >= corpusBadIPThreshold()
}

// ipRateLimit is the per-minute cap on one IP's requests ACROSS every link and
// site — catches an IP that stays under each link's own limit by spreading
// itself thin. 0 disables it.
func ipRateLimit() int64 {
	if v := env("IP_RATE_PER_MIN", ""); v != "" {
		if n, err := strconv.Atoi(v); err == nil {
			return int64(n)
		}
	}
	return 120
}

// resolveIntel returns what we know about an IP, looking it up synchronously
// when the site's own rules depend on the answer.
//
// The default path stays cache-plus-background-warm, because most sites don't
// filter on IP intelligence and shouldn't pay a provider round-trip to find
// that out. But a site WITH such a rule needs the answer now: judging the first
// request from an unseen IP against empty intel is what let a VPN visitor
// through the rule that was meant to stop them.
//
// Bounded and fail-open. If the provider is slow or down we proceed with
// whatever the cache held, exactly as before — a visitor must never be left
// waiting on a third party.
func (h *handler) resolveIntel(ctx context.Context, ip string, known ipIntel, ruleSet []rules.Rule) ipIntel {
	if ip == "" || !rules.NeedsIntel(ruleSet) {
		intelTrace(ip, "SKIPPED: no rule on this site tests an IP-intelligence field "+
			"(rules loaded: %d)", len(ruleSet))
		return known
	}
	// Already answered by the cache: nothing to wait for.
	if known.ISP != "" || known.flagged() {
		intelTrace(ip, "cache hit: vpn=%v proxy=%v datacenter=%v isp=%q",
			known.VPN, known.Proxy, known.Datacenter, known.ISP)
		return known
	}
	if !intelProviderConfigured() {
		intelTrace(ip, "SKIPPED: IP_INTEL_PROVIDER/key not configured in this container")
		return known
	}
	// Deliberately NOT derived from ctx.
	//
	// The caller's context is the 150ms risk-scoring budget, and a child
	// context cannot outlive its parent — so this lookup, nominally allowed
	// 600ms, actually died at 150ms. Everything downstream then failed on an
	// already-expired deadline: the intel CACHE READ returned nothing, so every
	// visitor looked uncached, and the cache WRITE was dropped, so the answer
	// was never stored. The result was a fresh provider query on literally
	// every request — which is what burned a 1,000/day allowance, and once that
	// allowance was gone the provider returned "denied", intel came back empty,
	// and a "block VPN" rule matched nothing at all.
	lctx, cancel := context.WithTimeout(context.Background(), intelSyncTimeout())
	defer cancel()
	got := h.lookupIP(lctx, ip)
	intelTrace(ip, "provider answered: vpn=%v proxy=%v datacenter=%v isp=%q risk=%d",
		got.VPN, got.Proxy, got.Datacenter, got.ISP, got.FraudScore)
	if got.ISP != "" || got.flagged() {
		return got
	}
	// Reached only when the provider gave us nothing usable. Silent until now,
	// which is why "the VPN rule does not fire" was impossible to tell apart
	// from "the provider says this address is clean".
	intelTrace(ip, "provider returned NOTHING usable — rules on is_vpn/is_proxy/"+
		"is_datacenter cannot match this visitor")
	return known
}

// intelTrace logs one line per decision about where the IP intelligence came
// from, or why it never arrived. Off unless IP_INTEL_DEBUG is set, because it
// is one line per request; on, it turns a day of inference into a single visit.
func intelTrace(ip, format string, args ...any) {
	if env("IP_INTEL_DEBUG", "") == "" {
		return
	}
	log.Printf("ipintel[%s]: %s", ip, fmt.Sprintf(format, args...))
}

// IP-intelligence flags, as per-IP keys with a TTL rather than members of a
// permanent Redis set.
//
// They used to be SAdd'd into "ipintel:proxy" / "ipintel:datacenter", which
// have no expiry — so an address stayed flagged forever while the detailed
// record beside it expired after 24h. Residential and mobile addresses are
// reassigned constantly, so an IP that was a VPN exit last month permanently
// turned away whichever real customer holds it today. That is the "real users
// sometimes get the decoy" report.
//
// A key per IP lets Redis expire them individually, which a set cannot do.
func intelFlagKey(kind, ip string) string { return "ipintel:flag:" + kind + ":" + ip }

// intelFlagTTL is how long a coarse proxy/datacenter flag is trusted. Long
// enough to be worth caching across sessions, short enough that a reassigned
// address clears without anyone intervening.
func intelFlagTTL() time.Duration {
	if v := env("IP_INTEL_FLAG_DAYS", ""); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n > 0 {
			return time.Duration(n) * 24 * time.Hour
		}
	}
	return 7 * 24 * time.Hour
}

func (h *handler) hasIntelFlag(ctx context.Context, kind, ip string) bool {
	return h.st.GetStr(ctx, intelFlagKey(kind, ip)) != ""
}

func (h *handler) setIntelFlag(ctx context.Context, kind, ip string) {
	h.st.SetEx(ctx, intelFlagKey(kind, ip), "1", intelFlagTTL())
}

// intelSyncTimeout caps how long a decision may wait on the IP-intelligence
// provider.
//
// MUST stay comfortably below the tracker's strict-mode reveal timer (1800ms,
// see revealTimer in tracker.js) with room for a round trip. The two were both
// 1200ms, which meant a decision that used the full lookup budget could not
// physically reach the browser before the page had already been revealed: the
// visitor saw the content, and a blocked one was redirected a moment later —
// which looks exactly like the protection not working. A fresh private window
// made it near-certain, having neither a cached tracker nor a warm connection.
//
// 600ms is generous for proxycheck, which typically answers in well under 200.
// shieldTimeout is the whole budget for a server-side decision (/v1/decide and
// /v1/guard).
//
// DERIVED from intelSyncTimeout rather than written as its own number. These
// were a flat 300ms while the intel lookup inside wanted 600ms, and a child
// context cannot outlive its parent — so the lookup was silently cut short and
// a cold IP came back with no proxy/VPN data on the one path customers are told
// is the reliable one. Two independent constants that have to stay in step is
// the same mistake as the reveal timer; deriving one from the other is the fix.
//
// The headroom covers Redis, geo and scoring, which are all local and fast.
func shieldTimeout() time.Duration {
	return intelSyncTimeout() + 350*time.Millisecond
}

func intelSyncTimeout() time.Duration {
	if v := env("IP_INTEL_SYNC_MS", ""); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n > 0 {
			return time.Duration(n) * time.Millisecond
		}
	}
	return 600 * time.Millisecond
}

// warmIntel enriches an IP's record (ISP/ASN/connection type) in the background
// when it isn't cached yet, so the hot path never blocks on the provider. The
// lookup is cache-first and 24h-cached, so a busy IP is fetched at most once a
// day. Fire-and-forget: a failure just means we try again next time.
func (h *handler) warmIntel(ip string, alreadyKnown bool) {
	if ip == "" || alreadyKnown {
		return
	}
	// Any configured provider, not just IPQualityScore.
	//
	// This used to require IP_INTEL_PROVIDER=ipqualityscore AND an IPQS key,
	// which was written when IPQS was the only provider and never revisited
	// when proxycheck was added. On a proxycheck deployment it returned here
	// every time, so the intel cache was never filled from the hot path —
	// and knownIntel(), which only READS that cache, therefore reported every
	// visitor as not-proxy. A "Proxy / VPN / Datacenter is Yes" rule could
	// never match on a website, while short links were unaffected because they
	// call lookupIP synchronously. That is exactly the shape of the bug that
	// was reported: VPN traffic sailing past a rule that looked correct.
	if !intelProviderConfigured() {
		return
	}
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
		defer cancel()
		h.lookupIP(ctx, ip)
	}()
}

// intelProviderConfigured reports whether a provider AND its key are present.
// Kept next to lookupIP's dispatch so the two stay in step: every provider
// added to that switch must be added here, or the warmer silently stops.
func intelProviderConfigured() bool {
	switch strings.ToLower(env("IP_INTEL_PROVIDER", "")) {
	case "ipqualityscore":
		return env("IPQUALITYSCORE_KEY", "") != ""
	case "proxycheck":
		return env("PROXYCHECK_KEY", "") != ""
	}
	return false
}

// inflightLookup is one provider call that other callers can wait on.
type inflightLookup struct {
	wg  sync.WaitGroup
	val ipIntel
}

var (
	inflightMu sync.Mutex
	inflight   = map[string]*inflightLookup{}
)

// dedupeLookup runs fn once per address at a time; callers arriving while it is
// in flight wait for that same answer instead of starting their own.
//
// This is a correctness fix, not an optimisation. See the comment at the call
// site: a rate-limited provider refuses the second of two simultaneous queries,
// and the caller that gets refused ends up with no intelligence at all.
func dedupeLookup(ip string, fn func() ipIntel) ipIntel {
	inflightMu.Lock()
	if c, ok := inflight[ip]; ok {
		inflightMu.Unlock()
		c.wg.Wait() // happens-before: c.val is fully written when Wait returns
		return c.val
	}
	c := &inflightLookup{}
	c.wg.Add(1)
	inflight[ip] = c
	inflightMu.Unlock()

	c.val = fn()

	// Remove before Done so a caller arriving after this point starts a fresh
	// lookup rather than joining one that has already finished.
	inflightMu.Lock()
	delete(inflight, ip)
	inflightMu.Unlock()
	c.wg.Done()
	return c.val
}

func (h *handler) lookupIP(ctx context.Context, ip string) ipIntel {
	var out ipIntel
	if ip == "" {
		return out
	}
	key := "ipintel:cache:" + ip
	// Redis gets its own short budget rather than the caller's.
	//
	// Redis is local and answers in well under a millisecond; the thing it must
	// never inherit is a deadline that is already spent. When it did, a cached
	// answer read as a miss and a fresh answer was never written back, so the
	// cache did nothing at all and every visitor cost a provider query.
	sctx, scancel := context.WithTimeout(context.Background(), 300*time.Millisecond)
	defer scancel()
	// Cache first: it holds the full record (ISP/ASN/connection type), which the
	// proxy/datacenter sets don't — so checking the sets first would throw that
	// detail away for any IP we've already flagged.
	if raw := h.st.GetStr(sctx, key); raw != "" {
		json.Unmarshal([]byte(raw), &out)
		if h.hasIntelFlag(sctx, "datacenter", ip) {
			out.Datacenter = true
		}
		if h.hasIntelFlag(sctx, "proxy", ip) {
			out.Proxy = true
		}
		return out
	}
	// One provider call per address at a time.
	//
	// The tracker sends more than one request per page load, so two requests
	// for the same visitor routinely arrive together, both miss the cold cache
	// and both query the provider. On a rate-limited plan the second is refused
	// and returns empty — leaving that request with NO intelligence, so a
	// "block VPN" rule has nothing to match and the visitor is let through.
	// Live traffic showed it on one address a second apart:
	//
	//   18:55:46  provider answered: proxy=true datacenter=true risk=66
	//   18:55:47  provider returned NOTHING usable
	//
	// The first caller does the work and the rest wait for its answer, which
	// removes that failure and roughly halves the queries we pay for.
	return dedupeLookup(ip, func() ipIntel {
		// Re-check the cache: a lookup that completed while we were queued has
		// already written it, and buying the same answer twice is the thing
		// this whole function exists to avoid.
		if raw := h.st.GetStr(sctx, key); raw != "" {
			var cached ipIntel
			if json.Unmarshal([]byte(raw), &cached) == nil {
				return cached
			}
		}
		// Dispatch to whichever IP-intelligence provider is configured. Both map
		// into the same ipIntel shape, so the rest of the engine is provider-blind.
		var res ipIntel
		var ok bool
		switch strings.ToLower(env("IP_INTEL_PROVIDER", "")) {
		case "ipqualityscore":
			res, ok = fetchIPQS(ip)
		case "proxycheck":
			res, ok = fetchProxycheck(ip)
		default:
			return ipIntel{} // no provider configured
		}
		if !ok {
			return ipIntel{} // fail open: a bad/slow lookup never holds a visitor up
		}
		// Share the answer with Django's cache and sets, same keys and shape.
		// On sctx, not ctx: the write is the whole point of having paid for the
		// lookup, and dropping it because the caller's budget ran out is how one
		// query per visitor became one query per request.
		if b, err := json.Marshal(res); err == nil {
			h.st.SetEx(sctx, key, string(b), 24*time.Hour)
		}
		if res.Datacenter {
			h.setIntelFlag(sctx, "datacenter", ip)
		}
		if res.Proxy || res.VPN {
			h.setIntelFlag(sctx, "proxy", ip)
		}
		return res
	})
}

// fetchIPQS queries IPQualityScore. ok=false on any error or unsuccessful body.
func fetchIPQS(ip string) (ipIntel, bool) {
	apiKey := env("IPQUALITYSCORE_KEY", "")
	if apiKey == "" {
		return ipIntel{}, false
	}
	resp, err := intelClient.Get("https://ipqualityscore.com/api/json/ip/" +
		url.PathEscape(apiKey) + "/" + url.PathEscape(ip))
	if err != nil {
		return ipIntel{}, false
	}
	defer resp.Body.Close()
	var d struct {
		Success        bool   `json:"success"`
		Proxy          bool   `json:"proxy"`
		VPN            bool   `json:"vpn"`
		Tor            bool   `json:"tor"`
		Mobile         bool   `json:"mobile"`
		ConnectionType string `json:"connection_type"`
		ISP            string `json:"ISP"`
		ASN            int    `json:"ASN"`
		FraudScore     int    `json:"fraud_score"`
		RecentAbuse    bool   `json:"recent_abuse"`
		BotStatus      bool   `json:"bot_status"`
	}
	if json.NewDecoder(io.LimitReader(resp.Body, 1<<16)).Decode(&d) != nil || !d.Success {
		return ipIntel{}, false
	}
	out := ipIntel{
		Proxy: d.Proxy, VPN: d.VPN || d.Tor, Datacenter: d.ConnectionType == "Data Center",
		ISP: d.ISP, ConnType: d.ConnectionType, Mobile: d.Mobile,
		FraudScore: d.FraudScore, RecentAbuse: d.RecentAbuse, BotStatus: d.BotStatus,
	}
	if d.ASN > 0 {
		out.ASN = strconv.Itoa(d.ASN)
	}
	return out, true
}

// fetchProxycheck queries proxycheck.io (generous free tier) and maps its
// answer onto the same signals. It reports proxy/VPN and a risk score directly;
// datacenter/hosting is inferred (a non-VPN proxy is almost always hosting),
// and connection_type is normalised to the same words IPQS uses so existing
// rules keep working.
func fetchProxycheck(ip string) (ipIntel, bool) {
	apiKey := env("PROXYCHECK_KEY", "")
	if apiKey == "" {
		return ipIntel{}, false
	}
	resp, err := intelClient.Get("https://proxycheck.io/v2/" + url.PathEscape(ip) +
		"?key=" + url.QueryEscape(apiKey) + "&vpn=3&asn=1&risk=1")
	if err != nil {
		// Never silent. A timeout here means this visitor is about to be let
		// through unchecked, which on a site with a VPN rule is the single
		// most expensive thing this engine can do quietly.
		log.Printf("ipintel: proxycheck lookup FAILED for %s (%v)"+
			" — this visitor is being allowed through unchecked", ip, err)
		return ipIntel{}, false
	}
	defer resp.Body.Close()
	var raw map[string]json.RawMessage
	if json.NewDecoder(io.LimitReader(resp.Body, 1<<16)).Decode(&raw) != nil {
		return ipIntel{}, false
	}
	var status string
	if s, okS := raw["status"]; okS {
		_ = json.Unmarshal(s, &status)
	}
	if status != "ok" {
		// "denied" is what proxycheck returns once the daily query allowance is
		// spent. Failing open is right — a visitor must never wait on a third
		// party — but failing open SILENTLY means every VPN sails through and
		// the dashboard looks identical to a working day. Logged so the cause
		// is one grep away instead of a fortnight of guessing.
		var message string
		if m, okM := raw["message"]; okM {
			_ = json.Unmarshal(m, &message)
		}
		log.Printf("ipintel: proxycheck refused the lookup (status=%q message=%q)"+
			" — traffic is being allowed through unchecked", status, message)
		return ipIntel{}, false
	}
	rec, okR := raw[ip]
	if !okR {
		return ipIntel{}, false
	}
	var d struct {
		Proxy    string `json:"proxy"`
		VPN      string `json:"vpn"`
		Type     string `json:"type"`
		Provider string `json:"provider"`
		ASN      string `json:"asn"`
		Risk     int    `json:"risk"`
	}
	if json.Unmarshal(rec, &d) != nil {
		return ipIntel{}, false
	}
	return mapProxycheck(d.Proxy, d.VPN, d.Type, d.Provider, d.ASN, d.Risk), true
}

// mapProxycheck normalises a proxycheck.io record onto our provider-blind
// signals. Pure, so the mapping is unit-tested without any network.
func mapProxycheck(proxyField, vpnField, typ, provider, asn string, risk int) ipIntel {
	proxy := strings.EqualFold(proxyField, "yes")
	t := strings.ToLower(typ)
	// proxycheck answers the &vpn=3 flag in its OWN "vpn" field, and that field
	// is authoritative. We only ever read "type" — which a VPN-only answer does
	// not include at all. So a reply that said, in plain words,
	//
	//     "proxy": "no",  "vpn": "yes",  "provider": "WorldStream B.V."
	//
	// mapped to completely clean intel: is_vpn false, is_proxy false,
	// is_datacenter false. A "block VPN" rule could never match it. Whether a
	// VPN visitor was stopped came down to whether their risk score happened to
	// cross some other threshold, which is exactly why blocking looked random
	// and why customers reported VPN traffic walking through a correct rule.
	vpn := strings.EqualFold(vpnField, "yes") ||
		strings.Contains(t, "vpn") || strings.Contains(t, "tor")
	mobile := strings.Contains(t, "mobile") || strings.Contains(t, "wireless")
	// Hosting is hosting whether or not the provider also calls it a proxy.
	//
	// This used to be `proxy && !vpn` alone, which meant an address proxycheck
	// typed as "Hosting" but did not flag as a proxy — an ordinary VPS, the
	// kind someone runs an RDP session from — came back datacenter=false, and a
	// "Datacenter / RDP is Yes" rule never fired on it.
	hosting := strings.Contains(t, "hosting") || strings.Contains(t, "datacenter") ||
		strings.Contains(t, "data center") || strings.Contains(t, "server")
	datacenter := hosting || (proxy && !vpn)
	// Normalise proxycheck's type words to the same vocabulary IPQS uses, so a
	// connection_type rule written for one provider still matches on the other.
	conn := "Residential"
	switch {
	case vpn:
		conn = "VPN"
	case datacenter:
		conn = "Data Center"
	case strings.Contains(t, "tor"):
		conn = "VPN"
	case mobile:
		conn = "Mobile"
	case strings.Contains(t, "business") || strings.Contains(t, "corporate") || strings.Contains(t, "organization"):
		conn = "Corporate"
	case strings.Contains(t, "residential"):
		conn = "Residential"
	}
	return ipIntel{
		Proxy: proxy, VPN: vpn, Datacenter: datacenter, Mobile: mobile,
		ISP: provider, ASN: strings.TrimPrefix(strings.ToUpper(asn), "AS"),
		ConnType: conn, FraudScore: risk,
	}
}

// knownIntel reports what we already know about an IP without going to the
// network: the cache Django and lookupIP both write, then the coarse sets.
// Used to fill the rule fields, so evaluating a rule never adds latency.
func (h *handler) knownIntel(ctx context.Context, ip string) ipIntel {
	var out ipIntel
	if ip == "" {
		return out
	}
	if raw := h.st.GetStr(ctx, "ipintel:cache:"+ip); raw != "" {
		json.Unmarshal([]byte(raw), &out)
	}
	// The flags can only say "proxy-ish" or "datacenter", never VPN specifically.
	if h.hasIntelFlag(ctx, "datacenter", ip) {
		out.Datacenter = true
	}
	if h.hasIntelFlag(ctx, "proxy", ip) {
		out.Proxy = true
	}
	return out
}

func mergeQuery(dest, raw string, only []string) string {
	if raw == "" || len(raw) > 2048 {
		return dest
	}
	in, err := url.ParseQuery(raw)
	if err != nil || len(in) == 0 {
		return dest
	}
	u, err := url.Parse(dest)
	if err != nil {
		return dest
	}
	var allow map[string]bool
	if len(only) > 0 {
		allow = make(map[string]bool, len(only))
		for _, k := range only {
			allow[k] = true
		}
	}
	q := u.Query()
	for k, vs := range in {
		if allow != nil && !allow[k] {
			continue // not on the list — drop it rather than pass it on
		}
		if len(vs) > 0 {
			q.Set(k, vs[0])
		}
	}
	// Keep "@" literal instead of %40. It's valid in a query value (RFC 3986),
	// and some destinations key off an email address and match it literally.
	u.RawQuery = strings.ReplaceAll(q.Encode(), "%40", "@")
	return u.String()
}

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

// --- Human check ("click to continue") ---------------------------------
// A link with challenge=true shows an interstitial to visitors we would
// otherwise send straight through. Bots already get bot_action, so this is
// aimed at the automation the scorer missed: anything that can't run JS or
// won't click never reaches the destination.
//
// Passing sets a short-lived signed cookie, so a real visitor is asked once
// rather than on every click. The signature is keyed on the app secret, so
// the cookie can't be forged or lifted from one visitor's browser and reused
// past its expiry.

const challengeCookie = "tnb_hc"

// --- Deep check (silent "checking your browser" interstitial) -----------------

// signLCheck ties a deep-check page to one slug for a short window, so the
// /v1/lcheck endpoint can't be driven for arbitrary slugs. It's a bound, not the
// security itself — the endpoint re-scores the visitor regardless.
func signLCheck(slug string, exp int64) string {
	return fmt.Sprintf("%d.%s", exp, sign("lc|"+slug, exp))
}

func lcheckValid(slug, token string) bool {
	parts := strings.SplitN(token, ".", 2)
	if len(parts) != 2 {
		return false
	}
	var exp int64
	if _, err := fmt.Sscanf(parts[0], "%d", &exp); err != nil {
		return false
	}
	if time.Now().Unix() > exp {
		return false
	}
	return hmac.Equal([]byte(signLCheck(slug, exp)), []byte(token))
}

// clientBotSignals reads the two verdict-moving flags out of a posted browser
// fingerprint: webdriver, and "headless-like" when two or more anomaly flags
// are present (same threshold the tracker path uses). Pure and nil-safe.
func clientBotSignals(fp *FP) (webdriver, headlessFP bool) {
	if fp == nil {
		return false, false
	}
	return fp.Webdriver, len(fp.Flags) >= 2
}

func hostOf(r *http.Request) string {
	host := r.Host
	if i := strings.IndexByte(host, ':'); i >= 0 {
		host = host[:i]
	}
	return strings.ToLower(host)
}

// POST /v1/lcheck — the deep-check verdict. The interstitial posts a browser
// fingerprint; we re-score WITH those client-side signals (the ones a bare
// redirect can't see) and either let the visitor through (set the pass cookie,
// tell the page to reload) or hand back the link's bot handling.
func (h *handler) lcheck(w http.ResponseWriter, r *http.Request) {
	cors(w)
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	var body struct {
		Slug  string `json:"slug"`
		Token string `json:"token"`
		FP    *FP    `json:"fp"`
	}
	if err := json.NewDecoder(io.LimitReader(r.Body, 32*1024)).Decode(&body); err != nil || body.Slug == "" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"action": "notfound"})
		return
	}
	if !lcheckValid(body.Slug, body.Token) {
		writeJSON(w, http.StatusOK, map[string]string{"action": "notfound"})
		return
	}

	ctx, cancel := context.WithTimeout(context.Background(), 500*time.Millisecond)
	defer cancel()
	raw := h.st.GetStr(ctx, "shortlink:"+hostOf(r)+":"+body.Slug)
	if raw == "" {
		writeJSON(w, http.StatusOK, map[string]string{"action": "notfound"})
		return
	}
	var link struct {
		Active    bool   `json:"active"`
		BotAction string `json:"bot_action"`
		DecoyURL  string `json:"decoy_url"`
		DeepCheck bool   `json:"deep_check"`
	}
	if json.Unmarshal([]byte(raw), &link) != nil || !link.Active {
		writeJSON(w, http.StatusOK, map[string]string{"action": "notfound"})
		return
	}

	fp := fingerprint.Extract(r)
	webdriver, headlessFP := clientBotSignals(body.FP)
	intel := h.knownIntel(ctx, fp.IP)
	result := risk.Evaluate(risk.Input{
		KnownBot:     fp.IsBot,
		Webdriver:    webdriver,
		HeadlessFP:   headlessFP,
		Automation:   fp.IsHeadless,
		Datacenter:   intel.Datacenter,
		Proxy:        intel.Proxy || intel.VPN,
		IPBot:        intel.BotStatus,
		RecentAbuse:  intel.RecentAbuse,
		IPFraudScore: intel.FraudScore,
	})
	human := !(fp.IsBot || fp.IsHeadless || webdriver || headlessFP || result.Score >= 40)

	if human {
		exp := time.Now().Add(30 * time.Minute).Unix()
		http.SetCookie(w, &http.Cookie{
			Name: challengeCookie, Value: signChallenge(exp), Path: "/",
			Expires: time.Unix(exp, 0), HttpOnly: true, SameSite: http.SameSiteLaxMode,
		})
		writeJSON(w, http.StatusOK, map[string]string{"action": "go"})
		return
	}
	// Bot: hand back the link's chosen handling for the page to carry out.
	act := link.BotAction
	if act != "decoy" && act != "notfound" && act != "blank" {
		act = "notfound"
	}
	writeJSON(w, http.StatusOK, map[string]string{"action": act, "url": link.DecoyURL})
}

const challengeTTL = 30 * time.Minute

// How long the visitor must hold the button. Enforced on BOTH sides: the page
// animates it, and the server refuses a pass that comes back faster than this.
// Client-only timing would be trivial to skip by calling the endpoint directly.
const holdSeconds = 5
const holdSlack = 1 * time.Second // clock skew / rounding

// Minimum time between being served the page and coming back, per style. The
// hold style animates five seconds; the checkbox only has to outlast an
// instant automated POST, and asking a person to wait would just be friction.
func minDwell(style string) time.Duration {
	switch style {
	case "checkbox":
		return 1 * time.Second
	case "slide":
		// A drag across the track takes a moment even when done briskly.
		return 1500 * time.Millisecond
	}
	return holdSeconds * time.Second
}

func normStyle(s string) string {
	switch s {
	case "checkbox", "slide":
		return s
	}
	return "hold"
}

const challengePageTTL = 10 * time.Minute

func challengeSecret() string {
	return env("DJANGO_SECRET_KEY", "insecure-dev-secret")
}

func sign(label string, v int64) string {
	m := hmac.New(sha256.New, []byte(challengeSecret()))
	fmt.Fprintf(m, "%s|%d", label, v)
	return hex.EncodeToString(m.Sum(nil))
}

func signChallenge(exp int64) string {
	return fmt.Sprintf("%d.%s", exp, sign("hc", exp))
}

func challengePassed(r *http.Request) bool {
	c, err := r.Cookie(challengeCookie)
	if err != nil || c.Value == "" {
		return false
	}
	parts := strings.SplitN(c.Value, ".", 2)
	if len(parts) != 2 {
		return false
	}
	var exp int64
	if _, err := fmt.Sscanf(parts[0], "%d", &exp); err != nil {
		return false
	}
	if time.Now().Unix() > exp {
		return false
	}
	// constant-time compare so the signature can't be probed byte by byte
	return hmac.Equal([]byte(signChallenge(exp)), []byte(c.Value))
}

// GET /v1/challenge?to=<slug>&iat=<issued>&sig=<hmac>
// Passes only when the issued-at token is ours, unexpired, and at least
// holdSeconds old — so the button really was held, not just posted.
func (h *handler) challenge(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	slug := strings.Trim(q.Get("to"), "/")
	// Only ever bounce back to one of our own slugs, never an arbitrary URL —
	// otherwise this endpoint is an open redirect.
	if slug == "" || strings.ContainsAny(slug, "/:?#\\") {
		http.NotFound(w, r)
		return
	}

	var iat int64
	fmt.Sscanf(q.Get("iat"), "%d", &iat)
	style := normStyle(q.Get("style"))
	age := time.Since(time.Unix(iat, 0))
	// The style is part of the signature: without that, a bot served the 5s
	// hold could simply come back claiming "checkbox" and clear the 1s bar.
	ok := iat > 0 &&
		hmac.Equal([]byte(sign("hc-iss|"+style, iat)), []byte(q.Get("sig"))) &&
		age >= minDwell(style)-holdSlack &&
		age <= challengePageTTL
	carry := q.Get("q")
	if len(carry) > 2048 {
		carry = ""
	}
	if !ok {
		// Too fast, forged, or a stale page: start over rather than pass.
		writeChallengePage(w, slug, carry, style)
		return
	}

	exp := time.Now().Add(challengeTTL).Unix()
	http.SetCookie(w, &http.Cookie{
		Name: challengeCookie, Value: signChallenge(exp), Path: "/",
		Expires: time.Unix(exp, 0), HttpOnly: true, Secure: true,
		SameSite: http.SameSiteLaxMode,
	})
	// Back to the link itself, query intact — slug is validated above, so this
	// stays on our own host and can't be steered elsewhere.
	back := "/" + slug
	if carry != "" {
		back += "?" + carry
	}
	http.Redirect(w, r, back, http.StatusFound)
}

func writeDeepCheckPage(w http.ResponseWriter, slug string) {
	exp := time.Now().Add(2 * time.Minute).Unix()
	token := signLCheck(slug, exp)
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Robots-Tag", "noindex, nofollow")
	w.WriteHeader(http.StatusOK)
	fmt.Fprintf(w, deepCheckHTML, template.JSEscapeString(slug), template.JSEscapeString(token))
}

// %[1]s = slug, %[2]s = lcheck token. The page collects a compact browser
// fingerprint, posts it, and acts on the verdict. Everything is wrapped so a
// quirky browser still submits *something* rather than hanging forever.
const deepCheckHTML = `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Just a moment…</title>
<style>
 :root{color-scheme:light}*{box-sizing:border-box}
 body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
   font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#f7f8fa;color:#12151c}
 .card{text-align:center;padding:28px}
 .spin{width:34px;height:34px;margin:0 auto 14px;border:3px solid #e3e6ec;border-top-color:#2563eb;
   border-radius:50%%;animation:s 0.8s linear infinite}
 @keyframes s{to{transform:rotate(360deg)}}
 .muted{color:#5a6272;font-size:13px}
 a{color:#2563eb}
</style></head>
<body>
<div class="card">
  <div class="spin" id="sp"></div>
  <div id="msg">Checking your browser…</div>
  <div class="muted" id="sub">This takes a moment.</div>
</div>
<script>
(function(){
  var SLUG="%[1]s", TOKEN="%[2]s", done=false;
  function fp(){
    var n=navigator, sc=screen, o={flags:[]};
    try{
      o.webdriver=!!n.webdriver;
      o.plugins=(n.plugins&&n.plugins.length)||0;
      o.hw=n.hardwareConcurrency||0;
      var ua=n.userAgent||"", lang=n.language||"";
      if(o.webdriver) o.flags.push("webdriver");
      if(!lang && !(n.languages&&n.languages.length)) o.flags.push("no_languages");
      if(o.plugins===0 && /chrome/i.test(ua) && !/mobi|android|iphone|ipad/i.test(ua)) o.flags.push("no_plugins");
      if(/chrome/i.test(ua) && !window.chrome) o.flags.push("no_chrome_object");
      if(o.hw===0) o.flags.push("no_hardware_concurrency");
      try{var c=document.createElement("canvas");if(!c.getContext("2d"))o.flags.push("no_canvas");}catch(e){o.flags.push("no_canvas");}
    }catch(e){}
    return o;
  }
  function fail(){
    if(done)return; done=true;
    document.getElementById("sp").style.display="none";
    document.getElementById("msg").textContent="Couldn't verify your browser.";
    document.getElementById("sub").innerHTML='<a href="javascript:location.reload()">Try again</a>';
  }
  function act(d){
    if(done)return; done=true;
    if(d.action==="go"){ location.reload(); return; }
    if(d.action==="decoy" && d.url){ location.replace(d.url); return; }
    if(d.action==="blank"){ document.documentElement.innerHTML=""; return; }
    // notfound (and anything else)
    document.getElementById("sp").style.display="none";
    document.getElementById("msg").textContent="Not available.";
    document.getElementById("sub").textContent="";
  }
  var t=setTimeout(fail, 8000);
  try{
    fetch("/v1/lcheck",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({slug:SLUG,token:TOKEN,fp:fp()})})
      .then(function(r){return r.json();})
      .then(function(d){clearTimeout(t);act(d);})
      .catch(function(){clearTimeout(t);fail();});
  }catch(e){clearTimeout(t);fail();}
})();
</script>
</body></html>`

func writeChallengePage(w http.ResponseWriter, slug, rawQuery, style string) {
	iat := time.Now().Unix()
	if len(rawQuery) > 2048 {
		rawQuery = ""
	}
	style = normStyle(style)
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Robots-Tag", "noindex, nofollow")
	w.WriteHeader(http.StatusOK)
	tpl := challengeHTML
	switch style {
	case "checkbox":
		tpl = checkboxHTML
	case "slide":
		tpl = slideHTML
	}
	fmt.Fprintf(w, tpl, template.HTMLEscapeString(slug), iat,
		sign("hc-iss|"+style, iat), int(minDwell(style)/time.Millisecond), rawQuery, style)
}

const challengeHTML = `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Just a moment…</title>
<style>
 :root{color-scheme:light}*{box-sizing:border-box}
 body{margin:0;min-height:100vh;display:grid;place-items:center;padding:1.5rem;
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  background:#f6f8fc;color:#0f1626}
 .card{max-width:26rem;width:100%%;text-align:center;background:#fff;border:1px solid #e6e9f0;
  border-radius:1rem;padding:2.25rem 1.75rem;box-shadow:0 24px 60px -30px rgba(15,22,38,.35)}
 h1{font-size:1.15rem;margin:0 0 .4rem}
 p{color:#566072;font-size:.9rem;line-height:1.6;margin:0 auto;max-width:20rem}
 #hold{position:relative;overflow:hidden;margin-top:1.5rem;width:100%%;border:0;border-radius:999px;
  background:#e6e9f0;color:#0f1626;font:600 .95rem system-ui;padding:.85rem 1rem;cursor:pointer;
  touch-action:none;-webkit-user-select:none;user-select:none}
 #fill{position:absolute;inset:0 auto 0 0;width:0%%;background:#2563eb;transition:width .08s linear}
 #label{position:relative;z-index:1;mix-blend-mode:normal}
 #hold.armed #label{color:#fff}
 #pct{display:block;margin-top:.75rem;font-size:.8rem;color:#8b93a3;font-variant-numeric:tabular-nums}
 noscript p{color:#dc2626}
</style></head><body>
 <main class="card">
  <h1>Confirm you're human</h1>
  <p>Press and hold the button until it fills.</p>
  <button id="hold" type="button" aria-describedby="pct">
    <span id="fill"></span><span id="label">Press and hold</span>
  </button>
  <span id="pct" role="status" aria-live="polite">0%%</span>
  <noscript><p>JavaScript is required to continue.</p></noscript>
 </main>
 <script>
  // The destination is wired up in JS and only after a real, timed hold, so a
  // scraper reading the HTML has nothing to follow. The server independently
  // rejects anything that comes back faster than the hold — see challenge().
  var slug = %q, iat = %d, sig = %q, need = %d, qs = %q, style = %q;
  var btn = document.getElementById("hold"), fill = document.getElementById("fill"),
      label = document.getElementById("label"), pct = document.getElementById("pct");
  var raf = 0, started = 0, done = false;

  function paint(p) {
    fill.style.width = p + "%%";
    pct.textContent = Math.floor(p) + "%%";
  }
  function tick() {
    var p = Math.min(100, (Date.now() - started) / need * 100);
    paint(p);
    if (p >= 100) { finish(); return; }
    raf = requestAnimationFrame(tick);
  }
  function finish() {
    done = true;
    cancelAnimationFrame(raf);
    label.textContent = "Verified — taking you there…";
    btn.disabled = true;
    // location.hash is kept on the end: a fragment never reaches the server, so
    // the only way it survives the hold is for the browser to carry it. It then
    // rides the redirect chain to the destination on its own.
    location.href = "/v1/challenge?to=" + encodeURIComponent(slug) +
                    "&iat=" + iat + "&sig=" + encodeURIComponent(sig) +
                    "&style=" + encodeURIComponent(style) +
                    (qs ? "&q=" + encodeURIComponent(qs) : "") + location.hash;
  }
  function start(e) {
    if (done) return;
    e.preventDefault();
    started = Date.now();
    btn.classList.add("armed");
    label.textContent = "Keep holding…";
    raf = requestAnimationFrame(tick);
  }
  function stop() {
    if (done || !started) return;
    cancelAnimationFrame(raf);
    started = 0;
    btn.classList.remove("armed");
    paint(0);
    label.textContent = "Hold it a bit longer";
  }
  btn.addEventListener("pointerdown", start);
  ["pointerup", "pointerleave", "pointercancel", "blur"].forEach(function (ev) {
    btn.addEventListener(ev, stop);
  });
  // Keyboard: hold Space or Enter. Browsers repeat keydown, so ignore repeats.
  btn.addEventListener("keydown", function (e) {
    if ((e.key === " " || e.key === "Enter") && !e.repeat) start(e);
  });
  btn.addEventListener("keyup", function (e) {
    if (e.key === " " || e.key === "Enter") stop();
  });
 </script>
</body></html>`

// The checkbox alternative to press-and-hold. Same signed round trip and the
// same server-side dwell check — only the interaction differs, so an operator
// can pick whichever suits their audience.
const checkboxHTML = `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Just a moment…</title>
<style>
 :root{color-scheme:light}*{box-sizing:border-box}
 body{margin:0;min-height:100vh;display:grid;place-items:center;padding:1.5rem;
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  background:#f1f3f5;color:#1f2937}
 .card{max-width:24rem;width:100%%;text-align:center;background:#fff;
  border-radius:1rem;padding:2.5rem 2rem;box-shadow:0 10px 40px -18px rgba(15,23,42,.3)}
 .icon{width:76px;height:76px;margin:0 auto .5rem;display:block}
 h1{font-size:1.35rem;color:#1e3a8a;margin:.75rem 0 .5rem;letter-spacing:-.01em}
 p{color:#4b5563;font-size:.95rem;margin:0 0 1.5rem}
 #box{display:inline-flex;align-items:center;gap:.7rem;background:#f8fafc;
  border:1px solid #e2e8f0;border-radius:.6rem;padding:.75rem 1.1rem;cursor:pointer;
  font:600 .95rem system-ui;color:#1f2937;-webkit-user-select:none;user-select:none}
 #box:hover{border-color:#94a3b8}
 #box:disabled{cursor:default;opacity:.85}
 .tick{width:22px;height:22px;border:2px solid #334155;border-radius:.35rem;
  display:grid;place-items:center;background:#fff;flex:0 0 auto}
 .tick svg{width:14px;height:14px;opacity:0;transition:opacity .15s}
 #box.done .tick{background:#2563eb;border-color:#2563eb}
 #box.done .tick svg{opacity:1}
 .spin{width:16px;height:16px;border:2px solid #cbd5e1;border-top-color:#2563eb;
  border-radius:50%%;animation:sp .6s linear infinite}
 @keyframes sp{to{transform:rotate(360deg)}}
 @media (prefers-reduced-motion:reduce){.spin{animation:none}}
 noscript p{color:#dc2626}
</style></head><body>
 <main class="card">
  <svg class="icon" viewBox="0 0 64 64" aria-hidden="true">
    <defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="#2f6fd0"/><stop offset="1" stop-color="#5eb3f0"/>
    </linearGradient></defs>
    <path d="M32 6c-7 0-12 5-12 12v6h7v-6c0-3 2-5 5-5s5 2 5 5v6h7v-6c0-7-5-12-12-12z" fill="#2f6fd0"/>
    <rect x="14" y="24" width="36" height="32" rx="8" fill="url(#g)"/>
    <circle cx="32" cy="36" r="6" fill="#fff" opacity=".95"/>
    <path d="M32 44c-6 0-10 4-11 8h22c-1-4-5-8-11-8z" fill="#fff" opacity=".95"/>
  </svg>
  <h1>Security Verification</h1>
  <p>Click the checkbox to verify you are human</p>
  <button id="box" type="button">
    <span class="tick"><svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="3.5"
      stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg></span>
    <span id="label">I am human</span>
  </button>
  <noscript><p>JavaScript is required to continue.</p></noscript>
 </main>
 <script>
  // Destination wired in JS and only after a click, so a scraper reading the
  // HTML has nothing to follow. The server independently rejects anything that
  // comes back faster than the dwell time — see challenge().
  var slug = %q, iat = %d, sig = %q, need = %d, qs = %q, style = %q;
  var box = document.getElementById("box"), label = document.getElementById("label"), done = false;
  box.addEventListener("click", function () {
    if (done) return;
    done = true;
    box.classList.add("done");
    box.disabled = true;
    label.textContent = "Verifying…";
    // Never leave before the server's minimum, or it bounces us back.
    var wait = Math.max(need - (Date.now() - iat * 1000), 350);
    setTimeout(function () {
      label.innerHTML = '<span class="spin"></span>';
      location.href = "/v1/challenge?to=" + encodeURIComponent(slug) +
                      "&iat=" + iat + "&sig=" + encodeURIComponent(sig) +
                      "&style=" + encodeURIComponent(style) +
                      (qs ? "&q=" + encodeURIComponent(qs) : "") + location.hash;
    }, wait);
  });
 </script>
</body></html>`

// Slide to continue: the third option. Language-free — nothing to read — which
// matters for an audience spread across countries. Same signed round trip and
// the same server-side dwell check as the other two.
const slideHTML = `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Just a moment…</title>
<style>
 :root{color-scheme:light}*{box-sizing:border-box}
 body{margin:0;min-height:100vh;display:grid;place-items:center;padding:1.5rem;
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  background:#f1f3f5;color:#1f2937}
 .card{max-width:25rem;width:100%%;text-align:center;background:#fff;border-radius:1rem;
  padding:2.25rem 1.75rem;box-shadow:0 10px 40px -18px rgba(15,23,42,.3)}
 h1{font-size:1.2rem;margin:0 0 .4rem;letter-spacing:-.01em}
 p{color:#4b5563;font-size:.92rem;margin:0 0 1.5rem}
 #track{position:relative;height:56px;border-radius:999px;background:#eef2f7;
  border:1px solid #e2e8f0;overflow:hidden;touch-action:none;-webkit-user-select:none;user-select:none}
 #fill{position:absolute;inset:0 auto 0 0;width:56px;background:#dbeafe;transition:width .18s}
 #hint{position:absolute;inset:0;display:grid;place-items:center;font-size:.88rem;
  color:#64748b;pointer-events:none}
 #knob{position:absolute;top:4px;left:4px;width:48px;height:48px;border-radius:50%%;
  background:#2563eb;display:grid;place-items:center;cursor:grab;box-shadow:0 4px 10px -3px rgba(37,99,235,.6)}
 #knob:active{cursor:grabbing}
 #track.done #knob{background:#16a34a}
 #track.done #hint{color:#15803d}
 svg{width:20px;height:20px}
 noscript p{color:#dc2626}
 @media (prefers-reduced-motion:reduce){#fill{transition:none}}
</style></head><body>
 <main class="card">
  <h1>Confirm you're human</h1>
  <p>Slide the button all the way to the right.</p>
  <div id="track">
    <span id="fill"></span>
    <span id="hint">Slide to continue</span>
    <span id="knob">
      <svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5"
        stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h13M13 6l6 6-6 6"/></svg>
    </span>
  </div>
  <noscript><p>JavaScript is required to continue.</p></noscript>
 </main>
 <script>
  var slug = %q, iat = %d, sig = %q, need = %d, qs = %q, style = %q;
  var track = document.getElementById("track"), knob = document.getElementById("knob"),
      fill = document.getElementById("fill"), hint = document.getElementById("hint");
  var dragging = false, startX = 0, x = 0, done = false;
  function maxX() { return track.clientWidth - knob.offsetWidth - 8; }
  function place(v) {
    x = Math.max(0, Math.min(maxX(), v));
    knob.style.left = (x + 4) + "px";
    fill.style.width = (x + 56) + "px";
  }
  function down(e) { if (done) return; dragging = true; startX = (e.touches ? e.touches[0].clientX : e.clientX) - x; }
  function move(e) {
    if (!dragging || done) return;
    e.preventDefault();
    place((e.touches ? e.touches[0].clientX : e.clientX) - startX);
  }
  function up() {
    if (!dragging || done) return;
    dragging = false;
    if (x < maxX() - 4) { place(0); return; }   // didn't reach the end — snap back
    done = true;
    track.classList.add("done");
    hint.textContent = "Verified";
    // Never leave before the server's minimum, or it bounces us back.
    var wait = Math.max(need - (Date.now() - iat * 1000), 250);
    setTimeout(function () {
      location.href = "/v1/challenge?to=" + encodeURIComponent(slug) +
                      "&iat=" + iat + "&sig=" + encodeURIComponent(sig) +
                      "&style=" + encodeURIComponent(style) +
                      (qs ? "&q=" + encodeURIComponent(qs) : "") + location.hash;
    }, wait);
  }
  knob.addEventListener("mousedown", down); knob.addEventListener("touchstart", down, {passive:true});
  window.addEventListener("mousemove", move); window.addEventListener("touchmove", move, {passive:false});
  window.addEventListener("mouseup", up);    window.addEventListener("touchend", up);
 </script>
</body></html>`
