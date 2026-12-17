from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as Base

from .models import EmailDelivery, User


@admin.register(User)
class UserAdmin(Base):
    ordering = ("email",)
    list_display = ("email", "display_name", "email_verified_at", "is_staff", "date_joined")
    search_fields = ("email",)
    fieldsets = ((None, {"fields": ("email", "password", "display_name", "email_verified_at")}),
                 ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}))
    add_fieldsets = ((None, {"fields": ("email", "display_name", "password1", "password2")}),)


@admin.register(EmailDelivery)
class EmailDeliveryAdmin(admin.ModelAdmin):
    list_display = ("kind", "key", "created_at", "sent_at", "attempts")
    readonly_fields = ("user", "kind", "key", "created_at", "sent_at", "attempts", "last_error")
