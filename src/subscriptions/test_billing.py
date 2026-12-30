import hashlib
import hmac
import json
import time
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

import stripe
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.template.loader import render_to_string
from django.test import Client, TestCase, override_settings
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

    def test_which_statuses_give_access(self):
        self.assertIsNone(self.ask())
        self.assertIsNone(self.ask("canceled", "unpaid", "incomplete", "paused"))
        self.assertEqual(self.ask("past_due"), "price_past_due")
        self.assertEqual(self.ask("canceled", "active"), "price_active")
        self.assertEqual(self.ask("trialing"), "price_trialing")


class PageTests(BillingTestCase):
    def test_pricing_cards_say_how_often_you_pay_and_what_you_save(self):
        SubscriptionPrice.objects.all().delete()
        for interval, amount in (("month", "99.99"), ("year", "1000.00")):
            SubscriptionPrice.objects.create(
                subscription=self.plan, stripe_id=f"price_{interval}",
                interval=interval, price=Decimal(amount),
            )
        response = self.client.get(reverse("pricing"))
        self.assertContains(response, "Pro Plan: Monthly")
        self.assertContains(response, "Pro Plan: Yearly")
        self.assertContains(response, "Save $199", count=1)

    def test_pricing_page_is_public(self):
        response = self.client.get(reverse("pricing"))
        self.assertContains(response, "Pro Plan")
        self.assertContains(response, "19.99")

    def test_checkout_needs_login_and_post(self):
        url = reverse("checkout", args=[self.price.id])
        self.assertIn("/accounts/login/", self.client.post(url).url)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 405)

    def checkout(self, already_subscribed=False, **create):
        self.client.force_login(self.user)
        with (
            patch("helpers.billing.has_open_subscription", return_value=already_subscribed),
            patch("helpers.billing.expire_open_checkouts") as self.expire,
            patch("helpers.billing.create_checkout_session", **create) as self.create,
        ):
            return self.client.post(reverse("checkout", args=[self.price.id]), follow=False)

    def test_checkout_sends_the_user_to_stripe(self):
        response = self.checkout(return_value="https://stripe.test/pay")
        self.assertEqual(response.url, "https://stripe.test/pay")
        self.assertEqual(self.create.call_args.kwargs["price_id"], "price_1")
        self.assertEqual(self.create.call_args.kwargs["customer_id"], "cus_1")
        self.expire.assert_called_once_with("cus_1")

    def test_cannot_buy_a_second_plan(self):
        self.assertEqual(self.checkout(already_subscribed=True).url, reverse("pricing"))
        self.create.assert_not_called()

    def test_a_price_that_is_turned_off_cannot_be_bought(self):
        SubscriptionPrice.objects.update(active=False)
        self.assertEqual(self.checkout().status_code, 404)
        self.assertNotContains(self.client.get(reverse("pricing")), "19.99")

    @patch("helpers.billing.create_customer", return_value="cus_new")
    def test_admin_user_without_a_customer_can_pay(self, mock_create_customer):
        self.customer.delete()
        with override_settings(EMAIL_IS_SET_UP=False):
            response = self.checkout(return_value="https://stripe.test/pay")
        self.assertEqual(response.url, "https://stripe.test/pay")
        self.assertEqual(self.create.call_args.kwargs["customer_id"], "cus_new")

    @override_settings(EMAIL_IS_SET_UP=True)
    @patch("helpers.billing.create_checkout_session")
    def test_unconfirmed_email_cannot_pay(self, mock_create):
        Customer.objects.filter(pk=self.customer.pk).update(stripe_id=None, init_email_confirmed=False)
        self.client.force_login(self.user)
        response = self.client.post(reverse("checkout", args=[self.price.id]))
        self.assertEqual(response.url, reverse("account_email"))
        mock_create.assert_not_called()

    def test_stripe_outage_shows_a_message(self):
        with self.assertLogs("subscriptions.views", level="ERROR"):
            self.checkout(side_effect=stripe.APIConnectionError("down"))
        self.assertContains(
            self.client.get(reverse("pricing")), "could not reach the payment service"
        )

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

    def test_home_page_shows_the_plan(self):
        self.assertContains(self.client.get(reverse("home")), "Create an account")
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("links")), "0 of 5 links used")
        UserSubs.objects.create(user=self.user, subscription=self.plan)
        self.assertContains(self.client.get(reverse("links")), "Pro Plan")

    def test_protected_page_is_closed_when_no_code_is_set(self):
        with patch("amircfe.views.VALID_CODE", ""):
            for code in ("", "abc123"):
                self.client.post("/protected/", {"code": code})
                self.assertNotIn("protected_page_allowed", self.client.session)


class ErrorPageTests(BillingTestCase):
    def test_not_found_page_has_our_header(self):
        response = self.client.get("/no-such-page/")
        self.assertContains(response, "We cannot find this page", status_code=404)

    def test_old_form_after_login_in_another_tab(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            reverse("account_logout"), HTTP_REFERER="http://testserver/accounts/logout/"
        )
        self.assertContains(response, "This page is out of date", status_code=403)
        self.assertContains(
            response, 'href="http://testserver/accounts/logout/"', status_code=403
        )

    def test_old_form_never_links_to_another_site(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse("account_logout"), HTTP_REFERER="https://evil.test/")
        self.assertNotContains(response, "evil.test", status_code=403)

    def test_server_error_page_renders(self):
        self.assertIn("Something went wrong", render_to_string("500.html"))


class StripeOutageAdminTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser("root", password="pw"))
        self.group = Group.objects.create(name="basic-group")

    def save_plan(self):
        return self.client.post(reverse("admin:subscriptions_subscription_add"), {
            "name": "Basic", "active": "on", "groups": [self.group.pk],
            "permissions": [Permission.objects.get(codename="basic").pk],
            "subscriptionprice_set-TOTAL_FORMS": 1, "subscriptionprice_set-INITIAL_FORMS": 0,
            "subscriptionprice_set-0-interval": "month", "subscriptionprice_set-0-price": "5.00",
            "subscriptionprice_set-0-active": "on",
        }, follow=True)

    @patch("helpers.billing.create_price", return_value="price_2")
    @patch("helpers.billing.create_product", return_value="prod_2")
    def test_saving_a_plan_creates_it_in_stripe_and_sets_up_the_group(self, product, price):
        self.save_plan()
        plan = Subscription.objects.get(name="Basic")
        self.assertEqual(plan.stripe_id, "prod_2")
        self.assertEqual(product.call_args.kwargs["metadata"], {"subscription_plan_id": plan.id})
        self.assertEqual(price.call_args.kwargs["unit_amount"], 500)
        self.assertEqual(plan.subscriptionprice_set.get().stripe_id, "price_2")
        self.assertEqual(self.group.permissions.get().codename, "basic")

    @patch("helpers.billing.create_product", side_effect=stripe.APIConnectionError("down"))
    def test_stripe_outage_keeps_the_plan_and_warns(self, product):
        with self.assertLogs("subscriptions.models", level="ERROR"):
            response = self.save_plan()
        self.assertContains(response, "Save again to retry")
        self.assertIsNone(Subscription.objects.get(name="Basic").stripe_id)

    def test_amount_of_a_stripe_price_cannot_change(self):
        self.price.refresh_from_db()
        self.price.full_clean()
        self.price.price = "29.99"
        with self.assertRaises(ValidationError):
            self.price.full_clean()


class SetPricesTests(BillingTestCase):
    def run_command(self):
        out = StringIO()
        call_command("set_prices", "Pro Plan", "--month", "10", "--year", "100", stdout=out)
        return out.getvalue()

    def active(self):
        return sorted(
            SubscriptionPrice.objects.filter(active=True).values_list("interval", "price")
        )

    @patch("helpers.billing.create_price", side_effect=["price_m", "price_y"])
    def test_new_prices_replace_the_old_one(self, mock_create):
        self.assertIn("Turned off 1", self.run_command())
        self.assertEqual(self.active(), [("month", Decimal("10")), ("year", Decimal("100"))])
        # Someone may still be paying the old price, so it must stay in the table.
        self.assertTrue(SubscriptionPrice.objects.filter(stripe_id="price_1", active=False).exists())

    @patch("helpers.billing.create_price", side_effect=["price_m", "price_y"])
    def test_running_it_twice_changes_nothing(self, mock_create):
        self.run_command()
        self.assertIn("Turned off 0", self.run_command())
        self.assertEqual(mock_create.call_count, 2)
        self.assertEqual(SubscriptionPrice.objects.count(), 3)

    @patch("helpers.billing.create_price", side_effect=stripe.APIConnectionError("down"))
    def test_old_price_stays_when_stripe_is_down(self, mock_create):
        with self.assertLogs("subscriptions.models", level="ERROR"), self.assertRaises(CommandError):
            self.run_command()
        self.assertEqual(self.active(), [("month", Decimal("19.99"))])
