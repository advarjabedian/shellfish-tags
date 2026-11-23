import csv
import io
import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Company
from tags import reader
from tags.models import Movement, TagScan

from .helpers import make_login, photo_bytes

MEDIA = tempfile.mkdtemp(prefix="shellfish-tags-test-")


def tearDownModule():
    shutil.rmtree(MEDIA, ignore_errors=True)


def upload_file(color=(200, 180, 120), name="tag.jpg"):
    return SimpleUploadedFile(name, photo_bytes(color), content_type="image/jpeg")


@override_settings(MEDIA_ROOT=MEDIA, TAG_READER_BACKEND="fake", RUN_JOBS_INLINE=True)
class AppTestCase(TestCase):
    def setUp(self):
        self.user, self.company = make_login()
        self.client.force_login(self.user)

    def upload(self, **extra):
        data = {"photos": [upload_file()], "received_on": "2026-11-20", **extra}
        return self.client.post(reverse("tags:upload"), data)

    def confirm_data(self, scan, **changes):
        data = {k: v for k, v in scan.field_values().items()}
        data.update(tag_type=scan.tag_type, received_on=scan.received_on.isoformat(),
                    supplier=scan.supplier, invoice_ref=scan.invoice_ref, emptied_on="", notes="",
                    action="confirm")
        data.update(changes)
        return data


class AccessTests(AppTestCase):
    def test_every_app_page_needs_a_login(self):
        self.upload()
        scan = TagScan.objects.get()
        self.client.logout()
        for name, args in [("tags:dashboard", []), ("tags:upload", []), ("tags:log", []),
                           ("tags:scan", [scan.pk]), ("tags:scan_photo", [scan.pk]),
                           ("tags:scan_status", [scan.pk])]:
            with self.subTest(page=name):
                response = self.client.get(reverse(name, args=args))
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login/", response["Location"])

    def test_one_company_cannot_see_or_change_another_companys_tags(self):
        self.upload()
        scan = TagScan.objects.get()
        other_user, _ = make_login("rival@example.com", "Rival Seafood")
        self.client.force_login(other_user)

        for name in ("tags:scan", "tags:scan_photo", "tags:scan_status"):
            self.assertEqual(self.client.get(reverse(name, args=[scan.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("tags:scan", args=[scan.pk]), {"action": "delete"}).status_code, 404)
        self.assertEqual(self.client.post(reverse("tags:mark_emptied", args=[scan.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("tags:movement_add", args=[scan.pk]), {}).status_code, 404)
        self.assertNotContains(self.client.get(reverse("tags:log")), "SAMPLE Oysters")
        self.assertNotIn(b"SAMPLE", self.client.get(reverse("tags:log") + "?format=csv").content)
        self.assertTrue(TagScan.objects.filter(pk=scan.pk).exists())

    def test_a_login_without_a_business_sets_one_up_then_carries_on(self):
        self.user.profile.delete()
        self.user.is_staff = True          # an admin login; others would be asked for a card next
        self.user.save()
        response = self.client.get(reverse("tags:upload"))
        setup = reverse("business_setup") + "?next=%2Fapp%2Fupload%2F"
        self.assertRedirects(response, setup)
        response = self.client.post(setup, {"company_name": "Admin Test Co", "kind": "dealer", "state": "CA"})
        self.assertRedirects(response, reverse("tags:upload"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.profile.company.name, "Admin Test Co")
        self.assertRedirects(self.client.get(reverse("business_setup")), reverse("tags:dashboard"))


class UploadTests(AppTestCase):
    def test_uploading_a_photo_reads_it_and_opens_the_review_screen(self):
        response = self.upload(supplier="Sample Shellfish Co.", invoice_ref="INV-9")
        scan = TagScan.objects.get()
        self.assertRedirects(response, reverse("tags:scan", args=[scan.pk]))
        self.assertEqual(scan.status, TagScan.READ)
        self.assertEqual(scan.company, self.company)
        self.assertEqual(scan.uploaded_by, self.user)
        self.assertEqual(scan.dealer_cert, "WA-0000-SS")
        self.assertEqual(scan.harvest_date, date(2026, 11, 18))
        self.assertEqual(scan.received_on, date(2026, 11, 20))
        self.assertEqual((scan.supplier, scan.invoice_ref), ("Sample Shellfish Co.", "INV-9"))
        self.assertEqual(scan.ai_fields["dealer_cert"], "WA-0000-SS")
        self.assertEqual(scan.uncertain_fields, ["harvest_area"])

        page = self.client.get(reverse("tags:scan", args=[scan.pk]))
        self.assertContains(page, "hard to read, check")
        self.assertEqual(self.client.get(reverse("tags:scan_photo", args=[scan.pk])).status_code, 200)

    def test_the_same_photo_is_not_recorded_twice(self):
        self.upload()
        response = self.upload()
        self.assertEqual(TagScan.objects.count(), 1)
        self.assertContains(response, "already uploaded")

    def test_staff_can_read_the_same_photo_again(self):
        self.user.is_staff = True
        self.user.save()
        self.upload()
        self.upload()
        self.assertEqual(TagScan.objects.count(), 2)

    def test_several_photos_make_several_tags(self):
        photos = [upload_file((10, 10, 10), "a.jpg"), upload_file((90, 90, 90), "b.jpg")]
        response = self.client.post(reverse("tags:upload"), {"photos": photos, "received_on": "2026-11-20"})
        batch = TagScan.objects.first().batch
        self.assertRedirects(response, reverse("tags:batch", args=[batch]))
        self.assertEqual(TagScan.objects.filter(status=TagScan.READ, batch=batch).count(), 2)

    def test_a_file_that_is_not_a_photo_is_refused_with_a_reason(self):
        bad = SimpleUploadedFile("notes.pdf", b"%PDF-1.4", content_type="application/pdf")
        response = self.client.post(reverse("tags:upload"), {"photos": [bad], "received_on": "2026-11-20"})
        self.assertEqual(TagScan.objects.count(), 0)
        self.assertContains(response, "could not be opened as a photo")

    def test_a_failed_read_is_kept_and_can_be_typed_in_or_read_again(self):
        with mock.patch("tags.jobs.reader.read", side_effect=reader.ReaderError("The tag reader is busy.")):
            self.upload()
        scan = TagScan.objects.get()
        self.assertEqual(scan.status, TagScan.FAILED)
        self.assertContains(self.client.get(reverse("tags:scan", args=[scan.pk])), "The tag reader is busy.")

        self.client.post(reverse("tags:scan", args=[scan.pk]), {"action": "reread"})
        scan.refresh_from_db()
        self.assertEqual(scan.status, TagScan.READ)
        self.assertEqual(scan.error, "")

    def test_an_unexpected_crash_while_reading_is_recorded_not_lost(self):
        with mock.patch("tags.jobs.reader.read", side_effect=RuntimeError("boom")), \
                self.assertLogs("tags.jobs", level="ERROR"):
            self.upload()
        scan = TagScan.objects.get()
        self.assertEqual(scan.status, TagScan.FAILED)
        self.assertNotIn("boom", scan.error)


class ReviewTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.upload()
        self.scan = TagScan.objects.get()
        self.url = reverse("tags:scan", args=[self.scan.pk])

    def test_confirming_saves_corrections_and_keeps_what_the_reader_said(self):
        response = self.client.post(self.url, self.confirm_data(self.scan, harvest_area="Sample Bay, Area 7"))
        self.assertRedirects(response, reverse("tags:batch", args=[self.scan.batch]))
        self.scan.refresh_from_db()
        self.assertEqual(self.scan.status, TagScan.CONFIRMED)
        self.assertEqual(self.scan.harvest_area, "Sample Bay, Area 7")
        self.assertEqual(self.scan.ai_fields["harvest_area"], "Sample Bay, Area 1")
        self.assertEqual(self.scan.confirmed_by, self.user)
        self.assertIsNotNone(self.scan.confirmed_at)

    def test_confirming_with_a_required_field_blank_warns_but_records_it(self):
        response = self.client.post(self.url, self.confirm_data(self.scan, dealer_cert=""), follow=True)
        self.scan.refresh_from_db()
        self.assertEqual(self.scan.status, TagScan.CONFIRMED)
        self.assertEqual(self.scan.missing_fields, ["Dealer certificate number"])
        self.assertContains(response, "the tag is missing: Dealer certificate number")

    def test_a_harvest_date_after_receiving_is_rejected(self):
        response = self.client.post(self.url, self.confirm_data(self.scan, harvest_date="2026-11-25"))
        self.assertContains(response, "after the day it was received")
        self.scan.refresh_from_db()
        self.assertEqual(self.scan.status, TagScan.READ)

    def test_save_for_later_does_not_confirm(self):
        self.client.post(self.url, self.confirm_data(self.scan, action="save", notes="check with Dana"))
        self.scan.refresh_from_db()
        self.assertEqual((self.scan.status, self.scan.notes), (TagScan.READ, "check with Dana"))

    def test_delete_removes_the_record_and_the_photo(self):
        path = self.scan.photo.path
        self.client.post(self.url, {"action": "delete"})
        self.assertFalse(TagScan.objects.exists())
        with self.assertRaises(FileNotFoundError):
            open(path, "rb")

    def test_the_ninety_day_clock_starts_when_the_container_is_emptied(self):
        self.assertIsNone(self.scan.retain_until)
        self.client.post(self.url, self.confirm_data(self.scan, emptied_on="2026-11-22"))
        self.scan.refresh_from_db()
        self.assertEqual(self.scan.retain_until, date(2027, 2, 20))
        with mock.patch("tags.models.timezone.localdate", return_value=date(2027, 2, 20)):
            self.assertFalse(self.scan.can_discard_tag)
        with mock.patch("tags.models.timezone.localdate", return_value=date(2027, 2, 21)):
            self.assertTrue(self.scan.can_discard_tag)

    def test_where_it_went_can_be_added_and_removed(self):
        add = reverse("tags:movement_add", args=[self.scan.pk])
        self.client.post(add, {"kind": "sold", "moved_on": "2026-11-21", "customer": "Blue Door Oyster Bar",
                               "quantity": "50 count", "reference": "SO-77"})
        movement = Movement.objects.get()
        self.assertEqual((movement.scan, movement.customer), (self.scan, "Blue Door Oyster Bar"))
        self.assertContains(self.client.get(self.url), "Blue Door Oyster Bar")
        self.client.post(reverse("tags:movement_delete", args=[self.scan.pk, movement.pk]))
        self.assertFalse(Movement.objects.exists())


class LogTests(AppTestCase):
    def setUp(self):
        super().setUp()
        base = dict(company=self.company, photo="x.jpg", status=TagScan.CONFIRMED, tag_type="dealer")
        self.oysters = TagScan.objects.create(
            **base, photo_sha256="a", species="Oysters", harvest_area="Hammersley Inlet",
            harvest_state="WA", harvest_date=date(2026, 11, 10), received_on=date(2026, 11, 12),
            dealer_cert="WA-1234-SS", dealer_name="=cmd|' /C calc'!A0")
        self.clams = TagScan.objects.create(
            **base, photo_sha256="b", species="Hard clams", harvest_area="Cedar Key",
            harvest_state="FL", harvest_date=date(2026, 11, 15), received_on=date(2026, 11, 17),
            dealer_cert="FL-22-SS", emptied_on=date(2026, 11, 19))
        Movement.objects.create(scan=self.clams, kind="sold", moved_on=date(2026, 11, 18),
                                customer="Blue Door", quantity="2 bags")

    def rows(self, query=""):
        response = self.client.get(reverse("tags:log") + "?format=csv" + query)
        text = response.content.decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))

    def test_search_and_date_filters_narrow_the_log(self):
        log = reverse("tags:log")
        self.assertContains(self.client.get(log), "2 tags")
        self.assertContains(self.client.get(log + "?q=hammersley"), "1 tag.")
        self.assertContains(self.client.get(log + "?q=FL-22"), "Cedar Key")
        self.assertNotContains(self.client.get(log + "?harvest_from=2026-11-12"), "Hammersley")
        self.assertNotContains(self.client.get(log + "?harvest_to=2026-11-12"), "Cedar Key")
        self.assertNotContains(self.client.get(log + "?held=1"), "Cedar Key")
        self.assertContains(self.client.get(log + "?q=nothing-matches"), "No tags match")

    def test_the_spreadsheet_has_every_field_and_follows_the_filters(self):
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        clams = next(r for r in rows if r["Shellfish"] == "Hard clams")
        self.assertEqual(clams["Harvest date"], "2026-11-15")
        self.assertEqual(clams["Dealer certificate number"], "FL-22-SS")
        self.assertEqual(clams["Keep tag until"], "2027-02-17")
        self.assertIn("Blue Door", clams["Where it went"])
        self.assertEqual([r["Shellfish"] for r in self.rows("&q=cedar")], ["Hard clams"])

    def test_spreadsheet_cells_cannot_start_a_formula(self):
        oysters = next(r for r in self.rows() if r["Shellfish"] == "Oysters")
        self.assertTrue(oysters["Dealer name"].startswith("'="))

    def test_emptied_today_starts_the_clock_and_ignores_an_outside_return_address(self):
        url = reverse("tags:mark_emptied", args=[self.oysters.pk])
        response = self.client.post(url, {"next": "https://evil.example/steal"})
        self.assertRedirects(response, reverse("tags:log"))
        self.oysters.refresh_from_db()
        self.assertEqual(self.oysters.emptied_on, timezone.localdate())
        self.assertEqual(self.oysters.retain_until, timezone.localdate() + timedelta(days=90))

    def test_dashboard_counts(self):
        TagScan.objects.create(company=self.company, photo="y.jpg", photo_sha256="c", status=TagScan.READ)
        TagScan.objects.filter(pk=self.clams.pk).update(emptied_on=timezone.localdate() - timedelta(days=91))
        response = self.client.get(reverse("tags:dashboard"))
        self.assertEqual(response.context["to_check_count"], 1)
        self.assertEqual(response.context["held_count"], 1)
        self.assertEqual(response.context["discardable_count"], 1)
        self.assertEqual(response.context["total_count"], 3)


class SignupTests(TestCase):
    def test_signing_up_needs_only_an_email_and_a_password(self):
        form = self.client.get(reverse("signup")).context["form"]
        self.assertEqual(list(form.fields), ["email", "password"])
        response = self.client.post(reverse("signup"), {
            "email": "Owner@Dockside.example", "password": "a long enough pass 42",
        })
        self.assertRedirects(response, reverse("billing"))          # a card next, with the free trial
        Company.objects.filter(profiles__user__email="owner@dockside.example").update(plan="dealer")
        page = self.client.get(reverse("tags:dashboard"))
        self.assertContains(page, "owner@dockside.example")      # named after the email until renamed
        self.assertContains(page, "Start with one tag")
        self.client.post(reverse("company_settings"), {"name": "Dockside Shellfish", "auto_confirm": "1"})
        self.assertContains(self.client.get(reverse("tags:dashboard")), "Dockside Shellfish")

    def test_an_email_can_only_sign_up_once(self):
        make_login("owner@dockside.example")
        response = self.client.post(reverse("signup"), {
            "email": "OWNER@dockside.example", "password": "a long enough pass 42",
        })
        self.assertContains(response, "already an account")

    def test_a_weak_password_is_refused(self):
        response = self.client.post(reverse("signup"), {
            "email": "owner@dockside.example", "password": "12345",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["form"].is_valid())
