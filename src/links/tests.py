from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Click, Link
from .services import FREE_LINKS, clicks_per_day

User = get_user_model()
BROWSER = "Mozilla/5.0 (Windows NT 10.0) Chrome/143.0"


@override_settings(STORAGES={
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class LinkTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("alice", password="pw")
        self.link = Link.objects.create(owner=self.user, target="https://example.com/page?a=1")
        self.client.force_login(self.user)

    def make_pro(self):
        self.user.user_permissions.add(
            Permission.objects.get(content_type__app_label="subscriptions", codename="pro")
        )

    def go(self, link=None, **headers):
        headers.setdefault("user-agent", BROWSER)
        return self.client.get(reverse("go", args=[(link or self.link).code]), headers=headers)

    def add(self, target):
        return self.client.post(reverse("links"), {"target": target})


class CreateTests(LinkTestCase):
    def test_needs_login(self):
        self.client.logout()
        self.assertIn("/accounts/login/", self.client.get(reverse("links")).url)

    def test_new_link_belongs_to_the_user(self):
        response = self.add("https://example.com/new")
        link = Link.objects.get(target="https://example.com/new")
        self.assertRedirects(response, link.get_absolute_url())
        self.assertEqual(link.owner, self.user)
        self.assertEqual(len(link.code), 6)

    def test_https_is_added(self):
        self.add("example.com/x")
        self.assertTrue(Link.objects.filter(target="https://example.com/x").exists())

    def test_dangerous_and_wrong_links_are_refused(self):
        for target in ("javascript:alert(1)", "ftp://example.com/a", "data:text/html,x", "hello", ""):
            with self.subTest(target):
                self.assertEqual(self.add(target).status_code, 200)
        self.assertEqual(Link.objects.count(), 1)

    def test_a_link_to_this_site_is_refused(self):
        response = self.client.post(
            reverse("links"), {"target": "https://demo.railway.app/l/abc/"},
            headers={"host": "demo.railway.app"},
        )
        self.assertContains(response, "already belongs to this site")

    def fill_free_plan(self):
        for n in range(FREE_LINKS - 1):
            self.add(f"https://example.com/{n}")

    def test_free_plan_stops_at_the_limit(self):
        self.fill_free_plan()
        self.assertEqual(Link.objects.count(), FREE_LINKS)
        self.assertRedirects(self.add("https://example.com/extra"), reverse("links"))
        self.assertEqual(Link.objects.count(), FREE_LINKS)
        self.assertContains(self.client.get(reverse("links")), "See the Pro plan")

    def test_pro_has_no_limit(self):
        self.make_pro()
        self.fill_free_plan()
        self.add("https://example.com/extra")
        self.assertEqual(Link.objects.count(), FREE_LINKS + 1)


class RedirectTests(LinkTestCase):
    def test_redirects_and_counts_without_login(self):
        self.client.logout()
        response = self.go(referer="https://www.t.me/some/chat")
        self.assertEqual((response.status_code, response.url), (302, self.link.target))
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(Click.objects.get().source, "t.me")

    def test_bots_are_sent_on_but_not_counted(self):
        self.assertEqual(self.go(**{"user-agent": "TelegramBot (like TwitterBot)"}).status_code, 302)
        self.client.head(reverse("go", args=[self.link.code]))
        self.assertEqual(Click.objects.count(), 0)

    def test_broken_referrer_does_not_break_the_link(self):
        self.assertEqual(self.go(referer="http://[broken").status_code, 302)
        self.assertEqual(Click.objects.get().source, "")

    def test_unknown_and_blocked_links(self):
        self.assertEqual(self.client.get(reverse("go", args=["nothere"])).status_code, 404)
        Link.objects.update(blocked=True)
        self.assertEqual(self.go().status_code, 404)
        self.assertEqual(Click.objects.count(), 0)


class StatsTests(LinkTestCase):
    def test_free_plan_sees_only_the_total(self):
        self.go()
        page = self.client.get(self.link.get_absolute_url())
        self.assertContains(page, "<strong>1</strong> click in total")
        self.assertContains(page, "See more with Pro")
        self.assertNotContains(page, "Clicks per day")
        self.assertRedirects(
            self.client.get(reverse("link_qr", args=[self.link.code])), reverse("pricing")
        )

    def test_pro_sees_the_chart_sources_and_qr_code(self):
        self.make_pro()
        self.go(referer="https://t.me/")
        page = self.client.get(self.link.get_absolute_url())
        self.assertContains(page, "Clicks per day")
        self.assertContains(page, "t.me")
        qr = self.client.get(reverse("link_qr", args=[self.link.code]))
        self.assertEqual(qr["Content-Type"], "image/svg+xml")
        self.assertIn(b"<svg", qr.content)

    def test_days_without_clicks_are_zero_and_old_clicks_are_left_out(self):
        for days_ago, count in ((0, 2), (29, 1), (30, 5)):
            for _ in range(count):
                click = Click.objects.create(link=self.link)
                when = timezone.now() - timedelta(days=days_ago)
                Click.objects.filter(pk=click.pk).update(created_at=when)
        days = clicks_per_day(self.link)
        self.assertEqual(len(days), 30)
        self.assertEqual([day["total"] for day in days], [1] + [0] * 28 + [2])
        self.assertEqual((days[0]["height"], days[-1]["height"]), (50, 100))

    def test_other_users_cannot_see_or_delete_my_link(self):
        self.client.force_login(User.objects.create_user("mallory"))
        self.assertEqual(self.client.get(self.link.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("link_qr", args=[self.link.code])).status_code, 404)
        self.assertEqual(self.client.post(reverse("link_delete", args=[self.link.code])).status_code, 404)
        self.assertTrue(Link.objects.exists())

    def test_delete_needs_post(self):
        url = reverse("link_delete", args=[self.link.code])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse("links"))
        self.assertFalse(Link.objects.exists())


class PagesTests(LinkTestCase):
    def test_many_links_are_split_into_pages(self):
        self.make_pro()
        Link.objects.bulk_create(
            [Link(owner=self.user, target=f"https://example.com/{n}") for n in range(20)]
        )
        first = self.client.get(reverse("links"))
        self.assertEqual(len(first.context["links"]), 20)
        self.assertContains(first, "Page 1 of 2")
        self.assertEqual(first.context["links"][0].target, "https://example.com/19")
        self.assertEqual(len(self.client.get(reverse("links") + "?page=2").context["links"]), 1)
        # A wrong page number must not break the page.
        self.assertEqual(self.client.get(reverse("links") + "?page=abc").status_code, 200)
