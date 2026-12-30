import logging

from django.db import transaction

import helpers.billing
from customers.models import Customer

from .models import SubscriptionPrice, UserSubs

logger = logging.getLogger(__name__)


@transaction.atomic
def sync_customer_subscription(stripe_customer_id):
    """Make our database match what Stripe says about one customer.

    Webhooks can arrive twice or in the wrong order, so we never trust the
    details inside them. We ask Stripe for the current state instead, which
    makes this safe to run any number of times.
    """
    # Guest payments have no customer. Django would read stripe_id=None as "any
    # customer without a Stripe id", so stop here.
    if not stripe_customer_id:
        return

    # The row lock makes two webhooks for one customer run one after the other.
    customer = (
        Customer.objects.select_for_update().filter(stripe_id=stripe_customer_id).first()
    )
    if customer is None:
        logger.warning("No customer with Stripe id %s", stripe_customer_id)
        return

    price_id = helpers.billing.get_active_price_id(stripe_customer_id)
    if price_id is None:
        user_sub = UserSubs.objects.filter(user_id=customer.user_id).first()
        if user_sub is not None:
            user_sub.active = False
            user_sub.save()
        return

    price = SubscriptionPrice.objects.filter(stripe_id=price_id).first()
    if price is None or price.subscription is None:
        logger.error("Stripe price %s does not match any plan", price_id)
        return

    # Saving UserSubs also updates the user's groups (see models.py).
    UserSubs.objects.update_or_create(
        user_id=customer.user_id,
        defaults={"subscription": price.subscription, "active": True},
    )
