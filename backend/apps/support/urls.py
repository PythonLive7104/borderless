from django.urls import path

from .health import StatusView
from .views import ContactView, FeedbackView

urlpatterns = [
    path("contact/", ContactView.as_view(), name="contact"),
    path("feedback/", FeedbackView.as_view(), name="feedback"),
    path("status/", StatusView.as_view(), name="status"),
]
