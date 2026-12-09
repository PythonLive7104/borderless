"""Proof of fulfilment: a one-page PDF showing that a paid subscription payment
was followed by access being granted.

Payment processors ask for this on dispute or underwriting review. Everything on
the page is read from our own records at generation time; nothing is invented or
rounded up. Usage figures are counts of what the workspace actually recorded.
"""
from datetime import timezone as dt_timezone
from io import BytesIO

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _fmt(dt):
    return dt.astimezone(dt_timezone.utc).strftime("%d %b %Y, %H:%M UTC") if dt else "—"


def usage_evidence(record):
    """What the workspace actually did with the access this payment bought."""
    from apps.traffic.models import TrafficEvent
    from apps.websites.models import Website
    org = record.organization
    sites = Website.objects.filter(organization=org).count()
    start = record.access_start or record.paid_at
    end = min(record.access_end, timezone.now()) if record.access_end else timezone.now()
    ev = TrafficEvent.objects.filter(website__organization=org, created_at__gte=start, created_at__lte=end)
    last = ev.order_by("-created_at").values_list("created_at", flat=True).first()
    return {"sites": sites, "events": ev.count(), "last_event": last}


def _render(title, ref, sections, footer) -> bytes:
    """Shared one-page layout. `sections` is [(heading, rows | paragraph_text)]."""
    merchant = getattr(settings, "COMPANY_LEGAL_NAME", "") or "TryNoBot"
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=18, spaceAfter=2)
    sub = ParagraphStyle("sub", parent=ss["Normal"], textColor=colors.HexColor("#555555"), fontSize=9.5)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=11.5, spaceBefore=14, spaceAfter=4)
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8.5, textColor=colors.HexColor("#666666"), leading=11)
    cell = ParagraphStyle("cell", parent=ss["Normal"], fontSize=9.5, leading=12)

    def table(rows):
        t = Table([[Paragraph(f"<b>{a}</b>", cell), Paragraph(str(b), cell)] for a, b in rows],
                  colWidths=[52 * mm, 118 * mm])
        t.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#dddddd")),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        return t

    story = [Paragraph(title, h1),
             Paragraph(f"{merchant} · {settings.FRONTEND_URL}", sub),
             Paragraph(f"Generated {_fmt(timezone.now())}", sub)]
    for heading, body in sections:
        story.append(Paragraph(heading, h2))
        story.append(Paragraph(body, cell) if isinstance(body, str) else table(body))
    story += [Spacer(1, 10), Paragraph(footer, small)]
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=18 * mm, bottomMargin=18 * mm,
                      title=f"{title} {ref}", author=merchant).build(story)
    return buf.getvalue()


def build_pdf(record) -> bytes:
    """Subscription payment."""
    org = record.organization
    owner = getattr(org, "owner", None)
    u = usage_evidence(record)
    interval = record.get_interval_display().lower()
    return _render("Proof of fulfilment", record.reference, [
        ("Payment", [
            ("Payment reference", record.reference),
            ("Payment method", record.get_provider_display()),
            ("Amount", f"${record.amount_usd} USD"),
            ("Paid on", _fmt(record.paid_at)),
            ("Product", f"{record.plan_name} plan, {interval} access"),
            *([("Promo code", record.promo_code)] if record.promo_code else []),
        ]),
        ("Customer", [
            ("Workspace", org.name),
            ("Account email", getattr(owner, "email", "—")),
            ("Workspace created", _fmt(getattr(org, "created_at", None))),
        ]),
        ("Service delivered",
         "TryNoBot is an online traffic-quality service. The purchase is digital access to the "
         "software for a fixed period; nothing is shipped. Access is granted automatically when "
         "the payment is confirmed."),
        ("Access", [
            ("Access granted from", _fmt(record.access_start)),
            ("Access valid until", _fmt(record.access_end)),
            ("Plan activated", f"{record.plan_name} ({interval})"),
        ]),
        ("Evidence the service was used", [
            ("Websites in the workspace", u["sites"]),
            ("Traffic events recorded during this access period", f"{u['events']:,}"),
            ("Most recent event recorded", _fmt(u["last_event"])),
        ]),
    ], "Figures above are counted from the platform's own records at the time this document was "
       "generated. A count of zero means the customer had not yet sent traffic, not that access "
       "was withheld.")


class NotFulfilled(Exception):
    """Raised when asked for proof of delivery of something not delivered."""


def build_domain_pdf(purchase) -> bytes:
    """Private-domain purchase. Only for orders that were paid AND delivered:
    a proof of fulfilment for an undelivered or refunded order would be false."""
    from apps.links.models import PrivateDomainPurchase as P
    if purchase.status != P.Status.FULFILLED or not purchase.domain_id:
        raise NotFulfilled(f"Order {purchase.pk} is {purchase.get_status_display().lower()}, not delivered.")
    org = purchase.organization
    owner = getattr(org, "owner", None)
    d = purchase.domain
    links = d.links.count() if hasattr(d, "links") else 0
    wallet = "wallet" in (purchase.note or "").lower()
    renewal = bool(purchase.renew_domain_id)
    return _render("Proof of fulfilment", f"domain-order-{purchase.pk}", [
        ("Payment", [
            ("Order number", purchase.pk),
            ("Payment reference", purchase.bachs_session_id or "—"),
            ("Paid with", "Account credit (wallet)" if wallet else "Card / checkout (Bachs)"),
            ("Amount", f"${purchase.amount} USD"),
            ("Paid on", _fmt(purchase.paid_at)),
            ("Product", "Private short domain, renewal" if renewal else "Private short domain, exclusive use"),
        ]),
        ("Customer", [
            ("Workspace", org.name),
            ("Account email", getattr(owner, "email", "—")),
        ]),
        ("Service delivered",
         "A private short domain is a hostname assigned for the exclusive use of one workspace, "
         "used to host that workspace's redirect links. It is a rental of exclusive use, not a "
         "transfer of domain registration. Nothing is shipped."),
        ("Delivery", [
            ("Domain assigned", d.host),
            ("Assigned on", _fmt(purchase.fulfilled_at)),
            ("Exclusive use paid through", _fmt(d.private_until)),
            ("Redirect links on this domain", links),
        ]),
    ], "Figures above are read from the platform's own records at the time this document was "
       "generated.")
