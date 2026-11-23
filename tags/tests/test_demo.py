from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from tags.models import DemoScan, TagScan
from tags.reader import ReaderError

from .helpers import make_login, photo_bytes


def photo():
    return SimpleUploadedFile("tag.jpg", photo_bytes(), "image/jpeg")


@override_settings(TAG_READER_BACKEND="fake", DEMO_SCANS_PER_BROWSER=3, DEMO_SCANS_PER_NETWORK_PER_DAY=12,
                   DEMO_SCANS_PER_DAY=150, TRIAL_DAYS=30)
class FrontPageTests(TestCase):
    def test_visitors_get_the_front_page_and_signed_in_people_their_tags(self):
        page = self.client.get("/")
        self.assertContains(page, "Scan shellfish tags with AI")
        self.assertContains(page, reverse("try"))
        self.assertContains(page, reverse("watch:index"))
        user, _ = make_login()
        self.client.force_login(user)
        self.assertRedirects(self.client.get("/"), reverse("tags:dashboard"))

    def test_a_free_scan_reads_the_photo_and_keeps_nothing_but_a_count(self):
        response = self.client.post(reverse("try"), {"photo": photo()})
        self.assertContains(response, "SAMPLE Oysters")
        self.assertContains(response, "hard to read")          # the fake reading doubts the harvest area
        self.assertContains(response, "data:image/jpeg;base64,")
        self.assertContains(response, "2 free scans, no account needed")
        self.assertEqual(TagScan.objects.count(), 0)
        self.assertEqual(DemoScan.objects.get().read_ok, True)

    def test_an_old_tag_is_not_judged_against_today(self):
        with mock.patch.dict("tags.reader.FAKE_READING", {"harvest_date": "2020-06-21"}):
            response = self.client.post(reverse("try"), {"photo": photo()})
        self.assertContains(response, "06/21/2020")
        self.assertNotContains(response, "60 days")
        self.assertNotContains(response, "after the day it was received")

    def test_three_free_scans_per_browser_then_an_account(self):
        for _ in range(3):
            self.client.post(reverse("try"), {"photo": photo()})
        with mock.patch("tags.demo.reader.read") as read:
            response = self.client.post(reverse("try"), {"photo": photo()})
        read.assert_not_called()
        self.assertContains(response, "You have used the free scans")
        self.assertContains(response, reverse("signup"))
        self.assertContains(self.client.get("/"), "You have used the free scans")

    @override_settings(DEMO_SCANS_PER_NETWORK_PER_DAY=2)
    def test_a_network_is_capped_even_with_fresh_browsers(self):
        for _ in range(2):
            self.client.cookies.clear()
            self.client.post(reverse("try"), {"photo": photo()}, REMOTE_ADDR="203.0.113.9")
        self.client.cookies.clear()
        with mock.patch("tags.demo.reader.read") as read:
            response = self.client.post(reverse("try"), {"photo": photo()}, REMOTE_ADDR="203.0.113.9")
        read.assert_not_called()
        self.assertContains(response, "used up for today")
        self.assertNotIn("203.0.113.9", DemoScan.objects.first().network)

    @override_settings(DEMO_SCANS_PER_DAY=1)
    def test_a_daily_ceiling_for_everyone(self):
        self.client.post(reverse("try"), {"photo": photo()})
        self.client.cookies.clear()
        response = self.client.post(reverse("try"), {"photo": photo()}, REMOTE_ADDR="198.51.100.4")
        self.assertContains(response, "The free scans are used up for today")
        self.assertEqual(DemoScan.objects.count(), 1)

    def test_staff_can_demo_without_limit(self):
        user, _ = make_login()
        user.is_staff = True
        user.save()
        self.client.force_login(user)
        for _ in range(5):
            response = self.client.post(reverse("try"), {"photo": photo()})
        self.assertContains(response, "SAMPLE Oysters")
        self.assertEqual(DemoScan.objects.count(), 0)        # not counted against the network

    def test_a_file_that_is_not_a_photo_costs_no_scan(self):
        bad = SimpleUploadedFile("tag.jpg", b"not a picture", "image/jpeg")
        response = self.client.post(reverse("try"), {"photo": bad})
        self.assertContains(response, "could not be opened as a photo")
        self.assertEqual(DemoScan.objects.count(), 0)
        self.assertContains(response, "3 free scans, no account needed")

    def test_a_failed_read_is_explained(self):
        with mock.patch("tags.demo.reader.read", side_effect=ReaderError("The reader is busy. Try again.")):
            response = self.client.post(reverse("try"), {"photo": photo()})
        self.assertContains(response, "The reader is busy")
        self.assertFalse(DemoScan.objects.get().read_ok)

    def test_several_photos_are_read_at_once_and_can_be_exported(self):
        response = self.client.post(reverse("try"), {"photo": [photo(), photo()]})
        self.assertContains(response, "Tag 2 of 2")
        self.assertContains(response, "SAMPLE Oysters", count=2)
        self.assertContains(response, "Export to Excel")
        self.assertEqual(DemoScan.objects.filter(read_ok=True).count(), 2)
