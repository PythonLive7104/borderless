from django.contrib import admin
from django.utils import timezone

from . import rentals
from .models import AbuseReport, PrivateDomainPurchase, ShortDomain, ShortLink
from .sync import publish_link


def _skipped_sentence(skipped: dict) -> str:
    """Say which rows were left alone and why.

    A bare "3 skipped" sends the admin back to the list to work out which three
    and what to do about them, so each reason is named and the ones that will
    become releasable on their own say so.
    """
    if not skipped:
        return ""
    reasons = {
        rentals.PAID: "still paid up — leave them alone",
        rentals.GRACE: "lapsed but still in grace — their links are meant to keep working",
        rentals.NO_TERM: "owned with no end date — set one, or use Reclaim",
        rentals.UNOWNED: "nobody rents them",
    }
    parts = [f"{n} {reasons.get(state, state)}"
             for state, n in sorted(skipped.items(), key=lambda kv: -kv[1])]
    return "Skipped: " + "; ".join(parts) + "."


class RentalStateFilter(admin.SimpleListFilter):
    """Find the domains sitting idle on a lapsed rental.

    Rental state is a comparison between two dates and a grace period, so it
    cannot be a plain field filter — and without it, finding the domains that
    are ready to go back on sale means opening rows one at a time.
    """
    title = "rental"
    parameter_name = "rental"

    def lookups(self, request, model_admin):
        # Most actionable first: this filter is opened to answer "what can I
        # put back on sale?", not to browse.
        return [(s, rentals.LABELS[s]) for s in
                (rentals.IDLE_PLAN, rentals.RELEASABLE, rentals.GRACE,
                 rentals.PAID, rentals.NO_TERM, rentals.UNOWNED)]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        return rentals.filter_by_state(queryset, self.value())


@admin.register(ShortDomain)
class ShortDomainAdmin(admin.ModelAdmin):
    list_display = ("host", "health_badge", "rental", "active", "is_shared",
                    "organization", "is_default", "health_checked_at")
    # health first: "which domain is broken?" is the question this page gets
    # opened to answer, and scanning a status column beats opening each row.
    list_filter = ("health", RentalStateFilter, "active", "is_shared", "is_default")
    readonly_fields = ("health", "health_detail", "health_checked_at")
    actions = ("assign_to_workspace", "release_lapsed_rentals", "reclaim_for_abuse",
               "hold_as_private_stock", "return_to_shared_pool", "check_health")

    @admin.action(description="Allocate to a workspace — make it their private domain")
    def assign_to_workspace(self, request, queryset):
        """Hand a domain to a workspace directly, without a purchase.

        For money that came in outside checkout — a BTC payment, an offline
        deal, a comp. It does the same thing a paid purchase does to the row, so
        the result is a normal private domain in every downstream check.

        Two steps: pick the rows, then this renders a small form to choose the
        workspace and term. Nothing changes until that form is submitted.
        """
        from django.contrib import messages
        from django.http import HttpResponseRedirect
        from django.template.response import TemplateResponse
        from apps.organizations.models import Organization

        ids = request.POST.getlist("_selected_action") or list(
            queryset.values_list("pk", flat=True))
        domains = ShortDomain.objects.filter(pk__in=ids)

        if "apply" in request.POST:
            org_id = (request.POST.get("organization") or "").strip()
            org = Organization.objects.filter(pk=org_id).first() if org_id.isdigit() else None
            if not org:
                self.message_user(request, "Choose a workspace.", level=messages.ERROR)
                return HttpResponseRedirect(request.get_full_path())
            days = request.POST.get("days") or None
            make_default = bool(request.POST.get("make_default"))
            notify = bool(request.POST.get("notify"))
            granted, held = 0, []
            for d in domains:
                if d.sale_blocker and not request.POST.get("force"):
                    held.append(f"{d.host} ({d.sale_blocker})")
                    continue
                rentals.grant_to_org(d, org, days=int(days) if days else None,
                                     is_default=make_default, notify=notify)
                granted += 1
            msg = f"{granted} domain(s) allocated to {org.name}."
            if held:
                msg += (" Skipped (won't serve until fixed; use Force to override): "
                        + ", ".join(held) + ".")
            self.message_user(request, msg,
                              level=messages.WARNING if held else messages.SUCCESS)
            return HttpResponseRedirect(request.get_full_path())

        # First step: render the picker.
        ctx = {
            **self.admin_site.each_context(request),
            "title": "Allocate private domain to a workspace",
            "domains": domains,
            "organizations": Organization.objects.order_by("name"),
            "action_name": "assign_to_workspace",
            "selected": ids,
            "opts": self.model._meta,
        }
        return TemplateResponse(request, "admin/links/assign_domain.html", ctx)

    def get_queryset(self, request):
        # organization is rendered for every row by both the rental column and
        # the built-in one; without this the list costs a query per domain.
        return super().get_queryset(request).select_related("organization")

    @admin.display(description="Rental")
    def rental(self, obj):
        state = rentals.rental_state(obj)
        if state == rentals.UNOWNED:
            return "—"
        if state == rentals.NO_TERM:
            return "⚠️ owned, no end date"
        if state == rentals.IDLE_PLAN:
            # Says the term too, because the term is what looks reassuring here
            # and is the reason this domain was not already releasable: the
            # October 2026 top-up gave every domain a free year, so a term into
            # 2027 says nothing about whether the customer is still paying.
            term = (f" (term to {obj.private_until:%Y-%m-%d})"
                    if obj.private_until else "")
            return f"🔁 subscription lapsed — idle (stays with owner){term}"
        if state == rentals.PAID:
            return f"✅ paid to {obj.private_until:%Y-%m-%d}"
        if state == rentals.GRACE:
            return (f"⏳ expired {obj.private_until:%Y-%m-%d} — links paused, "
                    f"owner reminded until {obj.private_grace_ends:%Y-%m-%d}")
        return f"🔁 expired {obj.private_until:%Y-%m-%d} — links paused, stays with owner"

    @admin.action(description="Release idle domain — back on sale, notifies the owner")
    def release_lapsed_rentals(self, request, queryset):
        """Put an idle private domain back into purchasable stock.

        This is what the nightly job does, on demand and for chosen rows — for
        when the job is not running yet, or an admin is looking at a specific
        domain and wants it on sale now rather than tomorrow.

        Idle means one of two things, and the second is the common one:
        the rental term ran out and its grace period is over, OR the workspace's
        subscription lapsed more than a grace period ago, which stops their
        links serving at all and leaves the domain reserved against a customer
        who has left. The term alone is not trusted, because the October 2026
        top-up extended every domain by a free year regardless of who was still
        paying.

        Anything else is skipped and counted. Releasing a domain whose owner is
        still paying kills live campaigns, and releasing one inside grace breaks
        links while the owner is still being told they have time to renew;
        neither is recoverable by the customer. An admin who needs to take a
        domain back regardless has "Reclaim from the workspace (abuse)".
        """
        released = withdrawn = 0
        skipped = {}
        not_sellable = []

        for d in queryset:
            state = rentals.rental_state(d)
            if state not in rentals.IDLE_STATES:
                skipped[state] = skipped.get(state, 0) + 1
                continue
            withdrawn += rentals.release_to_stock(d, reason=state)
            released += 1
            # Back in stock is not the same as on sale: a retired, unverified,
            # blocklisted or dead domain is excluded from private_stock(). Say
            # so, with the reason, rather than let it sit unsold and
            # unexplained — the blocklisted case especially, because the row
            # otherwise looks completely normal.
            blocker = d.sale_blocker
            if blocker:
                not_sellable.append(f"{d.host} ({blocker})")

        if not released:
            self.message_user(
                request,
                "Nothing released. " + _skipped_sentence(skipped),
                level="WARNING")
            return

        msg = (f"{released} domain(s) released and back on sale"
               f" — {withdrawn} link(s) withdrawn, former owners notified.")
        if skipped:
            msg += " " + _skipped_sentence(skipped)
        self.message_user(request, msg)

        if not_sellable:
            self.message_user(
                request,
                "Released, but NOT offered for purchase: " + ", ".join(not_sellable) +
                ". Fix the cause or retire the domain — do not sell it as is.",
                level="WARNING")

        waiting = PrivateDomainPurchase.objects.filter(
            status=PrivateDomainPurchase.Status.PAID, domain__isnull=True).count()
        if waiting:
            self.message_user(
                request,
                f"{waiting} paid order(s) are waiting on stock — "
                f'select them on the Private domain purchases page and run "Fulfil now".',
                level="INFO")

    @admin.action(description="Reclaim from the workspace (abuse) — notifies them")
    def reclaim_for_abuse(self, request, queryset):
        """Take a private domain back from a workspace, in one step, with notice.

        return_to_shared_pool deliberately refuses to touch an owned domain, so
        reclaiming an abused one meant clearing the owner by hand and then
        running it — and the customer was told nothing at all. Their links
        simply stopped resolving and they found out by finding them broken.
        That is poor even for someone who earned it, and a reported domain is
        sometimes reported wrongly; the owner needs to know what happened and
        that their click history is intact.

        Held back as stock rather than returned to the shared pool: a host that
        has just been used for abuse should not start serving every other
        customer's links.
        """
        from apps.notifications.system import notify_workspace

        taken = skipped = 0
        for d in queryset:
            if d.organization_id is None:
                skipped += 1
                continue
            org = d.organization
            links = list(d.links.all())
            d.organization = None
            d.private_until = None
            d.is_shared = False          # sellable stock, NOT the public pool
            d.save(update_fields=["organization", "private_until", "is_shared"])
            for link in links:
                publish_link(link)       # withdraws them — no longer entitled
            notify_workspace(
                org,
                f"{d.host} has been withdrawn",
                f"We have withdrawn {d.host} from your workspace following a report of "
                f"abuse, and the {len(links)} link(s) on it no longer resolve.\n\n"
                f"Your links and their click history are still in your account. If you "
                f"believe this is a mistake, reply to this notice or contact support and "
                f"we will look again.",
            )
            taken += 1

        msg = f"{taken} domain(s) withdrawn and the owner notified."
        if skipped:
            msg += f" {skipped} skipped — nobody owns them."
        self.message_user(request, msg)

    @admin.display(description="Health", ordering="health")
    def health_badge(self, obj):
        icon = {"ok": "✅", "flagged": "⚠️",
                "unreachable": "❌", "unknown": "—"}.get(obj.health, "—")
        return f"{icon} {obj.get_health_display()}" + (
            f" — {obj.health_detail}" if obj.health_detail and obj.health != "ok" else "")

    @admin.action(description="Check health now (DNS, HTTPS, blacklist)")
    def check_health(self, request, queryset):
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        for host in queryset.values_list("host", flat=True):
            call_command("check_domain_health", host=host, stdout=out)
        bad = queryset.model.objects.filter(
            host__in=list(queryset.values_list("host", flat=True))
        ).exclude(health="ok")
        if bad:
            self.message_user(request, "Unhealthy: " + ", ".join(
                f"{d.host} ({d.get_health_display()})" for d in bad), level="ERROR")
        else:
            self.message_user(request, "All checked domains are serving normally.")

    @admin.action(description="Hold back as private stock (removes from the shared pool)")
    def hold_as_private_stock(self, request, queryset):
        n = queryset.filter(organization__isnull=True).update(is_shared=False, is_default=False)
        self.message_user(request, f"{n} domain(s) held as private stock. "
                                   "Assign one to a workspace to sell it.")

    @admin.action(description="Return to the shared pool")
    def return_to_shared_pool(self, request, queryset):
        sold = queryset.filter(organization__isnull=False).count()
        n = queryset.filter(organization__isnull=True).update(is_shared=True)
        msg = f"{n} domain(s) returned to the shared pool."
        if sold:
            msg += f" {sold} skipped — they belong to a workspace; clear the owner first."
        self.message_user(request, msg)
    search_fields = ("host",)


@admin.register(ShortLink)
class ShortLinkAdmin(admin.ModelAdmin):
    list_display = ("slug", "domain", "destination_url", "organization", "active", "url_safe",
                    "clicks", "created_at")
    list_filter = ("active", "url_safe", "bot_action", "domain")
    search_fields = ("slug", "destination_url", "title", "organization__name")
    readonly_fields = ("clicks", "human_clicks", "bot_clicks", "url_scanned_at", "created_at")
    actions = ("disable_and_withdraw",)

    def save_model(self, request, obj, form, change):
        """Push every admin edit to the engine.

        The redirect is served from Redis, not the database, so a change saved
        here is invisible to visitors until it is republished. Without this,
        unticking Active on a malicious link looks like it worked — the row says
        inactive — while the engine keeps redirecting every click.
        """
        super().save_model(request, obj, form, change)
        publish_link(obj)       # withdraws it when inactive; see publish_link()

    @admin.action(description="Disable and stop redirecting")
    def disable_and_withdraw(self, request, queryset):
        n = 0
        for link in queryset:
            link.active = False
            link.save(update_fields=["active"])
            publish_link(link)
            n += 1
        self.message_user(request, f"{n} link(s) disabled and withdrawn from the engine.")


@admin.register(AbuseReport)
class AbuseReportAdmin(admin.ModelAdmin):
    """Triage queue. Default view is the open reports, newest first."""
    list_display = ("created_at", "reason", "reported_slug", "open_link", "reported_text",
                    "status", "auto_disabled", "reporter_email", "link_active")
    list_filter = ("status", "reason", "auto_disabled")
    search_fields = ("slug", "reported_url", "reporter_email", "details")
    readonly_fields = ("created_at", "scan_result", "reporter_ip", "reported_url", "slug",
                       "open_link", "link_destination")
    actions = ("disable_links", "dismiss_reports")

    @admin.display(description="Slug", ordering="slug")
    def reported_slug(self, obj):
        return obj.slug or "none given"

    @admin.display(description="Reported link")
    def open_link(self, obj):
        """The matched short link, with a jump to its admin page, where it can be
        edited, disabled or deleted straight away."""
        if not obj.link_id:
            return "not matched"
        from django.urls import reverse
        from django.utils.html import format_html
        host = obj.link.domain.host if obj.link.domain_id else ""
        return format_html('<a href="{}">{}/{}</a>',
                           reverse("admin:links_shortlink_change", args=[obj.link_id]),
                           host, obj.link.slug)

    @admin.display(description="Where the link goes")
    def link_destination(self, obj):
        return obj.link.destination_url if obj.link_id else "-"

    @admin.display(description="What the reporter pasted")
    def reported_text(self, obj):
        t = obj.reported_url or ""
        return (t[:60] + "…") if len(t) > 60 else t

    @admin.display(boolean=True, description="Link live?")
    def link_active(self, obj):
        return bool(obj.link and obj.link.active)

    @admin.action(description="Disable the reported links and mark actioned")
    def disable_links(self, request, queryset):
        n = 0
        for report in queryset.select_related("link"):
            if report.link and report.link.active:
                report.link.active = False
                report.link.save(update_fields=["active"])
                publish_link(report.link)   # or the engine keeps redirecting
                n += 1
            report.status = AbuseReport.Status.ACTIONED
            report.resolved_at = timezone.now()
            report.save(update_fields=["status", "resolved_at"])
        self.message_user(request, f"{n} link(s) disabled.")

    @admin.action(description="Dismiss — no action needed")
    def dismiss_reports(self, request, queryset):
        queryset.update(status=AbuseReport.Status.DISMISSED, resolved_at=timezone.now())


@admin.register(PrivateDomainPurchase)
class PrivateDomainPurchaseAdmin(admin.ModelAdmin):
    """Private domain orders — including the ones we owe a domain on.

    This page did not exist, which meant the paid-but-not-yet-fulfilled backlog
    was invisible: finding out who had paid and was still waiting took a shell
    session. That is also where "they asked for a specific host" orders sit
    until someone registers the name, so it is the queue to work from.
    """
    list_display = ("id", "organization", "wanted", "amount", "status",
                    "paid_from", "created_at", "fulfilled_at")
    list_filter = ("status",)
    search_fields = ("requested_host", "organization__name", "organization__slug",
                     "bachs_session_id")
    readonly_fields = ("bachs_session_id", "paid_at", "fulfilled_at", "created_at")
    actions = ("refund_to_wallet", "fulfil_now", "download_proof")

    @admin.action(description="Download proof of fulfilment (PDF, or ZIP if several)")
    def download_proof(self, request, queryset):
        """Only delivered orders: proof of delivery for an unassigned or refunded
        order would be false, so those are skipped and named."""
        import io
        import zipfile
        from django.http import HttpResponse
        from apps.billing.proof import NotFulfilled, build_domain_pdf
        files, skipped = [], []
        for p in queryset.select_related("organization", "domain", "renew_domain")[:200]:
            try:
                files.append((p, build_domain_pdf(p)))
            except NotFulfilled:
                skipped.append(str(p.pk))
        if skipped:
            self.message_user(request, "Skipped (not delivered, or refunded): order "
                              + ", ".join(skipped), level="WARNING")
        if not files:
            return None
        if len(files) == 1:
            p, pdf = files[0]
            return HttpResponse(pdf, content_type="application/pdf", headers={
                "Content-Disposition": f'attachment; filename="proof-domain-order-{p.pk}.pdf"'})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p, pdf in files:
                z.writestr(f"proof-domain-order-{p.pk}.pdf", pdf)
        return HttpResponse(buf.getvalue(), content_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="proofs-domain-orders.zip"'})

    @admin.display(description="Wanted")
    def wanted(self, obj):
        if obj.domain_id:
            return obj.domain.host
        if obj.requested_host:
            return f"{obj.requested_host} (to register)"
        if obj.renew_domain_id:
            return f"renewal: {obj.renew_domain.host}"
        return "any from stock"

    @admin.display(description="Paid by")
    def paid_from(self, obj):
        # The wallet path stamps the note; anything else came through Bachs.
        return "wallet" if "wallet" in (obj.note or "").lower() else "card"

    @admin.action(description="Refund to wallet (could not source the domain)")
    def refund_to_wallet(self, request, queryset):
        """Put the money back as wallet credit and tell the customer.

        Only touches PAID orders. A FULFILLED one got what it paid for, and a
        REFUNDED one has already been settled — refunding either again would
        hand out money twice, so both are skipped rather than silently redone.

        Note this returns credit, not a card reversal. For a card purchase the
        customer gets spendable balance rather than money back in their bank;
        if they want the latter, refund it in Bachs instead and leave this
        order alone.
        """
        from apps.notifications.system import notify_workspace
        from apps.referrals.service import refund

        done = skipped = no_user = 0
        for p in queryset.select_related("organization", "user"):
            if p.status != PrivateDomainPurchase.Status.PAID:
                skipped += 1
                continue
            if p.user_id is None:
                # The buyer's account was deleted; there is no wallet to credit.
                no_user += 1
                continue

            wanted = p.requested_host or "a private domain"
            refund(p.user, int(p.amount) * 100,
                   note=f"Refund: could not source {wanted}"[:200])
            p.status = PrivateDomainPurchase.Status.REFUNDED
            p.save(update_fields=["status"])
            notify_workspace(
                p.organization,
                f"Refunded ${p.amount} for {wanted}",
                f"We could not register {wanted}, so the ${p.amount} you paid has been "
                f"returned to your wallet as credit. You can spend it on another "
                f"private domain, a plan or a renewal whenever you like.",
            )
            done += 1

        msg = f"{done} order(s) refunded to wallet and the customer notified."
        if skipped:
            msg += f" {skipped} skipped — not in the PAID state."
        if no_user:
            msg += f" {no_user} skipped — the buyer's account no longer exists."
        self.message_user(request, msg)

    @admin.action(description="Fulfil now (assign a domain from stock)")
    def fulfil_now(self, request, queryset):
        """Hand over a domain to an order that is paid and waiting.

        Use after adding the host to stock. An order naming a specific host is
        only filled once THAT host exists — assign_domain will not substitute a
        different name for one somebody asked for by name.
        """
        from .purchases import assign_domain

        filled = waiting = 0
        for p in queryset.filter(status=PrivateDomainPurchase.Status.PAID):
            if assign_domain(p):
                filled += 1
            else:
                waiting += 1
        self.message_user(
            request,
            f"{filled} order(s) fulfilled." +
            (f" {waiting} still waiting — the host they asked for is not in stock yet."
             if waiting else ""))
