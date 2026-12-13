from django.contrib import admin
from django.urls import path, include
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from apps.integrations.views import PublicConversionView
from apps.intelligence.tooltrack import ToolEventView
from apps.intelligence.views import BotCheckView, BotCheckLeadView, UnsubscribeView, ReportUnsubscribeView
from apps.notifications.ingest import NotifyIngestView
from apps.links.views import AbuseReportView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/organizations/", include("apps.organizations.urls")),
    path("api/websites/", include("apps.websites.urls")),
    path("api/campaigns/", include("apps.campaigns.urls")),
    path("api/rules/", include("apps.rules.urls")),
    path("api/analytics/", include("apps.analytics.urls")),
    path("api/integrations/", include("apps.integrations.urls")),
    path("api/billing/", include("apps.billing.urls")),
    path("api/admin/", include("apps.staff.urls")),
    path("api/links/", include("apps.links.urls")),
    path("api/testimonials/", include("apps.testimonials.urls")),
    path("api/referrals/", include("apps.referrals.urls")),
    path("api/v1/conversions/", PublicConversionView.as_view()),
    path("api/v1/bot-check/", BotCheckView.as_view()),
    path("api/v1/tool-events/", ToolEventView.as_view()),
    path("api/v1/bot-check/lead/", BotCheckLeadView.as_view()),
    path("api/v1/unsubscribe/", UnsubscribeView.as_view()),  # opt-out, reached from email
    path("api/v1/reports/unsubscribe/", ReportUnsubscribeView.as_view()),  # weekly report opt-out
    path("api/v1/notify/<str:key>/", NotifyIngestView.as_view()),  # ntfy-style publish
    path("api/v1/abuse/", AbuseReportView.as_view()),
    path("api/telegram/", include("apps.telegrambot.urls")),
    path("api/v1/", include("apps.support.urls")),  # public contact form
    path("api/notifications/", include("apps.notifications.urls")),
]
