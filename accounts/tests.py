import json
import shutil
import tempfile
from types import SimpleNamespace
from unittest import mock

import stripe
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts import plans
from accounts.models import Company
from tags.models import TagScan
from tags.tests.helpers import make_login, photo_bytes

MEDIA = tempfile.mkdtemp(prefix="shellfish-billing-test-")


def tearDownModule():
    shutil.rmtree(MEDIA, ignore_errors=True)


def photos(n, start=0):
    return [SimpleUploadedFile(f"t{i}.jpg", photo_bytes((i * 7 % 255, i * 13 % 255, i * 29 % 255)), "image/jpeg")
            for i in range(start, start + n)]


@override_settings(MEDIA_ROOT=MEDIA, TAG_READER_BACKEND="fake", RUN_JOBS_INLINE=True)
class AllowanceTests(TestCase):
    def setUp(self):
        self.user, self.company = make_login()
        self.company.plan = plans.DEALER          # set by staff, so no card is asked for
        self.company.save()
        self.client.force_login(self.user)

    def upload(self, files):
        return self.client.post(reverse("tags:upload"), {"photos": files, "received_on": "2026-11-20"}, follow=True)

    def test_without_a_paid_plan_a_business_is_sent_to_add_a_card(self):
        self.company.plan = plans.FREE
        self.company.save()
        response = self.upload(photos(1))
        self.assertRedirects(response, reverse("billing"))
        self.assertEqual(TagScan.objects.count(), 0)
        self.assertContains(response, "Add a card to start")
        self.assertContains(response, "The first <strong>30 days are free</strong>", html=False)
        for name in ("tags:dashboard", "tags:log", "recalls:list"):
            self.assertRedirects(self.client.get(reverse(name)), reverse("billing"))

    def test_staff_are_never_asked_for_a_card(self):
        self.company.plan = plans.FREE
        self.company.save()
        self.user.is_staff = True
        self.user.save()
        self.assertEqual(self.client.get(reverse("tags:dashboard")).status_code, 200)

    def test_the_monthly_ceiling_stops_reading(self):
        small = plans.Plan(plans.STARTER, "Starter", 10, "$49 / month", "STRIPE_PRICE_STARTER")
        self.company.plan = plans.STARTER
        self.company.save()
        with mock.patch.dict(plans.PLANS, {plans.STARTER: small}):
            self.upload(photos(15))
            response = self.upload(photos(10, start=15))
            self.assertEqual(TagScan.objects.count(), 20)
            self.assertContains(response, "5 photos not read")
            self.assertEqual(plans.remaining(self.company), 0)
            self.assertContains(self.client.get(reverse("tags:upload")), "No more tags can be read this month")

    def test_staff_have_no_monthly_limit(self):
        small = plans.Plan(plans.STARTER, "Starter", 2, "$49 / month", "STRIPE_PRICE_STARTER")
        self.company.plan = plans.STARTER
        self.company.save()
        self.user.is_staff = True
        self.user.save()
        with mock.patch.dict(plans.PLANS, {plans.STARTER: small}):
            response = self.upload(photos(6))
            self.assertEqual(TagScan.objects.count(), 6)
            self.assertNotContains(response, "not read")
            self.assertContains(self.client.get(reverse("tags:upload")), "no monthly limit")

    def test_a_paid_plan_keeps_reading_past_its_tags_up_to_twice_them(self):
        small = plans.Plan(plans.STARTER, "Starter", 2, "$49 / month", "STRIPE_PRICE_STARTER")
        self.company.plan = plans.STARTER
        self.company.save()
        with mock.patch.dict(plans.PLANS, {plans.STARTER: small}):
            self.upload(photos(3))
            self.assertEqual(TagScan.objects.count(), 3)
            page = self.client.get(reverse("tags:upload"))
            self.assertContains(page, "past the 2 tags on the Starter plan")
            self.assertContains(page, "move to Dealer")
            response = self.upload(photos(3, start=3))
            self.assertEqual(TagScan.objects.count(), 4)
            self.assertContains(response, "2 photos not read")

    def test_a_paid_plan_reads_more_and_a_lapsed_one_falls_back_to_free(self):
        self.company.plan = plans.DEALER
        self.company.stripe_subscription_id = "sub_1"
        self.company.subscription_status = "active"
        self.company.save()
        self.assertEqual(plans.included_left(self.company), 1500)
        self.company.subscription_status = "canceled"
        self.assertEqual(plans.plan_for(self.company).key, plans.FREE)

    def test_a_plan_set_by_staff_without_a_subscription_applies(self):
        self.company.plan = plans.RESTAURANT
        self.company.save()
        self.assertEqual(plans.plan_for(self.company).monthly_tags, 300)

    def test_several_photos_open_the_batch_page_and_export_together(self):
        response = self.upload(photos(3))
        batch = TagScan.objects.first().batch
        self.assertTrue(batch)
        self.assertRedirects(response, reverse("tags:batch", args=[batch]))
        self.assertContains(response, "3 tags added")
        self.assertContains(response, "3 need checking")
        csv_text = self.client.get(reverse("tags:log") + f"?batch={batch}&format=csv").content.decode("utf-8-sig")
        self.assertEqual(len(csv_text.strip().splitlines()), 4)

    def test_confirming_walks_through_the_batch_then_returns_to_it(self):
        self.upload(photos(2))
        first, second = TagScan.objects.order_by("id")
        data = {**first.field_values(), "tag_type": first.tag_type, "received_on": "2026-11-20",
                "supplier": "", "invoice_ref": "", "emptied_on": "", "notes": "", "action": "confirm"}
        response = self.client.post(reverse("tags:scan", args=[first.pk]), data)
        self.assertRedirects(response, reverse("tags:scan", args=[second.pk]))
        data.update({**second.field_values()})
        response = self.client.post(reverse("tags:scan", args=[second.pk]), data)
        self.assertRedirects(response, reverse("tags:batch", args=[first.batch]))

    def test_another_company_cannot_open_a_batch(self):
        self.upload(photos(2))
        batch = TagScan.objects.first().batch
        other, rival = make_login("rival@example.com", "Rival")
        rival.plan = plans.DEALER
        rival.save()
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("tags:batch", args=[batch])).status_code, 404)


@override_settings(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_x",
                   STRIPE_PRICE_DEALER="price_dealer", STRIPE_PRICE_RESTAURANT="price_rest",
                   STRIPE_PRICE_STARTER="price_starter")
class StripeTests(TestCase):
    def setUp(self):
        self.user, self.company = make_login(plan=plans.FREE)       # a new business, before its card
        self.client.force_login(self.user)

    def test_billing_page_shows_usage_and_plans(self):
        page = self.client.get(reverse("billing"))
        self.assertContains(page, "Add a card to start")
        self.assertContains(page, "Start 30 days free")
        self.assertNotContains(page, "Free</span>")
        self.company.plan = plans.DEALER
        self.company.save()
        page = self.client.get(reverse("billing"))
        self.assertContains(page, "0 of 1500 scans used this month")

    @override_settings(STRIPE_PRICE_RESTAURANT="")
    def test_a_plan_without_a_stripe_price_is_not_offered(self):
        page = self.client.get(reverse("billing"))
        self.assertContains(page, "$99 / month")
        self.assertNotContains(page, "$29 / month")

    @override_settings(STRIPE_SECRET_KEY="")
    def test_without_stripe_the_page_says_so(self):
        self.assertContains(self.client.get(reverse("billing")), "Online payment is not set up yet")

    def test_choosing_a_plan_starts_stripe_checkout_for_this_company(self):
        fake = mock.MagicMock()
        fake.v1.checkout.sessions.create.return_value = SimpleNamespace(url="https://checkout.stripe.test/s")
        with mock.patch("accounts.billing.client", return_value=fake):
            response = self.client.post(reverse("billing_checkout"), {"plan": "dealer"})
        self.assertRedirects(response, "https://checkout.stripe.test/s", fetch_redirect_response=False)
        params = fake.v1.checkout.sessions.create.call_args.kwargs["params"]
        self.assertEqual(params["line_items"], [{"price": "price_dealer", "quantity": 1}])
        self.assertEqual(params["client_reference_id"], str(self.company.pk))
        self.assertEqual(params["customer_email"], self.user.email)
        self.assertTrue(params["allow_promotion_codes"])
        self.assertEqual(params["subscription_data"]["trial_period_days"], 30)
        self.assertEqual(params["payment_method_collection"], "always")

    def test_a_business_that_has_subscribed_before_gets_no_second_trial(self):
        self.company.stripe_subscription_id, self.company.subscription_status = "sub_old", "canceled"
        self.company.save()
        fake = mock.MagicMock()
        fake.v1.checkout.sessions.create.return_value = SimpleNamespace(url="https://checkout.stripe.test/s")
        with mock.patch("accounts.billing.client", return_value=fake):
            self.client.post(reverse("billing_checkout"), {"plan": "dealer"})
        params = fake.v1.checkout.sessions.create.call_args.kwargs["params"]
        self.assertNotIn("trial_period_days", params["subscription_data"])

    def test_two_plans_are_on_sale(self):
        page = self.client.get(reverse("billing"))
        self.assertContains(page, "Starter")
        self.assertContains(page, "$49 / month")
        self.assertContains(page, "$99 / month")
        self.assertNotContains(page, "$29 / month")
        response = self.client.post(reverse("billing_checkout"), {"plan": "restaurant"}, follow=True)
        self.assertContains(response, "cannot be bought online")

    def test_moving_up_changes_the_running_subscription_instead_of_starting_another(self):
        self.company.plan, self.company.stripe_subscription_id = plans.STARTER, "sub_1"
        self.company.subscription_status = "trialing"
        self.company.save()
        fake = mock.MagicMock()
        fake.v1.subscriptions.retrieve.return_value = {
            "id": "sub_1", "metadata": {"company_id": str(self.company.pk), "plan": "starter"},
            "items": {"data": [{"id": "si_1", "price": {"id": "price_starter"}}]}}
        fake.v1.subscriptions.update.return_value = {
            "id": "sub_1", "customer": "cus_1", "status": "trialing",
            "metadata": {"company_id": str(self.company.pk), "plan": "dealer"},
            "items": {"data": [{"id": "si_1", "price": {"id": "price_dealer"}, "current_period_end": 1798761600}]}}
        with mock.patch("accounts.billing.client", return_value=fake):
            page = self.client.post(reverse("billing_checkout"), {"plan": "dealer"}, follow=True)
        fake.v1.checkout.sessions.create.assert_not_called()
        args = fake.v1.subscriptions.update.call_args
        self.assertEqual(args.args[0], "sub_1")
        self.assertEqual(args.kwargs["params"]["items"], [{"id": "si_1", "price": "price_dealer"}])
        self.company.refresh_from_db()
        self.assertEqual(self.company.plan, plans.DEALER)
        self.assertContains(page, "You are now on the Dealer plan")

    def test_the_plan_follows_the_subscription_price(self):
        from accounts.billing import _apply_subscription
        _apply_subscription({"id": "sub_7", "customer": "cus_7", "status": "active",
                             "metadata": {"company_id": str(self.company.pk), "plan": "dealer"},
                             "items": {"data": [{"price": {"id": "price_starter"}}]}})
        self.company.refresh_from_db()
        self.assertEqual(self.company.plan, plans.STARTER)

    def test_an_unknown_plan_is_refused(self):
        response = self.client.post(reverse("billing_checkout"), {"plan": "free"}, follow=True)
        self.assertContains(response, "cannot be bought online")

    def post_event(self, event):
        with mock.patch("accounts.billing.client") as fake:
            fake.return_value.construct_event.return_value = event
            fake.return_value.v1.subscriptions.retrieve.return_value = {
                "id": "sub_9", "customer": "cus_9", "status": "active",
                "metadata": {"company_id": str(self.company.pk), "plan": "dealer"},
                "items": {"data": [{"current_period_end": 1798761600}]},
            }
            return self.client.post(reverse("stripe_webhook"), data=json.dumps({}), content_type="application/json",
                                    HTTP_STRIPE_SIGNATURE="t=1,v1=x")

    def test_a_completed_checkout_moves_the_company_to_its_plan(self):
        event = SimpleNamespace(type="checkout.session.completed", data=SimpleNamespace(object={
            "client_reference_id": str(self.company.pk), "customer": "cus_9", "subscription": "sub_9"}))
        self.assertEqual(self.post_event(event).status_code, 200)
        self.company.refresh_from_db()
        self.assertEqual((self.company.plan, self.company.subscription_status), ("dealer", "active"))
        self.assertEqual(self.company.stripe_customer_id, "cus_9")
        self.assertIsNotNone(self.company.current_period_end)
        self.assertEqual(plans.included_left(self.company), 1500)

    def test_a_cancelled_subscription_returns_the_company_to_free(self):
        Company.objects.filter(pk=self.company.pk).update(plan="dealer", stripe_subscription_id="sub_9",
                                                          subscription_status="active")
        event = SimpleNamespace(type="customer.subscription.deleted", data=SimpleNamespace(object={
            "id": "sub_9", "customer": "cus_9", "status": "canceled", "metadata": {}}))
        self.post_event(event)
        self.company.refresh_from_db()
        self.assertEqual((self.company.plan, self.company.subscription_status), ("free", "canceled"))

    def test_a_bad_signature_is_rejected(self):
        with mock.patch("accounts.billing.client") as fake:
            fake.return_value.construct_event.side_effect = stripe.SignatureVerificationError("bad", "sig")
            response = self.client.post(reverse("stripe_webhook"), data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 400)


@override_settings(STRIPE_SECRET_KEY="rk_test_x", STRIPE_WEBHOOK_SECRET="whsec_real_test")
class RealStripeEventTests(TestCase):
    """Signed with the real library and parsed by it: Stripe objects, not dicts."""

    def setUp(self):
        _, self.company = make_login()

    def signed_post(self, event):
        import hashlib
        import hmac
        import time
        payload = json.dumps(event)
        ts = int(time.time())
        sig = hmac.new(b"whsec_real_test", f"{ts}.{payload}".encode(), hashlib.sha256).hexdigest()
        return self.client.post(reverse("stripe_webhook"), data=payload, content_type="application/json",
                                HTTP_STRIPE_SIGNATURE=f"t={ts},v1={sig}")

    def subscription(self, status="active"):
        return {"id": "sub_r", "object": "subscription", "customer": "cus_r", "status": status,
                "metadata": {"company_id": str(self.company.pk), "plan": "restaurant"},
                "items": {"object": "list", "data": [{"id": "si_1", "object": "subscription_item",
                                                      "current_period_end": 1798761600}]}}

    def test_a_signed_subscription_event_updates_the_plan(self):
        # The event's own copy says "past_due"; the subscription fetched from Stripe (now) is "active".
        current = stripe.Subscription.construct_from(self.subscription(), "rk_test_x")
        with mock.patch("accounts.billing.client") as fake:
            fake.return_value.construct_event.side_effect = stripe.StripeClient("rk_test_x").construct_event
            fake.return_value.v1.subscriptions.retrieve.return_value = current
            response = self.signed_post({"id": "evt_1", "object": "event", "type": "customer.subscription.updated",
                                         "data": {"object": self.subscription("past_due")}})
        fake.return_value.v1.subscriptions.retrieve.assert_called_once_with("sub_r")
        self.assertEqual(response.status_code, 200)
        self.company.refresh_from_db()
        self.assertEqual((self.company.plan, self.company.subscription_status), ("restaurant", "active"))
        self.assertEqual(self.company.current_period_end.year, 2027)

    def test_a_signed_checkout_event_fetches_the_subscription(self):
        sub = stripe.Subscription.construct_from(self.subscription(), "rk_test_x")
        with mock.patch("accounts.billing.client") as fake:
            fake.return_value.construct_event.side_effect = stripe.StripeClient("rk_test_x").construct_event
            fake.return_value.v1.subscriptions.retrieve.return_value = sub
            response = self.signed_post({"id": "evt_2", "object": "event", "type": "checkout.session.completed",
                                         "data": {"object": {"id": "cs_1", "object": "checkout.session",
                                                             "client_reference_id": str(self.company.pk),
                                                             "customer": "cus_r", "subscription": "sub_r"}}})
        self.assertEqual(response.status_code, 200)
        self.company.refresh_from_db()
        self.assertEqual((self.company.plan, self.company.stripe_customer_id), ("restaurant", "cus_r"))

    def test_a_wrongly_signed_event_is_refused(self):
        response = self.client.post(reverse("stripe_webhook"), data="{}", content_type="application/json",
                                    HTTP_STRIPE_SIGNATURE="t=1,v1=bad")
        self.assertEqual(response.status_code, 400)
