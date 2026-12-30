from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

from subscriptions.models import Subscription, SubscriptionPrice


class Command(BaseCommand):
    help = (
        "Set the prices of a plan. Stripe prices cannot be edited, so this adds "
        "new ones and turns the old ones off. Safe to run twice."
    )

    def add_arguments(self, parser):
        parser.add_argument("plan", help='The name of the plan, for example "Pro Plan"')
        parser.add_argument("--month", type=Decimal, required=True)
        parser.add_argument("--year", type=Decimal, required=True)

    def handle(self, *args, **options):
        plans = Subscription.objects.filter(name=options["plan"], active=True)
        if len(plans) != 1:
            raise CommandError(f"Found {len(plans)} active plans with this name, need 1.")

        keep = []
        for interval in ("month", "year"):
            amount = options[interval]
            wanted = {"subscription": plans[0], "interval": interval, "price": amount}
            price = SubscriptionPrice.objects.filter(**wanted).order_by("-active", "id").first()
            price = price or SubscriptionPrice(**wanted, active=False)
            price.save()  # creates it in Stripe if it is not there yet
            if not price.stripe_id:
                # The old prices are still on, so the site keeps selling.
                raise CommandError("Stripe did not create the price. Nothing was changed.")
            keep.append(price.pk)

        SubscriptionPrice.objects.filter(pk__in=keep).update(active=True)
        old = SubscriptionPrice.objects.filter(subscription=plans[0], active=True).exclude(pk__in=keep)
        turned_off = old.update(active=False)
        self.stdout.write(f"{plans[0].name}: ${options['month']} a month, ${options['year']} a year.")
        self.stdout.write(f"Turned off {turned_off} old price(s).")
