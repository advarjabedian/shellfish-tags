import json
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from tags import evalkit
from tags.models import TagScan
from tags.reader import ReaderError, Reading
from tags.reader.fields import FIELD_KEYS
from tags.reader.normalize import clean_reading

from .helpers import make_login, photo_bytes

TRUTH = {"file": "a.jpg", "tag_type": "dealer", "species": "Oysters", "quantity": "100 count",
         "harvest_date": "2026-11-18", "harvest_state": "WA", "harvest_area": "Hammersley Inlet",
         "dealer_name": "Sample Shellfish", "dealer_cert": "WA-1234-SS"}


def reading(**changes):
    return {**TRUTH, "uncertain": "", "input_tokens": 1500, "output_tokens": 200, "seconds": 3.0, **changes}


class ScoreTests(SimpleTestCase):
    def test_a_perfect_reading_scores_every_present_field_right(self):
        scores, mismatches = evalkit.score([("m", TRUTH, reading(dealer_cert="wa 1234 ss"))])
        total = scores["m"].total()
        self.assertEqual((total.present, total.right, total.invented), (7, 7, 0))
        self.assertEqual(total.absent, len(FIELD_KEYS) - 7)
        self.assertEqual(scores["m"].all_fields_right, 1)
        self.assertEqual(scores["m"].tag_type_right, 1)
        self.assertEqual(mismatches, [])

    def test_wrong_blank_and_invented_are_counted_apart(self):
        got = reading(dealer_cert="WA-1284-SS", harvest_area="", lot_number="L-9", uncertain="dealer_cert")
        scores, mismatches = evalkit.score([("m", TRUTH, got)])
        ms = scores["m"]
        self.assertEqual((ms.fields["dealer_cert"].right, ms.fields["dealer_cert"].wrong_flagged), (0, 1))
        self.assertEqual(ms.fields["harvest_area"].blank_when_present, 1)
        self.assertEqual((ms.fields["lot_number"].absent, ms.fields["lot_number"].invented), (1, 1))
        self.assertEqual(ms.all_fields_right, 0)
        self.assertEqual({m["field"]: m["problem"] for m in mismatches}, {
            "Dealer certificate number": "wrong", "Harvest area": "left blank", "Lot number": "invented",
        })

    def test_the_report_names_each_model_and_its_cost(self):
        scores, _ = evalkit.score([
            ("claude-haiku-5-5", TRUTH, reading()),
            ("claude-opus-5-5", TRUTH, reading(species="Clams")),
        ])
        text = evalkit.report(scores)
        self.assertIn("Model: claude-haiku-5-5", text)
        self.assertIn("Fields right when present on the tag: 7 of 7 (100.0%)", text)
        self.assertIn("Fields right when present on the tag: 6 of 7 (85.7%)", text)
        self.assertIn("$0.0003 a tag", text)   # 1,500 in + 200 out at Haiku 5.5 prices
        self.assertIn("$0.0100 a tag", text)   # the same tokens at Opus 5.5 prices

    def test_cost_is_unknown_for_a_model_without_a_price(self):
        self.assertIsNone(evalkit.cost("some-future-model", 1000, 1000))
        self.assertAlmostEqual(evalkit.cost("claude-sonnet-5-5", 1_000_000, 100_000), 3.0)


class CommandTests(TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="shellfish-eval-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.photos = self.dir / "photos"
        self.photos.mkdir()
        (self.photos / "a.jpg").write_bytes(photo_bytes((1, 2, 3)))
        (self.photos / "b.jpg").write_bytes(photo_bytes((4, 5, 6)))
        (self.photos / "notes.txt").write_text("not a photo")
        self.results = self.dir / "results.csv"
        self.truth = self.dir / "truth.csv"

    def fake_read(self, calls):
        cleaned = clean_reading({**TRUTH, "uncertain_fields": []})

        def read(data, model=None, effort=None):
            calls.append(model)
            if len(calls) == 2 and model == "claude-opus-5-5":
                raise ReaderError("The tag reader is busy.")
            return Reading(tag_type="dealer", fields=dict(cleaned["fields"]), uncertain=[],
                           model=model, input_tokens=1500, output_tokens=200, seconds=2.5)
        return read

    def run_read(self, calls, *extra):
        out = StringIO()
        with mock.patch("tags.management.commands.read_tags.read_tag", side_effect=self.fake_read(calls)):
            call_command("read_tags", str(self.photos), "--out", str(self.results), "--yes", *extra, stdout=out)
        return out.getvalue()

    def test_read_then_score_end_to_end(self):
        calls = []
        output = self.run_read(calls, "--truth-template", str(self.truth))
        self.assertIn("2 photos, 1 model(s): 2 reads to make", output)
        rows = evalkit.read_csv(self.results)
        self.assertEqual([r["file"] for r in rows], ["a.jpg", "b.jpg"])
        self.assertEqual(rows[1]["error"], "The tag reader is busy.")

        # A second run only retries the read that failed.
        calls.clear()
        self.run_read(calls)
        self.assertEqual(calls, ["claude-opus-5-5"])

        # The draft truth holds the one tag that had been read when it was written.
        truth = evalkit.read_csv(self.truth)
        self.assertEqual([r["file"] for r in truth], ["a.jpg"])
        truth[0]["harvest_area"] = "Totten Inlet"   # the person corrects the draft
        evalkit.write_csv(self.truth, evalkit.TRUTH_COLUMNS, truth)

        out = StringIO()
        mismatches = self.dir / "mismatches.csv"
        call_command("score_tags", "--truth", str(self.truth), "--results", str(self.results),
                     "--mismatches", str(mismatches), stdout=out)
        self.assertIn("Fields right when present on the tag: 6 of 7", out.getvalue())
        self.assertIn("1 photo(s) have readings but no truth row", out.getvalue())
        self.assertEqual([m["field"] for m in evalkit.read_csv(mismatches)], ["Harvest area"])

    def test_a_review_page_sheet_scores_only_checked_tags_and_its_own_fields(self):
        self.run_read([])
        self.run_read([])  # retry the busy read so both photos have a reading
        self.truth.write_text(
            "file,status,tag_type,harvest_date,dealer_cert,lot_number\n"
            "a.jpg,checked,,2026-11-18,WA-1234-SS,L-1\n"
            "b.jpg,skipped,,,,\n",
            encoding="utf-8",
        )
        out = StringIO()
        call_command("score_tags", "--truth", str(self.truth), "--results", str(self.results),
                     "--mismatches", str(self.dir / "m.csv"), stdout=out)
        text = out.getvalue()
        self.assertIn("Scoring 1 checked tag(s) on 3 field(s).", text)
        self.assertIn("Fields right when present on the tag: 2 of 3", text)   # lot was blank in the reading
        self.assertNotIn("Harvest area", text)

    def test_nothing_is_read_without_a_yes(self):
        calls, out = [], StringIO()
        with mock.patch("tags.management.commands.read_tags.read_tag", side_effect=self.fake_read(calls)), \
                mock.patch("builtins.input", return_value="n"):
            call_command("read_tags", str(self.photos), "--out", str(self.results), stdout=out)
        self.assertEqual(calls, [])
        self.assertIn("Nothing was read", out.getvalue())

    def test_an_existing_truth_file_is_never_overwritten(self):
        self.truth.write_text("file,tag_type\nkeep.jpg,dealer\n")
        self.run_read([], "--truth-template", str(self.truth))
        self.assertIn("keep.jpg", self.truth.read_text())

    def test_scoring_needs_matching_file_names(self):
        self.run_read([])
        self.truth.write_text("file,tag_type\nother.jpg,dealer\n")
        with self.assertRaises(CommandError):
            call_command("score_tags", "--truth", str(self.truth), "--results", str(self.results),
                         "--mismatches", str(self.dir / "m.csv"), stdout=StringIO())

    def test_score_confirmed_compares_corrections_with_the_first_reading(self):
        _, company = make_login()
        first = clean_reading({**TRUTH, "uncertain_fields": []})["fields"]
        scan = TagScan(company=company, photo="x.jpg", photo_sha256="a", status=TagScan.CONFIRMED)
        scan.apply_reading(Reading(tag_type="dealer", fields=first, uncertain=[], model="claude-opus-5-5",
                                   input_tokens=1500, output_tokens=200, seconds=2.0))
        scan.status = TagScan.CONFIRMED
        scan.harvest_area = "Totten Inlet"      # the person's correction
        scan.save()
        self.assertEqual(json.loads(json.dumps(scan.ai_fields))["harvest_area"], "Hammersley Inlet")

        out = StringIO()
        call_command("score_confirmed", stdout=out)
        self.assertIn("Model: claude-opus-5-5", out.getvalue())
        self.assertIn("Fields right when present on the tag: 6 of 7", out.getvalue())
