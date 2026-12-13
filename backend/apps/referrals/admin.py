from django.contrib import admin

from django.contrib import messages
from django.utils import timezone

from . import partners
from .models import (CreditEntry, Partner, PartnerCommission, PartnerPayout, Referral,
                     Wallet)


@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = ("user", "code", "balance_cents", "earned_cents", "created_at")
    search_fields = ("user__email", "code")
    # The balance is a running total of the ledger, maintained transactionally.
    # Typing a new number here would desynchronise it from the entries that
    # explain it — adjust by adding a CreditEntry instead.
    readonly_fields = ("balance_cents", "earned_cents", "code", "user", "created_at")


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display = ("referrer", "referred", "code", "reward_count", "first_reward_at", "created_at")
    search_fields = ("referrer__email", "referred__email", "code")
    readonly_fields = ("referrer", "referred", "code", "created_at")


@admin.register(CreditEntry)
class CreditEntryAdmin(admin.ModelAdmin):
    list_display = ("wallet", "amount_cents", "kind", "source_ref", "created_at")
    list_filter = ("kind",)
    search_fields = ("wallet__user__email", "source_ref", "note")
    readonly_fields = ("wallet", "amount_cents", "kind", "referral", "source_ref", "created_at")


@admin.register(Partner)
class PartnerAdmin(admin.ModelAdmin):
    list_display = ("display_name", "user", "kind", "status", "commission_percent",
                    "payable", "applied_at")
    list_filter = ("status", "kind")
    search_fields = ("display_name", "user__email", "website")
    readonly_fields = ("user", "applied_at", "decided_at")
    actions = ["approve", "reject", "suspend", "record_payout"]

    @admin.display(description="Payable now")
    def payable(self, obj):
        return f"${partners.totals(obj)['payable_cents'] / 100:.2f}"

    def _set(self, request, qs, status):
        changed = list(qs.exclude(status=status).select_related("user"))
        n = qs.update(status=status, decided_at=timezone.now())
        for p in changed:                       # only those whose status really changed
            p.status = status
            partners.notify_decision(p)
        self.message_user(request, f"{n} partner(s) set to {status}.")

    @admin.action(description="Approve selected partners")
    def approve(self, request, qs):
        self._set(request, qs, Partner.Status.APPROVED)

    @admin.action(description="Reject selected applications")
    def reject(self, request, qs):
        self._set(request, qs, Partner.Status.REJECTED)

    @admin.action(description="Suspend selected partners (stops new commissions)")
    def suspend(self, request, qs):
        self._set(request, qs, Partner.Status.SUSPENDED)

    @admin.action(description="Record payout: mark everything payable as PAID (after you have sent the money)")
    def record_payout(self, request, qs):
        for p in qs:
            payout = partners.create_payout(p, note="Recorded from admin")
            if payout:
                self.message_user(
                    request, f"{p.display_name}: recorded ${payout.amount_cents / 100:.2f} "
                             f"(pay to: {partners.payout_label(p.payout_method) or 'no method set'}, {p.payout_details or 'no address set'}). Add the "
                             "transaction reference on the payout record.")
            else:
                self.message_user(
                    request, f"{p.display_name}: nothing payable yet (minimum "
                             f"${partners.min_payout_cents() // 100}, after the hold period).",
                    level=messages.WARNING)


@admin.register(PartnerCommission)
class PartnerCommissionAdmin(admin.ModelAdmin):
    list_display = ("partner", "commission_cents", "payment_cents", "percent", "status",
                    "eligible_at", "created_at")
    list_filter = ("status",)
    search_fields = ("partner__display_name", "partner__user__email", "source_ref")
    readonly_fields = ("partner", "referral", "source_ref", "payment_cents", "percent",
                       "commission_cents", "payout", "created_at")
    actions = ["void"]

    @admin.action(description="Void selected commissions (refund / fraud). Paid ones are skipped.")
    def void(self, request, qs):
        n = qs.exclude(status=PartnerCommission.Status.PAID).update(
            status=PartnerCommission.Status.VOID)
        self.message_user(request, f"{n} commission(s) voided.")


@admin.register(PartnerPayout)
class PartnerPayoutAdmin(admin.ModelAdmin):
    list_display = ("partner", "amount_cents", "method", "reference", "created_at")
    search_fields = ("partner__display_name", "reference")
    readonly_fields = ("partner", "amount_cents", "created_at")
