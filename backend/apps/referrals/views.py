"""Referral dashboard endpoints.

Redemption lives in apps.billing.views alongside the rest of checkout, because
spending credit has to activate a subscription and that machinery belongs there.
This module only reads.
"""
from rest_framework import permissions, views
from rest_framework.response import Response

from .models import CreditEntry, wallet_for
from .service import summary


class MyReferralsView(views.APIView):
    """GET — code, balance, and who they've referred."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(summary(request.user))


class MyCreditLedgerView(views.APIView):
    """GET — the movements behind the balance.

    Shown because a balance nobody can account for is a support ticket. Every
    earn names the referral it came from; every spend names the plan.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        wallet = wallet_for(request.user)
        entries = (CreditEntry.objects
                   .filter(wallet=wallet)
                   .select_related("referral__referred")
                   .order_by("-created_at")[:200])
        return Response([{
            "amount_cents": e.amount_cents,
            "kind": e.kind,
            "note": e.note,
            "created_at": e.created_at,
        } for e in entries])


class WalletTopupView(views.APIView):
    """POST — start a wallet top-up. Returns a Bachs checkout URL.

    The amount is chosen on Bachs's own checkout page, because the product is
    "pay what you want". We therefore do NOT record an amount here: whatever we
    wrote would be a guess, and the only number that may ever reach a balance
    is the one Bachs confirms was paid.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from django.conf import settings
        from apps.billing import bachs
        from .models import WalletTopup

        amounts = getattr(settings, "BACHS_WALLET_TOPUP_PRODUCTS", {}) or {}
        product_id = getattr(settings, "BACHS_PRODUCT_WALLET_TOPUP", "")
        if amounts:
            # Fixed amounts: the customer must pick one we actually sell. The
            # number is only used to choose a product, never to credit anything.
            try:
                chosen = int(request.data.get("amount"))
            except (TypeError, ValueError):
                chosen = None
            if chosen not in amounts:
                return Response({"detail": "Choose one of the available amounts."}, status=400)
            product_id = amounts[chosen]
        if not bachs.is_enabled() or not product_id:
            import logging
            logging.getLogger("referrals").error(
                "wallet topup blocked: bachs_enabled=%s product_id=%r",
                bachs.is_enabled(), product_id)
            return Response({"detail": "Wallet top-ups aren't available just yet."}, status=503)

        org_id = request.data.get("organization") or None
        topup = WalletTopup.objects.create(user=request.user, organization_id=org_id)

        # Come back to wherever the top-up was started from. Someone told to
        # top up while ordering a domain should land back on that page, not be
        # dumped on the wallet to find their own way. Restricted to a dashboard
        # path so this can never be turned into an open redirect.
        back = str(request.data.get("return_to") or "/dashboard/referrals")
        if not back.startswith("/dashboard/") or "//" in back:
            back = "/dashboard/referrals"

        front = settings.FRONTEND_URL.rstrip("/")
        sep = "&" if "?" in back else "?"
        data, err = bachs.create_checkout_session(
            product_id=product_id,
            email=request.user.email,
            return_url=f"{front}{back}{sep}topup=success",
            cancel_url=f"{front}{back}{sep}topup=cancelled",
            metadata={"kind": "wallet_topup", "topup_id": str(topup.id),
                      "user_id": str(request.user.id)},
        )
        if err:
            return Response({"detail": err}, status=502)

        from apps.billing.views import _find_session_id
        topup.bachs_session_id = _find_session_id(data)
        topup.save(update_fields=["bachs_session_id"])

        url = (data.get("checkout_url") or data.get("url") or data.get("redirect_url")
               or (data.get("data") or {}).get("checkout_url"))
        if not url:
            return Response({"detail": "Bachs did not return a checkout URL."}, status=502)
        return Response({"checkout_url": url})


class WalletTopupOptionsView(views.APIView):
    """GET - which fixed amounts can be topped up, if any.

    An empty list with `available` true means one product whose amount is
    confirmed on the Bachs page (the older pay-what-you-want setup).
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from django.conf import settings
        amounts = sorted((getattr(settings, "BACHS_WALLET_TOPUP_PRODUCTS", {}) or {}).keys())
        single = bool(getattr(settings, "BACHS_PRODUCT_WALLET_TOPUP", ""))
        return Response({"amounts": amounts, "available": bool(amounts or single)})


class WalletTopupVerifyView(views.APIView):
    """POST — settle a top-up on return from checkout, by asking Bachs directly.

    The webhook cannot be the only path. A delivery that never arrives, or one
    rejected on signature, would mean money taken and no balance — so the
    browser polls this when it comes back, exactly as plan checkout does.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from apps.billing import bachs
        from .models import WalletTopup
        from .service import complete_topup

        pending = (WalletTopup.objects
                   .filter(user=request.user, status=WalletTopup.Status.PENDING)
                   .exclude(bachs_session_id="")
                   .first())
        if not pending:
            return Response({"paid": False})

        data, err = bachs.get_checkout_session(pending.bachs_session_id)
        if err or not bachs.session_is_paid(data):
            return Response({"paid": False})

        complete_topup(pending, data)
        pending.refresh_from_db()
        return Response({
            "paid": pending.status == WalletTopup.Status.CREDITED,
            "amount_cents": pending.amount_cents,
            "balance_cents": wallet_for(request.user).balance_cents,
        })


class PartnerView(views.APIView):
    """GET — the partner programme state for the signed-in user.

    `status` is none | pending | approved | rejected | suspended. Earnings,
    referrals and payouts are included only once approved (or suspended, so a
    suspended partner can still see what they are owed).
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from . import partners
        return Response(partners.dashboard(request.user))


class PartnerApplyView(views.APIView):
    """POST — apply to the programme (or re-apply after a rejection)."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from . import partners
        from .models import Partner
        d = request.data
        name = str(d.get("display_name") or "").strip()
        kind = str(d.get("kind") or "other")
        if not name:
            return Response({"detail": "Tell us your name or company."}, status=400)
        if kind not in Partner.Kind.values:
            return Response({"detail": "Choose what best describes you."}, status=400)
        website = str(d.get("website") or "").strip()
        if website and not website.lower().startswith(("http://", "https://")):
            website = "https://" + website
        audience = str(d.get("audience") or "").strip()
        if len(audience) < 20:
            return Response({"detail": "Say a little about how you'd introduce TryNoBot (a couple of sentences)."},
                            status=400)
        try:
            partners.apply(request.user, display_name=name, kind=kind, website=website,
                           audience=audience, payout_method=str(d.get("payout_method") or ""),
                           payout_details=str(d.get("payout_details") or ""))
        except ValueError as e:
            return Response({"detail": str(e)}, status=400)
        return Response(partners.dashboard(request.user), status=201)


class PartnerPayoutDetailsView(views.APIView):
    """PATCH — an approved partner updates where they want to be paid."""
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request):
        from . import partners
        from .models import Partner
        p = partners.partner_for(request.user)
        if not p or p.status != Partner.Status.APPROVED:
            return Response({"detail": "Only approved partners can do this."}, status=403)
        try:
            p.payout_method, p.payout_details = partners.clean_payout(
                request.data.get("payout_method"), request.data.get("payout_details"))
        except ValueError as e:
            return Response({"detail": str(e)}, status=400)
        p.save(update_fields=["payout_method", "payout_details"])
        return Response(partners.dashboard(request.user))


class PartnerTermsView(views.APIView):
    """GET — the public programme terms, for the marketing page."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        from . import partners
        return Response(partners.program_terms())
