from datetime import date, timedelta
from unittest import mock

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from recalls.models import Recall
from watch import emails
from watch.models import Area, FetchRun, StatusChange, Subscriber
from watch.sources import Reading, Result, SourceError
from watch.updates import update_state


def fl(*statuses):
    """A Florida-style roster: area N has statuses[N]."""
    return lambda: Result([Reading(str(i), f"Area {i}", "Harvest area", s) for i, s in enumerate(statuses)])


def me(*names):
    """A Maine-style list: only the named areas, all closed."""
    return lambda: Result([Reading(n, n, "Bacterial closure", "closed", "Rain") for n in names])


class UpdateTests(TestCase):
    def test_the_first_fetch_is_a_baseline_with_no_changes(self):
        run = update_state("FL", fl("open", "closed", "open"))
        self.assertTrue(run.ok)
        self.assertEqual((run.areas, run.closed, run.changes), (3, 1, 0))
        self.assertFalse(StatusChange.objects.exists())

    def test_a_closing_and_a_reopening_are_recorded(self):
        update_state("FL", fl("open", "closed", "open"))
        run = update_state("FL", fl("closed", "open", "open"))
        self.assertEqual(run.changes, 2)
        summaries = {c.area.name: c.summary for c in StatusChange.objects.all()}
        self.assertEqual(summaries, {"Area 0": "closed", "Area 1": "reopened"})
        self.assertEqual(Area.objects.get(name="Area 0").status, Area.CLOSED)

    def test_nothing_changes_when_nothing_changed(self):
        update_state("FL", fl("open", "closed"))
        self.assertEqual(update_state("FL", fl("open", "closed")).changes, 0)

    def test_a_failed_fetch_changes_nothing(self):
        update_state("FL", fl("open", "closed"))

        def broken():
            raise SourceError("timed out")
        run = update_state("FL", broken)
        self.assertFalse(run.ok)
        self.assertIn("timed out", run.error)
        self.assertEqual(Area.objects.get(name="Area 1").status, Area.CLOSED)

    def test_a_roster_that_suddenly_shrinks_is_treated_as_broken(self):
        update_state("FL", fl(*["closed"] * 10))
        run = update_state("FL", fl("closed", "closed"))
        self.assertFalse(run.ok)
        self.assertEqual(Area.objects.filter(status=Area.CLOSED).count(), 10)

    def test_on_a_list_source_an_area_that_drops_off_has_reopened(self):
        update_state("ME", me("Salt Pond", "Back Cove"))
        update_state("ME", me("Salt Pond", "Long Cove"))
        changes = {c.area.name: c.summary for c in StatusChange.objects.all()}
        self.assertEqual(changes, {"Back Cove": "reopened", "Long Cove": "closed"})

    def test_the_first_closure_on_an_empty_list_source_is_alerted(self):
        update_state("ME", me())                 # nothing in force: a successful, empty baseline
        run = update_state("ME", me("Casco Bay emergency closure"))
        self.assertEqual(run.changes, 1)
        self.assertEqual(StatusChange.objects.get().summary, "closed")

    def test_a_changed_closure_reason_is_recorded(self):
        update_state("WA", lambda: Result([Reading("1", "Zone 1", "Biotoxin", "closed", "Closed for: Butter Clams")]))
        update_state("WA", lambda: Result([Reading("1", "Zone 1", "Biotoxin", "closed", "Closed for: All Species")]))
        change = StatusChange.objects.get()
        self.assertEqual((change.summary, change.new_detail), ("closure changed", "Closed for: All Species"))


@override_settings(MAIL_POSTAL_ADDRESS="PO Box 1, Los Angeles, CA 90001", SITE_URL="https://example.test")
class EmailTests(TestCase):
    def setUp(self):
        update_state("FL", fl("open", "closed"))
        self.sub = Subscriber.objects.create(email="buyer@example.com", states="FL",
                                             confirmed_at=timezone.now() - timedelta(hours=1))

    def test_an_alert_lists_the_changes_with_the_caveat_address_and_unsubscribe(self):
        update_state("FL", fl("closed", "open"))
        self.assertEqual(emails.send_alerts(), 1)
        message = mail.outbox[0]
        self.assertEqual(message.subject, "Shellfish alert: 1 closed, 1 reopened")
        self.assertIn("Area 0 (Harvest area): CLOSED", message.body)
        self.assertIn("Area 1 (Harvest area): REOPENED", message.body)
        self.assertIn("nothing here says any shellfish is safe", message.body)
        self.assertIn("PO Box 1, Los Angeles", message.body)
        self.assertIn(f"https://example.test/closures/unsubscribe/{self.sub.token}/", message.body)
        self.assertEqual(message.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        # Already told: the next run sends nothing.
        self.assertEqual(emails.send_alerts(), 0)

    def test_no_alert_without_changes_or_for_other_states(self):
        update_state("WA", lambda: Result([Reading("1", "Zone 1", "Biotoxin", "open")]))
        update_state("WA", lambda: Result([Reading("1", "Zone 1", "Biotoxin", "closed", "x")]))
        self.assertEqual(emails.send_alerts(), 0)

    def test_a_new_recall_is_alerted(self):
        Recall.objects.create(title="Oysters from Hammersley Inlet", source_url="https://www.fda.gov/x",
                              published_on=date(2026, 11, 20))
        emails.send_alerts()
        self.assertIn("Oysters from Hammersley Inlet", mail.outbox[0].body)

    def test_unconfirmed_and_unsubscribed_people_get_nothing(self):
        Subscriber.objects.create(email="new@example.com", states="FL")
        Subscriber.objects.create(email="gone@example.com", states="FL", confirmed_at=timezone.now(),
                                  unsubscribed_at=timezone.now())
        update_state("FL", fl("closed", "open"))
        emails.send_alerts()
        self.assertEqual([m.to for m in mail.outbox], [["buyer@example.com"]])

    def test_the_weekly_digest_lists_what_is_closed(self):
        self.assertEqual(emails.send_digest(), 1)
        self.assertIn("Florida: 1 closed", mail.outbox[0].body)
        self.assertIn("- Area 1", mail.outbox[0].body)

    @override_settings(MAIL_POSTAL_ADDRESS="", DEBUG=False)
    def test_nothing_is_sent_without_a_postal_address(self):
        update_state("FL", fl("closed", "open"))
        with self.assertLogs("watch.emails", level="ERROR"):
            self.assertEqual(emails.send_alerts(), 0)
        self.assertEqual(mail.outbox, [])


@override_settings(SITE_URL="https://example.test")
class PageTests(TestCase):
    def test_the_closures_page_is_public_and_is_the_home_page_for_visitors(self):
        update_state("FL", fl("open", "closed"))
        self.assertRedirects(self.client.get("/"), reverse("watch:index"))
        page = self.client.get(reverse("watch:index"))
        self.assertContains(page, "closed in Florida")
        state = self.client.get(reverse("watch:state", args=["fl"]))
        self.assertContains(state, "Area 1")
        self.assertEqual(self.client.get(reverse("watch:state", args=["TX"])).status_code, 404)

    def test_signing_up_sends_a_confirmation_and_confirming_activates(self):
        response = self.client.post(reverse("watch:index"), {"email": "Buyer@Example.com", "states": ["FL", "VA"]},
                                    follow=True)
        self.assertContains(response, "Check your email")
        sub = Subscriber.objects.get()
        self.assertEqual((sub.email, sub.state_list, sub.active), ("buyer@example.com", ["FL", "VA"], False))
        self.assertIn(f"https://example.test/closures/confirm/{sub.token}/", mail.outbox[0].body)
        self.client.get(reverse("watch:confirm", args=[sub.token]))
        sub.refresh_from_db()
        self.assertTrue(sub.active)

    def test_a_bot_filling_the_hidden_field_is_ignored(self):
        self.client.post(reverse("watch:index"), {"email": "bot@example.com", "states": ["FL"], "website": "x"})
        self.assertFalse(Subscriber.objects.exists())

    def test_one_click_unsubscribe_from_a_mail_client(self):
        sub = Subscriber.objects.create(email="a@example.com", states="FL", confirmed_at=timezone.now())
        response = self.client.post(reverse("watch:unsubscribe", args=[sub.token]),
                                    {"List-Unsubscribe": "One-Click"})
        self.assertEqual(response.status_code, 200)
        sub.refresh_from_db()
        self.assertFalse(sub.active)

    def test_the_fetch_command_runs_every_state_and_reports_failures(self):
        from io import StringIO

        from django.core.management import call_command
        with mock.patch("watch.management.commands.fetch_closures.update_state") as update:
            update.side_effect = lambda state: FetchRun(state=state, ok=state != "ME", error="down", areas=1)
            out, err = StringIO(), StringIO()
            call_command("fetch_closures", "--no-alerts", stdout=out, stderr=err)
        self.assertEqual([c.args[0] for c in update.call_args_list], ["FL", "WA", "VA", "ME"])
        self.assertIn("ME: failed", out.getvalue())
        self.assertIn("1 state(s) failed", err.getvalue())
