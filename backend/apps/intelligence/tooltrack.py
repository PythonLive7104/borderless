"""Public, cookie-less counters for the free tools (see ToolDailyStat)."""
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import permissions, views
from rest_framework.response import Response

from .models import ToolDailyStat

# The slugs that exist. Anything else is ignored, so a caller cannot grow the
# table by inventing tool names.
TOOLS = ("bot-check", "ad-budget-leakage-calculator", "traffic-quality-checker",
         "click-fraud-risk-checker")
EVENTS = {"view": "views", "complete": "completions"}

RL_LIMIT = 120     # events per client per window: generous for a person, tight for a script
RL_WINDOW = 600


def _limited(ip) -> bool:
    try:
        from apps.intelligence.service import _r
        r = _r()
        key = f"tooltrack:rl:{ip}"
        n = r.incr(key)
        if n == 1:
            r.expire(key, RL_WINDOW)
        return n > RL_LIMIT
    except Exception:
        return False        # never fail a visitor over a Redis hiccup


def record(tool: str, event: str) -> bool:
    field = EVENTS.get(event)
    if tool not in TOOLS or not field:
        return False
    today = timezone.localdate()
    with transaction.atomic():
        stat, _ = ToolDailyStat.objects.get_or_create(tool=tool, day=today)
        ToolDailyStat.objects.filter(pk=stat.pk).update(**{field: F(field) + 1})
    return True


class ToolEventView(views.APIView):
    """POST {tool, event} -> 204. Never errors loudly: tracking must not be able
    to break a free tool."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        from .views import _client_ip
        if _limited(_client_ip(request)):
            return Response(status=204)
        try:
            record(str(request.data.get("tool") or ""), str(request.data.get("event") or ""))
        except Exception:
            pass
        return Response(status=204)
