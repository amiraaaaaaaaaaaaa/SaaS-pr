import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import Group, Permission
from django.conf import settings
from django.db.models.signals import post_save
import stripe

import helpers.billing


logger = logging.getLogger(__name__)

User = settings.AUTH_USER_MODEL
ALLOW_CUSTOM_GROUPS = True

SUBSCRIPTION_PERMISSIONS = [
            ("advanced", "Advances Perm"), #subscriptions.advanced
            ("pro", "Pro Perm"), #Pro
            ("basic", "Basic Perm") #Basic
        ]


class Subscription(models.Model):
    """
    Subscription = Stripe Product
    """
    name = models.CharField(max_length=120)
    groups = models.ManyToManyField(Group)
    active = models.BooleanField(default=True)
    permissions = models.ManyToManyField(Permission, limit_choices_to={"content_type__app_label" : "subscriptions",
                                                                      "codename__in" :[x[0] for x in
                                                                      SUBSCRIPTION_PERMISSIONS]})
    stripe_id = models.CharField(max_length=120, null=True,
    blank=True)

    class Meta:
        permissions = SUBSCRIPTION_PERMISSIONS



    def save(self, *args, **kwargs):
        # Save first: a new plan has no id to send to Stripe until then.
        super().save(*args,**kwargs)
        if not self.stripe_id:
            # If Stripe is down, the plan is kept and the next save tries again.
            try:
                self.stripe_id = helpers.billing.create_product(
                    name = self.name,
                    metadata={"subscription_plan_id": self.id,
                              },
                    raw=False,
                )
            except stripe.StripeError:
                logger.exception("Could not create a Stripe product for plan %s", self.id)
                return
            super().save(update_fields=["stripe_id"])

    def push_permissions_to_groups(self):
        """Users get a plan's permissions through its groups."""
        for group in self.groups.all():
            group.permissions.set(self.permissions.all())

    def __str__(self):
        return f"{self.name}"


class SubscriptionPrice(models.Model):
    """
    Subscription Price = Stripe Price
    """
    class IntervalChoices(models.TextChoices):
        MONTHLY = "month", "Monthly"
        YEARLY = "year", "Yearly"
    subscription = models.ForeignKey(Subscription, on_delete=models.SET_NULL, null=True, blank=True)
    stripe_id = models.CharField(max_length=120, null=True,
    blank=True)
    interval  = models.CharField(max_length=120,
                                 default = IntervalChoices.MONTHLY,
                                 choices = IntervalChoices.choices)

    price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("99.99"))
    # Turn a price off instead of deleting it: people may still be paying it.
    active = models.BooleanField(default=True)



    @property
    def stripe_currency(self):
        return "usd"


    @property
    def stripe_price(self):
        """
        remove decimal_purposes
        """
        # Stripe wants an integer number of cents, not a Decimal.
        return int(self.price * 100)



    @property
    def product_stripe_id(self):
        if not self.subscription:
            return None
        return self.subscription.stripe_id

    def clean(self):
        """Stripe does not allow changing the amount of a price. Without this
        check the site would show one amount and Stripe would charge another."""
        if not self.stripe_id:
            return
        saved = SubscriptionPrice.objects.get(pk=self.pk)
        if (saved.price, saved.interval) != (self.price, self.interval):
            raise ValidationError(
                "This price already exists in Stripe. Turn it off and add a new one."
            )

    def save(self,*args,**kwargs):
        super().save(*args,**kwargs)
        if (not self.stripe_id and
                self.product_stripe_id is not None):
            try:
                self.stripe_id = helpers.billing.create_price(
                    currency=self.stripe_currency,
                    unit_amount=self.stripe_price,
                    interval = self.interval,
                    product= self.product_stripe_id,
                    metadata={
                        "subscription_plan_price_id" : self.id
                    },
                    raw = False
                )
            except stripe.StripeError:
                logger.exception("Could not create a Stripe price for %s", self.id)
                return
            super().save(update_fields=["stripe_id"])



    def __str__(self):
        return f"{self.subscription} - {self.interval}"


class UserSubs(models.Model):
    user = models.OneToOneField(User, on_delete = models.CASCADE)
    subscription = models.ForeignKey(Subscription, on_delete=models.SET_NULL, null=True, blank=True)
    active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.user} - {self.subscription}"


def user_sub_post_save(sender, instance, *args, **kwargs):
    user = instance.user
    # An inactive subscription gives no access, same as having none.
    subscription_obj = instance.subscription if instance.active else None

    groups_ids = []
    if subscription_obj is not None:
        groups_ids = list(subscription_obj.groups.values_list("id", flat=True))

    if not ALLOW_CUSTOM_GROUPS:
        user.groups.set(groups_ids)
        return

    # Keep any group the user was given by hand, but drop groups that belong to
    # a *different* subscription -- those are managed here, not custom.
    other_subs_qs = Subscription.objects.all()
    if subscription_obj is not None:
        other_subs_qs = other_subs_qs.exclude(id=subscription_obj.id)
    managed_elsewhere = set(other_subs_qs.values_list("groups__id", flat=True))
    managed_elsewhere.discard(None)

    current_groups = set(user.groups.values_list("id", flat=True))
    custom_groups = current_groups - managed_elsewhere
    user.groups.set(list(set(groups_ids) | custom_groups))


post_save.connect(user_sub_post_save, sender = UserSubs)
