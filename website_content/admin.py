from django.contrib import admin
from .models import GeneralSettings

@admin.register(GeneralSettings)
class GeneralSettingsAdmin(admin.ModelAdmin):
    list_display = ("site_name", "site_phone")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Support messages", {"fields": (
            "whatsapp_public_message", "whatsapp_customer_message", "whatsapp_purchaser_message",
        ), "description": "Both floating support actions use Site Phone in website settings."}),
        ("Existing website settings", {"fields": (
            "site_name", "site_email", "site_phone", "site_address", "currency", "timezone",
            "support_email", "support_phone", "website_url", "is_active",
        ), "classes": ("collapse",)}),
    )

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not GeneralSettings.objects.exists()
