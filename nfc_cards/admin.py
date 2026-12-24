from django.contrib import admin
from django.db import transaction

from .assignment import is_replacement_card
from .models import NfcCard


@admin.register(NfcCard)
class NfcCardAdmin(admin.ModelAdmin):
    list_display = ["serial_number", "uid", "card_type", "status", "user", "activated_on"]
    list_filter = ["status", "card_type"]
    search_fields = ["uid", "serial_number", "user__email", "user__full_name"]
    readonly_fields = ["created_at", "updated_at"]
    assignment_fields = ("uid", "card_type", "status", "user", "assigned_on", "activated_on", "programmed_at")

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj and (obj.status == NfcCard.Status.LOST or is_replacement_card(obj)):
            return [*fields, *self.assignment_fields]
        if obj and (obj.programmed_at or obj.card_type == NfcCard.CardType.REVIEW and (obj.user_id or obj.assigned_on)):
            return [*fields, "uid", "card_type"]
        return fields

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        if change:
            current = NfcCard.objects.select_for_update().get(pk=obj.pk)
            if current.status == NfcCard.Status.LOST or is_replacement_card(current):
                # A loss or replacement assignment may have arrived after the form was opened.
                for field in self.assignment_fields:
                    setattr(obj, field, getattr(current, field))
        return super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        if obj and (obj.status == NfcCard.Status.LOST or obj.replacement_checkouts.exists() or is_replacement_card(obj)):
            return False
        return super().has_delete_permission(request, obj)
