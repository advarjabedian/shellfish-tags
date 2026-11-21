import base64
import io
import json
from datetime import date

import anthropic
import httpx2
from django.test import SimpleTestCase, override_settings
from PIL import Image

from tags import reader
from tags.reader import claude, fields, images
from tags.reader.normalize import clean_reading, clean_state, parse_date, same

from .helpers import StubClient, photo_bytes

GOOD = {
    "tag_type": "dealer", "species": "Oysters", "quantity": "100 count",
    "harvest_date": "2026-11-18", "final_harvest_date": None, "harvest_time": None, "harvest_state": "Washington",
    "harvest_area": "Hammersley Inlet", "harvester_id": None, "harvester_name": None,
    "dealer_name": "Sample Shellfish", "dealer_address": "1 Dock St", "dealer_cert": "WA-1234-SS",
    "original_shipper_cert": None, "ship_date": "11/19/2026", "wet_storage": None,
    "lot_number": None, "other_text": None, "uncertain_fields": ["harvest_area", "not_a_field"],
}


class NormalizeTests(SimpleTestCase):
    def test_dates_are_read_month_first_and_never_guessed(self):
        self.assertEqual(parse_date("03/04/2026"), date(2026, 3, 4))
        self.assertEqual(parse_date("2026-03-04"), date(2026, 3, 4))
        self.assertEqual(parse_date("3/4/26"), date(2026, 3, 4))
        self.assertIsNone(parse_date("3/4"))
        self.assertIsNone(parse_date("March"))
        self.assertIsNone(parse_date(""))

    def test_state_names_become_codes_and_other_text_is_kept(self):
        self.assertEqual(clean_state("washington"), "WA")
        self.assertEqual(clean_state(" wa "), "WA")
        self.assertEqual(clean_state("British Columbia"), "British Columbia")

    def test_clean_reading_keeps_only_known_fields(self):
        cleaned = clean_reading(GOOD)
        self.assertEqual(cleaned["tag_type"], "dealer")
        self.assertEqual(cleaned["fields"]["harvest_state"], "WA")
        self.assertEqual(cleaned["fields"]["ship_date"], "2026-11-19")
        self.assertEqual(cleaned["fields"]["harvester_id"], "")
        self.assertEqual(cleaned["uncertain"], ["harvest_area"])
        self.assertEqual(set(cleaned["fields"]), set(fields.FIELD_KEYS))

    def test_an_unreadable_date_is_kept_as_text_and_flagged(self):
        cleaned = clean_reading({**GOOD, "harvest_date": "11/1?"})
        self.assertEqual(cleaned["fields"]["harvest_date"], "")
        self.assertIn("harvest_date", cleaned["uncertain"])
        self.assertIn("11/1?", cleaned["fields"]["other_text"])

    def test_garbage_from_the_model_becomes_an_empty_unknown_tag(self):
        cleaned = clean_reading(["not", "a", "dict"])
        self.assertEqual(cleaned["tag_type"], "unknown")
        self.assertTrue(all(v == "" for v in cleaned["fields"].values()))

    def test_same_forgives_formatting_but_not_a_wrong_digit(self):
        self.assertTrue(same("dealer_cert", "WA-1234-SS", "wa 1234 ss"))
        self.assertFalse(same("dealer_cert", "WA-1234-SS", "WA-1284-SS"))
        self.assertTrue(same("harvest_date", "2026-03-04", "3/4/2026"))
        self.assertFalse(same("harvest_date", "2026-03-04", "2026-04-03"))
        self.assertTrue(same("harvest_state", "Washington", "WA"))

    def test_a_harvest_area_may_carry_extra_words_but_not_a_different_number(self):
        self.assertTrue(same("harvest_area", "WILD CAUGHT N,Y SS-7", "SS-7"))
        self.assertTrue(same("harvest_area", "Laguna de Guerrero Negro, B.C.", "LAGUNA DE GUERRERO NEGRO, B.C. MÉXICO"))
        self.assertFalse(same("harvest_area", "Area 3", "Area 30"))
        self.assertTrue(same("harvest_area", "LAGUNA DE GUERRERO NEGRO, B.C., MEXICO", "Laguna de Guerrero Negro, B.C., México"))
        self.assertFalse(same("harvest_area", "Oakland Bay - OB203", "WS10.213870"))
        self.assertFalse(same("lot_number", "6306008", "6306008.WS10.213870"))


class RequiredFieldTests(SimpleTestCase):
    def test_each_tag_type_has_its_own_required_fields(self):
        self.assertIn("harvester_id", fields.required_keys("harvester"))
        self.assertNotIn("dealer_cert", fields.required_keys("harvester"))
        self.assertIn("dealer_cert", fields.required_keys("dealer"))
        self.assertNotIn("harvester_id", fields.required_keys("dealer"))
        self.assertNotIn("dealer_cert", fields.required_keys("unknown"))
        self.assertIn("harvest_date", fields.required_keys("unknown"))

    def test_missing_keys_reports_blank_required_fields(self):
        values = clean_reading({**GOOD, "dealer_cert": None, "harvest_area": "  "})["fields"]
        self.assertEqual(fields.missing_keys("dealer", values), ["harvest_area", "dealer_cert"])


class ImageTests(SimpleTestCase):
    def test_large_photos_are_shrunk_to_jpeg(self):
        jpeg, width, height = images.prepare(photo_bytes(size=(6000, 3000), fmt="PNG"))
        self.assertEqual((width, height), (2048, 1024))
        self.assertEqual(Image.open(io.BytesIO(jpeg)).format, "JPEG")

    def test_sideways_phone_photos_are_turned_upright(self):
        img = Image.new("RGB", (400, 200), "white")
        exif = img.getexif()
        exif[0x0112] = 6  # orientation: rotate 90 degrees to display
        out = io.BytesIO()
        img.save(out, format="JPEG", exif=exif)
        _, width, height = images.prepare(out.getvalue())
        self.assertEqual((width, height), (200, 400))

    def test_a_file_that_is_not_a_picture_is_refused(self):
        with self.assertRaises(images.NotAnImage):
            images.prepare(b"%PDF-1.4 not a photo")


def _status_error(cls, status):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("boom", response=httpx2.Response(status, request=request), body=None)


class ClaudeReaderTests(SimpleTestCase):
    def test_request_sends_the_photo_and_the_schema(self):
        client = StubClient(json.dumps(GOOD))
        reading = claude.read_tag(photo_bytes(), model="claude-opus-5-5", effort="medium", client=client)

        surface, request = client.calls[0]
        self.assertEqual(surface, "beta")
        self.assertEqual(request["fallbacks"], "default")
        self.assertEqual(request["betas"], [claude.FALLBACK_BETA])
        self.assertEqual(request["output_config"]["effort"], "medium")
        schema = request["output_config"]["format"]["schema"]
        self.assertEqual(schema["required"], list(schema["properties"]))
        self.assertIs(schema["additionalProperties"], False)
        # The API allows at most 16 union-typed (e.g. nullable) parameters in a schema.
        unions = [k for k, v in schema["properties"].items() if isinstance(v.get("type"), list) or "anyOf" in v]
        self.assertLessEqual(len(unions), 16)
        image = request["messages"][0]["content"][0]
        self.assertEqual(image["source"]["media_type"], "image/jpeg")
        self.assertTrue(base64.standard_b64decode(image["source"]["data"]).startswith(b"\xff\xd8"))
        self.assertNotIn("thinking", request)
        self.assertNotIn("temperature", request)

        self.assertEqual(reading.fields["dealer_cert"], "WA-1234-SS")
        self.assertEqual(reading.fields["harvest_state"], "WA")
        self.assertEqual(reading.uncertain, ["harvest_area"])
        self.assertEqual((reading.input_tokens, reading.output_tokens), (1500, 200))
        self.assertEqual(reading.model, "claude-opus-5-5")

    def test_haiku_is_sent_without_the_fallback_option(self):
        client = StubClient(json.dumps(GOOD))
        claude.read_tag(photo_bytes(), model="claude-haiku-5-5", effort="low", client=client)
        surface, request = client.calls[0]
        self.assertEqual(surface, "stable")
        self.assertNotIn("fallbacks", request)
        self.assertNotIn("betas", request)

    def test_a_refusal_is_reported_not_parsed(self):
        client = StubClient("", stop_reason="refusal")
        with self.assertRaises(reader.ReaderError):
            claude.read_tag(photo_bytes(), model="claude-opus-5-5", effort="medium", client=client)

    def test_an_answer_that_is_not_json_is_a_retryable_error(self):
        client = StubClient("I could not read that.")
        with self.assertRaises(reader.ReaderError) as caught:
            claude.read_tag(photo_bytes(), model="claude-opus-5-5", effort="medium", client=client)
        self.assertTrue(caught.exception.retryable)

    def test_api_errors_become_plain_messages(self):
        cases = [
            (_status_error(anthropic.AuthenticationError, 401), False, "API key"),
            (_status_error(anthropic.RateLimitError, 429), True, "busy"),
            (_status_error(anthropic.InternalServerError, 500), True, "problem on its side"),
            (_status_error(anthropic.NotFoundError, 404), False, "does not exist"),
        ]
        for error, retryable, phrase in cases:
            with self.subTest(error=type(error).__name__):
                client = StubClient("", raises=error)
                with self.assertRaises(reader.ReaderError) as caught:
                    claude.read_tag(photo_bytes(), model="claude-opus-5-5", effort="medium", client=client)
                self.assertEqual(caught.exception.retryable, retryable)
                self.assertIn(phrase, str(caught.exception))

    def test_a_bad_file_never_reaches_the_api(self):
        client = StubClient(json.dumps(GOOD))
        with self.assertRaises(reader.ReaderError):
            claude.read_tag(b"not a photo", model="claude-opus-5-5", effort="medium", client=client)
        self.assertEqual(client.calls, [])

    @override_settings(TAG_READER_BACKEND="fake")
    def test_the_fake_backend_makes_no_api_call_and_says_it_is_fake(self):
        reading = reader.read(photo_bytes())
        self.assertEqual(reading.model, "fake")
        self.assertIn("not a real reading", reading.fields["species"])
