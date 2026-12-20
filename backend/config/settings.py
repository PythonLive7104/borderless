import os
import sys
from datetime import timedelta
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR.parent / ".env")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-insecure-key")
DEBUG = os.getenv("DJANGO_DEBUG", "1").strip().lower() in ("1", "true", "yes", "on")
TESTING = "test" in sys.argv  # Django forces DEBUG=False under tests; skip prod-only hardening
def build_allowed_hosts(raw: str, *short_domain_vars: str) -> list:
    """Merge DJANGO_ALLOWED_HOSTS with the short-link domains.

    The short domains serve the abuse-report form, which posts back to
    /api/v1/abuse/ on their own host. Django rejects an unlisted Host before any
    view runs, so leaving them out breaks reporting with a bare 400 — and
    nothing in the dashboard shows reports going missing. They're already
    configured for nginx, so they're read from there rather than asking for the
    same list twice.
    """
    hosts = [h.strip() for h in (raw or "").split(",") if h.strip()]
    if "*" in hosts:
        return ["*"]
    for group in short_domain_vars:
        for host in (group or "").split(","):
            host = host.strip().lower()
            if host and host not in hosts:
                hosts.append(host)
    return hosts


ALLOWED_HOSTS = build_allowed_hosts(
    os.getenv("DJANGO_ALLOWED_HOSTS", "*"),
    os.getenv("SHORT_DOMAIN", ""),
    os.getenv("SHORT_DOMAINS", ""),
    os.getenv("SHORT_DOMAINS_PRIVATE", ""),
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "apps.accounts",
    "apps.organizations",
    "apps.websites",
    "apps.traffic",
    "apps.campaigns",
    "apps.rules",
    "apps.integrations",
    "apps.billing",
    "apps.staff",
    "apps.analytics",
    "apps.intelligence",
    "apps.links",
    "apps.telegrambot",
    "apps.support",
    "apps.notifications",
    "apps.testimonials",
    "apps.referrals",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ]},
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database: prefer a single DATABASE_URL (12-factor); fall back to POSTGRES_* vars.
def _database_from_url(url):
    from urllib.parse import urlparse, unquote
    u = urlparse(url)
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": (u.path or "/").lstrip("/"),
        "USER": unquote(u.username or ""),
        "PASSWORD": unquote(u.password or ""),
        "HOST": u.hostname or "localhost",
        "PORT": str(u.port or 5432),
    }

_DATABASE_URL = os.getenv("DATABASE_URL")
if _DATABASE_URL:
    DATABASES = {"default": _database_from_url(_DATABASE_URL)}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "borderless"),
            "USER": os.getenv("POSTGRES_USER", "borderless"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "borderless"),
            "HOST": os.getenv("POSTGRES_HOST", "localhost"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
        }
    }

# Keep each worker thread's Postgres connection open between requests. Without
# this Django opens and authenticates a brand-new connection for EVERY request,
# which on a small, busy server is a visible slice of each API call — and the
# dashboard makes a dozen of them on load. Health checks drop a connection the
# server closed (a Postgres restart during deploy) instead of failing one request.
DATABASES["default"]["CONN_MAX_AGE"] = int(os.getenv("DB_CONN_MAX_AGE", "60"))
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 50,
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=60),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
}

CORS_ALLOW_ALL_ORIGINS = DEBUG
# In production CORS is off by default, so list your site origins explicitly.
CORS_ALLOWED_ORIGINS = [o for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o]
CSRF_TRUSTED_ORIGINS = [o for o in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if o]

# --- Production hardening (auto-enabled when DEBUG is off) ---
# Assumes TLS is terminated by the reverse proxy (nginx / Cloudflare) in front.
if not DEBUG and not TESTING:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = os.getenv("DJANGO_SSL_REDIRECT", "1") == "1"
    SECURE_HSTS_SECONDS = 31536000  # 1 year
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

# Celery (scheduled maintenance tasks) — reuses the Redis instance.
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", REDIS_URL)
CELERY_TASK_ALWAYS_EAGER = os.getenv("CELERY_TASK_ALWAYS_EAGER", "false").lower() == "true"
CELERY_BEAT_SCHEDULE_FILENAME = "/tmp/celerybeat-schedule"

# Email. Backend is chosen by whichever credentials are present, so moving to
# production is a pure .env change:
#   1. RESEND_API_KEY set  -> Resend HTTP API (our custom backend)
#   2. EMAIL_HOST set      -> classic SMTP
#   3. neither             -> dev console (prints to the backend log)
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
if RESEND_API_KEY:
    EMAIL_BACKEND = "apps.accounts.resend_backend.ResendBackend"
elif EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "true").lower() == "true"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Resend requires a verified sender domain; onboarding@resend.dev works for tests.
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "no-reply@borderless.local")
BRAND_NAME = os.getenv("BRAND_NAME", "TryNoBot")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173")

# Company identity. Commercial email must identify the sender and carry a postal
# address in every one of our target markets (CAN-SPAM in the US, CASL in
# Canada, the Spam Act 2003 in Australia, PECR in the UK), and Google Ads
# advertiser verification checks the same details against the site. Keeping them
# here means the email footers, the legal pages and the contact page can never
# drift apart. Leave blank in dev; they are required before sending live mail.
COMPANY_LEGAL_NAME = os.getenv("COMPANY_LEGAL_NAME", "")

# Partner programme (apps.referrals). Approved partners earn a cash commission
# on what their referred customers really pay, instead of the 10% wallet credit
# ordinary referrers get. Defaults are deliberately modest; change them here.
# Where "new partner application" alerts go. Falls back to the abuse inbox.
PARTNER_NOTIFY_EMAIL = os.getenv("PARTNER_NOTIFY_EMAIL", "")
FEEDBACK_NOTIFY_EMAIL = os.getenv("FEEDBACK_NOTIFY_EMAIL", "")
PARTNER_COMMISSION_PERCENT = int(os.getenv("PARTNER_COMMISSION_PERCENT", "20"))
# How long after a customer signs up their payments keep earning (0 = lifetime).
PARTNER_COMMISSION_MONTHS = int(os.getenv("PARTNER_COMMISSION_MONTHS", "12"))
# Days a commission waits before it can be paid out (the refund window).
PARTNER_HOLD_DAYS = int(os.getenv("PARTNER_HOLD_DAYS", "30"))
# Payable balance a partner must reach before a payout is made, in USD.
PARTNER_MIN_PAYOUT_USD = int(os.getenv("PARTNER_MIN_PAYOUT_USD", "50"))
COMPANY_ADDRESS = os.getenv("COMPANY_ADDRESS", "")
SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL", "support@trynobot.com")

# Payments (Bachs — bachs.io). Set these to accept live payments; when blank,
# plan changes activate instantly (dev stub). Environment is derived from the
# key prefix (sk_sandbox_ / sk_live_).
BACHS_API_KEY = os.getenv("BACHS_API_KEY", "")
BACHS_WEBHOOK_SECRET = os.getenv("BACHS_WEBHOOK_SECRET", "")
# Card payments run through the same Bachs hosted checkout as crypto, so this
# is a merchant-side switch in the Bachs dashboard rather than a code change.
# Set it true ONLY once card is actually live on the account: the public
# pricing page reads it, and advertising a method checkout can't honour is a
# misrepresentation Google Ads suspends accounts over.
BACHS_CARD_ENABLED = os.getenv("BACHS_CARD_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
# Processing fee passed on to the buyer at checkout, disclosed beside every
# price so the advertised figure and the amount charged agree — advertising $70
# and charging $73.90 is drip pricing, which the ACCC, the ASA/CMA and Google
# Ads' misrepresentation policy all treat as misleading.
#
# Both default to 0 because the fee is absorbed merchant-side in the Bachs
# dashboard: the buyer pays the advertised price and there is nothing to
# disclose. Keep these two in step with that setting. If Bachs is ever switched
# back to charging the buyer, set them again and the disclosure returns
# everywhere at once. The observed formula was 5% + $0.40, confirmed to the
# cent at $25, $40, $70, $100 and $150 — note it is percent PLUS fixed, so the
# effective rate ran from 6.6% on the cheapest plan to 5.27% on the dearest.
PAYMENT_FEE_PCT = float(os.getenv("PAYMENT_FEE_PCT", "0"))
PAYMENT_FEE_FIXED = float(os.getenv("PAYMENT_FEE_FIXED", "0"))
# Map each plan slug to its Bachs product id (used by checkout). The weekly
# Basic/Plus/Pro tiers reuse the existing products (starter->basic, growth->plus,
# business->pro), so the BACHS_PRODUCT_* env keys stay unchanged. NOTE: a product's
# price and billing interval live in Bachs — to charge weekly at the new prices,
# edit those products in the Bachs dashboard (keeping the same ids).
BACHS_PRODUCTS = {
    "basic": os.getenv("BACHS_PRODUCT_STARTER", ""),
    "plus": os.getenv("BACHS_PRODUCT_GROWTH", ""),
    "pro": os.getenv("BACHS_PRODUCT_BUSINESS", ""),
}
# Monthly is a SEPARATE Bachs product per tier (different price), so it needs its
# own ids. Leave blank until the monthly products exist in the Bachs dashboard —
# checkout then reports monthly as unavailable rather than charging the weekly
# price by mistake.
# One-off purchase: exclusive use of a short domain. Leave the product id blank
# until it exists in Bachs — checkout then refuses rather than handing one over
# unpaid.
PRIVATE_DOMAIN_PRICE = int(os.getenv("PRIVATE_DOMAIN_PRICE", "10"))
# How long one payment buys: 365 days (yearly). It was monthly, then briefly
# yearly in October 2026, and is yearly again.
#
# Settable so the term can change without a code deploy, and SERVED to the
# dashboard rather than hard-coded there, so the half-dozen strings that
# mention it follow automatically. Note the PRICE lives in the Bachs product,
# not here — this figure is only what we display, so the two have to be changed
# together or the button advertises one number while the invoice charges another.
# Show "N+ customers have paid for TryNoBot" on the homepage. Off until you have
# checked `manage.py paying_count` against the payment processor's dashboard.
PUBLIC_CUSTOMER_COUNT = os.getenv("PUBLIC_CUSTOMER_COUNT", "0").lower() in ("1", "true", "yes")

PRIVATE_DOMAIN_PERIOD_DAYS = int(os.getenv("PRIVATE_DOMAIN_PERIOD_DAYS", "365"))
BACHS_PRODUCT_PRIVATE_DOMAIN = os.getenv("BACHS_PRODUCT_PRIVATE_DOMAIN", "")

# Wallet top-ups. We always credit whatever Bachs says was actually paid, never
# a number from the browser. Blank disables top-ups rather than offering a
# button that takes money nothing can credit.
#
#   BACHS_WALLET_TOPUPS         fixed amounts, one Bachs product each, as
#                               "10=prod_aaa,25=prod_bbb,50=prod_ccc". The
#                               customer picks a button; no free-form box.
#   BACHS_PRODUCT_WALLET_TOPUP  a single product (fixed or pay-what-you-want),
#                               used when no amounts are configured above.
#                               BACHS_WALLET_ID is the older name for it and
#                               still works as a fallback.
def _topup_amounts(raw):
    out = {}
    for part in (raw or "").split(","):
        amount, _, product = part.partition("=")
        amount, product = amount.strip(), product.strip()
        if amount.isdigit() and int(amount) > 0 and product:
            out[int(amount)] = product
    return out


BACHS_WALLET_TOPUP_PRODUCTS = _topup_amounts(os.getenv("BACHS_WALLET_TOPUPS", ""))
BACHS_PRODUCT_WALLET_TOPUP = (os.getenv("BACHS_PRODUCT_WALLET_TOPUP")
                              or os.getenv("BACHS_WALLET_ID", ""))

BACHS_PRODUCTS_YEARLY = {
    "basic": os.getenv("BACHS_PRODUCT_BASIC_YEARLY", ""),
    "plus": os.getenv("BACHS_PRODUCT_PLUS_YEARLY", ""),
    "pro": os.getenv("BACHS_PRODUCT_PRO_YEARLY", ""),
    "agency": os.getenv("BACHS_PRODUCT_AGENCY_YEARLY", ""),
}

BACHS_PRODUCTS_MONTHLY = {
    "basic": os.getenv("BACHS_PRODUCT_BASIC_MONTHLY", ""),
    "plus": os.getenv("BACHS_PRODUCT_PLUS_MONTHLY", ""),
    "pro": os.getenv("BACHS_PRODUCT_PRO_MONTHLY", ""),
    "agency": os.getenv("BACHS_PRODUCT_AGENCY_MONTHLY", ""),
}

# Threat scanning (destination-URL safety). Optional; scan no-ops when unset.
GOOGLE_SAFE_BROWSING_KEY = os.getenv("GOOGLE_SAFE_BROWSING_KEY", "")
VIRUSTOTAL_KEY = os.getenv("VIRUSTOTAL_KEY", "")

TRACKER_URL = os.getenv("TRACKER_URL", "https://cdn.borderless.local/bl.js")

# Base for short links (/l/<slug>). Set this to a separate short domain to keep
# link traffic off the main domain; falls back to FRONTEND_URL when unset.
SHORTLINK_BASE = os.getenv("SHORTLINK_BASE", "")

# Require five VirusTotal engines to agree before auto-disabling a link.
# Google Safe Browsing remains an independent, higher-confidence signal.
THREATSCAN_VT_MIN_DETECTIONS = int(os.getenv("THREATSCAN_VT_MIN_DETECTIONS", "5"))

# Promo code that DOUBLES the subscription period on the Pro plan (Black Friday).
# A customer who enters BLACKFRIDAY_CODE at Pro checkout gets 2x the time for the
# same price — 2 weeks / 2 months / 2 years instead of 1. Empty = no promo
# running, and any entered code is then rejected. The multiplier is configurable
# so the same mechanism can run a "3x" or a different campaign later.
BLACKFRIDAY_CODE = os.getenv("BLACKFRIDAY_CODE", "")
try:
    BLACKFRIDAY_MULTIPLIER = max(1, int(os.getenv("BLACKFRIDAY_MULTIPLIER", "2")))
except (TypeError, ValueError):
    BLACKFRIDAY_MULTIPLIER = 2
# Optional campaign end date, YYYY-MM-DD. The promo stays valid through this day
# and switches off by itself the day after — so a code left in the .env can't
# keep doubling once the sale is over. Empty = open-ended (off only when the
# code is cleared). This date is also what the pricing banner counts down to.
BLACKFRIDAY_ENDS = os.getenv("BLACKFRIDAY_ENDS", "")

# Direct Bitcoin payment. A customer pays this address and an admin confirms
# receipt, which activates the plan. Entirely optional: with no address set the
# method is not offered and the endpoints 404 — nothing references a wallet that
# isn't configured. Set BTC_PAYMENT_ADDRESS to turn it on.
BTC_PAYMENT_ADDRESS = os.getenv("BTC_PAYMENT_ADDRESS", "")

# Google Ads — campaign IP-exclusion push. Entirely optional and inert when
# unset: the connect flow 404s, no OAuth URL is built, nothing calls Google, and
# the feature is invisible in the UI. Access level now attaches to the Cloud
# project (the developer token was sunset in Sept 2026), so the token is optional
# and only set if a client library wants it present.
GOOGLE_ADS_CLIENT_ID = os.getenv("GOOGLE_ADS_CLIENT_ID", "")
GOOGLE_ADS_CLIENT_SECRET = os.getenv("GOOGLE_ADS_CLIENT_SECRET", "")
GOOGLE_ADS_REDIRECT_URI = os.getenv("GOOGLE_ADS_REDIRECT_URI", "")
GOOGLE_ADS_DEVELOPER_TOKEN = os.getenv("GOOGLE_ADS_DEVELOPER_TOKEN", "")
GOOGLE_ADS_LOGIN_CUSTOMER_ID = os.getenv("GOOGLE_ADS_LOGIN_CUSTOMER_ID", "")
# Hard off-switch for the LIVE mutate. Even with credentials present, the push
# stays dry-run until this is explicitly turned on AND tested against a real
# account — so an untested integration can never alter a customer's ad account.
GOOGLE_ADS_LIVE_PUSH = os.getenv("GOOGLE_ADS_LIVE_PUSH", "0").strip().lower() in ("1", "true", "yes", "on")

# Abuse handling for the short domain. ABUSE_EMAIL is published on the report
# page and belongs in the domain's WHOIS record; being reachable and fast is
# what stops a complainant escalating to the registrar (which suspends the whole
# domain, killing every customer's links). Reports never disable a link by
# themselves — only a confirmed threat scan does — so watch the triage queue.
ABUSE_EMAIL = os.getenv("ABUSE_EMAIL", "")
ABUSE_NOTIFY_EMAIL = os.getenv("ABUSE_NOTIFY_EMAIL", "") or ABUSE_EMAIL

# Telegram bot. The webhook is only reachable when BOTH the secret in the URL
# and the secret Telegram echoes back in a header match, so make it long.
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "")  # without the @
