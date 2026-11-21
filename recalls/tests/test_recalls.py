import csv
import io
from datetime import date

from django.test import TestCase
from django.urls import reverse

from recalls import matching
from recalls.models import Recall
from tags.models import Movement, TagScan
from tags.tests.helpers import make_login


def recall(**kw):
    data = dict(title="Oysters from Hammersley Inlet", source_url="https://www.fda.gov/example",
                published_on=date(2026, 3, 1), species="Raw oysters", reason="Norovirus",
                harvest_states="WA", harvest_areas="Hammersley Inlet",
                harvest_from=date(2026, 2, 1), harvest_to=date(2026, 2, 28))
    data.update(kw)
    return Recall.objects.create(**data)


class MatchingTests(TestCase):
    def setUp(self):
        _, self.company = make_login()
        self.n = 0

    def tag(self, **kw):
        self.n += 1
        data = dict(company=self.company, photo="x.jpg", photo_sha256=str(self.n), status=TagScan.CONFIRMED,
                    species="Oysters", harvest_state="WA", harvest_area="Hammersley Inlet, Mason Co.",
                    harvest_date=date(2026, 2, 10), received_on=date(2026, 2, 12), dealer_cert="WA-1234-SS")
        data.update(kw)
        return TagScan.objects.create(**data)

    def strengths(self, r):
        return {h.scan.pk: h.strength for h in matching.matches(r, self.company)}

    def test_area_names_match_as_whole_words(self):
        self.assertTrue(matching.area_matches("Area 3", "LA Area 3, Calcasieu Lake"))
        self.assertFalse(matching.area_matches("Area 3", "Area 30"))
        self.assertTrue(matching.area_matches("hammersley inlet", "Hammersley Inlet, WA"))
        self.assertFalse(matching.area_matches("Hammersley Inlet", ""))

    def test_a_tag_agreeing_on_every_point_is_a_match(self):
        t = self.tag()
        self.assertEqual(self.strengths(recall()), {t.pk: matching.MATCH})

    def test_a_different_state_area_or_date_rules_a_tag_out(self):
        self.tag(harvest_state="BC")
        self.tag(harvest_area="Totten Inlet", dealer_cert="WA-9-SS")
        self.tag(harvest_date=date(2026, 3, 5))
        self.tag(harvest_date=date(2026, 1, 31))
        self.assertEqual(self.strengths(recall()), {})

    def test_a_blank_date_or_state_on_the_tag_is_possible_not_ruled_out(self):
        no_date = self.tag(harvest_date=None)
        no_state = self.tag(harvest_state="")
        self.assertEqual(self.strengths(recall()), {no_date.pk: matching.POSSIBLE, no_state.pk: matching.POSSIBLE})

    def test_a_certificate_number_matches_whatever_the_area_says(self):
        r = recall(harvest_areas="", cert_numbers="KR-15-SP", harvest_states="Korea")
        by_cert = self.tag(harvest_area="Tongyeong", harvest_state="Korea", original_shipper_cert="kr 15 sp")
        self.tag(harvest_area="Tongyeong", harvest_state="Korea", dealer_cert="KR-16-SP")
        self.assertEqual(self.strengths(r), {by_cert.pk: matching.MATCH})

    def test_a_recall_naming_only_a_state_matches_on_state(self):
        r = recall(harvest_areas="", cert_numbers="", harvest_from=None, harvest_to=None)
        wa = self.tag()
        self.tag(harvest_state="MA")
        self.assertEqual(self.strengths(r), {wa.pk: matching.MATCH})

    def test_failed_reads_and_other_companies_are_left_out(self):
        self.tag(status=TagScan.FAILED)
        _, other = make_login("rival@example.com", "Rival")
        self.tag(company=other)
        self.assertEqual(self.strengths(recall()), {})

    def test_unconfirmed_tags_are_included(self):
        t = self.tag(status=TagScan.READ)
        self.assertEqual(self.strengths(recall()), {t.pk: matching.MATCH})


class RecallPageTests(TestCase):
    def setUp(self):
        self.user, self.company = make_login()
        self.client.force_login(self.user)
        self.scan = TagScan.objects.create(
            company=self.company, photo="x.jpg", photo_sha256="a", status=TagScan.CONFIRMED,
            species="Oysters", harvest_state="WA", harvest_area="Hammersley Inlet",
            harvest_date=date(2026, 2, 10), received_on=date(2026, 2, 12), dealer_cert="WA-1234-SS",
            supplier="Sound Shellfish")
        Movement.objects.create(scan=self.scan, kind="sold", moved_on=date(2026, 2, 13),
                                customer="Blue Door Oyster Bar", quantity="50 count", reference="SO-77")
        Movement.objects.create(scan=self.scan, kind="sold", moved_on=date(2026, 2, 14),
                                customer="=HYPERLINK(\"x\")", quantity="50 count")
        self.recall = recall()

    def test_the_dashboard_warns_about_an_active_recall(self):
        page = self.client.get(reverse("tags:dashboard"))
        self.assertContains(page, "may cover 1 of your tag")
        self.recall.active = False
        self.recall.save()
        self.assertNotContains(self.client.get(reverse("tags:dashboard")), "may cover")

    def test_the_tag_page_names_the_recall(self):
        page = self.client.get(reverse("tags:scan", args=[self.scan.pk]))
        self.assertContains(page, "This tag matches")
        self.assertContains(page, self.recall.title)

    def test_the_recall_page_lists_matches_and_where_they_went(self):
        page = self.client.get(reverse("recalls:detail", args=[self.recall.pk]))
        self.assertContains(page, "Blue Door Oyster Bar")
        self.assertEqual(page.context["match_count"], 1)
        listing = self.client.get(reverse("recalls:list"))
        self.assertContains(listing, "1 match")

    def test_the_traceback_spreadsheet_has_a_row_per_destination(self):
        response = self.client.get(reverse("recalls:detail", args=[self.recall.pk]) + "?format=csv")
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual([r["Went to"] for r in rows], ["Blue Door Oyster Bar", "'=HYPERLINK(\"x\")"])
        self.assertEqual(rows[0]["Match"], "match")
        self.assertEqual(rows[0]["Bought from"], "Sound Shellfish")

    def test_another_company_sees_the_recall_but_none_of_these_tags(self):
        other, _ = make_login("rival@example.com", "Rival")
        self.client.force_login(other)
        page = self.client.get(reverse("recalls:detail", args=[self.recall.pk]))
        self.assertContains(page, "None of your recorded tags match")
        self.assertNotContains(page, "Blue Door")

    def test_recall_pages_need_a_login(self):
        self.client.logout()
        for url in (reverse("recalls:list"), reverse("recalls:detail", args=[self.recall.pk])):
            self.assertIn("/login/", self.client.get(url)["Location"])
