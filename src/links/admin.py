from django.contrib import admin

from .models import Link


@admin.register(Link)
class LinkAdmin(admin.ModelAdmin):
    list_display = ["code", "target", "owner", "created_at", "blocked"]
    list_filter = ["blocked"]
    list_editable = ["blocked"]
    search_fields = ["code", "target", "owner__username"]
    raw_id_fields = ["owner"]
    readonly_fields = ["code", "created_at"]
