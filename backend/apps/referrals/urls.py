from django.urls import path

from .views import (MyCreditLedgerView, MyReferralsView, PartnerApplyView,
                    PartnerPayoutDetailsView, PartnerTermsView, PartnerView,
                    WalletTopupOptionsView, WalletTopupVerifyView, WalletTopupView)

urlpatterns = [
    path("me/", MyReferralsView.as_view(), name="referrals-me"),
    path("ledger/", MyCreditLedgerView.as_view(), name="referrals-ledger"),
    path("topup/", WalletTopupView.as_view(), name="wallet-topup"),
    path("topup/options/", WalletTopupOptionsView.as_view(), name="wallet-topup-options"),
    path("topup/verify/", WalletTopupVerifyView.as_view(), name="wallet-topup-verify"),
    path("partner/", PartnerView.as_view(), name="partner"),
    path("partner/apply/", PartnerApplyView.as_view(), name="partner-apply"),
    path("partner/payout-details/", PartnerPayoutDetailsView.as_view(), name="partner-payout-details"),
    path("partner/terms/", PartnerTermsView.as_view(), name="partner-terms"),
]
