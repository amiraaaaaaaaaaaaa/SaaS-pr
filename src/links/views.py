from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST, require_safe
import segno

from subscriptions.models import UserSubs

from . import services
from .forms import LinkForm
from .models import Link


LINKS_PER_PAGE = 20


def short_url(request, link):
    return request.build_absolute_uri(reverse("go", args=[link.code]))


@login_required
def dashboard_view(request):
    form = LinkForm(request.POST or None, own_host=request.get_host())
    if request.method == "POST" and form.is_valid():
        try:
            link = services.create_link(request.user, form.cleaned_data["target"])
        except services.LinkLimitReached:
            messages.error(request, "You have used all your free links. Pro has no limit.")
            return redirect("links")
        messages.success(request, "Your short link is ready.")
        return redirect(link)

    # Counting drops the model's default order, so ask for it again.
    newest_first = request.user.links.annotate(total=Count("clicks")).order_by("-created_at", "-id")
    page = Paginator(newest_first, LINKS_PER_PAGE).get_page(request.GET.get("page"))
    for link in page:
        link.short = short_url(request, link)
        link.label = link.short.split("://")[1]
    current = UserSubs.objects.filter(
        user=request.user, active=True, subscription__isnull=False
    ).select_related("subscription").first()
    pro = services.is_pro(request.user)
    used = page.paginator.count
    return render(request, "links/dashboard.html", {
        "form": form, "links": page, "current": current, "is_pro": pro,
        "free_links": services.FREE_LINKS,
        "used": f"{used} of {services.FREE_LINKS} links used",
        "can_add": pro or used < services.FREE_LINKS,
    })


@login_required
@require_GET
def link_stats_view(request, code):
    # owner= in the query: other people's links look like they do not exist.
    link = get_object_or_404(Link, code=code, owner=request.user)
    short = short_url(request, link)
    context = {
        "link": link, "short": short, "label": short.split("://")[1],
        "total": link.clicks.count(), "is_pro": services.is_pro(request.user),
    }
    if context["is_pro"]:
        days = services.clicks_per_day(link)
        context.update({
            "days": days,
            "highest": max(day["total"] for day in days),
            "recent": sum(day["total"] for day in days),
            "sources": services.top_sources(link),
        })
    return render(request, "links/stats.html", context)


@login_required
@require_GET
def link_qr_view(request, code):
    link = get_object_or_404(Link, code=code, owner=request.user)
    if not services.is_pro(request.user):
        messages.error(request, "QR codes are part of the Pro plan.")
        return redirect("pricing")
    response = HttpResponse(content_type="image/svg+xml")
    segno.make(short_url(request, link), error="m").save(response, kind="svg", scale=8, light="#fff")
    if "download" in request.GET:
        response["Content-Disposition"] = f'attachment; filename="{link.code}.svg"'
    return response


@login_required
@require_POST
def link_delete_view(request, code):
    get_object_or_404(Link, code=code, owner=request.user).delete()
    messages.success(request, "The link was deleted.")
    return redirect("links")


@require_safe
def go_view(request, code):
    """The short link itself."""
    link = get_object_or_404(Link, code=code)
    if link.blocked:
        raise Http404
    if request.method == "GET":
        services.record_click(
            link,
            user_agent=request.headers.get("User-Agent", ""),
            referrer=request.headers.get("Referer", ""),
        )
    # 302, not 301: browsers remember a 301 and would skip us the next time, so
    # we could not count the click.
    response = redirect(link.target)
    response["Cache-Control"] = "no-store"
    return response
