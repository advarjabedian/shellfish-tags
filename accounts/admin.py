from django.contrib import admin

from .models import Company, Profile


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "state", "cert_number", "created_at")
    list_filter = ("kind", "state")
    search_fields = ("name", "cert_number")


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "company")
    autocomplete_fields = ("company",)
