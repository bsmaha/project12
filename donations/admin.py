from django.contrib import admin

from .models import Donation


@admin.register(Donation)
class DonationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "amount", "currency", "is_recurring", "status")
    list_filter = ("status", "is_recurring")
    readonly_fields = [f.name for f in Donation._meta.fields]

    def has_add_permission(self, request):
        return False
