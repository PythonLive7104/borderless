import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from apps.integrations import dispatch, netsafe
from apps.integrations.models import Webhook
from apps.organizations.models import create_workspace

PUBLIC = [(2, 1, 6, "", ("93.184.216.34", 443))]


class DestinationUrlTest(SimpleTestCase):
    def test_ordinary_urls_pass(self):
        for u in ("https://example.com/landing?a=1", "http://shop.example.co.uk:8080/x",
                  "https://[2606:4700:4700::1111]/"):
            self.assertIsNone(netsafe.check_destination_url(u), u)

    def test_dangerous_destinations_are_refused(self):
        for u in ("javascript:alert(1)", "data:text/html,<script>1</script>", "file:///etc/passwd",
                  "ftp://example.com/x", "//evil.example", "https://user:pw@example.com/",
                  "https://bank.com@evil.example/", "http://localhost/", "http://127.0.0.1/",
                  "http://192.168.1.1/admin", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data/",
                  "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://2130706433/", "http://0x7f.1/",
                  "http://127.1/", "http://intranet/", "http://printer.local/", "http://db.internal/",
                  "https://example.com/\r\nSet-Cookie: x=1", "", "   ", "https://" + "a" * 2100 + ".com"):
            self.assertIsNotNone(netsafe.check_destination_url(u), u)

    def test_is_public_ip(self):
        for ip in ("93.184.216.34", "2606:4700:4700::1111"):
            self.assertTrue(netsafe.is_public_ip(ip), ip)
        for ip in ("127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.0.1", "169.254.169.254", "100.64.0.1",
                   "0.0.0.0", "224.0.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "not-an-ip"):
            self.assertFalse(netsafe.is_public_ip(ip), ip)


class FetchUrlTest(SimpleTestCase):
    def test_only_public_resolution_passes(self):
        with mock.patch("socket.getaddrinfo", return_value=PUBLIC):
            self.assertIsNone(netsafe.check_fetch_url("https://hooks.example.com/in"))
        for bad in ([(2, 1, 6, "", ("127.0.0.1", 443))],
                    [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("10.0.0.1", 443))]):   # any private address fails it
            with mock.patch("socket.getaddrinfo", return_value=bad):
                self.assertIsNotNone(netsafe.check_fetch_url("https://sneaky.example.com/"))

    def test_internal_ports_are_refused(self):
        with mock.patch("socket.getaddrinfo", return_value=PUBLIC):
            for u in ("https://example.com:6379/", "http://example.com:5432/", "https://example.com:22/"):
                self.assertIsNotNone(netsafe.check_fetch_url(u), u)

    def test_unresolvable_host_is_refused(self):
        with mock.patch("socket.getaddrinfo", side_effect=OSError("nope")):
            self.assertIn("resolve", netsafe.check_fetch_url("https://nxdomain.example/"))


class _Recorder(BaseHTTPRequestHandler):
    hits = []

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        _Recorder.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


class GuardedConnectTest(SimpleTestCase):
    """The guard that stops DNS rebinding: even if validation was fooled, the
    connection itself is refused when the peer is not a public address."""

    def setUp(self):
        _Recorder.hits.clear()
        self.srv = HTTPServer(("127.0.0.1", 0), _Recorder)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/hook"

    def tearDown(self):
        self.srv.shutdown()

    def test_loopback_server_is_never_reached(self):
        req = urllib.request.Request(self.url, data=b"{}", method="POST")
        with self.assertRaises(OSError):
            netsafe.open_guarded(req, timeout=3)
        self.assertEqual(_Recorder.hits, [])           # no request ever arrived

    def test_control_the_guard_is_what_blocked_it(self):
        """Same request through a plain opener does reach the server, so the
        test above is really proving the guard and not a dead server."""
        req = urllib.request.Request(self.url, data=b"{}", method="POST")
        with urllib.request.urlopen(req, timeout=3) as r:
            self.assertEqual(r.status, 200)
        self.assertEqual(_Recorder.hits, ["/hook"])


class WebhookTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="w@s.example", email="w@s.example", password="x12345678")
        self.org = create_workspace(self.user, "Hook Co")
        self.c = APIClient()
        self.c.force_authenticate(self.user)

    def create(self, url):
        return self.c.post("/api/integrations/webhooks/",
                           {"organization": self.org.id, "url": url, "events": ["conversion.created"]}, format="json")

    def test_cannot_create_a_webhook_pointing_inside_our_network(self):
        for u in ("http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://localhost:8000/admin/",
                  "http://redis:6379/", "http://10.0.0.4/", "https://example.com:6379/"):
            with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.4", 80))]):
                self.assertEqual(self.create(u).status_code, 400, u)

    def test_a_public_webhook_can_be_created(self):
        with mock.patch("socket.getaddrinfo", return_value=PUBLIC):
            self.assertEqual(self.create("https://hooks.example.com/in").status_code, 201)

    def test_delivery_rechecks_the_address_and_sends_nothing_if_it_went_internal(self):
        hook = Webhook.objects.create(organization=self.org, url="https://rebind.example.com/in",
                                      events=["conversion.created"])
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]), \
             mock.patch("apps.integrations.netsafe.open_guarded") as send:
            dispatch.dispatch(self.org.id, "conversion.created", {"x": 1})
        send.assert_not_called()
        d = hook.deliveries.get()
        self.assertEqual((d.success, d.status_code, d.attempts), (False, None, 0))

    def test_delivery_records_a_remote_error_code(self):
        hook = Webhook.objects.create(organization=self.org, url="https://hooks.example.com/in",
                                      events=["conversion.created"])
        err = urllib.error.HTTPError("https://hooks.example.com/in", 503, "x", {}, None)
        with mock.patch("socket.getaddrinfo", return_value=PUBLIC), \
             mock.patch("apps.integrations.netsafe.open_guarded", side_effect=err):
            dispatch.dispatch(self.org.id, "conversion.created", {})
        self.assertEqual(hook.deliveries.get().status_code, 503)


class RedirectDestinationApiTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="r@s.example", email="r@s.example", password="x12345678")
        self.org = create_workspace(self.user, "Redir Co")
        self.c = APIClient()
        self.c.force_authenticate(self.user)

    def test_short_link_destination_and_decoy_are_checked(self):
        bad = self.c.post("/api/links/", {"organization": self.org.id, "destination_url": "http://192.168.0.1/"}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("destination_url", bad.json())
        bad2 = self.c.post("/api/links/", {"organization": self.org.id, "destination_url": "https://example.com/",
                                           "decoy_url": "http://localhost/"}, format="json")
        self.assertEqual(bad2.status_code, 400)
        self.assertIn("decoy_url", bad2.json())

    def test_rule_redirect_url_is_checked(self):
        r = self.c.post("/api/rules/", {"organization": self.org.id, "name": "r", "action": "redirect",
                                        "redirect_url": "http://169.254.169.254/", "priority": 1,
                                        "conditions": [{"field": "country", "operator": "eq", "value": "XX"}]},
                        format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("redirect_url", r.json())
