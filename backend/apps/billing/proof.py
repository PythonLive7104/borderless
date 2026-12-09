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


def build_pdf(record) -> bytes:
    org = record.organization
    owner = getattr(org, "owner", None)
    merchant = getattr(settings, "COMPANY_LEGAL_NAME", "") or "TryNoBot"
    u = usage_evidence(record)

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

    interval = record.get_interval_display().lower()
    story = [
        Paragraph("Proof of fulfilment", h1),
        Paragraph(f"{merchant} · {settings.FRONTEND_URL}", sub),
        Paragraph(f"Generated {_fmt(timezone.now())}", sub),

        Paragraph("Payment", h2),
        table([
            ("Payment reference", record.reference),
            ("Payment method", record.get_provider_display()),
            ("Amount", f"${record.amount_usd} USD"),
            ("Paid on", _fmt(record.paid_at)),
            ("Product", f"{record.plan_name} plan, {interval} access"),
            *([("Promo code", record.promo_code)] if record.promo_code else []),
        ]),

        Paragraph("Customer", h2),
        table([
            ("Workspace", org.name),
            ("Account email", getattr(owner, "email", "—")),
            ("Workspace created", _fmt(getattr(org, "created_at", None))),
        ]),

        Paragraph("Service delivered", h2),
        Paragraph(
            "TryNoBot is an online traffic-quality service. The purchase is digital access to the "
            "software for a fixed period; nothing is shipped. Access is granted automatically when "
            "the payment is confirmed.", cell),
        Spacer(1, 4),
        table([
            ("Access granted from", _fmt(record.access_start)),
            ("Access valid until", _fmt(record.access_end)),
            ("Plan activated", f"{record.plan_name} ({interval})"),
        ]),

        Paragraph("Evidence the service was used", h2),
        table([
            ("Websites in the workspace", u["sites"]),
            ("Traffic events recorded during this access period", f"{u['events']:,}"),
            ("Most recent event recorded", _fmt(u["last_event"])),
        ]),
        Spacer(1, 10),
        Paragraph(
            "Figures above are counted from the platform's own records at the time this document was "
            "generated. A count of zero means the customer had not yet sent traffic, not that access "
            "was withheld.", small),
    ]
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=18 * mm, bottomMargin=18 * mm,
                      title=f"Proof of fulfilment {record.reference}", author=merchant).build(story)
    return buf.getvalue()
