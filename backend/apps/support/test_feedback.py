from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from apps.organizations.models import create_workspace

from .models import Feedback

URL = "/api/v1/feedback/"


def user(email):
    return get_user_model().objects.create_user(username=email, email=email, password="x12345678")


class FeedbackTest(TestCase):
    def setUp(self):
        self.u = user("fb@x.example")
        self.org = create_workspace(self.u, "Mine")
        self.c = APIClient(); self.c.force_authenticate(self.u)

    def send(self, **kw):
        return self.c.post(URL, {"category": "accuracy", "message": "Flagged a real customer.", **kw}, format="json")

    def test_requires_login(self):
        self.assertEqual(APIClient().post(URL, {"message": "hi"}, format="json").status_code, 401)

    def test_saves_feedback_with_category_rating_and_page(self):
        r = self.send(rating=4, page="/dashboard/click-log?token=secret#x", organization=self.org.id)
        self.assertEqual(r.status_code, 201)
        f = Feedback.objects.get()
        self.assertEqual((f.category, f.rating, f.user_id, f.organization_id), ("accuracy", 4, self.u.id, self.org.id))
        self.assertEqual(f.page, "/dashboard/click-log")         # query string and fragment dropped

    def test_rating_alone_or_message_alone_is_enough_but_not_neither(self):
        self.assertEqual(self.c.post(URL, {"category": "other", "rating": 5}, format="json").status_code, 201)
        self.assertEqual(self.c.post(URL, {"category": "other", "message": "idea"}, format="json").status_code, 201)
        self.assertEqual(self.c.post(URL, {"category": "other"}, format="json").status_code, 400)

    def test_bad_category_and_bad_rating_are_refused(self):
        self.assertEqual(self.send(category="nope").status_code, 400)
        self.assertEqual(self.send(rating=9).status_code, 400)
        self.assertEqual(self.send(rating=0).status_code, 400)

    def test_a_workspace_the_user_does_not_belong_to_is_not_attached(self):
        other = create_workspace(user("o@x.example"), "Theirs")
        self.send(organization=other.id)
        self.assertIsNone(Feedback.objects.get().organization_id)

    def test_long_messages_are_truncated(self):
        self.send(message="x" * 5000)
        self.assertEqual(len(Feedback.objects.get().message), 2000)

    def test_a_daily_limit_stops_floods(self):
        for _ in range(10):
            self.assertEqual(self.send().status_code, 201)
        self.assertEqual(self.send().status_code, 429)
        self.assertEqual(Feedback.objects.count(), 10)

    def test_a_non_path_page_value_is_discarded(self):
        self.send(page="https://evil.example/x")
        self.assertEqual(Feedback.objects.get().page, "")
