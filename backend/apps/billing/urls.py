from django.urls import path
from .views import (PaymentMethodsView, PlanListView, SubscriptionView, ChangePlanView, CancelView,
                    UsageView, CheckoutView, VerifyCheckoutView, BachsWebhookView,
                    RedeemCreditView, AutoRenewView)
from .btc_views import BtcInfoView, BtcStartView, BtcStatusView
from .views import PromoInfoView, PublicStatsView

urlpatterns = [
    path("promo/", PromoInfoView.as_view(), name="promo-info"),
    path("public-stats/", PublicStatsView.as_view(), name="public-stats"),
    path("btc/", BtcInfoView.as_view(), name="btc-info"),
    path("btc/start/", BtcStartView.as_view(), name="btc-start"),
    path("btc/status/", BtcStatusView.as_view(), name="btc-status"),
    path("plans/", PlanListView.as_view(), name="plans"),
    path("payment-methods/", PaymentMethodsView.as_view(), name="payment-methods"),
    path("subscription/", SubscriptionView.as_view(), name="subscription"),
    path("subscription/change/", ChangePlanView.as_view(), name="change-plan"),
    path("subscription/cancel/", CancelView.as_view(), name="cancel"),
    path("usage/", UsageView.as_view(), name="usage"),
    path("checkout/", CheckoutView.as_view(), name="checkout"),
    path("checkout/verify/", VerifyCheckoutView.as_view(), name="checkout-verify"),
    path("redeem/", RedeemCreditView.as_view(), name="redeem-credit"),
    path("auto-renew/", AutoRenewView.as_view(), name="auto-renew"),
    path("webhooks/bachs/", BachsWebhookView.as_view(), name="bachs-webhook"),
]
