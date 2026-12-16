from django.contrib import admin
from django.utils import timezone

from .models import Exercise, ExerciseAlternative, ExerciseVideo, ImportAudit, PlanVersion


class AlternativeInline(admin.TabularInline):
    model = ExerciseAlternative
    fk_name = "exercise"
    extra = 0


class VideoInline(admin.TabularInline):
    model = ExerciseVideo
    extra = 0
    fields = ("provider_id", "variant", "channel", "rank", "start_seconds", "review_state", "available", "is_ai_generated", "skip_count")
    readonly_fields = ("skip_count",)


@admin.register(Exercise)
class ExerciseAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "pattern", "stage", "unit", "published")
    list_filter = ("pattern", "stage", "published")
    inlines = [AlternativeInline, VideoInline]


@admin.action(description="Approve selected videos (after watching them)")
def approve(modeladmin, request, queryset):
    queryset.update(review_state="approved", reviewed_by=str(request.user.pk), reviewed_at=timezone.now())


@admin.action(description="Reject selected videos permanently for their exercise")
def reject(modeladmin, request, queryset):
    queryset.update(review_state="rejected", reviewed_by=str(request.user.pk), reviewed_at=timezone.now())


@admin.register(ExerciseVideo)
class ExerciseVideoAdmin(admin.ModelAdmin):
    list_display = ("exercise", "rank", "provider_id", "channel", "title", "review_state", "available", "is_ai_generated", "skip_count")
    list_filter = ("review_state", "available", "exercise")
    list_editable = ("rank",)
    actions = [approve, reject]
    readonly_fields = ("skip_count", "reviewed_by", "reviewed_at", "checked_at", "preview")

    @admin.display(description="Watch")
    def preview(self, obj):
        from django.utils.html import format_html
        return format_html('<a href="https://www.youtube.com/watch?v={}&t={}" target="_blank" rel="noopener">Open on YouTube</a>',
                           obj.provider_id, obj.start_seconds)


@admin.register(PlanVersion)
class PlanVersionAdmin(admin.ModelAdmin):
    list_display = ("user", "number", "stage", "source", "effective_date", "created_at")
    readonly_fields = [f.name for f in PlanVersion._meta.fields]


@admin.register(ImportAudit)
class ImportAuditAdmin(admin.ModelAdmin):
    list_display = ("user", "filename", "status", "base_version", "created_at", "applied_at")
    readonly_fields = [f.name for f in ImportAudit._meta.fields]
