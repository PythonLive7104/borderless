from django.urls import path
from .views import (OverviewView, VisitorListView, VisitorDetailView, EventListView,
                    SourcesView, ConversionsView, ReportView, FunnelView, SavingsView,
                    WeeklyReportView, EventReportView,
                    AgencyOverviewView, ClientReportView)

urlpatterns = [
    path("overview/", OverviewView.as_view(), name="overview"),
    path("savings/", SavingsView.as_view(), name="savings"),
    path("visitors/", VisitorListView.as_view(), name="visitors"),
    path("visitors/<int:pk>/", VisitorDetailView.as_view(), name="visitor-detail"),
    path("events/", EventListView.as_view(), name="events"),
    path("events/<int:pk>/report/", EventReportView.as_view(), name="event-report"),
    path("agency/", AgencyOverviewView.as_view(), name="agency-overview"),
    path("client-report/", ClientReportView.as_view(), name="client-report"),
    path("sources/", SourcesView.as_view(), name="sources"),
    path("conversions/", ConversionsView.as_view(), name="conversions"),
    path("report/", ReportView.as_view(), name="report"),
    path("funnel/", FunnelView.as_view(), name="funnel"),
    path("weekly-report/", WeeklyReportView.as_view(), name="weekly-report"),
]
