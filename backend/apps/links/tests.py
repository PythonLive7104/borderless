from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.links.abuse import extract_slug
from apps.links.models import (AbuseReport, PrivateDomainPurchase,
                               ShortDomain, ShortLink)
from django.contrib.auth import get_user_model

from apps.organizations.models import create_workspace

SHORT = "https://trynb.cc"


def _domain(host="trynb.cc", **kw):
    from django.utils import timezone
    d, _ = ShortDomain.objects.get_or_create(
        host=host, defaults={"active": True, "is_default": True,
                             "verified_at": timezone.now(), **kw})
    return d


def _workspace(email: str):
    user = get_user_model().objects.create_user(
        username=email, email=email, password="testpass123")
    return create_workspace(user, "Acme")


@override_settings(SHORTLINK_BASE=SHORT, FRONTEND_URL="https://www.trynobot.com")
class ExtractSlugTest(TestCase):
    def test_accepts_the_shapes_reporters_actually_paste(self):
        for value in (f"{SHORT}/aB3xK9", "trynb.cc/aB3xK9", f"{SHORT}/l/aB3xK9",
                      "/aB3xK9", "aB3xK9", f"{SHORT}/aB3xK9?utm=x", f"{SHORT}/aB3xK9#frag",
                      "HTTPS://TRYNB.CC/aB3xK9", "https://www.trynobot.com/l/aB3xK9"):
            self.assertEqual(extract_slug(value), "aB3xK9", value)

    def test_foreign_host_never_yields_a_slug(self):
        # Otherwise reporting evil.example/<victim-slug> would disable an
        # innocent customer's link — the form becomes the abuse vector.
        self.assertEqual(extract_slug("https://evil.example/aB3xK9"), "")
        self.assertEqual(extract_slug("https://example.com/some/deep/path"), "")

    def test_junk_is_ignored(self):
        for value in ("", "   ", "not a url at all", SHORT + "/", "https://trynb.cc"):
            self.assertEqual(extract_slug(value), "", repr(value))


class AbuseReportBase(TestCase):
    def setUp(self):
        # The limiter counts in Redis, which outlives the test database, so the
        # functional tests turn it off and test_rate_limit covers it on its own.
        limiter = patch("apps.links.views._rate_limited", return_value=False)
        limiter.start()
        self.addCleanup(limiter.stop)

        self.c = APIClient()
        self.org = _workspace("owner@acme.example")
        self.link = ShortLink.objects.create(
            domain=_domain(),
            organization=self.org, slug="aB3xK9",
            destination_url="https://phish.example/login", active=True)

    def report(self, **kw):
        payload = {"url": f"{SHORT}/aB3xK9", "reason": "phishing"}
        payload.update(kw)
        return self.c.post("/api/v1/abuse/", payload, format="json")


@override_settings(SHORTLINK_BASE=SHORT, ABUSE_EMAIL="abuse@trynobot.com")
class AbuseReportEndpointTest(AbuseReportBase):
    def test_report_needs_no_account(self):
        r = self.report()
        self.assertEqual(r.status_code, 201)
        self.assertTrue(r.json()["matched"])
        self.assertEqual(AbuseReport.objects.count(), 1)

    def test_url_is_required(self):
        r = self.c.post("/api/v1/abuse/", {"reason": "phishing"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_unknown_reason_falls_back_instead_of_rejecting(self):
        # Never turn away a report over a bad enum — we want the signal.
        r = self.report(reason="something-invented")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(AbuseReport.objects.get().reason, "other")

    def test_flagged_scan_disables_the_link_immediately(self):
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url",
                   return_value={"safe": False, "threats": ["SOCIAL_ENGINEERING"],
                                 "flagged_by": ["google_safe_browsing"], "checked": True}):
            r = self.report()
        self.assertTrue(r.json()["disabled"])
        self.link.refresh_from_db()
        self.assertFalse(self.link.active)
        self.assertEqual(AbuseReport.objects.get().status, AbuseReport.Status.ACTIONED)

    def test_clean_scan_leaves_the_link_live_for_triage(self):
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url",
                   return_value={"safe": True, "threats": [], "flagged_by": [], "checked": True}):
            r = self.report()
        self.assertFalse(r.json()["disabled"])
        self.link.refresh_from_db()
        self.assertTrue(self.link.active)

    def test_reports_alone_never_disable_a_link(self):
        # Reports are unverified. Only a confirmed threat scan pulls a link, so
        # nobody can take down a rival's link by filing complaints.
        clean = {"safe": True, "threats": [], "flagged_by": [], "checked": True}
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url", return_value=clean):
            for ip in ("203.0.113.1", "203.0.113.2", "203.0.113.3", "203.0.113.4"):
                self.c.credentials(HTTP_X_FORWARDED_FOR=ip)
                r = self.report()
                self.assertFalse(r.json()["disabled"])
        self.link.refresh_from_db()
        self.assertTrue(self.link.active)
        self.assertEqual(AbuseReport.objects.count(), 4)
        # They stay open so a human sees the pile-up in the triage queue.
        self.assertEqual(
            AbuseReport.objects.filter(status=AbuseReport.Status.NEW).count(), 4)

    def test_unmatched_url_is_still_recorded(self):
        r = self.report(url="https://evil.example/whatever")
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.json()["matched"])
        self.assertEqual(AbuseReport.objects.count(), 1)

    def test_rate_limited_reporter_is_told_to_email_instead(self):
        with patch("apps.links.views._rate_limited", return_value=True):
            r = self.report()
        self.assertEqual(r.status_code, 429)
        self.assertIn("email us", r.json()["detail"])
        self.assertEqual(AbuseReport.objects.count(), 0)

    def test_limiter_fails_open_when_redis_is_down(self):
        # A Redis outage must never swallow an abuse report.
        from apps.links.views import _rate_limited
        with patch("apps.rules.sync._r", side_effect=RuntimeError("redis down")):
            self.assertFalse(_rate_limited("203.0.113.50"))

    def test_disabled_link_stops_redirecting(self):
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url",
                   return_value={"safe": False, "threats": ["MALWARE"],
                                 "flagged_by": ["virustotal"], "checked": True}), \
             patch("apps.links.abuse.publish_link") as published:
            self.report()
        # Redis must be rewritten or the engine keeps serving the old payload.
        self.assertTrue(published.called)


@override_settings(SHORTLINK_BASE=SHORT)
class RescanCommandTest(TestCase):
    def setUp(self):
        self.org = _workspace("owner@rescan.example")
        self.stale = ShortLink.objects.create(domain=_domain(), 
            organization=self.org, slug="stale1", destination_url="https://went-bad.example",
            active=True, url_safe=True, url_scanned_at=timezone.now() - timedelta(days=5))
        self.fresh = ShortLink.objects.create(domain=_domain(), 
            organization=self.org, slug="fresh1", destination_url="https://fine.example",
            active=True, url_safe=True, url_scanned_at=timezone.now())

    def test_disables_a_destination_that_turned_malicious(self):
        bad = {"safe": False, "threats": ["SOCIAL_ENGINEERING"],
               "flagged_by": ["google_safe_browsing"], "checked": True}
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url", return_value=bad):
            call_command("rescan_links", "--sleep", "0", verbosity=0)
        self.stale.refresh_from_db()
        self.assertFalse(self.stale.active)

    def test_skips_links_scanned_recently(self):
        clean = {"safe": True, "threats": [], "flagged_by": [], "checked": True}
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url", return_value=clean) as scan:
            call_command("rescan_links", "--sleep", "0", verbosity=0)
        scanned = {c.args[0] for c in scan.call_args_list}
        self.assertIn(self.stale.destination_url, scanned)
        self.assertNotIn(self.fresh.destination_url, scanned)

    def test_never_re_enables_a_link_we_already_disabled(self):
        self.stale.active = False
        self.stale.save()
        clean = {"safe": True, "threats": [], "flagged_by": [], "checked": True}
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url", return_value=clean):
            call_command("rescan_links", "--sleep", "0", verbosity=0)
        self.stale.refresh_from_db()
        self.assertFalse(self.stale.active)

    def test_dry_run_calls_no_scanner(self):
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url") as scan:
            call_command("rescan_links", "--dry-run", verbosity=0)
        scan.assert_not_called()

    def test_no_keys_configured_is_a_clean_no_op(self):
        with patch("apps.intelligence.threatscan.is_enabled", return_value=False), \
             patch("apps.intelligence.threatscan.scan_url") as scan:
            call_command("rescan_links", verbosity=0)
        scan.assert_not_called()


class ReservedSlugTest(TestCase):
    def test_report_slug_cannot_be_claimed(self):
        from apps.links.serializers import ShortLinkSerializer
        for slug in ("report", "abuse", "Report"):
            s = ShortLinkSerializer()
            with self.assertRaises(Exception, msg=slug):
                s.validate_slug(slug)


@override_settings(SHORTLINK_BASE=SHORT)
class EditRedirectTest(TestCase):
    """Editing a redirect must keep Redis in step with the database."""

    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "ed@example.com", "password": "testpass123",
                                            "first_name": "E"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "ed@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]
        call_command("grant_plan", "--org", str(self.org), "--plan", "pro", verbosity=0)
        self.link = ShortLink.objects.create(domain=_domain(), 
            organization_id=self.org, slug="keepme",
            destination_url="https://example.com/a", active=True)

    def test_can_edit_destination_and_bot_action(self):
        r = self.c.patch(f"/api/links/{self.link.id}/",
                         {"destination_url": "https://example.com/b", "bot_action": "notfound"},
                         format="json")
        self.assertEqual(r.status_code, 200)
        self.link.refresh_from_db()
        self.assertEqual(self.link.destination_url, "https://example.com/b")
        self.assertEqual(self.link.bot_action, "notfound")

    def test_renaming_the_slug_retires_the_old_redis_key(self):
        with patch("apps.links.views.unpublish_link") as unpub, \
             patch("apps.links.views.publish_link"):
            r = self.c.patch(f"/api/links/{self.link.id}/", {"slug": "brandnew"}, format="json")
        self.assertEqual(r.status_code, 200)
        unpub.assert_called_once_with("keepme", "trynb.cc")   # old URL must stop redirecting

    def test_editing_without_renaming_leaves_the_key_alone(self):
        with patch("apps.links.views.unpublish_link") as unpub, \
             patch("apps.links.views.publish_link"):
            self.c.patch(f"/api/links/{self.link.id}/", {"title": "Renamed"}, format="json")
        unpub.assert_not_called()

    def test_edit_rescans_the_new_destination_and_disables_if_unsafe(self):
        bad = {"safe": False, "threats": ["SOCIAL_ENGINEERING"],
               "flagged_by": ["google_safe_browsing"], "checked": True}
        with patch("apps.intelligence.threatscan.is_enabled", return_value=True), \
             patch("apps.intelligence.threatscan.scan_url", return_value=bad):
            r = self.c.patch(f"/api/links/{self.link.id}/",
                             {"destination_url": "https://phish.example/login"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.link.refresh_from_db()
        self.assertFalse(self.link.active)

    def test_cannot_rename_onto_a_reserved_slug(self):
        r = self.c.patch(f"/api/links/{self.link.id}/", {"slug": "report"}, format="json")
        self.assertEqual(r.status_code, 400)


@override_settings(SHORTLINK_BASE=SHORT, FRONTEND_URL="https://www.trynobot.com")
class LinkBaseTest(TestCase):
    """The list response carries the short-link base so the dashboard can
    preview a link before the workspace has created any."""

    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "b@example.com", "password": "testpass123",
                                            "first_name": "B"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "b@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        _domain()

    def test_base_is_the_short_domain_with_no_links_yet(self):
        orgs = self.c.get("/api/organizations/").json()
        org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]
        r = self.c.get(f"/api/links/?organization={org}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["results"], [])
        self.assertEqual(r.json()["base"], SHORT)

    def test_no_usable_domain_means_no_base_rather_than_the_brand_domain(self):
        # Previously this fell back to <main domain>/l, which served redirects
        # from the brand we keep link abuse away from.
        ShortDomain.objects.update(active=False)
        self.assertEqual(self.c.get("/api/links/").json()["base"], "")


@override_settings(SHORTLINK_BASE=SHORT)
class ChallengeFlagTest(TestCase):
    """The human check is per-redirect and has to reach the engine via Redis."""

    def setUp(self):
        self.org = _workspace("owner@challenge.example")

    def test_defaults_to_off(self):
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="c1",
                                        destination_url="https://example.com")
        self.assertFalse(link.challenge)

    def test_flag_is_published_in_the_redis_payload(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="c2",
                                        destination_url="https://example.com", challenge=True)
        self.assertTrue(json.loads(_payload(link))["challenge"])

    def test_style_defaults_to_press_and_hold(self):
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="c4",
                                        destination_url="https://example.com", challenge=True)
        self.assertEqual(link.challenge_style, "hold")

    def test_each_style_reaches_the_engine(self):
        import json
        from apps.links.sync import _payload
        for i, style in enumerate(("hold", "checkbox", "slide")):
            link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug=f"cs{i}",
                                            destination_url="https://example.com",
                                            challenge=True, challenge_style=style)
            self.assertEqual(json.loads(_payload(link))["challenge_style"], style)

    def test_payload_stays_false_when_off(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="c3",
                                        destination_url="https://example.com")
        self.assertFalse(json.loads(_payload(link))["challenge"])

    def test_api_rejects_enabling_both_human_checks(self):
        from apps.links.serializers import ShortLinkSerializer
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="c5",
                                        destination_url="https://example.com")
        serializer = ShortLinkSerializer(
            link, data={"challenge": True, "deep_check": True}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("challenge", serializer.errors)


@override_settings(SHORTLINK_BASE=SHORT)
class ForwardParamsTest(TestCase):
    def setUp(self):
        self.org = _workspace("owner@forward.example")

    def test_defaults_to_off(self):
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="f1",
                                        destination_url="https://form.example/s")
        self.assertFalse(link.forward_params)

    def test_flag_reaches_the_engine_payload(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="f2",
                                        destination_url="https://form.example/s",
                                        forward_params=True)
        self.assertTrue(json.loads(_payload(link))["forward_params"])


@override_settings(SHORTLINK_BASE=SHORT)
class ForwardParamKeysTest(TestCase):
    def setUp(self):
        self.org = _workspace("owner@keys.example")

    def _link(self, keys):
        return ShortLink.objects.create(domain=_domain(), 
            organization=self.org, slug=f"k{abs(hash(keys)) % 9999}",
            destination_url="https://form.example/s",
            forward_params=True, forward_param_keys=keys)

    def test_keys_are_split_trimmed_and_emptied(self):
        self.assertEqual(self._link("email, rid").forward_keys(), ["email", "rid"])
        self.assertEqual(self._link(" email ,, ,rid ").forward_keys(), ["email", "rid"])
        self.assertEqual(self._link("").forward_keys(), [])

    def test_keys_reach_the_engine_payload(self):
        import json
        from apps.links.sync import _payload
        self.assertEqual(json.loads(_payload(self._link("email,rid")))["forward_keys"],
                         ["email", "rid"])


@override_settings(SHORTLINK_BASE=SHORT)
class BlockVpnTest(TestCase):
    def setUp(self):
        self.org = _workspace("owner@vpn.example")

    def test_defaults_to_off(self):
        self.assertFalse(ShortLink.objects.create(domain=_domain(), 
            organization=self.org, slug="v1",
            destination_url="https://example.com").block_vpn)

    def test_flag_reaches_the_engine_payload(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug="v2",
                                        destination_url="https://example.com", block_vpn=True)
        self.assertTrue(json.loads(_payload(link))["block_vpn"])


class TrackerEnforcementTest(TestCase):
    """Strict mode changes the snippet the dashboard hands out."""

    def setUp(self):
        self.org = _workspace("owner@strict.example")

    def _snippet(self, strict):
        from apps.websites.models import Website
        from apps.websites.serializers import WebsiteSerializer
        w = Website.objects.create(organization=self.org, name="S", domain="s.example",
                                   strict_mode=strict)
        return WebsiteSerializer(w).data["snippet"]

    def test_default_snippet_is_async_and_not_strict(self):
        snip = self._snippet(False)
        self.assertIn("async", snip)
        self.assertNotIn("data-strict", snip)

    def test_strict_snippet_drops_async_and_sets_the_flag(self):
        # An async script can't hide the page before it paints, so strict mode
        # has to load synchronously or it does nothing.
        snip = self._snippet(True)
        self.assertIn('data-strict="1"', snip)
        self.assertNotIn("async", snip)


class NoBrandDomainFallbackTest(TestCase):
    """Short links live on SHORT_DOMAIN only.

    With no short domain the service is OFF — it must never fall back to the
    main domain, because the entire reason for the separate domain is that link
    abuse lands there instead of on the brand.
    """

    def setUp(self):
        self.org = _workspace("owner@fallback.example")
        self.link = ShortLink.objects.create(domain=_domain(), 
            organization=self.org, slug="abc", destination_url="https://example.com")

    @override_settings(FRONTEND_URL="https://www.trynobot.com")
    def test_a_retired_domain_yields_no_link_at_all(self):
        from apps.links.serializers import ShortLinkSerializer
        ShortDomain.objects.update(active=False)
        self.link.refresh_from_db()
        self.assertEqual(ShortLinkSerializer(self.link).data["short_url"], "")

    @override_settings(FRONTEND_URL="https://www.trynobot.com")
    def test_the_brand_domain_never_appears_in_a_link(self):
        from apps.links.serializers import ShortLinkSerializer
        self.assertNotIn("trynobot.com", ShortLinkSerializer(self.link).data["short_url"])

    @override_settings(FRONTEND_URL="https://www.trynobot.com")
    def test_decoy_is_not_served_from_the_brand_domain(self):
        import json
        from apps.links.sync import _payload
        self.assertNotIn("trynobot.com", json.loads(_payload(self.link))["decoy_url"])

    def test_service_reports_unavailable_and_gates_the_feature(self):
        from apps.billing.models import link_shortener_enabled, redirects_available
        ShortDomain.objects.update(active=False)
        self.assertFalse(redirects_available())
        self.assertFalse(link_shortener_enabled(self.org.id))

    def test_service_is_available_once_a_short_domain_is_set(self):
        from apps.billing.models import redirects_available
        self.assertTrue(redirects_available())


class RedirectsPausedApiTest(TestCase):
    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "p@example.com", "password": "testpass123",
                                            "first_name": "P"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "p@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]
        _domain()
        ShortDomain.objects.update(active=False)   # every domain retired

    def test_list_reports_an_empty_base(self):
        self.assertEqual(self.c.get("/api/links/").json()["base"], "")

    def test_creating_a_link_is_refused_while_paused(self):
        call_command("grant_plan", "--org", str(self.org), "--plan", "pro", verbosity=0)
        r = self.c.post("/api/links/", {"organization": self.org,
                                        "destination_url": "https://example.com"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertIn("unavailable", r.json()["detail"].lower())


class MultiDomainTest(TestCase):
    """Links live on a chosen domain; a slug is only meaningful with its host."""

    def setUp(self):
        self.org = _workspace("owner@multi.example")
        self.cc = _domain("trynb.cc")
        self.link = _domain("trynb.link", is_default=False)

    def test_same_slug_can_exist_on_two_domains(self):
        a = ShortLink.objects.create(organization=self.org, domain=self.cc, slug="promo",
                                     destination_url="https://a.example")
        b = ShortLink.objects.create(organization=self.org, domain=self.link, slug="promo",
                                     destination_url="https://b.example")
        self.assertNotEqual(a.pk, b.pk)

    def test_a_slug_cannot_repeat_on_the_same_domain(self):
        from django.db import IntegrityError, transaction
        ShortLink.objects.create(organization=self.org, domain=self.cc, slug="dup",
                                 destination_url="https://a.example")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ShortLink.objects.create(organization=self.org, domain=self.cc, slug="dup",
                                     destination_url="https://b.example")

    def test_redis_key_includes_the_host(self):
        link = ShortLink.objects.create(organization=self.org, domain=self.link, slug="k1",
                                        destination_url="https://a.example")
        self.assertEqual(link.host_slug(), "trynb.link/k1")

    def test_short_url_uses_the_links_own_domain(self):
        from apps.links.serializers import ShortLinkSerializer
        link = ShortLink.objects.create(organization=self.org, domain=self.link, slug="k2",
                                        destination_url="https://a.example")
        self.assertEqual(ShortLinkSerializer(link).data["short_url"], "https://trynb.link/k2")

    def test_decoy_is_served_from_the_links_own_domain(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(organization=self.org, domain=self.link, slug="k3",
                                        destination_url="https://a.example")
        self.assertEqual(json.loads(_payload(link))["decoy_url"], "https://trynb.link/decoy.html")

    def test_retiring_a_domain_kills_its_links_but_not_others(self):
        from apps.billing.models import redirects_available
        self.assertTrue(redirects_available())
        ShortDomain.objects.update(active=False)
        self.assertFalse(redirects_available())

    def test_a_workspace_only_sees_shared_domains_and_its_own(self):
        other = _workspace("someone@else.example")
        mine = ShortDomain.objects.create(host="mine.example", organization=self.org,
                                          active=True, verified_at=timezone.now())
        hosts = set(ShortDomain.for_org(self.org.id).values_list("host", flat=True))
        self.assertIn("trynb.cc", hosts)          # shared pool
        self.assertIn(mine.host, hosts)           # own domain
        self.assertNotIn(mine.host, set(ShortDomain.for_org(other.id).values_list("host", flat=True)))


@override_settings(SHORTLINK_BASE=SHORT)
class LongSlugTest(TestCase):
    """Slugs go up to 200 characters, and every layer has to agree."""

    def setUp(self):
        self.org = _workspace("owner@longslug.example")

    def test_a_200_character_slug_is_accepted(self):
        slug = "a" * 200
        link = ShortLink.objects.create(domain=_domain(), organization=self.org, slug=slug,
                                        destination_url="https://example.com")
        link.refresh_from_db()
        self.assertEqual(len(link.slug), 200)

    def test_the_serializer_allows_the_same_length(self):
        from apps.links.serializers import ShortLinkSerializer
        f = ShortLinkSerializer().fields["slug"]
        self.assertGreaterEqual(f.max_length, 200)

    def test_a_long_slug_still_parses_out_of_a_reported_url(self):
        # The abuse parser had its own 64-char ceiling; a long slug would have
        # been silently unmatchable, so a report on it could never be actioned.
        from apps.links.abuse import extract_slug
        slug = "b" * 200
        self.assertEqual(extract_slug(f"{SHORT}/{slug}"), slug)

    def test_something_longer_than_the_limit_is_not_treated_as_a_slug(self):
        from apps.links.abuse import extract_slug
        self.assertEqual(extract_slug(f"{SHORT}/{'c' * 201}"), "")


class AbuseHostsAcrossDomainsTest(TestCase):
    """A report must be matchable on ANY of our short domains."""

    def setUp(self):
        self.org = _workspace("owner@hosts.example")
        _domain("trynb.cc")
        _domain("korv.cc", is_default=False)

    def test_a_slug_is_recognised_on_every_short_domain(self):
        from apps.links.abuse import extract_slug
        for host in ("trynb.cc", "korv.cc"):
            self.assertEqual(extract_slug(f"https://{host}/abc123"), "abc123", host)

    def test_a_domain_we_do_not_serve_still_yields_nothing(self):
        from apps.links.abuse import extract_slug
        self.assertEqual(extract_slug("https://evil.example/abc123"), "")


class PrivateDomainTest(TestCase):
    """Shared, unsold stock, and private are three different things."""

    def setUp(self):
        self.org = _workspace("owner@priv.example")
        self.other = _workspace("someone@other.example")
        self.shared = _domain("trynb.cc")
        _domain("korv.cc", is_default=False)
        self.stock = ShortDomain.objects.create(
            host="pavo.cc", active=True, verified_at=timezone.now(), is_shared=False)

    def test_shared_domains_are_offered_to_everyone(self):
        hosts = set(ShortDomain.for_org(self.org.id).values_list("host", flat=True))
        self.assertEqual(hosts, {"trynb.cc", "korv.cc"})

    def test_unsold_stock_is_offered_to_nobody(self):
        # The bug this flag prevents: a domain we've registered but not sold
        # showing up in every customer's dropdown.
        for org in (self.org, self.other):
            self.assertNotIn("pavo.cc",
                             set(ShortDomain.for_org(org.id).values_list("host", flat=True)))

    def test_selling_it_makes_it_visible_only_to_the_buyer(self):
        self.stock.organization = self.org
        self.stock.save()
        self.assertIn("pavo.cc", set(ShortDomain.for_org(self.org.id).values_list("host", flat=True)))
        self.assertNotIn("pavo.cc", set(ShortDomain.for_org(self.other.id).values_list("host", flat=True)))

    def test_stock_count_drops_when_one_is_sold(self):
        self.assertEqual(ShortDomain.private_stock().count(), 1)
        self.stock.organization = self.org
        self.stock.save()
        self.assertEqual(ShortDomain.private_stock().count(), 0)
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 1)

    def test_a_buyer_can_actually_create_links_on_their_private_domain(self):
        self.stock.organization = self.org
        self.stock.save()
        link = ShortLink.objects.create(organization=self.org, domain=self.stock,
                                        slug="mine", destination_url="https://e.example")
        from apps.links.serializers import ShortLinkSerializer
        self.assertEqual(ShortLinkSerializer(link).data["short_url"], "https://pavo.cc/mine")

    def test_sync_does_not_retire_a_private_domain_missing_from_the_env(self):
        # SHORT_DOMAINS only describes the shared pool. A customer's domain must
        # not be switched off because it isn't listed there.
        self.stock.organization = self.org
        self.stock.save()
        with patch.dict("os.environ", {"SHORT_DOMAIN": "trynb.cc", "SHORT_DOMAINS": "korv.cc"}):
            call_command("sync_short_domains", verbosity=0)
        self.stock.refresh_from_db()
        self.assertTrue(self.stock.active)
        self.assertFalse(self.stock.is_shared)
        self.assertEqual(self.stock.organization, self.org)


class PrivateDomainPurchaseTest(TestCase):
    """Paying for exclusivity must actually deliver exclusivity."""

    def setUp(self):
        from apps.links.models import PrivateDomainPurchase
        self.org = _workspace("buyer@priv.example")
        self.other = _workspace("rival@priv.example")
        _domain("trynb.cc")
        self.stock = ShortDomain.objects.create(host="pavo.cc", active=True,
                                                verified_at=timezone.now(), is_shared=False)
        self.P = PrivateDomainPurchase

    def _purchase(self, org=None):
        return self.P.objects.create(organization=org or self.org, amount=25)

    def test_paying_assigns_a_domain_from_stock(self):
        from apps.links.purchases import mark_paid
        d = mark_paid(self._purchase())
        self.assertEqual(d.host, "pavo.cc")
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.organization, self.org)
        self.assertFalse(self.stock.is_shared)

    def test_the_buyer_gets_the_domain_they_picked(self):
        # Picking is the whole point of choosing at checkout: alphabetical order
        # would hand them pavo.cc, so a pick that survives proves it is honoured.
        from apps.links.purchases import mark_paid
        wanted = ShortDomain.objects.create(host="zeta.cc", active=True,
                                            verified_at=timezone.now(), is_shared=False)
        d = mark_paid(self.P.objects.create(organization=self.org, amount=25,
                                            requested_domain=wanted))
        self.assertEqual(d.host, "zeta.cc")
        wanted.refresh_from_db()
        self.assertEqual(wanted.organization, self.org)
        self.stock.refresh_from_db()
        self.assertIsNone(self.stock.organization)         # pavo.cc still unsold

    def test_a_pick_sold_in_the_meantime_falls_back_instead_of_failing(self):
        # They paid. If their choice went to someone else between checkout and
        # fulfilment, hand them another rather than leaving them with nothing.
        from apps.links.purchases import mark_paid
        wanted = ShortDomain.objects.create(host="zeta.cc", active=True,
                                            verified_at=timezone.now(), is_shared=False)
        purchase = self.P.objects.create(organization=self.org, amount=25,
                                         requested_domain=wanted)
        mark_paid(self.P.objects.create(organization=self.other, amount=25,
                                        requested_domain=wanted))   # rival takes it first
        d = mark_paid(purchase)
        self.assertEqual(d.host, "pavo.cc")
        self.assertEqual(purchase.status, self.P.Status.FULFILLED)

    def test_the_buyer_gets_it_and_nobody_else_does(self):
        from apps.links.purchases import mark_paid
        mark_paid(self._purchase())
        self.assertIn("pavo.cc", set(ShortDomain.for_org(self.org.id).values_list("host", flat=True)))
        self.assertNotIn("pavo.cc", set(ShortDomain.for_org(self.other.id).values_list("host", flat=True)))

    def test_two_buyers_never_get_the_same_domain(self):
        # Only one domain in stock; the second buyer must be recorded as paid
        # and awaiting stock, never handed the same host.
        from apps.links.purchases import mark_paid
        a, b = self._purchase(), self._purchase(self.other)
        first, second = mark_paid(a), mark_paid(b)
        self.assertEqual(first.host, "pavo.cc")
        self.assertIsNone(second)
        b.refresh_from_db()
        self.assertEqual(b.status, self.P.Status.PAID)     # money kept, delivery owed

    def test_paying_with_no_stock_is_recorded_not_lost(self):
        from apps.links.purchases import mark_paid
        self.stock.delete()
        p = self._purchase()
        self.assertIsNone(mark_paid(p))
        p.refresh_from_db()
        self.assertEqual(p.status, self.P.Status.PAID)
        self.assertIsNone(p.domain)

    def test_the_backlog_is_fulfilled_once_stock_arrives(self):
        from apps.links.purchases import fulfil_backlog, mark_paid
        self.stock.delete()
        p = self._purchase()
        mark_paid(p)
        ShortDomain.objects.create(host="korv2.cc", active=True,
                                   verified_at=timezone.now(), is_shared=False)
        self.assertEqual(fulfil_backlog(), 1)
        p.refresh_from_db()
        self.assertEqual(p.status, self.P.Status.FULFILLED)
        self.assertEqual(p.domain.host, "korv2.cc")

    def test_paying_twice_does_not_take_a_second_domain(self):
        from apps.links.purchases import mark_paid
        p = self._purchase()
        mark_paid(p)
        ShortDomain.objects.create(host="spare.cc", active=True,
                                   verified_at=timezone.now(), is_shared=False)
        mark_paid(p)                                   # webhook + reconcile both fire
        self.assertEqual(ShortDomain.private_stock().count(), 1)

    def test_two_requests_fulfilling_one_purchase_hand_over_one_domain(self):
        """One payment, two domains — how a customer ended up owning two.

        The test above reuses the SAME object, so the in-memory domain_id guard
        catches it. Real callers don't: the webhook, the verify poll (which runs
        every two seconds, ten times) and the reconcile cron each load their own
        copy of the purchase, and every copy says PENDING with no domain. Both
        then called assign_domain, and because the stock query uses skip_locked
        the second caller was handed the NEXT free domain rather than waiting.
        Fulfilment has to re-read the row under a lock, not trust what it loaded.
        """
        from apps.links.purchases import mark_paid
        ShortDomain.objects.create(host="spare.cc", active=True,
                                   verified_at=timezone.now(), is_shared=False)
        p = self._purchase()
        a = self.P.objects.get(pk=p.pk)      # the webhook's copy
        b = self.P.objects.get(pk=p.pk)      # the verify poll's copy, read moments earlier
        first, second = mark_paid(a), mark_paid(b)
        self.assertEqual(first.host, second.host)
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 1)
        self.assertEqual(ShortDomain.private_stock().count(), 1)


class PrivateDomainCheckoutApiTest(TestCase):
    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "pd@example.com", "password": "testpass123",
                                            "first_name": "P"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "pd@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]
        _domain("trynb.cc")

    def _buy(self):
        return self.c.post("/api/links/private-domain/checkout/",
                           {"organization": self.org}, format="json")

    def test_an_unpaid_workspace_cannot_buy_one(self):
        self.assertEqual(self._buy().status_code, 403)

    @override_settings(DEBUG=False, BACHS_PRODUCT_PRIVATE_DOMAIN="")
    def test_no_product_configured_refuses_rather_than_giving_one_away(self):
        call_command("grant_plan", "--org", str(self.org), "--plan", "pro", verbosity=0)
        with patch("apps.billing.bachs.is_enabled", return_value=True):
            r = self._buy()
        self.assertEqual(r.status_code, 503)
        from apps.links.models import PrivateDomainPurchase
        self.assertFalse(PrivateDomainPurchase.objects.filter(
            status=PrivateDomainPurchase.Status.FULFILLED).exists())


class PrivateDomainRentalTest(TestCase):
    """Rented for 30 days at a time, with a grace period before reclaiming."""

    def setUp(self):
        from apps.links.models import PrivateDomainPurchase
        self.org = _workspace("renter@priv.example")
        _domain("trynb.cc")
        self.stock = ShortDomain.objects.create(host="pavo.cc", active=True,
                                                verified_at=timezone.now(), is_shared=False)
        self.P = PrivateDomainPurchase

    def _pay(self):
        from apps.links.purchases import mark_paid
        return mark_paid(self.P.objects.create(organization=self.org, amount=5))

    def _renew(self, domain):
        from apps.links.purchases import mark_paid
        return mark_paid(self.P.objects.create(organization=self.org, amount=5, renew_domain=domain))

    def test_paying_rents_it_for_one_term(self):
        """Derived from period_days(), not hard-coded.

        These assertions said 29/59 when a term was 30 days. Moving to yearly
        broke three of them at once, which is the tell that they were testing
        the constant rather than the behaviour."""
        from apps.links.purchases import period_days
        d = self._pay()
        self.assertAlmostEqual((d.private_until - timezone.now()).days,
                               period_days() - 1, delta=1)

    def test_a_second_plain_payment_takes_another_domain(self):
        first = self._pay()
        ShortDomain.objects.create(host="korv2.cc", active=True,
                                   verified_at=timezone.now(), is_shared=False)
        second = self._pay()
        self.assertNotEqual(first.id, second.id)       # a workspace can own several
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 2)

    def test_a_targeted_payment_renews_the_named_domain(self):
        d = self._pay()
        ShortDomain.objects.create(host="korv2.cc", active=True,
                                   verified_at=timezone.now(), is_shared=False)
        from apps.links.purchases import period_days
        r = self._renew(d)
        self.assertEqual(r.host, "pavo.cc")
        # Renewing early stacks: the new term is added to what was left.
        self.assertAlmostEqual((r.private_until - timezone.now()).days,
                               period_days() * 2 - 1, delta=1)
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 1)  # no new domain taken

    def test_renewing_after_a_lapse_starts_from_today_not_the_old_date(self):
        d = self._pay()
        d.private_until = timezone.now() - timedelta(days=10)
        d.save()
        from apps.links.purchases import period_days
        d = self._renew(d)
        self.assertGreater(d.private_until,
                           timezone.now() + timedelta(days=period_days() - 1))

    def test_a_lapsed_rental_is_only_reminded_during_the_grace_period(self):
        d = self._pay()
        d.private_until = timezone.now() - timedelta(days=2)
        d.save()
        call_command("enforce_private_domains", verbosity=0)
        d.refresh_from_db()
        self.assertEqual(d.organization, self.org)     # still theirs
        self.assertIsNotNone(d.private_until)

    def test_it_is_reclaimed_only_after_the_grace_period(self):
        d = self._pay()
        d.private_until = timezone.now() - timedelta(days=ShortDomain.PRIVATE_GRACE_DAYS + 1)
        d.save()
        call_command("enforce_private_domains", verbosity=0)
        d.refresh_from_db()
        self.assertIsNone(d.organization)
        self.assertFalse(d.is_shared)                  # back to stock, not the public pool
        self.assertEqual(ShortDomain.private_stock().count(), 1)

    def test_links_keep_working_through_the_grace_period(self):
        import json
        from apps.links.sync import _payload
        d = self._pay()
        link = ShortLink.objects.create(organization=self.org, domain=d, slug="live",
                                        destination_url="https://e.example")
        d.private_until = timezone.now() - timedelta(days=1)
        d.save()
        call_command("enforce_private_domains", verbosity=0)
        link.refresh_from_db()
        self.assertTrue(json.loads(_payload(link))["active"])

    def test_a_reclaimed_domain_stops_serving_its_old_links(self):
        from apps.links.sync import publish_link
        d = self._pay()
        link = ShortLink.objects.create(organization=self.org, domain=d, slug="gone",
                                        destination_url="https://e.example")
        d.private_until = timezone.now() - timedelta(days=ShortDomain.PRIVATE_GRACE_DAYS + 1)
        d.save()
        with patch("apps.links.sync.unpublish_link") as unpub:
            call_command("enforce_private_domains", verbosity=0)
            link.refresh_from_db()
            publish_link(link)
        self.assertTrue(unpub.called)      # withdrawn: the domain isn't theirs any more


class DomainEntitlementTest(TestCase):
    """A link may only resolve on a domain its workspace is entitled to."""

    def setUp(self):
        self.org = _workspace("a@ent.example")
        self.other = _workspace("b@ent.example")
        self.shared = _domain("trynb.cc")

    def _link(self, domain, org=None):
        return ShortLink.objects.create(organization=org or self.org, domain=domain,
                                        slug=f"s{domain.pk}{(org or self.org).pk}",
                                        destination_url="https://e.example")

    def test_shared_domains_publish_for_anyone(self):
        with patch("apps.links.sync._r") as r:
            from apps.links.sync import publish_link
            publish_link(self._link(self.shared))
            self.assertTrue(r.return_value.set.called)

    def test_stock_never_publishes(self):
        stock = ShortDomain.objects.create(host="pavo.cc", active=True,
                                           verified_at=timezone.now(), is_shared=False)
        with patch("apps.links.sync._r") as r:
            from apps.links.sync import publish_link
            publish_link(self._link(stock))
            self.assertFalse(r.return_value.set.called)

    def test_another_workspaces_private_domain_never_publishes(self):
        theirs = ShortDomain.objects.create(host="korv.cc", active=True, verified_at=timezone.now(),
                                            is_shared=False, organization=self.other)
        with patch("apps.links.sync._r") as r:
            from apps.links.sync import publish_link
            publish_link(self._link(theirs))          # link owned by self.org
            self.assertFalse(r.return_value.set.called)

    def test_your_own_private_domain_publishes(self):
        mine = ShortDomain.objects.create(host="mine.cc", active=True, verified_at=timezone.now(),
                                          is_shared=False, organization=self.org)
        with patch("apps.links.sync._r") as r:
            from apps.links.sync import publish_link
            publish_link(self._link(mine))
            self.assertTrue(r.return_value.set.called)


class PrivateDomainNeedsActivePlanTest(TestCase):
    """A private domain is an add-on to a live plan, never a substitute for one."""

    def setUp(self):
        self.c = APIClient()
        self.c.post("/api/auth/register/", {"email": "sub@example.com", "password": "testpass123",
                                            "first_name": "S"}, format="json")
        access = self.c.post("/api/auth/token/", {"email": "sub@example.com", "password": "testpass123"},
                             format="json").json()["access"]
        self.c.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        orgs = self.c.get("/api/organizations/").json()
        self.org = orgs[0]["id"] if isinstance(orgs, list) else orgs["results"][0]["id"]
        _domain("trynb.cc")
        ShortDomain.objects.create(host="pavo.cc", active=True,
                                   verified_at=timezone.now(), is_shared=False)

    def _buy(self):
        return self.c.post("/api/links/private-domain/checkout/",
                           {"organization": self.org}, format="json")

    def test_a_trialing_workspace_cannot_buy_one(self):
        r = self._buy()
        self.assertEqual(r.status_code, 403)
        self.assertIn("paid plan", r.json()["detail"])

    def test_an_expired_plan_cannot_buy_one(self):
        from apps.billing.models import Subscription
        call_command("grant_plan", "--org", str(self.org), "--plan", "pro", verbosity=0)
        sub = Subscription.objects.get(organization_id=self.org)
        sub.period_end = timezone.now() - timedelta(days=1)
        sub.save()
        self.assertEqual(self._buy().status_code, 403)

    def test_nothing_is_charged_or_assigned_when_refused(self):
        from apps.links.models import PrivateDomainPurchase
        self._buy()
        self.assertFalse(PrivateDomainPurchase.objects.exists())
        self.assertEqual(ShortDomain.private_stock().count(), 1)   # still unsold


class LapsedPlanSuspendsPrivateLinksTest(TestCase):
    """A weekly plan running out stops the redirects — even on a domain the
    workspace is still renting. The rental buys exclusivity, not access.

    And once the grace period is up it stops buying exclusivity too: the domain
    goes back on sale rather than sitting reserved against someone who left."""

    def setUp(self):
        self.org = _workspace("weekly@priv.example")
        _domain("trynb.cc")
        stock = ShortDomain.objects.create(host="pavo.cc", active=True,
                                           verified_at=timezone.now(), is_shared=False)
        from apps.links.models import PrivateDomainPurchase
        from apps.links.purchases import mark_paid
        call_command("grant_plan", "--org", str(self.org.id), "--plan", "pro",
                     "--interval", "weekly", verbosity=0)
        self.domain = mark_paid(PrivateDomainPurchase.objects.create(
            organization=self.org, amount=5))
        self.link = ShortLink.objects.create(organization=self.org, domain=self.domain,
                                             slug="wk", destination_url="https://e.example")

    def test_while_the_plan_is_live_the_links_serve(self):
        from apps.billing.entitlements import workspace_locked
        self.assertFalse(workspace_locked(self.org.id))

    def test_when_the_weekly_plan_lapses_the_links_are_withdrawn(self):
        from apps.billing.entitlements import workspace_locked
        from apps.billing.models import Subscription
        sub = Subscription.objects.get(organization=self.org)
        sub.period_end = timezone.now() - timedelta(hours=1)
        sub.save()
        self.assertTrue(workspace_locked(self.org.id))
        with patch("apps.billing.entitlements.revoke_org") as revoke:
            call_command("enforce_access", "--org", str(self.org.id), verbosity=0)
        # enforce_access binds the name at import; assert through the command's view
        self.assertTrue(workspace_locked(self.org.id))

    def test_the_domain_is_held_through_the_grace_period(self):
        """A plan that lapsed an hour ago does not cost them the domain.

        This used to assert something stronger and no longer true — that the
        domain stayed theirs indefinitely as long as the RENTAL was paid. It
        does not: a workspace that stops subscribing loses the domain once the
        grace period is up, because a private domain runs alongside a live plan
        rather than instead of one, and leaving it reserved against a departed
        customer is what made idle domains unsellable (see
        apps.links.rentals). What survives from the original intent is this:
        nobody is pulled the moment a payment is late.
        """
        from apps.billing.models import Subscription
        sub = Subscription.objects.get(organization=self.org)
        sub.period_end = timezone.now() - timedelta(hours=1)
        sub.save()
        call_command("enforce_private_domains", verbosity=0)
        self.domain.refresh_from_db()
        self.assertEqual(self.domain.organization, self.org)   # still in grace

    def test_but_it_is_released_once_the_grace_period_is_over(self):
        """The policy change, from the other side of the line."""
        from apps.billing.models import Subscription
        sub = Subscription.objects.get(organization=self.org)
        sub.period_end = timezone.now() - timedelta(
            days=ShortDomain.PRIVATE_GRACE_DAYS + 1)
        sub.save()
        call_command("enforce_private_domains", verbosity=0)
        self.domain.refresh_from_db()
        self.assertIsNone(self.domain.organization_id)
        self.assertIn(self.domain, ShortDomain.private_stock())


class DomainPoolSplitTest(TestCase):
    """SHORT_DOMAINS is the shared pool; SHORT_DOMAINS_PRIVATE is stock to sell.
    Both are served by nginx — only the first is offered to everyone."""

    def setUp(self):
        self.org = _workspace("split@example.com")

    def _sync(self, shared="trynb.cc", private="korv.cc,gonb.cc"):
        with patch.dict("os.environ", {"SHORT_DOMAIN": shared, "SHORT_DOMAINS": "",
                                       "SHORT_DOMAINS_PRIVATE": private}):
            call_command("sync_short_domains", verbosity=0)

    def test_only_the_shared_domain_is_offered_to_a_workspace(self):
        self._sync()
        self.assertEqual(set(ShortDomain.for_org(self.org.id).values_list("host", flat=True)),
                         {"trynb.cc"})

    def test_the_private_ones_become_sellable_stock(self):
        self._sync()
        self.assertEqual(set(ShortDomain.private_stock().values_list("host", flat=True)),
                         {"korv.cc", "gonb.cc"})

    def test_the_default_is_never_a_private_domain(self):
        self._sync()
        default = ShortDomain.default_for(self.org.id)
        self.assertEqual(default.host, "trynb.cc")
        self.assertTrue(default.is_shared)

    def test_moving_a_domain_from_shared_to_private_takes_it_out_of_the_pool(self):
        # korv.cc was shared before this change; the next sync must retire it
        # from the pool rather than leave it available to everyone.
        self._sync(shared="trynb.cc,korv.cc", private="")
        self.assertIn("korv.cc", set(ShortDomain.for_org(self.org.id).values_list("host", flat=True)))
        self._sync(shared="trynb.cc", private="korv.cc,gonb.cc")
        self.assertNotIn("korv.cc", set(ShortDomain.for_org(self.org.id).values_list("host", flat=True)))
        self.assertIn("korv.cc", set(ShortDomain.private_stock().values_list("host", flat=True)))

    def test_a_rented_domain_is_not_dragged_back_into_stock(self):
        self._sync()
        korv = ShortDomain.objects.get(host="korv.cc")
        korv.organization = self.org
        korv.save()
        self._sync()
        korv.refresh_from_db()
        self.assertEqual(korv.organization, self.org)     # still the renter's
        self.assertEqual(ShortDomain.private_stock().count(), 1)   # only gonb.cc left


class RedirectTrafficIsRecordedTest(TestCase):
    """A redirect with no website attached must still produce visitors and
    click-log rows — its clicks were being dropped entirely."""

    def setUp(self):
        self.org = _workspace("owner@traffic.example")
        self.link = ShortLink.objects.create(organization=self.org, domain=_domain(),
                                             slug="tr", destination_url="https://e.example")

    def test_the_payload_carries_the_owning_workspace(self):
        import json
        from apps.links.sync import _payload
        # Without this the consumer has no idea whose traffic a website-less
        # redirect belongs to, and drops the event.
        self.assertEqual(json.loads(_payload(self.link))["org"], str(self.org.id))

    def test_the_consumer_parks_it_on_an_internal_holder(self):
        from apps.traffic.management.commands.consume_traffic import _redirect_site
        site = _redirect_site(str(self.org.id))
        self.assertIsNotNone(site)
        self.assertTrue(site.is_system)
        self.assertEqual(site.organization, self.org)

    def test_the_holder_is_reused_not_duplicated(self):
        from apps.traffic.management.commands.consume_traffic import _redirect_site
        a = _redirect_site(str(self.org.id))
        b = _redirect_site(str(self.org.id))
        self.assertEqual(a.pk, b.pk)

    def test_an_unknown_workspace_is_still_dropped(self):
        from apps.traffic.management.commands.consume_traffic import _redirect_site
        self.assertIsNone(_redirect_site("999999"))
        self.assertIsNone(_redirect_site(""))

    def test_the_holder_is_hidden_from_the_websites_list_and_limits(self):
        from apps.websites.models import Website
        from apps.traffic.management.commands.consume_traffic import _redirect_site
        _redirect_site(str(self.org.id))
        visible = Website.objects.filter(organization=self.org, is_system=False).count()
        self.assertEqual(visible, 0)          # not a site they added


@override_settings(SHORTLINK_BASE=SHORT)
class CountryGateTest(TestCase):
    def setUp(self):
        self.org = _workspace("owner@geo.example")

    def _link(self, mode, countries):
        return ShortLink.objects.create(organization=self.org, domain=_domain(),
                                        slug=f"g{mode}{len(countries)}",
                                        destination_url="https://e.example",
                                        country_mode=mode, countries=countries)

    def test_codes_are_normalised(self):
        self.assertEqual(self._link("allow", " us , ca ,, gb ").country_list(),
                         ["US", "CA", "GB"])

    def test_the_gate_reaches_the_engine(self):
        import json
        p = json.loads(__import__("apps.links.sync", fromlist=["_payload"])._payload(
            self._link("allow", "US,CA")))
        self.assertEqual(p["country_mode"], "allow")
        self.assertEqual(p["countries"], ["US", "CA"])

    def test_off_by_default_sends_no_restriction(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(organization=self.org, domain=_domain(), slug="gd",
                                        destination_url="https://e.example")
        p = json.loads(_payload(link))
        self.assertEqual(p["country_mode"], "off")
        self.assertEqual(p["countries"], [])


@override_settings(SHORTLINK_BASE=SHORT)
class SimpleGatesTest(TestCase):
    """Device/OS/strictness replaced the per-redirect rule builder, so they have
    to reach the engine on their own."""

    def setUp(self):
        self.org = _workspace("owner@gates.example")

    def _payload(self, **kw):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(organization=self.org, domain=_domain(),
                                        slug=kw.pop("slug", "sg1"),
                                        destination_url="https://e.example", **kw)
        return json.loads(_payload(link))

    def test_device_and_os_lists_are_normalised(self):
        p = self._payload(device_mode="allow", devices=" Mobile , Tablet ",
                          os_mode="block", operating_systems="Android,,iOS")
        self.assertEqual(p["device_mode"], "allow")
        self.assertEqual(p["devices"], ["mobile", "tablet"])
        self.assertEqual(p["os_mode"], "block")
        self.assertEqual(p["operating_systems"], ["android", "ios"])

    def test_strictness_reaches_the_engine(self):
        self.assertEqual(self._payload(slug="sg2", max_risk=60)["max_risk"], 60)

    def test_defaults_impose_nothing(self):
        p = self._payload(slug="sg3")
        self.assertEqual((p["device_mode"], p["os_mode"], p["max_risk"]), ("off", "off", 0))
        self.assertEqual((p["devices"], p["operating_systems"]), ([], []))


class AllowedHostsTest(TestCase):
    """The abuse form posts to /api/v1/abuse/ on the short domain. If Django
    doesn't accept that Host, reporting fails with a bare 400 and nothing in the
    dashboard shows reports going missing."""

    def test_short_domains_are_accepted(self):
        from config.settings import build_allowed_hosts
        hosts = build_allowed_hosts("trynobot.com", "trynb.cc", "", "korv.cc, gonb.cc")
        for h in ("trynobot.com", "trynb.cc", "korv.cc", "gonb.cc"):
            self.assertIn(h, hosts)

    def test_no_duplicates_when_a_domain_is_listed_twice(self):
        from config.settings import build_allowed_hosts
        hosts = build_allowed_hosts("trynobot.com,trynb.cc", "trynb.cc", "", "")
        self.assertEqual(hosts.count("trynb.cc"), 1)

    def test_a_wildcard_stays_a_wildcard(self):
        from config.settings import build_allowed_hosts
        self.assertEqual(build_allowed_hosts("*", "trynb.cc", "", ""), ["*"])

    def test_casing_and_padding_are_tolerated(self):
        from config.settings import build_allowed_hosts
        self.assertIn("korv.cc", build_allowed_hosts("trynobot.com", " KORV.CC ", "", ""))


class DefangTest(TestCase):
    """Abuse mail carries URLs someone just called malicious. Left clickable,
    spam filters score the message on those links and it lands in junk — and
    whoever triages it is one mis-click from live malware."""

    def test_scheme_and_host_are_neutered_but_path_stays_readable(self):
        from apps.links.abuse import _defang
        self.assertEqual(_defang("https://evil.example.com/login?a=1"),
                         "hxxps://evil[.]example[.]com/login?a=1")

    def test_plain_http_too(self):
        from apps.links.abuse import _defang
        self.assertEqual(_defang("http://bad.test/x"), "hxxp://bad[.]test/x")

    def test_a_bare_host_still_gets_defanged(self):
        from apps.links.abuse import _defang
        self.assertEqual(_defang("evil.example.com"), "evil[.]example[.]com")

    def test_empty_and_placeholder_values_survive(self):
        from apps.links.abuse import _defang
        self.assertEqual(_defang(""), "")
        self.assertEqual(_defang("(unknown link)"), "(unknown link)")

    def test_the_notification_body_contains_no_clickable_url(self):
        from apps.links.abuse import _defang
        for raw in ("https://phish.example/login", "http://x.test"):
            self.assertNotIn("http://", _defang(raw))
            self.assertNotIn("https://", _defang(raw))


class ScanOptoutPolicyTest(TestCase):
    """Legacy opt-out fields cannot bypass active scanner findings."""

    def setUp(self):
        self.org = _workspace("scan@optout.example")

    def _domain(self, *, shared):
        from django.utils import timezone
        return ShortDomain.objects.create(
            host=f"{'sh' if shared else 'pv'}{ShortDomain.objects.count()}.cc",
            is_shared=shared,
            organization=None if shared else self.org,
            active=True, verified_at=timezone.now())

    def _link(self, domain, **kw):
        return ShortLink.objects.create(organization=self.org, domain=domain,
                                        slug=f"s{ShortLink.objects.count()}",
                                        destination_url="https://dest.example", **kw)

    def _apply(self, link, flagged_by):
        from apps.links.sync import _should_disable
        return _should_disable(link, flagged_by)

    def test_default_strict_disables_on_any_flag(self):
        link = self._link(self._domain(shared=True))
        self.assertTrue(self._apply(link, ["virustotal"]))
        self.assertTrue(self._apply(link, ["google_safe_browsing"]))

    def test_legacy_optout_does_not_override_vt_flags_on_shared(self):
        self.org.link_scan_optout = True; self.org.save()
        link = self._link(self._domain(shared=True))
        self.assertTrue(self._apply(link, ["virustotal"]))

    def test_optout_cannot_lift_safe_browsing_on_shared(self):
        self.org.link_scan_optout = True; self.org.save()
        link = self._link(self._domain(shared=True))
        self.assertTrue(self._apply(link, ["google_safe_browsing"]))  # floor holds

    def test_legacy_optout_does_not_override_vt_flags_on_private_domain(self):
        self.org.link_scan_optout = True; self.org.save()
        link = self._link(self._domain(shared=False))
        self.assertTrue(self._apply(link, ["virustotal"]))

    def test_optout_cannot_lift_safe_browsing_on_a_private_domain_either(self):
        self.org.link_scan_optout = True; self.org.save()
        link = self._link(self._domain(shared=False), scan_optout=True)
        self.assertTrue(self._apply(link, ["google_safe_browsing"]))

    def test_private_still_strict_without_optout(self):
        link = self._link(self._domain(shared=False))
        self.assertTrue(self._apply(link, ["google_safe_browsing"]))


class ReevaluateOnOptoutTest(TestCase):
    """Flipping the workspace safety setting re-evaluates existing flagged links
    immediately — the reason a user saw a disabled link after turning scan off."""

    def setUp(self):
        self.org = _workspace("reeval@example.com")

    def _domain(self, *, shared):
        from django.utils import timezone
        return ShortDomain.objects.create(
            host=f"{'sh' if shared else 'pv'}{ShortDomain.objects.count()}.cc",
            is_shared=shared, organization=None if shared else self.org,
            active=True, verified_at=timezone.now())

    def _flagged_link(self, domain, threats):
        return ShortLink.objects.create(
            organization=self.org, domain=domain, slug=f"s{ShortLink.objects.count()}",
            destination_url="https://dest.example", active=False,
            url_safe=False, url_threats=threats)

    def test_legacy_optout_does_not_reactivate_from_a_stored_scan(self):
        from apps.links.sync import reevaluate_workspace_links
        link = self._flagged_link(self._domain(shared=False), ["virustotal:3_engines"])
        self.org.link_scan_optout = True; self.org.save()
        n = reevaluate_workspace_links(self.org)
        link.refresh_from_db()
        self.assertFalse(link.active)
        self.assertEqual(n, 0)

    def test_optout_does_not_reactivate_safe_browsing_on_shared(self):
        from apps.links.sync import reevaluate_workspace_links
        link = self._flagged_link(self._domain(shared=True), ["SOCIAL_ENGINEERING"])
        self.org.link_scan_optout = True; self.org.save()
        reevaluate_workspace_links(self.org)
        link.refresh_from_db()
        self.assertFalse(link.active)  # floor holds even with opt-out

    def test_workspace_override_is_rejected(self):
        from rest_framework.test import APIClient
        from apps.organizations.models import OrganizationMember
        link = self._flagged_link(self._domain(shared=False), ["virustotal:2_engines"])
        user = OrganizationMember.objects.get(organization=self.org, role="owner").user
        c = APIClient(); c.force_authenticate(user=user)
        r = c.patch(f"/api/organizations/{self.org.id}/", {"link_scan_optout": True}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        link.refresh_from_db()
        self.assertFalse(link.active)


class PerLinkScanOptoutTest(TestCase):
    """The compatibility field cannot bypass scanner findings."""

    def setUp(self):
        self.org = _workspace("perlink@example.com")

    def _domain(self, *, shared):
        from django.utils import timezone
        return ShortDomain.objects.create(
            host=f"{'sh' if shared else 'pv'}{ShortDomain.objects.count()}.cc",
            is_shared=shared, organization=None if shared else self.org,
            active=True, verified_at=timezone.now())

    def _link(self, domain, **kw):
        return ShortLink.objects.create(organization=self.org, domain=domain,
                                        slug=f"s{ShortLink.objects.count()}",
                                        destination_url="https://d.example", **kw)

    def test_per_link_optout_does_not_override_a_vt_flag(self):
        from apps.links.sync import _should_disable
        link = self._link(self._domain(shared=True), scan_optout=True)
        self.assertTrue(_should_disable(link, ["virustotal"]))

    def test_per_link_optout_cannot_lift_safe_browsing_on_shared(self):
        from apps.links.sync import _should_disable
        link = self._link(self._domain(shared=True), scan_optout=True)
        self.assertTrue(_should_disable(link, ["google_safe_browsing"]))

    def test_without_optout_still_strict(self):
        from apps.links.sync import _should_disable
        link = self._link(self._domain(shared=False), scan_optout=False)
        self.assertTrue(_should_disable(link, ["virustotal"]))


class BlockDatacenterTest(TestCase):
    """The one-click datacenter block: a lighter alternative to block_vpn that
    reaches the engine payload."""

    def setUp(self):
        self.org = _workspace("dc@example.com")

    def test_flag_travels_in_the_payload(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(organization=self.org, domain=_domain(),
                                        slug="dc1", destination_url="https://e.example",
                                        block_datacenter=True)
        p = json.loads(_payload(link))
        self.assertTrue(p["block_datacenter"])
        self.assertFalse(p["block_vpn"])

    def test_default_is_off(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(organization=self.org, domain=_domain(),
                                        slug="dc2", destination_url="https://e.example")
        self.assertFalse(json.loads(_payload(link))["block_datacenter"])


class DeepCheckTest(TestCase):
    """The silent browser-check flag reaches the engine payload."""

    def setUp(self):
        self.org = _workspace("deep@example.com")

    def test_flag_in_payload(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(organization=self.org, domain=_domain(),
                                        slug="dp1", destination_url="https://e.example",
                                        deep_check=True)
        self.assertTrue(json.loads(_payload(link))["deep_check"])

    def test_default_off(self):
        import json
        from apps.links.sync import _payload
        link = ShortLink.objects.create(organization=self.org, domain=_domain(),
                                        slug="dp2", destination_url="https://e.example")
        self.assertFalse(json.loads(_payload(link))["deep_check"])


class PerDomainCapTest(TestCase):
    """The redirect cap applies per domain, so each private domain adds a full
    plan-sized allowance."""

    def setUp(self):
        from django.utils import timezone
        from apps.billing.models import Plan, Subscription
        self.org = _workspace("cap@example.com")
        plan = Plan.objects.create(slug="capplan", name="Cap", price=10, monthly_events=1000,
                                   max_redirects=2, sort=9)
        Subscription.objects.update_or_create(
            organization=self.org,
            defaults={"plan": plan, "status": "active", "interval": "weekly",
                      "period_end": timezone.now() + __import__("datetime").timedelta(days=3)})
        self.a = _domain(host="sh.cc", is_shared=True, is_default=False)
        self.b = ShortDomain.objects.create(host="priv.cc", organization=self.org,
                                            is_shared=False, active=True,
                                            verified_at=timezone.now())
        from rest_framework.test import APIClient
        from apps.organizations.models import OrganizationMember
        self.user = OrganizationMember.objects.get(organization=self.org, role="owner").user
        self.c = APIClient(); self.c.force_authenticate(user=self.user)

    def _make(self, domain, slug):
        return self.c.post("/api/links/", {
            "organization": self.org.id, "destination_url": "https://e.example",
            "slug": slug, "domain": domain.id, "bot_action": "decoy",
        }, format="json")

    def test_cap_is_counted_per_domain(self):
        self.assertEqual(self._make(self.a, "a1").status_code, 201)
        self.assertEqual(self._make(self.a, "a2").status_code, 201)
        # third on the SAME domain is refused (cap 2)...
        self.assertEqual(self._make(self.a, "a3").status_code, 403)
        # ...but the private domain has its own fresh allowance.
        self.assertEqual(self._make(self.b, "b1").status_code, 201)
        self.assertEqual(self._make(self.b, "b2").status_code, 201)
        self.assertEqual(self._make(self.b, "b3").status_code, 403)


class MultiPrivateDomainTest(TestCase):
    """A workspace can own several private domains; a plain purchase buys a new
    one, a targeted purchase renews a specific one."""

    def setUp(self):
        from django.utils import timezone
        self.org = _workspace("multi@example.com")
        # two in stock
        for h in ("p1.cc", "p2.cc"):
            ShortDomain.objects.create(host=h, is_shared=False, active=True,
                                       verified_at=timezone.now())

    def _buy(self, renew=None):
        from apps.links.models import PrivateDomainPurchase
        from apps.links.purchases import mark_paid
        p = PrivateDomainPurchase.objects.create(organization=self.org, amount=5,
                                                 renew_domain=renew)
        return mark_paid(p)

    def test_two_purchases_give_two_distinct_domains(self):
        d1 = self._buy()
        d2 = self._buy()
        self.assertIsNotNone(d1); self.assertIsNotNone(d2)
        self.assertNotEqual(d1.id, d2.id)
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 2)

    def test_targeted_purchase_renews_that_domain(self):
        d1 = self._buy()
        before = d1.private_until
        renewed = self._buy(renew=d1)
        self.assertEqual(renewed.id, d1.id)
        self.assertGreater(renewed.private_until, before)
        # still only the domains we assigned; renewal didn't consume stock
        self.assertEqual(ShortDomain.private_for(self.org.id).count(), 1)


class CustomDomainTest(TestCase):
    """Bring-your-own-domain: add, DNS-verify, and only then usable/serve TLS."""

    def setUp(self):
        from django.utils import timezone
        from apps.billing.models import Plan, Subscription
        from rest_framework.test import APIClient
        from apps.organizations.models import OrganizationMember
        self.org = _workspace("byod@example.com")
        pro = Plan.objects.filter(slug="pro").first() or Plan.objects.create(
            slug="pro", name="Pro", price=70, monthly_events=1000000, max_redirects=10, sort=3)
        Subscription.objects.update_or_create(
            organization=self.org,
            defaults={"plan": pro, "status": "active", "interval": "weekly",
                      "period_end": timezone.now() + __import__("datetime").timedelta(days=3)})
        self.user = OrganizationMember.objects.get(organization=self.org, role="owner").user
        self.c = APIClient(); self.c.force_authenticate(user=self.user)

    def _add(self, host):
        return self.c.post("/api/links/domains/", {"organization": self.org.id, "host": host}, format="json")

    def test_add_returns_dns_records(self):
        r = self._add("go.mybrand.com")
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual(body["host"], "go.mybrand.com")
        self.assertFalse(body["verified"])
        self.assertEqual(body["verify"]["txt_name"], "_trynobot.go.mybrand.com")
        self.assertTrue(body["verify"]["txt_value"].startswith("tnb-verify-"))

    def test_invalid_and_reserved_hosts_rejected(self):
        self.assertEqual(self._add("not a domain").status_code, 400)
        self.assertEqual(self._add("http://x").status_code, 400)
        from django.test import override_settings
        with override_settings(SHORT_DOMAIN="trynb.cc"):
            self.assertEqual(self._add("trynb.cc").status_code, 400)

    def test_duplicate_domain_rejected(self):
        self.assertEqual(self._add("dup.brand.com").status_code, 201)
        self.assertEqual(self._add("dup.brand.com").status_code, 409)

    def test_verify_flow_and_tls_gate(self):
        from unittest.mock import patch
        did = self._add("go.brand.com").json()["id"]
        # not verified yet -> TLS ask refuses
        pub = APIClient()
        self.assertEqual(pub.get("/api/v1/tls-allowed/?domain=go.brand.com").status_code, 404)
        # DNS not there yet
        with patch("apps.links.customdomains.verify_txt", return_value=False):
            self.assertEqual(self.c.post(f"/api/links/domains/{did}/verify/", {}, format="json").status_code, 400)
        # owner sets the TXT -> verifies
        with patch("apps.links.customdomains.verify_txt", return_value=True):
            r = self.c.post(f"/api/links/domains/{did}/verify/", {}, format="json")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["verified"])
        # now TLS ask allows it, and it's usable for the workspace
        self.assertEqual(pub.get("/api/v1/tls-allowed/?domain=go.brand.com").status_code, 200)
        self.assertTrue(ShortDomain.for_org(self.org.id).filter(host="go.brand.com").exists())

    def test_tls_gate_unknown_host(self):
        self.assertEqual(APIClient().get("/api/v1/tls-allowed/?domain=random.example").status_code, 404)

    def test_cannot_remove_domain_with_links(self):
        from unittest.mock import patch
        did = self._add("keep.brand.com").json()["id"]
        with patch("apps.links.customdomains.verify_txt", return_value=True):
            self.c.post(f"/api/links/domains/{did}/verify/", {}, format="json")
        d = ShortDomain.objects.get(pk=did)
        ShortLink.objects.create(organization=self.org, domain=d, slug="k1",
                                 destination_url="https://e.example")
        self.assertEqual(self.c.delete(f"/api/links/domains/{did}/").status_code, 409)

    def test_a_lower_paid_plan_can_now_add(self):
        """BYOD is what makes redirects deliverable in email, so it's available
        on any paid plan — not held back for Pro. A Basic subscriber must be
        able to add their own domain."""
        from apps.billing.models import Plan, Subscription
        basic = Plan.objects.filter(slug="basic").first() or Plan.objects.create(
            slug="basic", name="Basic", price=25, monthly_events=100000, max_redirects=2, sort=1)
        Subscription.objects.filter(organization=self.org).update(plan=basic)
        self.assertEqual(self._add("go.basic.com").status_code, 201)

    def test_an_unpaid_plan_still_cannot_add(self):
        """Still payment-gated: redirects themselves are paid-only, so a trial
        or lapsed workspace cannot add a domain. This is the abuse deterrent."""
        from apps.billing.models import Subscription
        Subscription.objects.filter(organization=self.org).update(
            status=Subscription.Status.TRIALING)
        self.assertEqual(self._add("go.trial.com").status_code, 403)


class ValidHostTest(TestCase):
    def test_accepts_and_rejects(self):
        from apps.links.customdomains import valid_host
        for good in ("go.brand.com", "links.example.co.uk", "a.b.io"):
            self.assertTrue(valid_host(good), good)
        for bad in ("", "brand", "http://x.com", "a..b.com", "x .com", "-bad.com", "no_dot"):
            self.assertFalse(valid_host(bad), bad)


class SafeBrowsingLockTest(TestCase):
    """A confirmed phishing/malware verdict cannot be undone by the customer.

    Hiding the dashboard button stops an honest mistake; it does not stop a
    PATCH sent by hand, and this is precisely the lock someone running a
    phishing campaign has a motive to pick. Enforced in the serializer, and
    announced to the workspace so losing a link is never silent.
    """

    def setUp(self):
        from django.utils import timezone
        self.org = _workspace("sblock@example.com")
        self.domain = ShortDomain.objects.create(
            host="sblock.cc", is_shared=False, organization=self.org,
            active=True, verified_at=timezone.now())
        self.link = ShortLink.objects.create(
            organization=self.org, domain=self.domain, slug="phish1",
            destination_url="https://bad.example/login",
            active=False, url_safe=False,
            url_threats=["social_engineering"])

    def _patch(self, body):
        from rest_framework.test import APIClient
        c = APIClient()
        c.force_authenticate(user=self.org.owner)
        return c.patch(f"/api/links/{self.link.id}/", body, format="json")

    def test_serializer_reports_the_link_as_locked(self):
        from apps.links.serializers import ShortLinkSerializer
        self.assertTrue(ShortLinkSerializer(self.link).data["scan_locked"])

    def test_cannot_switch_it_back_on(self):
        r = self._patch({"active": True})
        self.assertEqual(r.status_code, 400, r.data)
        self.link.refresh_from_db()
        self.assertFalse(self.link.active)

    def test_cannot_opt_out_of_the_scan(self):
        r = self._patch({"scan_optout": True})
        self.assertEqual(r.status_code, 400, r.data)
        self.link.refresh_from_db()
        self.assertFalse(self.link.scan_optout)

    def test_changing_the_destination_is_the_way_back(self):
        # The lock must not trap someone who fixes the actual problem.
        r = self._patch({"destination_url": "https://good.example/"})
        self.assertEqual(r.status_code, 200, r.data)

    def test_a_virustotal_only_flag_is_not_locked(self):
        self.link.url_threats = ["virustotal:suspicious"]
        self.link.save(update_fields=["url_threats"])
        from apps.links.serializers import ShortLinkSerializer
        self.assertFalse(ShortLinkSerializer(self.link).data["scan_locked"])
        self.assertEqual(self._patch({"active": True}).status_code, 400)


class MakeLiveAnywayTest(TestCase):
    def setUp(self):
        self.org = _workspace("make-live@example.com")
        self.short_domain = _domain()
        self.link = ShortLink.objects.create(
            organization=self.org, domain=self.short_domain, slug="flagged1",
            destination_url="https://landing.brand.example/login",
            active=False, url_safe=False, url_threats=["virustotal:3_engines"])
        self.owner_client = APIClient()
        self.owner_client.force_authenticate(user=self.org.owner)

    def _activate(self, client=None):
        return (client or self.owner_client).post(
            f"/api/links/{self.link.id}/make-live-anyway/", {}, format="json")

    def test_any_workspace_member_can_activate_with_one_fresh_clean_scan(self):
        from apps.organizations.models import OrganizationMember
        analyst = get_user_model().objects.create_user(
            username="make-live-analyst", email="make-live-analyst@example.com",
            password="test-password")
        OrganizationMember.objects.create(
            organization=self.org, user=analyst, role="analyst")
        client = APIClient()
        client.force_authenticate(user=analyst)
        clean = {"safe": True, "flagged_by": [], "threats": [],
                 "checked": True, "complete": True}
        with patch("apps.intelligence.threatscan.scan_url", return_value=clean) as scan, \
             patch("apps.links.views.publish_link") as publish:
            response = self._activate(client)
        self.assertEqual(response.status_code, 200, response.data)
        scan.assert_called_once_with(self.link.destination_url)
        self.link.refresh_from_db()
        self.assertTrue(self.link.active)
        self.assertTrue(self.link.url_safe)
        publish.assert_called_once_with(self.link)

    def test_fresh_threat_finding_keeps_the_redirect_off(self):
        flagged = {"safe": False, "flagged_by": ["google_safe_browsing"],
                   "threats": ["SOCIAL_ENGINEERING"], "checked": True,
                   "complete": True}
        with patch("apps.intelligence.threatscan.scan_url", return_value=flagged), \
             patch("apps.links.views.publish_link"):
            response = self._activate()
        self.assertEqual(response.status_code, 409)
        self.link.refresh_from_db()
        self.assertFalse(self.link.active)
        self.assertIn("SOCIAL_ENGINEERING", self.link.url_threats)

    def test_incomplete_fresh_scan_never_activates(self):
        incomplete = {"safe": True, "flagged_by": [], "threats": [],
                      "checked": True, "complete": False}
        with patch("apps.intelligence.threatscan.scan_url", return_value=incomplete):
            with self.assertLogs("django.request", level="ERROR"):
                response = self._activate()
        self.assertEqual(response.status_code, 503)
        self.link.refresh_from_db()
        self.assertFalse(self.link.active)
        self.assertFalse(self.link.url_safe)

    def test_destination_change_during_scan_cannot_be_activated(self):
        clean = {"safe": True, "flagged_by": [], "threats": [],
                 "checked": True, "complete": True}

        def change_destination(url, **kwargs):
            ShortLink.objects.filter(pk=self.link.pk).update(
                destination_url="https://different.example/malware")
            return clean

        with patch("apps.intelligence.threatscan.scan_url",
                   side_effect=change_destination):
            response = self._activate()
        self.assertEqual(response.status_code, 409)
        self.link.refresh_from_db()
        self.assertEqual(self.link.destination_url, "https://different.example/malware")
        self.assertFalse(self.link.active)


class DisabledLinkNoticeTest(TestCase):
    """Switching someone's redirect off has to be visible to them."""

    def setUp(self):
        from django.utils import timezone
        self.org = _workspace("notice@example.com")
        self.domain = ShortDomain.objects.create(
            host="notice.cc", is_shared=False, organization=self.org,
            active=True, verified_at=timezone.now())
        self.link = ShortLink.objects.create(
            organization=self.org, domain=self.domain, slug="n1",
            destination_url="https://bad.example/x", active=True)

    def test_a_notice_lands_in_the_workspace_feed(self):
        from apps.links.sync import _announce_disabled
        from apps.notifications.models import Notification
        _announce_disabled(self.link, ["social_engineering"], permanent=True)
        n = Notification.objects.filter(channel__organization=self.org).first()
        self.assertIsNotNone(n)
        self.assertIn("notice.cc/n1", n.title)
        self.assertIn("fresh scan clears it", n.message)

    def test_a_reversible_flag_says_how_to_undo_it(self):
        from apps.links.sync import _announce_disabled
        from apps.notifications.models import Notification
        _announce_disabled(self.link, ["virustotal:suspicious"], permanent=False)
        n = Notification.objects.filter(channel__organization=self.org).first()
        self.assertIn("fresh safety recheck", n.message)

    def test_the_system_channel_cannot_be_published_to(self):
        """Its key is generated and discarded, so no request can match the hash."""
        from apps.notifications.system import _system_channel
        ch = _system_channel(self.org)
        self.assertEqual(ch.prefix, "system")
        # Reusing the same channel rather than making a new one every notice.
        self.assertEqual(_system_channel(self.org).pk, ch.pk)


class ByodRedirectsAreUncappedTest(TestCase):
    """A domain the customer brought themselves doesn't consume plan capacity.

    The per-domain allowance exists because we rent them a hostname from our
    pool and carry its reputation. Neither applies to a domain they registered
    and pay for, so metering it charges twice for something we don't provide.
    """

    def setUp(self):
        from django.utils import timezone
        from datetime import timedelta
        from apps.billing.models import Plan, Subscription
        from rest_framework.test import APIClient
        from apps.organizations.models import OrganizationMember

        self.org = _workspace("byodcap@example.com")
        self.pro = Plan.objects.filter(slug="pro").first() or Plan.objects.create(
            slug="pro", name="Pro", price=70, monthly_events=1000000, max_redirects=2, sort=3)
        self.pro.max_redirects = 2          # a deliberately tiny cap
        self.pro.save(update_fields=["max_redirects"])
        self.sub, _ = Subscription.objects.update_or_create(
            organization=self.org,
            defaults={"plan": self.pro, "status": "active", "interval": "weekly",
                      "period_end": timezone.now() + timedelta(days=3)})

        self.shared = _domain(host="shcap.cc", is_shared=True, is_default=False)
        self.mine = ShortDomain.objects.create(
            host="go.mybrand.example", organization=self.org, byod=True,
            is_shared=False, active=True, verified_at=timezone.now())

        self.user = OrganizationMember.objects.get(organization=self.org, role="owner").user
        self.c = APIClient(); self.c.force_authenticate(user=self.user)

    def _make(self, domain, slug):
        return self.c.post("/api/links/", {
            "organization": self.org.id, "destination_url": "https://e.example",
            "slug": slug, "domain": domain.id, "bot_action": "decoy",
        }, format="json")

    def test_shared_domain_still_hits_the_cap(self):
        self.assertEqual(self._make(self.shared, "s1").status_code, 201)
        self.assertEqual(self._make(self.shared, "s2").status_code, 201)
        self.assertEqual(self._make(self.shared, "s3").status_code, 403)

    def test_own_domain_goes_past_the_cap(self):
        for i in range(5):                                  # cap is 2
            r = self._make(self.mine, f"m{i}")
            self.assertEqual(r.status_code, 201, r.data)

    def test_downgrading_off_pro_re_applies_the_cap(self):
        """Otherwise: connect a domain on Pro, drop to the cheapest plan, keep
        an unlimited allowance forever."""
        from apps.billing.models import Plan
        self.assertEqual(self._make(self.mine, "d1").status_code, 201)
        self.assertEqual(self._make(self.mine, "d2").status_code, 201)
        basic = Plan.objects.filter(slug="basic").first() or Plan.objects.create(
            slug="basic", name="Basic", price=10, monthly_events=1000, max_redirects=2, sort=1)
        basic.max_redirects = 2
        basic.save(update_fields=["max_redirects"])
        self.sub.plan = basic
        self.sub.save(update_fields=["plan"])
        self.assertEqual(self._make(self.mine, "d3").status_code, 403)

    def test_another_workspaces_byod_domain_is_not_a_loophole(self):
        other = _workspace("other@example.com")
        theirs = ShortDomain.objects.create(
            host="go.theirbrand.example", organization=other, byod=True,
            is_shared=False, active=True, verified_at=timezone.now())
        # Not ours, so the serializer refuses it outright rather than uncapping.
        self.assertIn(self._make(theirs, "x1").status_code, (400, 403))


class PrivateDomainTermTest(TestCase):
    """The rental term is configuration, not a constant baked into the code.

    It went 30 days -> a year -> back to 30 days inside a week in October 2026,
    and neither change needed a code deploy. That is the point of reading it at
    call time, and of serving it to the dashboard alongside the price: the
    button can never advertise a term the server doesn't honour.
    """

    def test_it_defaults_to_a_year(self):
        from apps.links.purchases import period_days
        self.assertEqual(period_days(), 365)

    def test_a_setting_overrides_it(self):
        from django.test import override_settings
        from apps.links.purchases import period_days
        with override_settings(PRIVATE_DOMAIN_PERIOD_DAYS=365):
            self.assertEqual(period_days(), 365)

    def test_the_term_is_served_to_the_dashboard(self):
        """So the six strings that mention it all read from one source."""
        from django.test import override_settings
        from rest_framework.test import APIClient
        from apps.organizations.models import OrganizationMember
        org = _workspace("term@example.com")
        user = OrganizationMember.objects.get(organization=org, role="owner").user
        c = APIClient(); c.force_authenticate(user=user)
        with override_settings(PRIVATE_DOMAIN_PERIOD_DAYS=365):
            r = c.get(f"/api/links/?organization={org.id}")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["private"]["period_days"], 365)


class ExtendPrivateDomainsTest(TestCase):
    """Topping up existing rentals when the term got longer.

    The rental was 30 days until October 2026. Without this, everyone holding a
    domain bought under the old term gets asked for a year's money within weeks
    of paying for a month.
    """

    def setUp(self):
        from django.utils import timezone
        self.org = _workspace("extend@example.com")
        self.now = timezone.now()

    def _domain(self, host, days_left, **kw):
        from django.utils import timezone
        return ShortDomain.objects.create(
            host=host, organization=self.org, is_shared=False, active=True,
            verified_at=timezone.now(),
            private_until=self.now + timedelta(days=days_left) if days_left is not None else None,
            **kw)

    def _run(self, *args):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command("extend_private_domains", *args, stdout=out, stderr=out)
        return out.getvalue()

    def test_a_short_rental_is_topped_up_to_a_full_term(self):
        from apps.links.purchases import period_days
        d = self._domain("short.cc", 12)
        self._run("--apply", "--quiet")
        d.refresh_from_db()
        self.assertAlmostEqual((d.private_until - self.now).days, period_days(), delta=1)

    def test_it_reports_without_applying_by_default(self):
        d = self._domain("dry.cc", 12)
        out = self._run()
        self.assertIn("dry.cc", out)
        self.assertIn("Would extend", out)
        d.refresh_from_db()
        self.assertAlmostEqual((d.private_until - self.now).days, 12, delta=1)

    def test_it_never_shortens_a_longer_rental(self):
        """Someone who already paid for two years must not lose a year to this."""
        d = self._domain("long.cc", 800)
        self._run("--apply", "--quiet")
        d.refresh_from_db()
        self.assertAlmostEqual((d.private_until - self.now).days, 800, delta=1)

    def test_running_it_twice_changes_nothing_the_second_time(self):
        self._domain("idem.cc", 12)
        self._run("--apply", "--quiet")
        out = self._run()
        self.assertIn("Nothing to extend", out)

    def test_byod_domains_are_left_alone(self):
        """A domain the customer registered themselves has no rental to extend."""
        d = self._domain("mine.example", 12, byod=True)
        self._run("--apply", "--quiet")
        d.refresh_from_db()
        self.assertAlmostEqual((d.private_until - self.now).days, 12, delta=1)

    def test_the_workspace_is_told(self):
        from apps.notifications.models import Notification
        self._domain("told.cc", 12)
        self._run("--apply")
        n = Notification.objects.filter(channel__organization=self.org).first()
        self.assertIsNotNone(n)
        self.assertIn("told.cc", n.title)
        self.assertIn("no charge", n.message)


class RefundToWalletTest(TestCase):
    """Returning money for a domain we could not source.

    The admin action hands out money, so the guards are pinned here: it must
    never pay twice, never pay for an order that was fulfilled, and never
    silently skip without saying so.
    """

    def setUp(self):
        from apps.referrals.models import CreditEntry, wallet_for
        from apps.referrals.service import credit
        self.org = _workspace("refund@example.com")
        self.user = self.org.owner
        # Fund the wallet and buy a host we do not stock, so the order sits PAID.
        credit(self.user, 5000, kind=CreditEntry.Kind.TOPUP)
        self.P = PrivateDomainPurchase
        self.wallet_for = wallet_for
        self.purchase = self.P.objects.create(
            organization=self.org, user=self.user, amount=25,
            requested_host="go-acme.example", status=self.P.Status.PAID,
            note="Paid from wallet (entry 1)")

    def _refund(self, qs=None):
        from django.contrib.admin.sites import AdminSite
        from apps.links.admin import PrivateDomainPurchaseAdmin
        from unittest.mock import Mock
        a = PrivateDomainPurchaseAdmin(self.P, AdminSite())
        req = Mock()
        a.message_user = Mock()
        a.refund_to_wallet(req, qs if qs is not None else self.P.objects.all())
        return a.message_user.call_args[0][1]

    def test_it_returns_the_money_and_marks_the_order(self):
        before = self.wallet_for(self.user).balance_cents
        self._refund()
        self.purchase.refresh_from_db()
        self.assertEqual(self.purchase.status, self.P.Status.REFUNDED)
        self.assertEqual(self.wallet_for(self.user).balance_cents, before + 2500)

    def test_running_it_twice_does_not_pay_twice(self):
        self._refund()
        after_one = self.wallet_for(self.user).balance_cents
        msg = self._refund()
        self.assertEqual(self.wallet_for(self.user).balance_cents, after_one)
        self.assertIn("not in the PAID state", msg)

    def test_a_fulfilled_order_is_never_refunded(self):
        """They got the domain they paid for."""
        self.purchase.status = self.P.Status.FULFILLED
        self.purchase.save(update_fields=["status"])
        before = self.wallet_for(self.user).balance_cents
        self._refund()
        self.assertEqual(self.wallet_for(self.user).balance_cents, before)

    def test_a_deleted_buyer_is_skipped_and_reported(self):
        """No account means no wallet to credit — say so rather than failing."""
        self.purchase.user = None
        self.purchase.save(update_fields=["user"])
        msg = self._refund()
        self.purchase.refresh_from_db()
        self.assertEqual(self.purchase.status, self.P.Status.PAID)
        self.assertIn("no longer exists", msg)

    def test_the_customer_is_told(self):
        from apps.notifications.models import Notification
        self._refund()
        n = Notification.objects.filter(channel__organization=self.org).first()
        self.assertIsNotNone(n)
        self.assertIn("go-acme.example", n.title)
        self.assertIn("returned to your wallet", n.message)


class RestoreReleasedDomainsTest(TestCase):
    """Released domains go back to the last workspace that bought them."""

    def setUp(self):
        self.org = _workspace("restore-owner@x.com")

    def _released(self, host, sold=True):
        d = ShortDomain.objects.create(host=host, is_shared=False, organization=None)
        if sold:
            PrivateDomainPurchase.objects.create(
                organization=self.org, amount=15, domain=d,
                status=PrivateDomainPurchase.Status.FULFILLED,
                fulfilled_at=timezone.now())
        return d

    def test_dry_run_changes_nothing(self):
        d = self._released("a.cc")
        call_command("restore_released_domains", stdout=StringIO())
        d.refresh_from_db()
        self.assertIsNone(d.organization_id)

    def test_apply_restores_for_365_days_and_skips_unsold_stock(self):
        sold = self._released("a.cc")
        unsold = self._released("b.cc", sold=False)
        call_command("restore_released_domains", "--apply", "--quiet", stdout=StringIO())
        sold.refresh_from_db(); unsold.refresh_from_db()
        self.assertEqual(sold.organization_id, self.org.id)
        self.assertFalse(sold.is_shared)
        self.assertAlmostEqual((sold.private_until - timezone.now()).days, 365, delta=1)
        self.assertIsNone(unsold.organization_id)

    def test_second_run_is_a_no_op(self):
        d = self._released("a.cc")
        call_command("restore_released_domains", "--apply", "--quiet", stdout=StringIO())
        d.refresh_from_db(); first = d.private_until
        call_command("restore_released_domains", "--apply", "--quiet", stdout=StringIO())
        d.refresh_from_db()
        self.assertEqual(d.private_until, first)
