import secrets

from django.conf import settings
from django.core.validators import URLValidator
from django.db import models
from django.urls import reverse

# No 0/O or 1/l/I: people sometimes type a short link by hand.
CODE_LETTERS = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 6


def new_code():
    # secrets, not random: nobody should guess the next person's link.
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))


class Link(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="links"
    )
    # unique=True also creates the index that makes every redirect fast.
    code = models.CharField(max_length=12, unique=True, default=new_code, editable=False)
    # Only web addresses. A javascript: or ftp: link must never get in.
    target = models.URLField(max_length=2000, validators=[URLValidator(schemes=["http", "https"])])
    created_at = models.DateTimeField(auto_now_add=True)
    # For the admin: turn off a link that leads to a scam.
    blocked = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.code} -> {self.target[:60]}"

    def get_absolute_url(self):
        return reverse("link_stats", args=[self.code])


class Click(models.Model):
    """One visit through a short link. No IP address: we do not need it."""

    link = models.ForeignKey(Link, on_delete=models.CASCADE, related_name="clicks")
    created_at = models.DateTimeField(auto_now_add=True)
    # Only the site name, such as "t.me". Empty when the browser did not say.
    source = models.CharField(max_length=255, blank=True)

    class Meta:
        # The chart asks for one link's clicks in a date range.
        indexes = [models.Index(fields=["link", "created_at"])]

    def __str__(self):
        return f"{self.link_id} at {self.created_at}"
