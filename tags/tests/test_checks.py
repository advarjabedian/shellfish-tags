from datetime import date

from django.test import SimpleTestCase

from tags.reader.checks import fix_area_code, lot_harvest_date
from tags.reader.normalize import clean_reading


class AreaCodeTests(SimpleTestCase):
    def test_letters_read_as_digits_are_put_back(self):
        cases = {
            "Totten Inlet - 17": "Totten Inlet - I7",
            "Eld Inlet - E1701": "Eld Inlet - EI701",
            "Totten Inlet - 11133": "Totten Inlet - TI133",
            "Oakland Bay - 08203": "Oakland Bay - OB203",
            "PE 31": "PE 3I",
            "PE31": "PE3I",
        }
        for read, fixed in cases.items():
            with self.subTest(read):
                self.assertEqual(fix_area_code(read), (fixed, False))

    def test_correct_areas_are_left_alone(self):
        for area in ("Totten Inlet - F12", "Hood Canal #3 - HD315", "Samish Bay - SB071", "PE 3M",
                     "Area 13 Sub area 15", "FED 526", "Nahcotta - WN418", "Oakland Bay - OB010", ""):
            with self.subTest(area):
                self.assertEqual(fix_area_code(area), (area, False))

    def test_a_code_still_starting_with_a_digit_is_doubtful(self):
        self.assertEqual(fix_area_code("Drayton Passage - 5703"), ("Drayton Passage - 5703", True))


class LotDateTests(SimpleTestCase):
    def test_lot_numbers_that_carry_the_harvest_day(self):
        near = date(2026, 11, 1)
        self.assertEqual(lot_harvest_date("6306008.WS10.213870", near), date(2026, 11, 2))
        self.assertEqual(lot_harvest_date("6277020 WS11.212326", near), date(2026, 10, 4))
        self.assertEqual(lot_harvest_date("W-1-168-6", near), date(2026, 6, 17))
        self.assertEqual(lot_harvest_date("299-LOT-W-1-299-6", near), date(2026, 10, 26))
        self.assertIsNone(lot_harvest_date("326075", near))
        self.assertIsNone(lot_harvest_date("6306008.WS10.213870", None))

    def test_agreement_clears_a_doubt_and_disagreement_raises_one(self):
        base = {"tag_type": "dealer", "lot_number": "6314001.WS10.213700"}
        agree = clean_reading({**base, "harvest_date": "2026-11-10", "uncertain_fields": ["harvest_date"]})
        self.assertEqual(agree["uncertain"], [])
        differ = clean_reading({**base, "harvest_date": "2026-11-16", "uncertain_fields": []})
        self.assertEqual(differ["uncertain"], ["harvest_date"])
        self.assertIn("11/10/2026", differ["fields"]["other_text"])

    def test_a_receiving_number_is_not_kept_as_the_lot(self):
        reading = clean_reading({"tag_type": "dealer", "lot_number": "Rec#:142410", "other_text": "PO 1"})
        self.assertEqual(reading["fields"]["lot_number"], "")
        self.assertIn("Rec#:142410", reading["fields"]["other_text"])
