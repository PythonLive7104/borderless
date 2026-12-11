"""Auto-renewal from the wallet, and the "your plan has expired" email.

Two rules shape everything here:

  * Auto-renew is OPT-IN and pays from the WALLET only. Nothing in this module
    can charge a card or a crypto address; the worst it can do is spend a
    balance the owner put there and told us to spend. The product has always
    said nothing renews by itself, so the switch is off until someone turns it
    on, and a short balance means "no renewal", never "partial payment".
  * Every job is idempotent. It runs hourly from cron, so each step must be
    safe to repeat: a renewal moves the deadline forward (so the next run no
    longer qualifies), and an expiry notice is keyed on the deadline it was
    sent for.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.utils import timezone

from apps.staff.mailer import render_email

log = logging.getLogger("billing.renewals")

#: Renew this long before access runs out. Unused days roll over on renewal, so
#: renewing early costs the customer nothing, and it means a flaky run of the
#: job cannot let a paying workspace lapse for want of a few minutes.
RENEW_AHEAD = timedelta(hours=24)
#: Do not resurrect a subscription that has been dead this long just because
#: the wallet was topped up later: they may well have moved on.
RENEW_BEHIND = timedelta(days=7)


def _front() -> str:
    return getattr(settings, "FRONTEND_URL", "https://trynobot.com").rstrip("/")


def _usd(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _button(label: str, href: str) -> str:
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:24px 0;">'
            f'<tr><td style="background:#2563eb;border-radius:999px;">'
            f'<a href="{href}" style="display:inline-block;padding:14px 30px;color:#ffffff;'
            f'font-weight:700;font-size:15px;text-decoration:none;">{label}</a>'
            f'</td></tr></table>')


def _send(to: str, subject: str, body_html: str) -> bool:
    """Branded multipart email. Never raises: a mail failure must not undo a
    renewal that already happened or stop the rest of the batch."""
    try:
        html, text = render_email(subject, body_html)
        msg = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [to])
        msg.attach_alternative(html, "text/html")
        msg.send(fail_silently=False)
        return True
    except Exception:  # pragma: no cover - defensive
        log.exception("could not send %r to %s", subject, to)
        return False


def _owner(sub):
    return getattr(sub.organization, "owner", None)


# --- the expiry email --------------------------------------------------------

def expiry_email(sub, balance_cents: int, price_cents: int) -> tuple[str, str]:
    """(subject, body_html) for an expired plan or trial."""
    front = _front()
    plan = sub.plan.name
    trial = sub.status == sub.Status.TRIALING
    deadline = sub._deadline()
    when = f"{deadline:%d %B %Y}" if deadline else "recently"
    org = sub.organization.name

    if trial:
        subject = "Your TryNoBot trial has ended"
        headline = "Your free trial has ended"
        lead = (f"Your trial for <b>{org}</b> ended on {when}, so protection is paused. "
                f"Pick a plan to switch it back on. It takes about a minute, and everything "
                f"you set up is still there.")
    else:
        subject = f"Your {plan} plan has expired"
        headline = f"Your {plan} plan has expired"
        lead = (f"Access for <b>{org}</b> ended on {when}. Until you renew, TryNoBot is no "
                f"longer scoring or blocking your traffic, and your redirect links have "
                f"stopped working. Your website itself is unaffected.")

    paused = ("<ul style=\"margin:12px 0 0;padding-left:20px;color:#334155;\">"
              "<li>Bot and click-fraud protection is switched off</li>"
              "<li>Your short links and redirects don&#8217;t resolve</li>"
              "<li>No new traffic is being analysed</li></ul>")

    wallet = ""
    if price_cents and balance_cents >= price_cents:
        wallet = (f'<p style="margin:18px 0 0;padding:14px 16px;background:#ecfdf5;border-radius:12px;'
                  f'color:#065f46;"><b>You have {_usd(balance_cents)} in your wallet</b>, which covers '
                  f'a renewal. One click and you&#8217;re protected again.</p>')
    elif price_cents and balance_cents > 0:
        wallet = (f'<p style="margin:18px 0 0;padding:14px 16px;background:#fffbeb;border-radius:12px;'
                  f'color:#92400e;">Your wallet holds {_usd(balance_cents)}; renewing costs '
                  f'{_usd(price_cents)}. Add funds or pay at checkout.</p>')
    if getattr(sub, "auto_renew", False) and price_cents and balance_cents < price_cents:
        wallet += (f'<p style="margin:12px 0 0;padding:14px 16px;background:#fef2f2;border-radius:12px;'
                   f'color:#991b1b;">Auto-renew is on, but your wallet balance was too low to cover '
                   f'{_usd(price_cents)}, so nothing was charged. Add funds and it will renew on its own.</p>')

    body = (
        f'<h1 style="margin:0 0 14px;font-size:24px;line-height:1.25;color:#0f172a;">{headline}</h1>'
        f'<p style="margin:0 0 14px;">{lead}</p>'
        f'{paused}{wallet}'
        f'{_button("Renew now", f"{front}/dashboard/billing")}'
        f'<p style="margin:0;color:#475569;">Unused days always roll over when you renew, and nothing '
        f'is lost: your websites, rules and history are all still here waiting. '
        f'Renew soon so bots can&#8217;t slip through while protection is off.</p>'
        f'<p style="margin:18px 0 0;color:#64748b;font-size:13px;">Questions? Just reply to this email.</p>'
    )
    return subject, body


def notify_expired(sub, now=None) -> bool:
    """Send the expiry email once for this deadline. True if one went out."""
    from apps.referrals.models import wallet_for

    owner = _owner(sub)
    email = getattr(owner, "email", "")
    deadline = sub._deadline()
    if not email or deadline is None:
        return False
    plan = sub.plan
    price_cents = int(plan.price_for(sub.interval) or 0) * 100
    balance = wallet_for(owner).balance_cents
    subject, body = expiry_email(sub, balance, price_cents)
    ok = _send(email, subject, body)
    # Record it either way the send was attempted? No: only on success, so a
    # mail outage retries on the next run instead of silently losing the notice.
    if ok:
        sub.expiry_notice_for = deadline
        sub.save(update_fields=["expiry_notice_for"])
        try:
            from apps.notifications.system import notify_workspace
            notify_workspace(sub.organization, subject,
                             "Renew in Billing to switch protection back on.")
        except Exception:  # pragma: no cover - defensive
            pass
    return ok


def due_for_expiry_notice(sub, now=None, max_age=timedelta(days=7)) -> bool:
    """Whether this subscription should get an expiry email right now."""
    now = now or timezone.now()
    if sub.covered_by_id:
        return False                      # mirrored from an Agency plan: the paid one gets the notice
    if sub.status == sub.Status.CANCELED:
        return False                      # they chose to leave; don't nag
    state = sub.access_state()
    if not state["locked"]:
        return False
    deadline = sub._deadline()
    if deadline is None or deadline > now:
        return False
    if now - deadline > max_age:
        return False                      # long gone: not an "expired" notice any more
    return sub.expiry_notice_for != deadline


# --- auto-renew: subscription --------------------------------------------------

def due_for_auto_renew(sub, now=None) -> bool:
    now = now or timezone.now()
    if not sub.auto_renew or sub.status != sub.Status.ACTIVE:
        return False
    deadline = sub._deadline()
    if deadline is None:
        return False
    return now - RENEW_BEHIND <= deadline <= now + RENEW_AHEAD


def auto_renew_subscription(sub, now=None) -> str:
    """Renew one subscription from the owner's wallet.

    Returns "renewed", "short" (balance does not cover a full period),
    "skipped" (not due / nothing to charge) or "error". The debit and the new
    period are committed together, so a failure in between cannot take money
    without extending access.
    """
    from apps.billing.views import _activate
    from apps.referrals.service import RedeemError, redeem
    from apps.referrals.models import wallet_for
    from .models import Subscription

    now = now or timezone.now()
    owner = _owner(sub)
    if owner is None:
        return "skipped"
    try:
        with transaction.atomic():
            locked = Subscription.objects.select_for_update().select_related(
                "plan", "organization").get(pk=sub.pk)
            if not due_for_auto_renew(locked, now):
                return "skipped"
            plan, interval = locked.plan, locked.interval
            cost = int(plan.price_for(interval) or 0) * 100
            if cost <= 0:
                return "skipped"
            if wallet_for(owner).balance_cents < cost:
                return "short"
            # No paid_ref: spending credit must never earn anyone referral credit.
            redeem(owner, plan, interval, locked.organization_id)
            _activate(locked, plan, interval)
    except RedeemError:
        return "short"
    except Exception:
        log.exception("auto-renew failed for subscription %s", sub.pk)
        return "error"

    sub.refresh_from_db()
    _receipt(sub, plan, interval, cost)
    return "renewed"


def _receipt(sub, plan, interval, cost_cents: int) -> None:
    owner = _owner(sub)
    email = getattr(owner, "email", "")
    if not email:
        return
    from apps.referrals.models import wallet_for
    front = _front()
    end = sub.current_period()[1]
    body = (
        f'<h1 style="margin:0 0 14px;font-size:24px;line-height:1.25;color:#0f172a;">'
        f'Your {plan.name} plan was renewed</h1>'
        f'<p style="margin:0 0 14px;">We renewed <b>{sub.organization.name}</b> from your wallet, as you '
        f'asked. Protection stays on without a gap.</p>'
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;margin:6px 0 4px;'
        f'border:1px solid #e2e8f0;border-radius:12px;">'
        f'<tr><td style="padding:12px 16px;color:#64748b;">Plan</td>'
        f'<td style="padding:12px 16px;text-align:right;"><b>{plan.name} ({interval})</b></td></tr>'
        f'<tr><td style="padding:12px 16px;color:#64748b;border-top:1px solid #e2e8f0;">Paid from wallet</td>'
        f'<td style="padding:12px 16px;text-align:right;border-top:1px solid #e2e8f0;"><b>{_usd(cost_cents)}</b></td></tr>'
        f'<tr><td style="padding:12px 16px;color:#64748b;border-top:1px solid #e2e8f0;">Access through</td>'
        f'<td style="padding:12px 16px;text-align:right;border-top:1px solid #e2e8f0;"><b>{end:%d %B %Y}</b></td></tr>'
        f'<tr><td style="padding:12px 16px;color:#64748b;border-top:1px solid #e2e8f0;">Wallet balance now</td>'
        f'<td style="padding:12px 16px;text-align:right;border-top:1px solid #e2e8f0;">'
        f'<b>{_usd(wallet_for(owner).balance_cents)}</b></td></tr></table>'
        f'<p style="margin:16px 0 0;color:#475569;">Auto-renew only ever uses your wallet balance and only '
        f'when it covers a full period. You can switch it off any time in Billing.</p>'
        f'{_button("Open billing", f"{front}/dashboard/billing")}'
    )
    _send(email, f"Your {plan.name} plan was renewed", body)


# --- auto-renew: private domains ------------------------------------------------

#: A private domain renews this far ahead of its end date.
DOMAIN_RENEW_AHEAD = timedelta(days=3)


def due_for_domain_renewal(domain, now=None) -> bool:
    now = now or timezone.now()
    if not (domain.auto_renew and domain.organization_id and domain.private_until):
        return False
    return domain.private_until - DOMAIN_RENEW_AHEAD <= now <= domain.private_until + timedelta(days=domain.PRIVATE_GRACE_DAYS)


def auto_renew_domain(domain, now=None) -> str:
    """Renew one private domain from the owner's wallet. Same return values as
    auto_renew_subscription."""
    from apps.billing.models import link_shortener_enabled
    from apps.links.models import PrivateDomainPurchase, ShortDomain
    from apps.links.purchases import mark_paid
    from apps.referrals.models import CreditEntry, wallet_for
    from apps.referrals.service import RedeemError, debit

    now = now or timezone.now()
    org = domain.organization
    owner = getattr(org, "owner", None)
    if owner is None or not link_shortener_enabled(org.id):
        return "skipped"     # a private domain only runs alongside a live plan
    price = int(getattr(settings, "PRIVATE_DOMAIN_PRICE", 25))
    cost = price * 100

    class _Rollback(Exception):
        pass

    try:
        with transaction.atomic():
            d = ShortDomain.objects.select_for_update().get(pk=domain.pk)
            if not due_for_domain_renewal(d, now):
                return "skipped"
            if wallet_for(owner).balance_cents < cost:
                return "short"
            entry = debit(owner, cost, kind=CreditEntry.Kind.SPENT,
                          note=f"Private domain auto-renew: {d.host}"[:200])
            purchase = PrivateDomainPurchase.objects.create(
                organization=org, user=owner, amount=price, renew_domain=d,
                note=f"Auto-renewed from wallet (entry {entry.id})"[:200])
            if mark_paid(purchase) is None:
                raise _Rollback()
    except RedeemError:
        return "short"
    except _Rollback:
        return "error"
    except Exception:
        log.exception("auto-renew failed for domain %s", domain.pk)
        return "error"

    domain.refresh_from_db()
    email = getattr(owner, "email", "")
    if email:
        front = _front()
        body = (
            f'<h1 style="margin:0 0 14px;font-size:24px;line-height:1.25;color:#0f172a;">'
            f'{domain.host} was renewed</h1>'
            f'<p style="margin:0 0 14px;">We renewed your private domain from your wallet ({_usd(cost)}). '
            f'It is now paid through <b>{domain.private_until:%d %B %Y}</b>.</p>'
            f'{_button("Manage domains", f"{front}/dashboard/links")}'
        )
        _send(email, f"{domain.host} was renewed", body)
    return "renewed"
