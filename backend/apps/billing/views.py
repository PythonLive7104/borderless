from django.utils import timezone
from rest_framework import permissions, views
from rest_framework.response import Response

from apps.organizations.models import OrganizationMember
from apps.traffic.models import TrafficEvent
from . import payment_methods
from .models import Plan, Subscription
from .serializers import PlanSerializer, SubscriptionSerializer


def _membership(user, org_id):
    return OrganizationMember.objects.filter(organization_id=org_id, user=user).first()


def _get_subscription(org_id):
    sub = Subscription.objects.filter(organization_id=org_id).select_related("plan").first()
    if not sub:  # lazily create for orgs that predate billing
        basic = Plan.objects.filter(slug="basic").first()
        if basic:
            sub = Subscription.objects.create(organization_id=org_id, plan=basic)
    return sub


class PlanListView(views.APIView):
    def get(self, request):
        return Response(PlanSerializer(Plan.objects.all(), many=True).data)


class PaymentMethodsView(views.APIView):
    """Public: the marketing pricing page reads this before anyone has logged
    in, so it can show what checkout will actually accept."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        methods = payment_methods.available()
        return Response({"methods": methods, "card": "card" in methods,
                         "crypto": "crypto" in methods,
                         # Quoted on the pricing page so the advertised price
                         # and the amount actually charged agree. The fee is
                         # percent + fixed, so the page computes it per plan
                         # rather than printing one rate that's wrong at both
                         # ends of the range. Both 0 = nothing to disclose.
                         "fee_pct": payment_methods.fee_pct(),
                         "fee_fixed": payment_methods.fee_fixed()})


class SubscriptionView(views.APIView):
    def get(self, request):
        org_id = request.query_params.get("organization")
        if not _membership(request.user, org_id):
            return Response({"detail": "Not a member."}, status=403)
        sub = _get_subscription(org_id)
        return Response(SubscriptionSerializer(sub).data)


class ChangePlanView(views.APIView):
    """Activate a plan WITHOUT payment. Staff only.

    This used to be open to any workspace Owner/Admin, which meant anyone could
    POST here and receive an active paid plan for free. Customers buy plans
    through checkout; the web app never calls this. It stays as a support tool
    for staff (comping an account), the same as `manage.py grant_plan`.
    """
    permission_classes = [permissions.IsAdminUser]

    def post(self, request):
        org_id = request.data.get("organization")
        m = _membership(request.user, org_id)
        if not m or not m.can_manage:
            return Response({"detail": "Only Owners and Admins can change the plan."}, status=403)
        plan = Plan.objects.filter(slug=request.data.get("plan")).first()
        if not plan:
            return Response({"detail": "Unknown plan."}, status=400)
        interval = (request.data.get("interval") or "").lower() or None
        if interval and interval not in INTERVAL_DAYS:
            return Response({"detail": "Interval must be 'weekly', 'monthly' or 'yearly'."}, status=400)
        sub = _get_subscription(org_id)
        sub.start_period(plan, interval)  # rollover-aware; staff comp, no payment taken
        sub.comped = True         # given, not bought: never counted as a customer
        sub.save(update_fields=["plan", "status", "interval", "period_start", "period_end",
                                "pending_plan_slug", "pending_interval", "comped"])
        return Response(SubscriptionSerializer(sub).data)


class CancelView(views.APIView):
    def post(self, request):
        org_id = request.data.get("organization")
        m = _membership(request.user, org_id)
        if not m or not m.can_manage:
            return Response({"detail": "Only Owners and Admins can cancel."}, status=403)
        sub = _get_subscription(org_id)
        sub.status = Subscription.Status.CANCELED
        sub.save(update_fields=["status"])
        return Response(SubscriptionSerializer(sub).data)


def _level(pct: float) -> str:
    """Shared by both meters so a warning means the same thing on each."""
    if pct >= 1.0:
        return "critical"
    if pct >= 0.85:
        return "warning"
    if pct >= 0.70:
        return "notice"
    return "ok"


class UsageView(views.APIView):
    def get(self, request):
        org_id = request.query_params.get("organization")
        if not _membership(request.user, org_id):
            return Response({"detail": "Not a member."}, status=403)
        sub = _get_subscription(org_id)
        start, end = sub.current_period()
        used = TrafficEvent.objects.filter(website__organization_id=org_id, created_at__gte=start, created_at__lt=end).count()
        limit = sub.plan.monthly_events
        pct = round(used / limit, 4) if limit else 0

        # Ad clicks: the meter shown to customers, counted one per SESSION that
        # began with a paid click — not per pageview — so it matches how the
        # rest of the category counts and can be compared plan for plan.
        from apps.traffic.models import Session
        ad_used = Session.objects.filter(
            website__organization_id=org_id, is_paid_click=True,
            started_at__gte=start, started_at__lt=end).count()
        ad_limit = sub.plan.ad_clicks_for(sub.interval)
        ad_pct = round(ad_used / ad_limit, 4) if ad_limit else 0
        members = OrganizationMember.objects.filter(organization_id=org_id).count()

        # Website / campaign counts vs. their limits. Trial caps at 1/1; paid
        # plans are uncapped here (limit 0 = unlimited, same convention as team).
        from apps.websites.models import Website
        from apps.campaigns.models import Campaign
        from apps.links.models import ShortLink
        from .models import is_on_trial, website_limit, campaign_limit, redirect_limit
        on_trial = is_on_trial(org_id)
        n_sites = Website.objects.filter(organization_id=org_id, is_system=False).count()
        n_campaigns = Campaign.objects.filter(website__organization_id=org_id).count()
        n_redirects = ShortLink.objects.filter(organization_id=org_id).count()

        level = _level(pct)

        return Response({
            "period": {"start": start, "end": end},
            "events": {"used": used, "limit": limit, "pct": pct, "remaining": max(limit - used, 0), "level": level},
            "ad_clicks": {"used": ad_used, "limit": ad_limit, "pct": ad_pct,
                          "remaining": max(ad_limit - ad_used, 0) if ad_limit else 0,
                          "level": _level(ad_pct)},
            "team": {"used": members, "limit": sub.plan.team_members},
            "websites": {"used": n_sites, "limit": website_limit(org_id)},
            "domains": {"used": n_sites, "limit": website_limit(org_id)},
            "campaigns": {"used": n_campaigns, "limit": campaign_limit(org_id)},
            "redirects": {"used": n_redirects, "limit": redirect_limit(org_id) or sub.plan.redirects_for(sub.interval)},
            "on_trial": on_trial,
            "retention_days": sub.plan.retention_days,
            "plan": PlanSerializer(sub.plan).data,
        })


# ---- Bachs (bachs.io) payment integration ----
import json

from django.conf import settings
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import permissions

from django.core.mail import send_mail

from . import bachs
from .entitlements import restore_org
from .models import INTERVAL_DAYS, MONTHLY, WEEKLY, YEARLY

# What one period is called in prose, for receipts and notification copy.
INTERVAL_NOUN = {WEEKLY: "week", MONTHLY: "month", YEARLY: "year"}


def _notify_activation(sub, plan):
    """Email the workspace owner that their subscription is active. Never blocks
    activation — mail failures are swallowed (fail_silently)."""
    owner = getattr(sub.organization, "owner", None)
    email = getattr(owner, "email", "")
    if not email:
        return
    start, end = sub.current_period()
    send_mail(
        f"Your {plan.name} plan is active",
        (
            f"Thanks for subscribing to {settings.BRAND_NAME}.\n\n"
            f"Plan: {plan.name} (${plan.price_for(sub.interval)}/{INTERVAL_NOUN.get(sub.interval, 'week')})\n"
            f"Included: {plan.redirects_for(sub.interval) or '∞'} redirects, "
            f"{plan.websites_for(sub.interval) or '∞'} domains.\n"
            f"Access through: {end:%b %d, %Y} ({sub.period_days}-day access; unused days roll over when you renew)\n\n"
            f"Manage your subscription any time at {settings.FRONTEND_URL}/dashboard/billing"
        ),
        settings.DEFAULT_FROM_EMAIL,
        [email],
        fail_silently=True,
    )


def _activate(sub, plan, interval=None, paid_ref: str = "", promo: str = "",
              promo_locked: bool = False):
    """Apply a plan to a subscription.

    `paid_ref` is set ONLY by the paths where real money changed hands — the
    Bachs webhook and the settle-on-return poll — and carries that payment's id.
    The free-tier and local-development bypasses below call this without it, so
    they can never trigger a referral payout. Referral credit that could be
    minted by a $0 activation would be free money, which is exactly the kind of
    thing a fraud-detection company should not ship.

    `promo` is the code captured at checkout (passed through from the caller, or
    read from sub.pending_promo). The period multiplier is computed here, server
    side, from the code and the plan — never trusted from the client — so a
    valid Black Friday code doubles the period and anything else is a 1x no-op.
    """
    from apps.billing import promo as promo_mod
    code = promo or sub.pending_promo
    if promo_locked and code:
        # Validated when the payment began (BTC); don't re-check the campaign clock.
        mult = promo_mod.locked_multiplier(plan.slug, interval)
    else:
        mult = promo_mod.period_multiplier(code, plan.slug, interval)
    sub.start_period(plan, interval, period_multiplier=mult)  # rolls unused days over
    if paid_ref:
        sub.comped = False      # real money arrived: no longer a comp
    sub.covered_by = None       # this workspace now holds its own subscription
    sub.save(update_fields=["plan", "status", "interval", "period_start", "period_end",
                            "pending_plan_slug", "pending_interval", "pending_promo", "comped",
                            "covered_by"])
    # Put the engine keys back immediately — a renewal shouldn't wait for the
    # hourly enforce_access run to start protecting traffic again.
    restore_org(sub.organization_id)
    _notify_activation(sub, plan)

    if plan.slug == "agency":
        from apps.billing.agency import sync_agency
        try:
            sync_agency(sub)
        except Exception:  # noqa: BLE001 - never fail an activation that was paid for
            import logging
            logging.getLogger("bachs").exception("agency sync failed for org=%s", sub.organization_id)

    if paid_ref:
        from apps.billing.payments import record_payment
        record_payment(sub, plan, interval, paid_ref, promo=code)
        _award_referral(sub, plan, interval, paid_ref)


def _award_referral(sub, plan, interval, paid_ref: str):
    """Pay the referrer, if this workspace's owner was referred.

    Isolated and swallowed: a referral payout must never be able to fail an
    activation the customer has already paid for. The ledger entry is keyed on
    the payment id, so the webhook and the poll cannot both pay out.
    """
    try:
        owner = getattr(sub.organization, "owner", None)
        if not owner:
            return
        from apps.referrals.service import award_for_payment
        award_for_payment(
            owner,
            source_ref=f"bachs:{paid_ref}",
            note=f"{plan.name} ({interval or sub.interval})",
            # What the customer paid. A promo that doubles the period leaves the
            # price unchanged, so the plan price is the amount on the invoice.
            amount_cents=int(plan.price_for(interval or sub.interval)) * 100,
        )
    except Exception:  # pragma: no cover - defensive
        import logging
        logging.getLogger("referrals").exception(
            "referral payout failed for org=%s ref=%r", sub.organization_id, paid_ref)


def settle_pending_checkout(sub) -> bool:
    """Ask Bachs whether this subscription's pending checkout was paid, and
    activate it if so. Returns True when it activated something.

    The webhook remains the fast path, but it can't be the only one: delivery
    can fail, and the signature scheme was written against documentation rather
    than a real event. This asks Bachs directly, so a paid customer gets their
    plan even if no webhook ever arrives. Safe to call repeatedly — it does
    nothing once the pending session has been cleared.
    """
    import logging
    log = logging.getLogger("bachs")

    if not sub or not sub.bachs_session_id or not sub.pending_plan_slug:
        return False
    plan = Plan.objects.filter(slug=sub.pending_plan_slug).first()
    if not plan:
        log.warning("settle: org=%s pending plan %r no longer exists",
                    sub.organization_id, sub.pending_plan_slug)
        return False

    data, err = bachs.get_checkout_session(sub.bachs_session_id)
    if err:
        log.warning("settle: org=%s could not read session %s — %s",
                    sub.organization_id, sub.bachs_session_id, err)
        return False
    if not bachs.session_is_paid(data):
        return False

    interval = sub.pending_interval or sub.interval or WEEKLY
    _activate(sub, plan, interval, paid_ref=sub.bachs_session_id)
    sub.bachs_session_id = ""
    sub.save(update_fields=["bachs_session_id"])
    log.info("settle: org=%s activated %s (%s) from the checkout session",
             sub.organization_id, plan.slug, interval)
    return True


class AutoRenewView(views.APIView):
    """POST {organization, enabled} - switch wallet auto-renew on or off.

    Opt-in and reversible. Turning it on is the customer's explicit instruction
    to spend their wallet balance on the next period; it never touches a card.
    """

    def post(self, request):
        org_id = request.data.get("organization")
        m = _membership(request.user, org_id)
        if not m or not m.can_manage:
            return Response({"detail": "Only Owners and Admins can change auto-renew."}, status=403)
        enabled = request.data.get("enabled")
        if not isinstance(enabled, bool):
            return Response({"detail": "enabled must be true or false."}, status=400)
        sub = _get_subscription(org_id)
        sub.auto_renew = enabled
        sub.save(update_fields=["auto_renew"])
        return Response(SubscriptionSerializer(sub).data)


class RedeemCreditView(views.APIView):
    """POST {organization, plan, interval} — buy a period with referral credit.

    Separate from CheckoutView rather than a flag on it: this path takes no
    payment, creates no Bachs session and has nothing to verify afterwards, so
    folding it in would mean threading "but not if paying by credit" through
    every branch of a method that already has several.

    Note what this deliberately does NOT do: award referral credit. Activation
    here passes no `paid_ref`, so spending credit cannot mint more of it. A
    chain of users redeeming free periods that each pay their referrer $2 would
    be a money printer.
    """

    def post(self, request):
        org_id = request.data.get("organization")
        m = _membership(request.user, org_id)
        if not m or not m.can_manage:
            return Response({"detail": "Only Owners and Admins can change the plan."}, status=403)

        plan = Plan.objects.filter(slug=request.data.get("plan")).first()
        if not plan:
            return Response({"detail": "Unknown plan."}, status=400)

        if plan.slug == "agency":
            from apps.billing.agency import can_buy
            from apps.organizations.models import Organization
            org = Organization.objects.filter(pk=org_id).first()
            if org is None or not can_buy(request.user, org):
                return Response({"detail": "Only the workspace owner can buy the Agency plan, "
                                           "because it covers every workspace they own."}, status=403)

        interval = (request.data.get("interval") or WEEKLY).lower()
        if interval not in INTERVAL_DAYS:
            return Response({"detail": "Interval must be 'weekly', 'monthly' or 'yearly'."}, status=400)
        if not plan.offers(interval):
            return Response({"detail": f"{plan.name} isn't available on {interval} billing."}, status=400)

        from apps.referrals.service import RedeemError, redeem
        try:
            redeem(request.user, plan, interval, org_id)
        except RedeemError as e:
            return Response({"detail": str(e)}, status=400)

        sub = _get_subscription(org_id)
        _activate(sub, plan, interval)
        return Response({"activated": True, "paid_with_credit": True,
                         **SubscriptionSerializer(sub).data})


class VerifyCheckoutView(views.APIView):
    """POST {organization} — called when the browser returns from Bachs.

    Confirms the payment with Bachs rather than waiting for a webhook, so the
    plan is live by the time the page reloads.
    """

    def post(self, request):
        org_id = request.data.get("organization")
        if not _membership(request.user, org_id):
            return Response({"detail": "Not a member of this workspace."}, status=403)
        sub = _get_subscription(org_id)
        activated = settle_pending_checkout(sub)
        sub.refresh_from_db()
        return Response({"activated": activated, **SubscriptionSerializer(sub).data})


class CheckoutView(views.APIView):
    """Start an upgrade. Free plans activate instantly. When Bachs is configured
    and the target plan has a Bachs product, we return a hosted checkout URL for
    the browser to redirect to; the webhook activates the plan after payment.
    When Bachs is not configured (dev), we activate immediately (stub)."""

    def post(self, request):
        org_id = request.data.get("organization")
        m = _membership(request.user, org_id)
        if not m or not m.can_manage:
            return Response({"detail": "Only Owners and Admins can change the plan."}, status=403)
        plan = Plan.objects.filter(slug=request.data.get("plan")).first()
        if not plan:
            return Response({"detail": "Unknown plan."}, status=400)

        if plan.slug == "agency":
            from apps.billing.agency import can_buy
            from apps.organizations.models import Organization
            org = Organization.objects.filter(pk=org_id).first()
            if org is None or not can_buy(request.user, org):
                return Response({"detail": "Only the workspace owner can buy the Agency plan, "
                                           "because it covers every workspace they own."}, status=403)

        interval = (request.data.get("interval") or WEEKLY).lower()
        if interval not in INTERVAL_DAYS:
            return Response({"detail": "Interval must be 'weekly', 'monthly' or 'yearly'."}, status=400)
        if not plan.offers(interval):
            return Response({"detail": f"{plan.name} isn't available on {interval} billing."}, status=400)

        # Promo code (Black Friday "double period"). Validated server-side before
        # anything is charged: a code that was entered but doesn't apply is a hard
        # error, so a customer is never quietly charged full price having thought
        # the promo applied. An empty code just means no promo.
        from apps.billing import promo as promo_mod
        promo_code = (request.data.get("promo_code") or "").strip()
        if promo_code:
            v = promo_mod.validate(promo_code, plan.slug, interval)
            if not v["valid"]:
                return Response({"detail": v["message"] or "That code isn't valid."}, status=400)

        sub = _get_subscription(org_id)
        product_id = plan.product_for(interval)

        # A genuinely free plan needs no payment.
        if plan.price_for(interval) == 0:
            _activate(sub, plan, interval, promo=promo_code)
            return Response({"activated": True, **SubscriptionSerializer(sub).data})

        # A PRICED plan must never activate without payment. This used to fall
        # through to the dev stub whenever Bachs was unconfigured or the product
        # id was missing — in production that hands out paid plans for free, and
        # it applies per interval, so a tier with no monthly product would give
        # monthly away while weekly charged correctly.
        if not bachs.is_enabled() or not product_id:
            import logging
            logging.getLogger("bachs").error(
                "checkout blocked: plan=%s interval=%s price=%s bachs_enabled=%s product_id=%r",
                plan.slug, interval, plan.price_for(interval), bachs.is_enabled(), product_id)
            if settings.DEBUG:
                _activate(sub, plan, interval, promo=promo_code)   # local development only
                return Response({"activated": True, **SubscriptionSerializer(sub).data})
            return Response(
                {"detail": f"{plan.name} isn't available on {interval} billing yet. "
                           "Please choose another option or contact support."},
                status=503)

        front = settings.FRONTEND_URL.rstrip("/")
        data, err = bachs.create_checkout_session(
            product_id=product_id,
            email=request.user.email,
            return_url=f"{front}/dashboard/billing?checkout=success",
            cancel_url=f"{front}/dashboard/billing?checkout=cancelled",
            metadata={"organization_id": str(org_id), "plan_slug": plan.slug,
                      "interval": interval},
        )
        if err:
            return Response({"detail": err}, status=502)
        checkout_url = (data.get("checkout_url") or data.get("url") or data.get("redirect_url")
                        or (data.get("data") or {}).get("checkout_url")
                        or (data.get("data") or {}).get("url"))
        session_id = _find_session_id(data)
        if not session_id:
            # Without an id we cannot confirm this payment later. Log the shape
            # we did get so the right key can be added rather than guessed at.
            import logging
            logging.getLogger("bachs").error(
                "checkout: NO session id in the Bachs response — org=%s plan=%s keys=%s",
                org_id, plan.slug, sorted(data.keys()) if isinstance(data, dict) else type(data))
        # Remember what they're buying so the webhook can activate it even if
        # Bachs doesn't echo our metadata back.
        sub.bachs_session_id = session_id
        sub.pending_plan_slug = plan.slug
        sub.pending_interval = interval
        # Carry the validated promo to activation — the webhook/settle poll run
        # out of band, after this request is long gone. Only a code that passed
        # validation above reaches here.
        sub.pending_promo = promo_code
        sub.save(update_fields=["bachs_session_id", "pending_plan_slug",
                                "pending_interval", "pending_promo"])
        if not checkout_url:
            return Response({"detail": "Bachs did not return a checkout URL.", "raw": data}, status=502)
        return Response({"checkout_url": checkout_url})


def _find_metadata(event: dict) -> dict:
    """Locate our checkout metadata in the webhook body. CONFIRM the exact path
    against a real Bachs event; we check the common nestings defensively."""
    for path in (("metadata",), ("data", "metadata"), ("data", "object", "metadata")):
        node = event
        ok = True
        for k in path:
            if isinstance(node, dict) and k in node:
                node = node[k]
            else:
                ok = False
                break
        if ok and isinstance(node, dict):
            return node
    return {}


def _find_session_id(event: dict) -> str:
    """Find the Bachs checkout/collection id in a webhook body OR in the
    create-checkout-session response.

    Reading only the top level cost us real money: the id came back nested, we
    stored "", and every payment made through that session became impossible to
    match — the webhook had nothing to look up and reconciliation skipped it.
    """
    for path in (("id",), ("data", "id"), ("data", "object", "id"),
                 ("session", "id"), ("checkout_session", "id"), ("data", "session", "id"),
                 ("reference",), ("data", "reference"), ("checkout_id",), ("data", "checkout_id"),
                 ("data", "checkout_session_id"), ("checkout_session_id",), ("session_id",)):
        node = event
        ok = True
        for k in path:
            if isinstance(node, dict) and k in node:
                node = node[k]
            else:
                ok = False
                break
        if ok and isinstance(node, str) and node:
            return node
    return ""


@method_decorator(csrf_exempt, name="dispatch")
class BachsWebhookView(views.APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        raw = request.body
        # V2 first: it carries its own timestamp and is what Bachs recommends
        # for new integrations. The others are accepted for older destinations.
        sig = (
            request.headers.get("X-Bachs-Signature-V2")
            or request.headers.get("Bachs-Signature")
            or request.headers.get("X-Bachs-Signature")
            or request.headers.get("Webhook-Signature")
            or ""
        )
        ts = request.headers.get("X-Bachs-Timestamp") or ""
        if not bachs.verify_signature(raw, sig, ts):
            # Logged loudly: a rejected webhook is indistinguishable from one
            # that never arrived, and that ambiguity cost a paying customer
            # their plan. settle_pending_checkout() is the safety net.
            import logging
            logging.getLogger("bachs").error(
                "bachs webhook REJECTED: signature did not verify "
                "(sig header=%s, timestamp header=%s, secret configured=%s, bytes=%d)",
                bool(sig), bool(ts),
                bool(getattr(settings, "BACHS_WEBHOOK_SECRET", "")), len(raw))
            return Response({"detail": "Invalid signature."}, status=400)
        try:
            event = json.loads(raw.decode())
        except Exception:
            return Response({"detail": "Bad payload."}, status=400)

        import logging
        log = logging.getLogger("bachs")
        etype = (event.get("type") or event.get("event") or "").lower()
        meta = _find_metadata(event)
        session_id = _find_session_id(event)

        # A successful payment, matched defensively across Bachs's event names
        # (collection.succeeded / checkout.completed / *.paid, but not *.failed).
        paid = any(k in etype for k in ("succeeded", "completed", "paid")) and "fail" not in etype
        if not paid:
            log.info("bachs webhook: ignoring event type=%s", etype)
            return Response({"received": True})

        # A private-domain purchase is a one-off, not a plan change. Without
        # this branch it would fall through and be read as a subscription
        # payment with no plan — activating nothing and losing the sale.
        # startswith, not ==: checkout tags renewals "private_domain_renew",
        # and an exact match sent those straight into the subscription branch,
        # where a one-off payment with no plan activates nothing at all.
        if (meta.get("kind") or "").startswith("private_domain"):
            from apps.links.models import PrivateDomainPurchase
            from apps.links.purchases import mark_paid
            purchase = None
            if meta.get("purchase_id"):
                purchase = PrivateDomainPurchase.objects.filter(pk=meta["purchase_id"]).first()
            if not purchase and session_id:
                purchase = PrivateDomainPurchase.objects.filter(bachs_session_id=session_id).first()
            if purchase:
                domain = mark_paid(purchase)
                log.info("bachs webhook: private domain paid org=%s domain=%s",
                         purchase.organization_id, domain.host if domain else "(none in stock)")
            else:
                log.warning("bachs webhook: private-domain payment with no matching purchase "
                            "(purchase_id=%r session=%r)", meta.get("purchase_id"), session_id)
            return Response({"received": True})

        # A wallet top-up is neither a plan nor a domain. Without this branch it
        # would fall through to the subscription logic, activate nothing, and
        # leave the customer with money taken and no balance.
        if (meta.get("kind") or "") == "wallet_topup":
            from apps.referrals.models import WalletTopup
            from apps.referrals.service import complete_topup
            topup = None
            if meta.get("topup_id"):
                topup = WalletTopup.objects.filter(pk=meta["topup_id"]).first()
            if not topup and session_id:
                topup = WalletTopup.objects.filter(bachs_session_id=session_id).first()
            if topup:
                # The event itself carries the amount; no need to re-fetch.
                entry = complete_topup(topup, event)
                log.info("bachs webhook: wallet topup user=%s credited=%s",
                         topup.user_id, bool(entry))
            else:
                log.error("bachs webhook: wallet topup with NO MATCHING ROW "
                          "(topup_id=%r session=%r) — money taken, nothing credited",
                          meta.get("topup_id"), session_id)
            return Response({"received": True})

        # Find the subscription: prefer our metadata org id, else the checkout
        # session id we saved. Find the plan: metadata, else the pending plan.
        sub = _get_subscription(meta["organization_id"]) if meta.get("organization_id") else None
        if not sub and session_id:
            sub = Subscription.objects.filter(bachs_session_id=session_id).first()
        plan_slug = meta.get("plan_slug") or (sub.pending_plan_slug if sub else "")
        plan = Plan.objects.filter(slug=plan_slug).first() if plan_slug else None
        interval = (meta.get("interval") or (sub.pending_interval if sub else "") or WEEKLY).lower()
        if interval not in INTERVAL_DAYS:
            interval = WEEKLY

        if sub and plan:
            _activate(sub, plan, interval, paid_ref=session_id or sub.bachs_session_id)
            log.info("bachs webhook: activated org=%s plan=%s interval=%s (type=%s)",
                     sub.organization_id, plan.slug, interval, etype)
        else:
            log.warning("bachs webhook: could NOT activate — type=%s sub_found=%s plan_slug=%r session=%r",
                        etype, bool(sub), plan_slug, session_id)
        return Response({"received": True})


class PublicStatsView(views.APIView):
    """Public, cached, read-only. Exposes one rounded-down number and nothing else."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        from .public_stats import public_customers_paid
        return Response({"customers_paid": public_customers_paid()})


class PromoInfoView(views.APIView):
    """Public: the running promo, for the banner and the checkout to display.

    Returns the code itself because a promo code is meant to be advertised — the
    whole point is for people to use it. Off (active=False) when no code is
    configured, so the banner disappears the moment the campaign ends.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        from apps.billing import promo as promo_mod
        return Response({
            "active": promo_mod.is_enabled(),
            "code": promo_mod.configured_code(),
            "multiplier": promo_mod.multiplier(),
            "plan": promo_mod.PROMO_PLAN,
            "plans": list(promo_mod.PROMO_PLANS),
            "intervals": promo_mod.PROMO_INTERVALS,
            "ends": promo_mod.ends_iso(),
        })
