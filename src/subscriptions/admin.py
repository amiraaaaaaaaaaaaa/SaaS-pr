from django.contrib import admin, messages
from .models import Subscription, UserSubs, SubscriptionPrice


class SubscriptionPriceInline(admin.TabularInline):
    model = SubscriptionPrice
    readonly_fields = ['stripe_id']
    can_delete = False
    extra = 0


class SubscriptionAdmin(admin.ModelAdmin):
    inlines = [SubscriptionPriceInline]
    list_display = ['name', 'active']
    readonly_fields = ['stripe_id']

    def save_related(self, request, form, formsets, change):
        # Groups and permissions are saved here, after the plan itself.
        super().save_related(request, form, formsets, change)
        plan = form.instance
        if plan.active:
            plan.push_permissions_to_groups()
        # Retry prices that could not be created while Stripe was down.
        for price in plan.subscriptionprice_set.filter(stripe_id__isnull=True):
            price.save()
        if not plan.stripe_id or plan.subscriptionprice_set.filter(stripe_id__isnull=True).exists():
            self.message_user(
                request,
                "Saved here, but Stripe could not be reached. Save again to retry.",
                messages.WARNING,
            )


admin.site.register(Subscription, SubscriptionAdmin)
admin.site.register(UserSubs)