from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (PrivateDomainCheckoutView, PrivateDomainVerifyView, ShortLinkViewSet,
                    PrivateDomainWalletView, PrivateDomainBtcView, PrivateDomainAutoRenewView,
                    PrivateDomainBtcStatusView)

router = DefaultRouter()
router.register("", ShortLinkViewSet, basename="shortlink")
urlpatterns = [
    path("private-domain/checkout/", PrivateDomainCheckoutView.as_view(), name="private-domain-checkout"),
    path("private-domain/verify/", PrivateDomainVerifyView.as_view(), name="private-domain-verify"),
    path("private-domain/wallet/", PrivateDomainWalletView.as_view(), name="private-domain-wallet"),
    path("private-domain/auto-renew/", PrivateDomainAutoRenewView.as_view(), name="private-domain-auto-renew"),
    path("private-domain/btc/", PrivateDomainBtcView.as_view(), name="private-domain-btc"),
    path("private-domain/btc/status/", PrivateDomainBtcStatusView.as_view(), name="private-domain-btc-status"),
] + router.urls
