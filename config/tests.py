from unittest import mock

from django.test import TestCase, override_settings


@override_settings(ALLOWED_HOSTS=["shellfishtags.onrender.com"], SECURE_SSL_REDIRECT=True, DEBUG=False)
class HealthCheckTests(TestCase):
    def test_render_checker_gets_ok_from_an_internal_address_over_http(self):
        response = self.client.get("/closures/", HTTP_HOST="10.219.23.27:10000", HTTP_USER_AGENT="Render/1.0")
        self.assertEqual((response.status_code, response.content), (200, b"ok"))

    def test_healthz_answers_anyone_without_a_host_check_or_redirect(self):
        response = self.client.get("/healthz", HTTP_HOST="10.0.0.1:10000")
        self.assertEqual(response.status_code, 200)

    def test_ordinary_requests_still_get_the_host_check_and_https_redirect(self):
        self.assertEqual(self.client.get("/closures/", HTTP_HOST="evil.example").status_code, 400)
        response = self.client.get("/closures/", HTTP_HOST="shellfishtags.onrender.com")
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response["Location"].startswith("https://shellfishtags.onrender.com/"))

    def test_a_dead_database_fails_the_check(self):
        with mock.patch("config.health.connection.cursor", side_effect=Exception("down")):
            self.assertEqual(self.client.get("/healthz", HTTP_HOST="x").status_code, 503)
