import shutil
import tempfile
from datetime import date
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from recalls.matching import cert_matches
from tags.models import TagScan
from tags.reader import FAKE_READING, Reading
from tags.reader.normalize import clean_reading, same

from .helpers import make_login, photo_bytes

MEDIA = tempfile.mkdtemp(prefix="shellfish-auto-test-")


def tearDownModule():
    shutil.rmtree(MEDIA, ignore_errors=True)


def reading(**changes):
    raw = {**FAKE_READING, "species": "Oysters", "uncertain_fields": [], **changes}
    cleaned = clean_reading(raw)
    return Reading(tag_type=cleaned["tag_type"], fields=cleaned["fields"], uncertain=cleaned["uncertain"], model="m")


@override_settings(MEDIA_ROOT=MEDIA, TAG_READER_BACKEND="fake", RUN_JOBS_INLINE=True)
class AutoConfirmTests(TestCase):
    def setUp(self):
        self.user, self.company = make_login()
        self.client.force_login(self.user)

    def upload(self, *readings):
        files = [SimpleUploadedFile(f"t{i}.jpg", photo_bytes((i * 40, 20, 90)), "image/jpeg") for i in range(len(readings))]
        with mock.patch("tags.jobs.reader.read", side_effect=list(readings)):
            return self.client.post(reverse("tags:upload"), {"photos": files, "received_on": "2026-11-20"}, follow=True)

    def test_a_reading_with_no_doubts_is_confirmed_without_a_person(self):
        self.upload(reading())
        scan = TagScan.objects.get()
        self.assertEqual((scan.status, scan.auto_confirmed, scan.confirmed_by), (TagScan.CONFIRMED, True, None))
        self.assertEqual(scan.status_label, "Read, no doubts")

    def test_doubts_send_a_tag_for_checking(self):
        cases = {
            "hard to read": reading(uncertain_fields=["harvest_area"]),
            "missing certificate": reading(dealer_cert=""),
            "unknown kind of tag": reading(tag_type="unknown"),
            "harvested after receiving": reading(harvest_date="2026-11-25"),
            "final before harvest": reading(final_harvest_date="2026-11-10"),
            "harvested long before": reading(harvest_date="2026-08-01"),
        }
        for name, r in cases.items():
            with self.subTest(name):
                TagScan.objects.all().delete()
                self.upload(r)
                scan = TagScan.objects.get()
                self.assertEqual(scan.status, TagScan.READ)
                self.assertTrue(scan.doubts())

    def test_doubt_about_fields_a_recall_does_not_use_does_not_hold_a_tag(self):
        self.upload(reading(uncertain_fields=["lot_number", "other_text", "dealer_address"], dealer_address=""))
        scan = TagScan.objects.get()
        self.assertEqual((scan.status, scan.auto_confirmed), (TagScan.CONFIRMED, True))
        self.assertIn("Dealer address", scan.missing_fields)
        self.assertContains(self.client.get(reverse("tags:log")), "incomplete")

    def test_the_reason_names_the_fields(self):
        self.upload(reading(uncertain_fields=["harvest_area", "lot_number"], harvest_state=""))
        reasons = TagScan.objects.get().doubts()
        self.assertIn("the harvest area was hard to read", reasons)
        self.assertIn("no harvest state was found on the tag", reasons)

    def test_the_batch_page_counts_both_kinds_and_checks_only_the_doubtful(self):
        response = self.upload(reading(), reading(uncertain_fields=["harvest_date"]))
        self.assertContains(response, "1 read with no doubts")
        self.assertContains(response, "1 need checking")
        doubtful = TagScan.objects.get(status=TagScan.READ)
        self.assertContains(response, reverse("tags:scan", args=[doubtful.pk]))

    def test_a_business_can_check_every_tag_itself(self):
        self.client.post(reverse("company_settings"), {})
        self.company.refresh_from_db()
        self.assertFalse(self.company.auto_confirm)
        self.upload(reading())
        self.assertEqual(TagScan.objects.get().status, TagScan.READ)
        self.client.post(reverse("company_settings"), {"auto_confirm": "1"})
        self.company.refresh_from_db()
        self.assertTrue(self.company.auto_confirm)

    def test_a_person_confirming_an_auto_confirmed_tag_takes_it_over(self):
        self.upload(reading())
        scan = TagScan.objects.get()
        data = {**scan.field_values(), "tag_type": scan.tag_type, "received_on": "2026-11-20", "supplier": "",
                "invoice_ref": "", "emptied_on": "", "notes": "", "action": "confirm"}
        self.client.post(reverse("tags:scan", args=[scan.pk]), data)
        scan.refresh_from_db()
        self.assertEqual((scan.auto_confirmed, scan.confirmed_by), (False, self.user))

    def test_auto_confirmed_tags_do_not_count_as_checked_in_accuracy(self):
        from io import StringIO

        from django.core.management import call_command
        self.upload(reading())
        out = StringIO()
        call_command("score_confirmed", stdout=out)
        self.assertIn("No confirmed tags", out.getvalue())


class CertificateTests(TestCase):
    def test_label_words_do_not_stop_certificates_agreeing(self):
        self.assertTrue(same("dealer_cert", "WA 1342SS", "WA CERT. #1342SS"))
        self.assertTrue(same("dealer_cert", "CA-398-SS", "Reshipper# CA-398-SS"))
        self.assertTrue(cert_matches("NY-780-SS", "Cert #: NY-780-SS"))
        self.assertFalse(cert_matches("WA-0046-SP", "WA-0045-SP"))
        self.assertFalse(same("dealer_cert", "NJ 1 SS", "NJ 11 SS"))


@override_settings(MEDIA_ROOT=MEDIA, TAG_READER_BACKEND="fake", RUN_JOBS_INLINE=True)
class ReceivingTemperatureTests(TestCase):
    def setUp(self):
        self.user, self.company = make_login()
        self.client.force_login(self.user)

    def upload(self, **extra):
        data = {"photos": [SimpleUploadedFile("t.jpg", photo_bytes(), "image/jpeg")], "received_on": "2026-11-20", **extra}
        with mock.patch("tags.jobs.reader.read", return_value=reading()):
            return self.client.post(reverse("tags:upload"), data, follow=True)

    def test_time_and_temperature_are_kept_and_exported(self):
        self.upload(received_time="06:45", receiving_temp_f="41.5")
        scan = TagScan.objects.get()
        self.assertEqual((str(scan.received_time), str(scan.receiving_temp_f)), ("06:45:00", "41.5"))
        self.assertEqual(scan.status, TagScan.CONFIRMED)
        text = self.client.get(reverse("tags:log") + "?format=csv").content.decode("utf-8-sig")
        header, row = text.splitlines()[:2]
        self.assertIn("Time received,Temperature at receipt (F)", header)
        self.assertIn("2026-11-20,06:45,41.5,", row)

    def test_a_warm_delivery_is_sent_for_checking_with_the_reason(self):
        response = self.upload(receiving_temp_f="52")
        scan = TagScan.objects.get()
        self.assertEqual(scan.status, TagScan.READ)
        self.assertContains(response, "received at 52.0°F, above 45°F")
        self.assertContains(self.client.get(reverse("tags:log")), "Above 45°F at receipt")

    def test_a_temperature_that_cannot_be_fahrenheit_is_refused(self):
        response = self.upload(receiving_temp_f="450")
        self.assertFalse(TagScan.objects.exists())
        self.assertEqual(response.status_code, 200)

    def test_both_are_optional(self):
        self.upload()
        scan = TagScan.objects.get()
        self.assertEqual((scan.receiving_temp_f, scan.status), (None, TagScan.CONFIRMED))
