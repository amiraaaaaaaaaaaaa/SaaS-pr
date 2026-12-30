"""The rules of the product: who can do what, and how clicks are counted."""
import re
from datetime import timedelta
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.utils import timezone

from .models import Click, Link

FREE_LINKS = 5
CHART_DAYS = 30

# Chat apps open a link to show a preview, and search engines crawl it. Those
# are not people. This list catches the honest ones, not all of them.
BOTS = re.compile(r"bot|crawl|spider|preview|facebookexternalhit|whatsapp", re.IGNORECASE)


class LinkLimitReached(Exception):
    pass


def is_pro(user):
    return user.has_perm("subscriptions.pro")


@transaction.atomic
def create_link(user, target):
    # Lock the user first. Without it, two requests at the same moment could both
    # count 4 links and both add one.
    get_user_model().objects.select_for_update().get(pk=user.pk)
    if not is_pro(user) and Link.objects.filter(owner=user).count() >= FREE_LINKS:
        raise LinkLimitReached
    return Link.objects.create(owner=user, target=target)


def record_click(link, user_agent, referrer):
    if BOTS.search(user_agent):
        return
    try:
        source = urlsplit(referrer).hostname or ""
    except ValueError:  # the browser can send anything
        source = ""
    Click.objects.create(link=link, source=source.removeprefix("www.")[:255])


def clicks_per_day(link):
    """The last 30 days, oldest first, with a 0 for days without clicks."""
    today = timezone.now().date()
    first = today - timedelta(days=CHART_DAYS - 1)
    counts = dict(
        link.clicks.filter(created_at__date__gte=first)
        .annotate(day=TruncDate("created_at"))
        .values_list("day")
        .annotate(total=Count("id"))
    )
    days = [first + timedelta(days=n) for n in range(CHART_DAYS)]
    highest = max(counts.values(), default=0)
    return [
        {
            "day": day,
            "total": counts.get(day, 0),
            "height": round(counts.get(day, 0) * 100 / highest) if highest else 0,
        }
        for day in days
    ]


def top_sources(link, limit=5):
    return list(
        link.clicks.values("source").annotate(total=Count("id")).order_by("-total", "source")[:limit]
    )
