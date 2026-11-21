from django.contrib import admin

from .models import Area, FetchRun, StatusChange, Subscriber


@admin.register(Area)
class AreaAdmin(admin.ModelAdmin):
    list_display = ("state", "name", "kind", "status", "status_since", "last_seen")
    list_filter = ("state", "status", "kind")
    search_fields = ("name", "key")


@admin.register(StatusChange)
class StatusChangeAdmin(admin.ModelAdmin):
    list_display = ("detected_at", "area", "old_status", "new_status")
    list_filter = ("area__state", "new_status")


@admin.register(FetchRun)
class FetchRunAdmin(admin.ModelAdmin):
    list_display = ("started_at", "state", "ok", "areas", "closed", "changes", "source_updated_at")
    list_filter = ("state", "ok")


@admin.register(Subscriber)
class SubscriberAdmin(admin.ModelAdmin):
    list_display = ("email", "states", "confirmed_at", "unsubscribed_at", "note", "created_at")
    list_filter = ("confirmed_at", "unsubscribed_at")
    search_fields = ("email", "note")
