from datetime import timedelta

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from quiz_project.testing import BaseTestCase, make_user
from . import delivery
from .models import AchievementAward, Notification
from .services import _award_thresholds


class AwardDeliveryTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_user("recipient")
        self.other = make_user("other")
        self.client.force_login(self.owner)
        self.menu = reverse("quizzes:menu")
        self.claim_url = reverse("quiz_statistics:award_claim")
        self.list_url = reverse("quiz_statistics:notifications")
        self.award(1)
        self.notice = Notification.objects.get()
        self.read_url = reverse("quiz_statistics:notification_read", args=[self.notice.pk])

    def award(self, level):
        _award_thresholds(
            kind=AchievementAward.Kind.PLAYER_COMPLETED_SERIES,
            thresholds=(level,), count=level, recipient_id=self.owner.pk, event_time=timezone.now(),
        )

    def queue(self):
        return self.client.get(self.menu).context["award_queue"]

    def claim(self, queue):
        return self.client.post(self.claim_url, {"queue": queue}).json()

    def confirm(self, queue, item, all_items=False):
        return self.client.post(item["confirm_url"], {
            "queue": queue, "claim": item["claim"], "all": int(all_items),
        }).json()

    def test_hidden_then_delivered_once_then_read(self):
        queue = self.queue()
        self.notice.refresh_from_db()
        self.assertIsNone(self.notice.claim_id)
        self.assertEqual(self.client.post(self.read_url).status_code, 404)
        item = self.claim(queue)
        page = self.client.get(self.list_url)
        self.assertEqual(page.context["unread_notifications_count"], 0)
        self.assertFalse(page.context["notifications"])
        self.assertEqual(self.confirm(queue, item), {"status": "delivered", "unread": 1, "added": 1})
        self.assertEqual(self.confirm(queue, item)["added"], 0)
        self.assertEqual(self.claim(queue)["status"], "done")
        self.assertIsNone(self.queue())
        self.assertNotContains(self.client.get(self.menu), "award-delivery.js")
        self.assertEqual(self.client.get(self.list_url).context["notifications"][0], self.notice)
        self.assertRedirects(self.client.post(self.read_url), self.list_url)
        self.assertEqual(self.client.get(self.list_url).context["unread_notifications_count"], 0)

    def test_two_tabs_and_expired_attempt(self):
        queue = self.queue()
        first = self.claim(queue)
        self.assertEqual(self.claim(self.queue())["status"], "busy")
        Notification.objects.update(claim_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.confirm(queue, first)["status"], "expired")
        second = self.claim(self.queue())
        self.assertNotEqual(first["claim"], second["claim"])
        self.assertEqual(self.confirm(queue, first, True)["added"], 0)
        self.assertEqual(self.confirm(queue, second)["added"], 1)

    def test_skip_only_snapshot(self):
        self.award(5)
        self.award(10)
        queue = self.queue()
        self.award(25)
        first = self.claim(queue)
        self.assertEqual((first["position"], first["total"], first["level"]), (1, 3, 1))
        self.assertEqual(self.confirm(queue, first)["added"], 1)
        second = self.claim(queue)
        self.assertEqual(second["level"], 5)
        self.assertEqual(self.confirm(queue, second, True)["added"], 2)
        self.assertEqual(self.claim(queue)["status"], "done")
        self.assertEqual(self.claim(self.queue())["level"], 25)

    def test_owner_signature_csrf_and_post(self):
        queue = self.queue()
        self.assertEqual(self.client.get(self.claim_url).status_code, 405)
        self.assertEqual(self.client.post(self.claim_url, {"queue": queue + "x"}).status_code, 404)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        self.assertEqual(strict.post(self.claim_url, {"queue": queue}).status_code, 403)
        item = self.claim(queue)
        data = {"queue": queue, "claim": item["claim"]}
        self.assertEqual(strict.post(item["confirm_url"], data).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.claim_url, data).status_code, 404)
        self.assertEqual(self.client.post(item["confirm_url"], data).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.post(self.claim_url, data).status_code, 302)
        self.assertNotContains(self.client.get(self.menu), "award-delivery.js")
        self.notice.refresh_from_db()
        self.assertIsNone(self.notice.delivered_at)
        self.assertIsNone(delivery.pending_queue(self.other))
