from decouple import config
from django.contrib import messages
from django.shortcuts import redirect, render
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from subscriptions.models import UserSubs
from visits.models import PageVisit
from django.conf import settings

LOGIN_URL = settings.LOGIN_URL


def home_view(request, *args, **kwargs):
    return about_view(request, *args, **kwargs)


def about_view(request, *args, **kwargs):
    PageVisit.objects.create(path=request.path)

    total_count = PageVisit.objects.count()
    page_count = PageVisit.objects.filter(path=request.path).count()
    percent = (page_count * 100) / total_count if total_count else 0

    current = None
    if request.user.is_authenticated:
        current = UserSubs.objects.filter(
            user=request.user, active=True, subscription__isnull=False
        ).select_related("subscription").first()

    my_context = {
        "page_title": "Home",
        "current": current,
        "percent": percent,
        "page_visit_count": page_count,
        "total_visit_count": total_count,
    }
    return render(request, "home.html", my_context)


VALID_CODE = config("PROTECTED_PAGE_CODE", cast=str, default="")

def pw_protected_view(request, *args, **kwargs):
    is_allowed = request.session.get('protected_page_allowed') or 0
    if request.method == "POST":
        user_pw_sent = request.POST.get("code") or None
        # With no code configured, nobody gets in.
        if VALID_CODE and user_pw_sent == VALID_CODE:
            is_allowed = 1
            request.session['protected_page_allowed'] = is_allowed
    if  is_allowed:
        return render(request, "protected/view.html",{})
    return render(request, "protected/entry.html",{})


@login_required
def user_only_view(request,*args, **kwargs):
    return render(request, "protected/user-only.html")

@staff_member_required(login_url=LOGIN_URL)
def staff_only_view(request, *args, **kwargs):
    return render(request, "protected/user-only.html")


@login_required
def pro_only_view(request, *args, **kwargs):
    if not request.user.has_perm("subscriptions.pro"):
        messages.error(request, "This page is for the Pro plan.")
        return redirect("pricing")
    return render(request, "protected/pro.html")


def csrf_failure_view(request, reason=""):
    """Logging in replaces the CSRF token, so a form opened before that in
    another tab stops working. Explain it instead of Django's bare 403 page."""
    came_from = request.META.get("HTTP_REFERER", "")
    is_ours = url_has_allowed_host_and_scheme(
        came_from, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )
    context = {"retry_url": came_from if is_ours else reverse("home")}
    return render(request, "403_csrf.html", context, status=403)
