from django import forms
from django.contrib import admin
from .models import BtcPayment, Plan, Subscription
from . import btcpay


class OrganizationEmailChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.name} ({obj.owner.email})"


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "monthly_events", "retention_days", "team_members")


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("organization", "plan", "status", "comped", "period_start", "period_end")
    list_filter = ("status", "comped")
    actions = ("mark_comped", "mark_paid")

    @admin.action(description="Mark as comped (given free, not counted as a customer)")
    def mark_comped(self, request, queryset):
        n = queryset.update(comped=True)
        self.message_user(request, f"Marked {n} subscription(s) as comped.")

    @admin.action(description="Mark as paid (really paid; counted as a customer)")
    def mark_paid(self, request, queryset):
        n = queryset.update(comped=False)
        self.message_user(request, f"Marked {n} subscription(s) as paid.")

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "organization":
            kwargs["form_class"] = OrganizationEmailChoiceField
        formfield = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == "organization" and formfield:
            formfield.queryset = formfield.queryset.select_related("owner")
        return formfield


@admin.register(BtcPayment)
class BtcPaymentAdmin(admin.ModelAdmin):
    """Direct Bitcoin payments awaiting confirmation.

    The default view is the pending queue, newest first — the list to work.
    'Confirm' is the only step that activates a plan, and it runs the same
    activation as every other paid path, so a BTC-paid workspace is identical
    afterwards. Both actions are idempotent: re-running on an already-decided
    payment does nothing, so a double-click can't double-activate.
    """
    list_display = ("created_at", "organization", "kind", "label", "plan", "interval",
                    "amount_usd", "status", "tx_reference", "reviewed_by", "reviewed_at")
    list_filter = ("status", "kind", "interval")

    @admin.display(description="For")
    def label(self, obj):
        from .serializers import BtcPaymentSerializer
        return BtcPaymentSerializer().get_label(obj)
    search_fields = ("organization__name", "organization__slug", "tx_reference", "address")
    readonly_fields = ("organization", "kind", "plan", "interval", "amount_usd", "address",
                       "pd_renew_domain", "pd_requested_domain", "pd_requested_host",
                       "created_by", "created_at", "reviewed_by", "reviewed_at")
    # status leads the filters so the pending queue is one click away.
    actions = ("confirm_payments", "reject_payments")

    @admin.action(description="Confirm payment — activates the plan")
    def confirm_payments(self, request, queryset):
        done = skipped = 0
        for p in queryset:
            if btcpay.confirm(p, admin_user=request.user):
                done += 1
            else:
                skipped += 1
        msg = f"{done} payment(s) confirmed and granted (plan or private domain)."
        if skipped:
            msg += f" {skipped} skipped — not pending (already decided)."
        self.message_user(request, msg)

    @admin.action(description="Reject payment — no plan change")
    def reject_payments(self, request, queryset):
        n = sum(1 for p in queryset if btcpay.reject(p, admin_user=request.user,
                                                      reason="Rejected by admin."))
        self.message_user(request, f"{n} payment(s) rejected.")
