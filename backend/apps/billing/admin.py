from django import forms
from django.contrib import admin
from .models import BtcPayment, PaymentRecord, Plan, Subscription
from . import btcpay


class OrganizationEmailChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.name} ({obj.owner.email})"


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "monthly_events", "retention_days", "team_members")


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    # "plan" alone prints Plan.__str__, which always shows the WEEKLY price
    # ("$25/wk") whatever the customer bought. These two columns show what the
    # subscription is actually on.
    list_display = ("organization", "plan_name", "billing", "status", "comped",
                    "period_start", "period_end")
    list_filter = ("status", "interval", "comped", "plan")
    list_select_related = ("organization", "plan")
    actions = ("mark_comped", "mark_paid")

    @admin.display(description="Plan", ordering="plan__sort")
    def plan_name(self, obj):
        return obj.plan.name

    @admin.display(description="Billing", ordering="interval")
    def billing(self, obj):
        if obj.status == obj.Status.TRIALING:
            return "Trial"
        unit = {"weekly": "wk", "monthly": "mo", "yearly": "yr"}.get(obj.interval, obj.interval)
        return f"{obj.get_interval_display()} · ${obj.plan.price_for(obj.interval)}/{unit}"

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


@admin.register(PaymentRecord)
class PaymentRecordAdmin(admin.ModelAdmin):
    """Real payments that granted access, with a proof-of-fulfilment PDF each.

    Rows appear automatically from now on. For earlier payments, add a row by
    hand using the amount, date and reference from the gateway dashboard.
    """
    list_display = ("paid_at", "organization", "plan_name", "interval", "amount_usd",
                    "provider", "reference", "pdf")
    list_filter = ("provider", "interval")
    search_fields = ("organization__name", "organization__owner__email", "reference")
    date_hierarchy = "paid_at"
    actions = ("download_proof",)

    def get_urls(self):
        from django.urls import path
        return [path("<int:pk>/proof/", self.admin_site.admin_view(self.proof_view),
                     name="billing_paymentrecord_proof")] + super().get_urls()

    @admin.display(description="Proof of fulfilment")
    def pdf(self, obj):
        from django.urls import reverse
        from django.utils.html import format_html
        return format_html('<a href="{}">Download PDF</a>',
                           reverse("admin:billing_paymentrecord_proof", args=[obj.pk]))

    def proof_view(self, request, pk):
        from django.http import Http404, HttpResponse
        from .proof import build_pdf
        obj = self.get_queryset(request).filter(pk=pk).first()
        if obj is None or not self.has_view_permission(request, obj):
            raise Http404
        return HttpResponse(build_pdf(obj), content_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="proof-of-fulfilment-{obj.pk}.pdf"'})

    @admin.action(description="Download proof of fulfilment (PDF, or ZIP if several)")
    def download_proof(self, request, queryset):
        import io
        import zipfile
        from django.http import HttpResponse
        from .proof import build_pdf
        rows = list(queryset.select_related("organization")[:200])
        if len(rows) == 1:
            return HttpResponse(build_pdf(rows[0]), content_type="application/pdf", headers={
                "Content-Disposition": f'attachment; filename="proof-of-fulfilment-{rows[0].pk}.pdf"'})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for r in rows:
                z.writestr(f"proof-of-fulfilment-{r.paid_at:%Y%m%d}-{r.pk}.pdf", build_pdf(r))
        return HttpResponse(buf.getvalue(), content_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="proofs-of-fulfilment.zip"'})
