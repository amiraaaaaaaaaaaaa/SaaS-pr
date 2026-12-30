import hashlib
import hmac
import json
import time
from io import StringIO
from unittest.mock import patch

import stripe
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

import helpers.billing
from customers.models import Customer

from .models import Subscription, SubscriptionPrice, UserSubs

User = get_user_model()
SECRET = "whsec_test"


# The production storage needs collectstatic to run first; tests don't.
@override_settings(STORAGES={
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class BillingTestCase(TestCase):
    """One user, one Pro plan. No test here talks to the real Stripe."""

    def setUp(self):
        self.user = User.objects.create_user("alice", email="alice@example.com", password="pw")
        self.customer = Customer.objects.create(
            user=self.user, stripe_id="cus_1", init_email="alice@example.com",
            init_email_confirmed=True,
        )
        self.plan = Subscription.objects.create(name="Pro Plan", stripe_id="prod_1")
        self.plan.groups.add(Group.objects.create(name="pro-group"))
        self.plan.permissions.set(Permission.objects.filter(codename="pro"))
        self.price = SubscriptionPrice.objects.create(
            subscription=self.plan, stripe_id="price_1", price="19.99"
        )
        call_command("sync_subs", stdout=StringIO())


class WebhookTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        secret = patch("helpers.billing.STRIPE_WEBHOOK_SECRET", SECRET)
        secret.start()
        self.addCleanup(secret.stop)
        # What Stripe answers when we ask about this customer.
        active_price = patch("helpers.billing.get_active_price_id")
        self.stripe_says = active_price.start()
        self.addCleanup(active_price.stop)

    def send(self, event_type="customer.subscription.updated", secret=SECRET, customer="cus_1"):
        body = json.dumps({
            "id": "evt_1", "object": "event", "type": event_type,
            "data": {"object": {"object": "subscription", "customer": customer}},
        })
        now = int(time.time())
        signature = hmac.new(secret.encode(), f"{now}.{body}".encode(), hashlib.sha256).hexdigest()
        return self.client.post(
            reverse("stripe_webhook"), body, content_type="application/json",
            headers={"Stripe-Signature": f"t={now},v1={signature}"},
        )

    def has_pro(self):
        # Load the user again: Django caches permissions on the object.
        return User.objects.get(pk=self.user.pk).has_perm("subscriptions.pro")

    def test_paying_gives_access(self):
        self.stripe_says.return_value = "price_1"
        self.assertFalse(self.has_pro())
        self.assertEqual(self.send("checkout.session.completed").status_code, 200)
        self.assertTrue(self.has_pro())

    def test_cancelling_removes_access(self):
        self.stripe_says.return_value = "price_1"
        self.send()
        self.stripe_says.return_value = None
        self.send("customer.subscription.deleted")
        self.assertFalse(self.has_pro())

    def test_same_event_twice_changes_nothing(self):
        self.stripe_says.return_value = "price_1"
        self.send()
        self.send()
        self.assertEqual(UserSubs.objects.filter(user=self.user).count(), 1)
        self.assertTrue(self.has_pro())

    def test_late_event_cannot_bring_back_a_cancelled_plan(self):
        self.stripe_says.return_value = None  # already cancelled in Stripe
        self.send("customer.subscription.created")
        self.assertFalse(self.has_pro())

    def test_forged_signature_is_rejected(self):
        self.stripe_says.return_value = "price_1"
        with self.assertLogs("subscriptions.views", level="WARNING"):
            response = self.send(secret="whsec_attacker")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.has_pro())

    def test_missing_secret_rejects_everything(self):
        """Without the guard, an attacker could sign with an empty secret."""
        with patch("helpers.billing.STRIPE_WEBHOOK_SECRET", ""):
            with self.assertLogs("subscriptions.views", level="WARNING"):
                self.assertEqual(self.send(secret="").status_code, 400)
        self.stripe_says.assert_not_called()

    def test_unknown_customer_and_unknown_price_do_not_crash(self):
        self.stripe_says.return_value = "price_unknown"
        with self.assertLogs("subscriptions.services", level="WARNING"):
            self.assertEqual(self.send(customer="cus_unknown").status_code, 200)
            self.assertEqual(self.send().status_code, 200)
        self.assertFalse(self.has_pro())

    def test_event_without_a_customer_gives_nobody_access(self):
        Customer.objects.filter(pk=self.customer.pk).update(stripe_id=None)
        self.stripe_says.return_value = "price_1"
        self.assertEqual(self.send(customer=None).status_code, 200)
        self.assertFalse(self.has_pro())

    def test_other_events_are_ignored(self):
        self.assertEqual(self.send("invoice.created").status_code, 200)
        self.stripe_says.assert_not_called()


class ActivePriceTests(TestCase):
    def ask(self, *statuses):
        data = [
            {"object": "subscription", "status": s,
             "items": {"object": "list", "data": [{"price": {"id": f"price_{s}"}}]}}
            for s in statuses
        ]
        answer = stripe.ListObject.construct_from({"object": "list", "data": data}, "sk_test_x")
        with patch("stripe.Subscription.list", return_value=answer):

            return helpers.billing.get_active_price_id("cus_1")

    def test_only_active_and_trialing_count(self):
        self.assertIsNone(self.ask())
        self.assertIsNone(self.ask("canceled", "past_due", "unpaid", "incomplete"))
        self.assertEqual(self.ask("canceled", "active"), "price_active")
        self.assertEqual(self.ask("trialing"), "price_trialing")


class PageTests(BillingTestCase):
    def test_pricing_page_is_public(self):
        response = self.client.get(reverse("pricing"))
        self.assertContains(response, "Pro Plan")
        self.assertContains(response, "19.99")

    def test_checkout_needs_login_and_post(self):
        url = reverse("checkout", args=[self.price.id])
        self.assertIn("/accounts/login/", self.client.post(url).url)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 405)

    @patch("helpers.billing.create_checkout_session", return_value="https://stripe.test/pay")
    def test_checkout_sends_the_user_to_stripe(self, mock_create):
        self.client.force_login(self.user)
        response = self.client.post(reverse("checkout", args=[self.price.id]))
        self.assertEqual(response.url, "https://stripe.test/pay")
        self.assertEqual(mock_create.call_args.kwargs["price_id"], "price_1")
        self.assertEqual(mock_create.call_args.kwargs["customer_id"], "cus_1")

    @patch("helpers.billing.create_checkout_session")
    def test_cannot_buy_a_second_plan(self, mock_create):
        UserSubs.objects.create(user=self.user, subscription=self.plan)
        self.client.force_login(self.user)
        self.client.post(reverse("checkout", args=[self.price.id]))
        mock_create.assert_not_called()

    @patch("helpers.billing.create_checkout_session")
    def test_unconfirmed_email_cannot_pay(self, mock_create):
        Customer.objects.filter(pk=self.customer.pk).update(stripe_id=None, init_email_confirmed=False)
        self.client.force_login(self.user)
        response = self.client.post(reverse("checkout", args=[self.price.id]))
        self.assertEqual(response.url, reverse("account_email"))
        mock_create.assert_not_called()

    @patch("helpers.billing.create_checkout_session", side_effect=stripe.APIConnectionError("down"))
    def test_stripe_outage_shows_a_message(self, mock_create):
        self.client.force_login(self.user)
        with self.assertLogs("subscriptions.views", level="ERROR"):
            response = self.client.post(reverse("checkout", args=[self.price.id]), follow=True)
        self.assertContains(response, "could not reach the payment service")

    def test_success_page_does_not_give_access(self):
        self.client.force_login(self.user)
        self.client.get(reverse("checkout_success"))
        self.assertFalse(UserSubs.objects.filter(user=self.user).exists())

    @patch("helpers.billing.create_portal_session", return_value="https://stripe.test/portal")
    def test_billing_portal(self, mock_create):
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(reverse("billing_portal")).url, "https://stripe.test/portal")

    def test_pro_page(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("pro_only")).url, reverse("pricing"))
        UserSubs.objects.create(user=self.user, subscription=self.plan)
        self.assertEqual(self.client.get(reverse("pro_only")).status_code, 200)
