import logging

import stripe
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

import helpers.billing
from customers.models import Customer
from links.services import FREE_LINKS

from .models import SubscriptionPrice, UserSubs
from .services import sync_customer_subscription

logger = logging.getLogger(__name__)

SUBSCRIPTION_EVENTS = {
    "checkout.session.completed",
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
}


def add_yearly_savings(prices):
    """Set price.saving: whole dollars saved by paying yearly, or 0."""
    monthly = {p.subscription_id: p.price for p in prices if p.interval == "month"}
    for price in prices:
        price.saving = 0
        if price.interval == "year" and price.subscription_id in monthly:
            price.saving = max(0, int(monthly[price.subscription_id] * 12 - price.price))


def pricing_view(request):
    prices = list(
        SubscriptionPrice.objects.filter(
            active=True, subscription__active=True, stripe_id__isnull=False
        )
        .select_related("subscription")
        .order_by("price")
    )
    add_yearly_savings(prices)
    current = None
    if request.user.is_authenticated:
        current = UserSubs.objects.filter(
            user=request.user, active=True, subscription__isnull=False
        ).select_related("subscription").first()
    has_billing = request.user.is_authenticated and Customer.objects.filter(
        user=request.user, stripe_id__isnull=False
    ).exists()
    return render(request, "subscriptions/pricing.html", {
        "prices": prices, "current": current, "has_billing": has_billing,
        "free_links": FREE_LINKS,
    })


@login_required
@require_POST
def checkout_view(request, price_id):
    price = get_object_or_404(
        SubscriptionPrice,
        id=price_id, active=True, subscription__active=True, stripe_id__isnull=False,
    )
    # Users made with createsuperuser never went through signup: add them here.
    customer, _ = Customer.objects.get_or_create(
        user=request.user, defaults={"init_email": request.user.email},
    )
    if not customer.stripe_id:
        customer.save()  # tries Stripe again if it was down when they signed up
    if not customer.stripe_id:
        if not customer.init_email:
            messages.error(request, "Your account has no email address for billing.")
            return redirect("pricing")
        if settings.EMAIL_IS_SET_UP and not customer.init_email_confirmed:
            messages.error(request, "Please confirm your email address before you subscribe.")
            return redirect("account_email")
        messages.error(request, "We could not reach the payment service. Please try again.")
        return redirect("pricing")

    try:
        # Someone who already pays should change their plan, not buy a second one.
        # Ask Stripe, because our copy can be a few seconds behind.
        if helpers.billing.has_open_subscription(customer.stripe_id):
            messages.error(request, "You already have a plan. Use Manage billing to change it.")
            return redirect("pricing")
        helpers.billing.expire_open_checkouts(customer.stripe_id)
        url = helpers.billing.create_checkout_session(
            customer_id=customer.stripe_id,
            price_id=price.stripe_id,
            success_url=request.build_absolute_uri(reverse("checkout_success")),
            cancel_url=request.build_absolute_uri(reverse("pricing")),
        )
    except stripe.StripeError:
        logger.exception("Checkout failed for user %s", request.user.id)
        messages.error(request, "We could not reach the payment service. Please try again.")
        return redirect("pricing")
    return redirect(url)


@login_required
def checkout_success_view(request):
    # Anyone can open this URL, so it must not give access. The webhook does.
    messages.success(request, "Thank you! Your plan will be active in a few seconds.")
    return redirect("pricing")


@login_required
@require_POST
def billing_portal_view(request):
    customer = get_object_or_404(Customer, user=request.user, stripe_id__isnull=False)
    try:
        url = helpers.billing.create_portal_session(
            customer_id=customer.stripe_id,
            return_url=request.build_absolute_uri(reverse("pricing")),
        )
    except stripe.StripeError:
        logger.exception("Billing portal failed for user %s", request.user.id)
        messages.error(request, "We could not reach the payment service. Please try again.")
        return redirect("pricing")
    return redirect(url)


# Stripe has no CSRF token. The signature check protects this view instead.
@csrf_exempt
@require_POST
def stripe_webhook_view(request):
    try:
        event = helpers.billing.read_webhook_event(
            request.body, request.headers.get("Stripe-Signature", "")
        )
    except (ValueError, stripe.SignatureVerificationError):
        logger.warning("Rejected a webhook that did not pass the signature check")
        return HttpResponse(status=400)

    if event.type in SUBSCRIPTION_EVENTS:
        # If this raises, Django answers 500 and Stripe sends the event again.
        sync_customer_subscription(event.data.object.customer)
    return HttpResponse(status=200)
