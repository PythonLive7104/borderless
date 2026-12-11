"""White-label client report: a one-to-two page PDF an agency can send a client.

Built from the same numbers as the weekly email and the dashboard
(weekly_report.build_report), so the three can never disagree. Branding is the
workspace's own: a name, one accent colour, a free-text note and an option to
omit our attribution line. No logo upload.

Honesty rules carried over: flagged is not fraud, dollar exposure is labelled an
estimate and only shown when the workspace has set its own CPC, and a report for
a period with no traffic says so instead of showing zeros as results.
"""
from datetime import datetime, timedelta, timezone as dt_tz
from io import BytesIO
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .weekly_report import build_report

RANGES = {"7d": 7, "30d": 30}


def window(range_key: str, now=None):
    """The last N FULL UTC days, ending at today 00:00 (same convention as the weekly report)."""
    days = RANGES.get(range_key, 7)
    now = now or datetime.now(dt_tz.utc)
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return end - timedelta(days=days), end


def _pct(v):
    return "—" if v is None else f"{v:.0%}"


def _delta_text(cur, prev):
    if cur is None or prev is None:
        return ""
    d = (cur - prev) * 100
    return f"{'+' if d >= 0 else ''}{d:.0f} pts vs previous period"


def build_pdf(org, range_key="7d") -> bytes:
    start, end = window(range_key)
    r = build_report(org.id, start, end)
    brand = (org.report_brand_name or org.name).strip()
    accent = colors.HexColor(org.report_accent) if org.report_accent else colors.HexColor("#2563eb")
    t, p = r["this_week"], r["last_week"]

    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=20, textColor=accent, spaceAfter=2)
    sub = ParagraphStyle("sub", parent=ss["Normal"], fontSize=9.5, textColor=colors.HexColor("#555555"))
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12, spaceBefore=14, spaceAfter=4)
    body = ParagraphStyle("body", parent=ss["Normal"], fontSize=9.5, leading=13)
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8, leading=10.5, textColor=colors.HexColor("#666666"))
    tile_v = ParagraphStyle("tv", parent=ss["Normal"], fontSize=18, leading=22, textColor=accent, alignment=1)
    tile_l = ParagraphStyle("tl", parent=ss["Normal"], fontSize=8, leading=10, textColor=colors.HexColor("#666666"), alignment=1)

    period = f"{start:%d %b %Y} to {(end - timedelta(days=1)):%d %b %Y}"
    story = [
        Paragraph(escape(brand), h1),
        Paragraph(f"Traffic quality report for {escape(org.name)}", body),
        Paragraph(f"{period} (UTC)", sub),
    ]

    if not r["has_traffic"]:
        story += [Spacer(1, 10), Paragraph(
            "No traffic was recorded in this period, so there is nothing to report yet. "
            "Check that the tracking snippet is installed on every page.", body)]
    else:
        def tile(value, label, extra=""):
            cell = [Paragraph(escape(str(value)), tile_v), Paragraph(escape(label), tile_l)]
            if extra:
                cell.append(Paragraph(escape(extra), tile_l))
            return cell
        tiles = Table([[
            tile(f"{t['events']:,}", "visits scored"),
            tile(_pct(t["quality"]), "traffic quality", _delta_text(t["quality"], p["quality"])),
            tile(f"{t['flagged']:,}", "visits flagged"),
            tile(f"{t['blocked'] + t['redirected']:,}", "blocked or redirected"),
        ]], colWidths=[42 * mm] * 4)
        tiles.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
            ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story += [Spacer(1, 10), tiles]
        story.append(Paragraph(
            "Traffic quality is the share of scored visits that looked like real people. "
            "Verified search crawlers are left out of every figure.", small))

        if r["estimated_exposure"] is not None:
            story += [Paragraph("Estimated budget exposure", h2), Paragraph(
                f"About ${r['estimated_exposure']:,.2f} of paid clicks ({r['invalid_paid_clicks']:,} clicks) "
                f"looked automated or invalid, at an average cost per click of ${r['avg_cpc']:.2f}. "
                "This is an estimate from the average cost per click entered for this workspace. "
                "It is not a verified saving or a refund amount.", body)]

        def top_table(title, rows):
            if not rows:
                return
            data = [["", "Visits", "Flagged", "Share"]] + [
                [Paragraph(escape(str(x["key"])), body), f"{x['total']:,}", f"{x['flagged']:,}", f"{x['share']:.0%}"]
                for x in rows]
            tb = Table(data, colWidths=[78 * mm, 28 * mm, 28 * mm, 28 * mm])
            tb.setStyle(TableStyle([
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#666666")),
                ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#dddddd")),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ]))
            story.extend([Paragraph(title, h2), tb])

        top_table("Sources with the most flagged visits", r["top_sources"])
        top_table("Campaigns with the most flagged visits", r["top_campaigns"])
        top_table("Countries with the most flagged visits", r["top_countries"])

        story.append(Paragraph("What we recommend", h2))
        for rec in r["recommendations"]:
            story.append(Paragraph("• " + escape(rec), body))

    if org.report_note:
        story += [Paragraph("Note", h2), Paragraph(escape(org.report_note), body)]

    foot = ("A flagged visit is suspicious, not proven fraud, and some automated visits look human. "
            "Figures are counted from recorded traffic at the time this report was generated.")
    if not org.report_hide_attribution:
        foot += " Traffic scoring by TryNoBot."
    story += [Spacer(1, 14), Paragraph(foot, small)]

    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=18 * mm, bottomMargin=18 * mm,
                      title=f"{brand} traffic quality report", author=brand).build(story)
    return buf.getvalue()
