from django.conf import settings

import helpers.billing


def site_status(request):
    """What is switched on, so that pages do not promise what cannot happen."""
    return {
        "email_is_set_up": settings.EMAIL_IS_SET_UP,
        "payments_are_live": helpers.billing.STRIPE_SECRET_KEY.startswith(("sk_live", "rk_live")),
    }
