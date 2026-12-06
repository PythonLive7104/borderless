"""Best-effort webhook delivery with HMAC signing and a short retry."""
import hashlib
import hmac
import json
import urllib.error
import urllib.request

from . import netsafe
from .models import Webhook, WebhookDelivery


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def dispatch(org_id: int, event: str, payload: dict):
    hooks = Webhook.objects.filter(organization_id=org_id, active=True)
    for hook in hooks:
        if event not in (hook.events or []):
            continue
        body = json.dumps({"event": event, "data": payload}).encode()
        sig = _sign(hook.secret, body)
        ok, code, attempts = False, None, 0
        # Checked again at delivery, not only when saved: a hostname that was
        # public when the webhook was created can be re-pointed at an internal
        # address later. Nothing is sent, and nothing is learned, if it fails.
        if netsafe.check_fetch_url(hook.url):
            WebhookDelivery.objects.create(webhook=hook, event=event, success=False,
                                           status_code=None, attempts=0)
            continue
        for attempt in range(2):  # 1 try + 1 retry
            attempts = attempt + 1
            try:
                req = urllib.request.Request(hook.url, data=body, method="POST", headers={
                    "Content-Type": "application/json",
                    "X-TryNoBot-Event": event,
                    "X-TryNoBot-Signature": sig,
                })
                with netsafe.open_guarded(req, timeout=3) as resp:
                    code = resp.status
                    ok = 200 <= code < 300
                if ok:
                    break
            except urllib.error.HTTPError as e:
                code, ok = e.code, False
            except Exception:
                ok = False
        WebhookDelivery.objects.create(webhook=hook, event=event, success=ok,
                                       status_code=code, attempts=attempts)
