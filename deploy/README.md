# Deploying Borderless to a VPS (e.g. InterServer)

The dev stack (`docker-compose.yml`) runs Vite + runserver. **Production uses
`docker-compose.prod.yml`**: gunicorn for Django, the frontend built and served
by nginx, which also reverse-proxies the API and the Go engine. Single public
port is **80** (put Cloudflare or certbot in front for HTTPS).

## 1. Provision the server
- InterServer VPS, **Ubuntu 22.04+**, **4 GB RAM recommended** (2 GB works with swap).
- Point your domain's **A record** at the VPS IP. Using **Cloudflare** in front is
  recommended — it gives you free TLS **and** the real JA3 header the engine uses.

## 2. Install Docker
```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER   # log out/in after this
```

## 3. Get the code
```bash
git clone <your-repo-url> borderless && cd borderless
# (or scp the project up if you're not using a git host yet)
```

## 4. Configure `.env`
```bash
cp .env.example .env
nano .env
```
Set these for production (the rest can stay as-is until you add the API keys):
```
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<64 random chars, NO $ signs>
DJANGO_ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
CORS_ALLOWED_ORIGINS=https://yourdomain.com
CSRF_TRUSTED_ORIGINS=https://yourdomain.com
FRONTEND_URL=https://yourdomain.com
TRACKER_URL=https://yourdomain.com/bl.js

POSTGRES_PASSWORD=<strong password>
DATABASE_URL=postgresql://borderless:<same password>@postgres:5432/borderless
REDIS_URL=redis://redis:6379/0
```
> If you use **Cloudflare in "Flexible" SSL mode**, also set `DJANGO_SSL_REDIRECT=0`
> to avoid a redirect loop. With Cloudflare "Full" or certbot, leave it at 1.

## 5. Launch
```bash
docker compose -f docker-compose.prod.yml up -d --build
```
This builds the frontend, runs migrations + collectstatic, and starts every
service. First build takes a few minutes.

## 6. Create an admin user
```bash
docker compose -f docker-compose.prod.yml exec backend python manage.py createsuperuser
```

## 7. HTTPS
- **Easiest:** put the domain behind **Cloudflare** (proxied) → set SSL to *Full*.
- **Or certbot:** run nginx/certbot on the host in front of the `web` container on 80.

## 8. Verify
- `https://yourdomain.com` → marketing site
- `https://yourdomain.com/bl.js` → tracker script (served by the Go engine)
- `https://yourdomain.com/admin/` → Django admin
- Sign up → you should get a real verification email once RESEND_API_KEY is set.

## Updating later
```bash
bash update.sh
```
That's the whole deploy. It backs the database up first (and refuses to continue
if the dump is empty), pulls, **checks the migration graph before touching the
running stack**, rebuilds the images, waits for gunicorn to actually answer, then
runs `sync_shield` and `enforce_access`. Any failure stops the script with the
restore command printed.

Rebuilding is not optional: production bakes the code into the images, so
`docker compose restart` silently keeps running the previous build.

## 9. Short-link domain & abuse handling
Short links run on their own domain so that link abuse can't blacklist
`trynobot.com` (dashboard + email deliverability).

1. Register the short domain at a registrar that **forwards** abuse complaints
   rather than suspending on the first one. Cloudflare Registrar is the safe
   pick; Namecheap suspends aggressively on phishing reports, which takes every
   customer's links down at once.
2. Point its DNS at this box, then issue the cert **before** deploying —
   `deploy/shortdomain.sh` silently no-ops while the cert is missing.
3. Set `SHORT_DOMAIN`, `SHORTLINK_BASE` and `ABUSE_EMAIL` in `.env`, then
   `docker compose -f docker-compose.prod.yml up -d --force-recreate web`
   (a plain `restart` will not reload `.env`).
4. Put `ABUSE_EMAIL` in the domain's WHOIS record and **read it**. Complaints
   reach the registrar only when the reporter can't get action from us.
5. Verify the domain in Google Search Console now, while things are calm — if it
   ever gets flagged you want to click "request review", not scramble to prove
   ownership mid-outage.

## Scheduled jobs (host cron)
Celery was removed to save RAM, so these run from host cron:

```cron
0 3 * * *   docker compose -f docker-compose.prod.yml exec -T backend python manage.py enforce_retention
0 * * * *   docker compose -f docker-compose.prod.yml exec -T backend python manage.py sync_ja3
5 * * * *   docker compose -f docker-compose.prod.yml exec -T backend python manage.py sync_ja4
15 * * * *  docker compose -f docker-compose.prod.yml exec -T backend python manage.py rescan_links
20 * * * *  docker compose -f docker-compose.prod.yml exec -T backend python manage.py process_renewals
30 * * * *  docker compose -f docker-compose.prod.yml exec -T backend python manage.py enforce_access
*/10 * * * * docker compose -f docker-compose.prod.yml exec -T backend python manage.py reconcile_payments
45 4 * * *  docker compose -f docker-compose.prod.yml exec -T backend python manage.py enforce_private_domains
0 */6 * * * docker compose -f docker-compose.prod.yml exec -T backend python manage.py check_safebrowsing
0 8 * * 1   docker compose -f docker-compose.prod.yml exec -T backend python manage.py send_weekly_reports
*/15 * * * * docker compose -f docker-compose.prod.yml exec -T backend python manage.py check_traffic_alerts
```

`send_weekly_reports` emails each workspace member the last 7 full UTC days of
traffic (quality, flagged visits, top sources, what to do next). It is safe to
re-run: a `ReportDelivery` row per workspace, person and week stops duplicates.
It skips locked workspaces, weeks with no traffic and anyone who opted out
(Settings → Notifications, or the one-click link in the email). On first deploy
run it with `--dry-run` to see the recipient list. It uses the same
`DEFAULT_FROM_EMAIL`/SMTP settings as every other email.

`check_traffic_alerts` looks for a sudden jump in flagged visits (vs the
workspace's own hourly norm), a 24-hour traffic-quality drop, and single IPs
producing many flagged visits. Alerts go to the in-app bell and by email to
members with "High-risk traffic alerts" on, limited by each person's frequency
setting; each alert has a 6-24h cooldown. It is a no-op for workspaces with no
traffic in the last hour. Try `--dry-run` first to see what it would raise.

`reconcile_payments` is the safety net under the payment webhook. It asks Bachs
about any checkout still marked pending and activates the plan if the money
arrived — so a customer is never left unpaid-looking because a webhook failed to
deliver, was rejected, or they closed the tab before returning.

`enforce_access` is what makes the weekly window real. A subscription expires at
a moment in time with no request behind it, so nothing in the request path
notices; this command withdraws the Redis keys the Go engine reads (`rules:`,
`ipfilter:`, `site:`, `apikey:`, `shortlink:`) for any workspace past its period,
and republishes them on renewal. Without it an expired customer keeps full bot
protection and working short links indefinitely. The engine fails open when the
keys are gone — /v1/decide answers "allow", short links 404 — so we stop
protecting their traffic without ever taking their own website down.

`rescan_links` re-checks the destinations of live short links and disables any
that turned malicious after they were created — the slow bait-and-switch that
create/edit-time scanning can't catch. Defaults scan 60 links/hour to stay inside
the VirusTotal free-tier quota; raise `--limit` (and `--sleep`) as volume grows.

## Notes
- `deploy/nginx.conf` + `deploy/proxy.inc` are baked into the `web` image.
- The traffic stream consumer runs in `worker`; scheduled jobs are host cron
  (above), not Celery.
- Real TLS/JA3 needs a TLS-terminating proxy (Cloudflare or an nginx JA3 build).

## Bring-your-own-domain (custom customer domains)

Customers can serve redirects on a domain they own (e.g. `go.brand.com`) instead
of a shared or rented one. The dashboard flow (add → verify by DNS → use) is
built in; the only operator step is the TLS front door, because arbitrary
customer domains need certificates issued on the fly.

**How a customer sets one up (in the app):**
1. Redirection → "Use your own domain" → add `go.brand.com`.
2. Add the two DNS records shown: a TXT (`_trynobot.go.brand.com`) that proves
   ownership, and a CNAME/A pointing the domain at this server.
3. Click Verify. Once the TXT resolves, the domain becomes usable and appears in
   the redirect domain picker. Its reputation is entirely theirs.

**Operator step — the on-demand-TLS edge (once):**
Arbitrary hostnames can't have pre-issued certs, so put **Caddy** in front on
:443 (see `deploy/Caddyfile`). Caddy issues a Let's Encrypt cert the first time a
customer domain is visited, but only for hostnames the backend approves via
`GET /api/v1/tls-allowed?domain=<host>` (200 = a verified customer domain).

  - Set `CADDY_ACME_EMAIL` and `OUR_DOMAINS` (space-separated: your own domains).
  - Caddy proxies your own domains to the existing `web` (nginx) and customer
    domains' slugs to `decision:8080`.
  - This makes Caddy the thing bound to :443 instead of nginx — **validate on a
    staging host first**; a mistake here affects every domain.
  - Customer domains must resolve to this server for the ACME HTTP challenge to
    succeed (that's the CNAME/A record above).

The `/api/v1/tls-allowed` gate is the safety valve: we never fetch a certificate
for a domain we don't recognise as a verified customer domain.

`process_renewals` runs just before `enforce_access` so a workspace whose wallet
covers a renewal is renewed first and is never locked or emailed. It does two
things: renews opted-in subscriptions and private domains from the owner's wallet
(never a card), then sends the branded "your plan has expired" email once per
expiry. On first deploy run `process_renewals --dry-run` to see which workspaces
would be emailed, because the first real run notifies everyone who expired in the
last 7 days (`--max-age-days` changes that window).
