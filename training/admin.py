from django.contrib import admin
from django.utils import timezone

from django import forms
from django.contrib import messages

from . import shared, videos
from .models import Exercise, ExerciseAlternative, ExerciseVideo, ImportAudit, PlanVersion, SharedProgram, SharedReport, VideoReport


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


@admin.action(description="Search YouTube for review candidates (needs P12_YOUTUBE_API_KEY)")
def search_candidates(modeladmin, request, queryset):
    for ex in queryset[:3]:
        try:
            made = videos.search(ex)
        except Exception as e:  # noqa: BLE001
            modeladmin.message_user(request, f"{ex.name}: {e}", messages.WARNING)
        else:
            modeladmin.message_user(request, f"{ex.name}: {len(made)} candidate(s) queued, not published")


ExerciseAdmin.actions = [search_candidates]


class VideoForm(forms.ModelForm):
    """Paste an ID or any YouTube URL; it is stored as the 11-character ID. New videos always start as candidates."""

    class Meta:
        model = ExerciseVideo
        fields = "__all__"

    def clean_provider_id(self):
        vid = videos.parse_id(self.cleaned_data["provider_id"])
        if not vid:
            raise forms.ValidationError("Not a YouTube video ID or URL.")
        return vid

    def clean(self):
        data = super().clean()
        if self.instance.pk is None:
            data["review_state"] = "candidate"
        return data


@admin.register(VideoReport)
class VideoReportAdmin(admin.ModelAdmin):
    list_display = ("video", "reason", "created_at", "resolved")
    list_filter = ("resolved", "reason")
    list_editable = ("resolved",)
    readonly_fields = ("user", "video", "reason", "created_at")


@admin.register(ExerciseVideo)
class ExerciseVideoAdmin(admin.ModelAdmin):
    form = VideoForm
    list_display = ("exercise", "rank", "provider_id", "channel", "title", "review_state", "available", "is_ai_generated",
                    "skip_count", "open_reports")
    list_filter = ("review_state", "available", "exercise")
    list_editable = ("rank",)
    actions = [approve, reject]
    readonly_fields = ("skip_count", "reviewed_by", "reviewed_at", "checked_at", "preview")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(exercise__program__isnull=True)  # members' own exercises are private

    @admin.display(description="Reports")
    def open_reports(self, obj):
        return obj.reports.filter(resolved=False).count()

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
    list_display = ("user", "kind", "filename", "status", "base_version", "created_at", "applied_at")
    exclude = ["payload"]  # what a member wrote, which can include health details, is not for staff to read
    readonly_fields = [f.name for f in ImportAudit._meta.fields if f.name != "payload"]


def _decision(status, label):
    @admin.action(description=label)
    def act(modeladmin, request, queryset):
        done = sum(shared.decide(x, status, request.user) for x in queryset)
        messages.info(request, f"{done} changed." + (" Taken down by their owner: left alone." if done < queryset.count() else ""))
    act.__name__ = f"mark_{status}"
    return act


class SharedReportInline(admin.TabularInline):
    model = SharedReport
    extra = 0
    can_delete = False
    fields, readonly_fields = ("reason", "created_at", "resolved"), ("reason", "created_at")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SharedProgram)
class SharedProgramAdmin(admin.ModelAdmin):
    """The review queue. Read the whole text before approving: approving makes exactly this copy public."""
    list_display = ("__str__", "alias", "status", "created_at", "open_reports")
    list_filter = ("status",)
    actions = [_decision("approved", "Approve: make public"), _decision("rejected", "Don't accept"), _decision("hidden", "Hide now")]
    fields = readonly_fields = ("alias", "description", "status", "created_at", "decided_at", "content")
    inlines = [SharedReportInline]

    def has_add_permission(self, request):
        return False

    @admin.display(description="Open reports")
    def open_reports(self, obj):
        return obj.reports.filter(resolved=False).count()

    @admin.display(description="Everything that becomes public")
    def content(self, obj):
        import json

        from django.utils.html import format_html
        return format_html('<pre style="white-space:pre-wrap">{}</pre>', json.dumps(obj.data, indent=2, ensure_ascii=False))
