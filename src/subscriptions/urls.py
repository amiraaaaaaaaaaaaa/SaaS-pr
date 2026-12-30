from django.urls import path

from . import views

urlpatterns = [
    path("pricing/", views.pricing_view, name="pricing"),
    path("checkout/success/", views.checkout_success_view, name="checkout_success"),
    path("checkout/<int:price_id>/", views.checkout_view, name="checkout"),
    path("billing/", views.billing_portal_view, name="billing_portal"),
    path("webhooks/stripe/", views.stripe_webhook_view, name="stripe_webhook"),
]
