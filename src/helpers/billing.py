import logging

import stripe
from decouple import config

logger = logging.getLogger(__name__)

DJANGO_DEBUG = config("DJANGO_DEBUG", default = False, cast = bool)
STRIPE_SECRET_KEY = config("STRIPE_SECRET_KEY", default = "", cast = str)
STRIPE_WEBHOOK_SECRET = config("STRIPE_WEBHOOK_SECRET", default = "", cast = str)

# A live key on a dev machine can move real money, so refuse to start.
if "sk_live" in STRIPE_SECRET_KEY and DJANGO_DEBUG:
    raise ValueError(
        "Refusing to start: a LIVE Stripe key is configured with DJANGO_DEBUG=1. "
        "Use an sk_test key for local development."
    )

# A test key in production is wrong but harmless -- billing simply isn't real.
# Warn loudly instead of raising, which used to take the whole site down at
# import time and left gunicorn unable to boot.
if "sk_test" in STRIPE_SECRET_KEY and not DJANGO_DEBUG:
    logger.warning(
        "Running with DJANGO_DEBUG=0 but a TEST Stripe key -- payments are not real. "
        "Set a live key before taking real customers."
    )


stripe.api_key = STRIPE_SECRET_KEY
def create_customer(name="",
                    email="",
                    metadata=None,
                    raw=False):
    response = stripe.Customer.create(
        name=name,
        email=email,
        metadata=metadata or {},
    )
    if raw:
        return response
    stripe_id = response.id
    return stripe_id


def create_product(name="",
                    metadata=None,
                    raw=False):
    response = stripe.Product.create(
        name=name,
        metadata=metadata or {},
    )
    if raw:
        return response
    stripe_id = response.id
    return stripe_id


def create_price(
                currency = "usd",
                unit_amount = 9999,
                interval = "month",
                product = None,
                metadata = None,
                raw=False):
    if product is None:
        return None
    response =  stripe.Price.create(
                currency = currency,
                unit_amount = unit_amount,
                recurring = {"interval" : interval},
                product = product,
                metadata = metadata or {},
            )
    if raw:
        return response
    stripe_id = response.id
    return stripe_id


# Past due: a renewal failed and Stripe is still retrying the card, so the user
# keeps access until Stripe gives up and changes the status.
ACCESS_STATUSES = ("active", "trialing", "past_due")
# Subscriptions that are over. With any other status, buying again is a mistake.
ENDED_STATUSES = ("canceled", "incomplete_expired")


def create_checkout_session(customer_id, price_id, success_url, cancel_url):
    """Return the URL of a Stripe-hosted payment page for one subscription."""
    session = stripe.checkout.Session.create(
        mode="subscription",
        customer=customer_id,
        line_items=[{"price": price_id, "quantity": 1}],
        success_url=success_url,
        cancel_url=cancel_url,
    )
    return session.url


def create_portal_session(customer_id, return_url):
    """Return the URL of the Stripe page where a customer manages their plan."""
    session = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=return_url,
    )
    return session.url


def get_active_price_id(customer_id):
    """Ask Stripe which price this customer is subscribed to right now.

    Returns None if they have no subscription that should give access.
    """
    subscriptions = stripe.Subscription.list(customer=customer_id, status="all", limit=100)
    for subscription in subscriptions.data:
        if subscription.status in ACCESS_STATUSES:
            # ["items"], not .items: StripeObject may treat .items as a method.
            return subscription["items"].data[0].price.id
    return None


def has_open_subscription(customer_id):
    subscriptions = stripe.Subscription.list(customer=customer_id, status="all", limit=100)
    return any(s.status not in ENDED_STATUSES for s in subscriptions.data)


def expire_open_checkouts(customer_id):
    """Close payment pages left open in other tabs, so nobody pays twice."""
    sessions = stripe.checkout.Session.list(customer=customer_id, status="open", limit=100)
    for session in sessions.data:
        stripe.checkout.Session.expire(session.id)


def read_webhook_event(payload, signature):
    """Check that a webhook really came from Stripe, then return the event."""
    if not STRIPE_WEBHOOK_SECRET:
        # An empty secret is one that anybody can sign with.
        raise ValueError("STRIPE_WEBHOOK_SECRET is not set")
    return stripe.Webhook.construct_event(payload, signature, STRIPE_WEBHOOK_SECRET)
