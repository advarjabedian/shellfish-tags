"""The protections added before the code was made public: each one is something a stranger reading
the source could otherwise use to crash the server, run up the reading bill or bother people."""

import io
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts import plans
from tags import reader
from tags.models import DemoScan, TagScan
from tags.reader.images import NotAnImage, prepare
from watch.models import Subscriber

from .helpers import make_login, photo_bytes


def huge_png():
    """A small file that declares a 60-megapixel picture."""
    out = io.BytesIO()
    Image.new("1", (10_000, 6_000)).save(out, format="PNG")
    return out.getvalue()


class ImageTests(TestCase):
    def test_a_picture_too_large_to_decode_safely_is_refused_before_decoding(self):
        data = huge_png()
        self.assertLess(len(data), 1_000_000)
        with self.assertRaises(NotAnImage):
            prepare(data)

    def test_formats_a_phone_does_not_produce_are_refused(self):
        with self.assertRaises(NotAnImage):
            prepare(photo_bytes(fmt="TIFF"))

    def test_a_large_phone_photo_is_still_read_at_full_reader_size(self):
        jpeg, width, height = prepare(photo_bytes(size=(4032, 3024)))
        self.assertEqual((width, height), (2048, 1536))


@override_settings(TAG_READER_BACKEND="fake", DEMO_SCANS_PER_BROWSER=30, DEMO_SCANS_PER_NETWORK_PER_DAY=2,
                   DEMO_SCANS_PER_DAY=150)
class FreeScanTests(TestCase):
    def post(self, n=1, forwarded="203.0.113.9"):
        photos = [SimpleUploadedFile(f"t{i}.jpg", photo_bytes(color=(i, 0, 0)), "image/jpeg") for i in range(n)]
        return self.client.post(reverse("try"), {"photo": photos}, HTTP_X_FORWARDED_FOR=forwarded)

    def test_a_made_up_forwarded_address_does_not_reset_the_network_cap(self):
        for fake in ("1.1.1.1", "2.2.2.2", "3.3.3.3"):
            self.client.cookies.clear()
            self.post(forwarded=f"{fake}, 203.0.113.9")       # Render appends the real address last
        self.assertEqual(DemoScan.objects.count(), 2)

    def test_a_visitor_gets_three_photos_per_pick(self):
        with override_settings(DEMO_SCANS_PER_NETWORK_PER_DAY=50):
            response = self.post(n=5)
        self.assertContains(response, "Only the first 3 photos were read")
        self.assertEqual(DemoScan.objects.count(), 3)

    def test_a_pick_that_would_pass_the_cap_reads_only_what_is_left(self):
        response = self.post(n=3)
        self.assertEqual(DemoScan.objects.count(), 2)
        self.assertContains(response, "The free scans are used up for today")


@override_settings(TAG_READER_BACKEND="fake", RUN_JOBS_INLINE=True)
class ReadAgainTests(TestCase):
    def setUp(self):
        self.user, self.company = make_login()
        self.client.force_login(self.user)
        self.scan = TagScan(company=self.company, uploaded_by=self.user, photo_sha256="x")
        self.scan.photo.save("tag.jpg", ContentFile(photo_bytes()), save=True)

    def test_read_again_is_limited_per_tag_for_customers(self):
        url = reverse("tags:scan", args=[self.scan.pk])
        with mock.patch("tags.jobs.reader.read", wraps=reader.read) as read:
            for _ in range(5):
                self.client.post(url, {"action": "reread"})
        self.assertEqual(read.call_count, 3)


class TrialTests(TestCase):
    @override_settings(TRIAL_TAG_LIMIT=100)
    def test_a_trial_reads_no_more_than_the_trial_limit(self):
        _, company = make_login(plan="dealer")
        company.stripe_subscription_id, company.subscription_status = "sub_1", "trialing"
        company.save()
        self.assertEqual(plans.remaining(company), 100)
        company.subscription_status = "active"
        self.assertEqual(plans.remaining(company), 3000)


class SignInThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user, _ = make_login()

    def test_repeated_wrong_passwords_lock_the_account_for_a_while(self):
        for _ in range(10):
            self.client.post(reverse("login"), {"username": self.user.username, "password": "wrong"})
        response = self.client.post(reverse("login"), {"username": self.user.username, "password": "correct horse 9"})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(response.status_code, 200)
        cache.clear()
        self.client.post(reverse("login"), {"username": self.user.username, "password": "correct horse 9"})
        self.assertIn("_auth_user_id", self.client.session)


@override_settings(MAIL_POSTAL_ADDRESS="1 Pier Rd")
class AlertSignupTests(TestCase):
    def setUp(self):
        cache.clear()

    def signup(self, email="cook@example.com", states=("FL",)):
        return self.client.post(reverse("watch:index"), {"email": email, "states": list(states)})

    def test_nobody_can_restart_alerts_someone_stopped_without_their_click(self):
        sub = Subscriber.objects.create(email="cook@example.com", states="WA", confirmed_at=timezone.now(),
                                        unsubscribed_at=timezone.now())
        self.signup(states=("FL",))
        sub.refresh_from_db()
        self.assertIsNotNone(sub.unsubscribed_at)
        self.assertEqual(sub.states, "WA")
        self.client.get(reverse("watch:confirm", args=[sub.token]))
        sub.refresh_from_db()
        self.assertEqual((sub.states, sub.unsubscribed_at), ("FL", None))

    def test_one_confirmation_email_a_day_per_address_and_a_few_signups_per_network(self):
        for _ in range(3):
            self.signup()
        self.assertEqual(len(mail.outbox), 1)
        cache.clear()                                    # a fresh hour
        for i in range(10):
            self.signup(email=f"x{i}@example.com")
        self.assertEqual(len(mail.outbox), 1 + 5)        # 5 sign-ups an hour from one address
