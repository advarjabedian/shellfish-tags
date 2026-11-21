from django.contrib import admin

from .models import Movement, TagScan


class MovementInline(admin.TabularInline):
    model = Movement
    extra = 0


@admin.register(TagScan)
class TagScanAdmin(admin.ModelAdmin):
    list_display = ("id", "company", "status", "species", "harvest_state", "harvest_area",
                    "harvest_date", "received_on", "model_id")
    list_filter = ("status", "tag_type", "harvest_state", "company")
    search_fields = ("species", "harvest_area", "dealer_name", "dealer_cert", "lot_number")
    date_hierarchy = "received_on"
    readonly_fields = ("photo_sha256", "ai_fields", "ai_tag_type", "model_id", "input_tokens",
                       "output_tokens", "read_seconds", "created_at")
    inlines = [MovementInline]
