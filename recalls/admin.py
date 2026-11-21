from django.contrib import admin

from .models import Recall


@admin.register(Recall)
class RecallAdmin(admin.ModelAdmin):
    list_display = ("title", "agency", "published_on", "harvest_states", "harvest_from", "harvest_to", "active")
    list_filter = ("active", "agency")
    search_fields = ("title", "harvest_areas", "cert_numbers", "species")
    date_hierarchy = "published_on"
    fieldsets = [
        (None, {"fields": ["title", "agency", "source_url", "published_on", "species", "reason", "active"]}),
        ("What it covers (as the notice says)", {
            "fields": ["harvest_states", "harvest_areas", "cert_numbers", "harvest_from", "harvest_to"],
        }),
        (None, {"fields": ["notes"]}),
    ]
