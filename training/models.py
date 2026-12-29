from django.conf import settings
from django.db import models
from django.db.models import Q

User = settings.AUTH_USER_MODEL

UNIT_CHOICES = [("reps", "reps"), ("seconds", "seconds")]


class CatalogManager(models.Manager):
    """The catalog only. A member's own exercises are private, so a query has to ask for them: `Exercise.every`."""

    def get_queryset(self):
        return super().get_queryset().filter(program__isnull=True)


class Exercise(models.Model):
    """The catalog, and members' own exercises from their programs (`program` set, training/library.py). `slug` is the stable ID
    used in exports and imports."""

    slug = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=80)
    pattern = models.CharField(max_length=30)  # pull, push, legs, core, shoulder, mobility
    stage = models.PositiveSmallIntegerField(default=1)
    unit = models.CharField(max_length=10, choices=UNIT_CHOICES, default="reps")
    per_side = models.BooleanField(default=False)
    equipment_any = models.JSONField(default=list, blank=True)  # needs ANY of these codes; empty = none needed
    equipment_label = models.CharField(max_length=80, blank=True)
    overhead = models.BooleanField(default=False)  # hanging / overhead pulling: excluded by gentle start
    cue = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True)
    instructions = models.TextField(blank=True)
    steps = models.JSONField(default=list, blank=True)
    cues = models.JSONField(default=list, blank=True)
    mistakes = models.JSONField(default=list, blank=True)
    stop_if = models.CharField(max_length=200, blank=True)
    default_rest_seconds = models.PositiveSmallIntegerField(default=75)
    published = models.BooleanField(default=True)
    # starter = the owner's starter program; draft = no exercise professional has reviewed it; reviewed = one has
    review_status = models.CharField(max_length=10, default="starter",
                                     choices=[("starter", "Starter"), ("draft", "Draft"), ("reviewed", "Reviewed")])
    # only for a member's own exercise, which starts with their program and never changes after that
    program = models.ForeignKey("Program", null=True, blank=True, on_delete=models.CASCADE, related_name="+", editable=False)
    equipment_all = models.JSONField(default=list, blank=True, editable=False)  # needs every one of these codes too
    takes = models.JSONField(default=list, blank=True, editable=False)  # kinds of listed weight it can use (training/loads.py)

    objects = CatalogManager()  # the first is Django's default, so admin and get_object_or_404 never see an own exercise either
    every = models.Manager()

    class Meta:
        ordering = ["stage", "name"]

    def __str__(self):
        return self.name

    def usable_with(self, equipment):
        from .catalog import ALSO_NEEDS
        if not {*ALSO_NEEDS.get(self.slug, []), *self.equipment_all} <= set(equipment):
            return False
        return not self.equipment_any or bool(set(self.equipment_any) & set(equipment))

    def approved_alternatives(self):
        """Links to alternatives measured in the same unit and never from a later stage, so a swap carries the
        target over unchanged (a 20-second plank never becomes 20 reps of something else)."""
        from .stages import active_stages
        return (self.alternative_links.filter(alternative__unit=self.unit, alternative__stage__lte=self.stage,
                                              alternative__stage__in=active_stages())
                .select_related("alternative"))


class ExerciseAlternative(models.Model):
    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name="alternative_links")
    alternative = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name="+")
    note = models.CharField(max_length=160, blank=True)
    rank = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["rank"]
        constraints = [models.UniqueConstraint(fields=["exercise", "alternative"], name="uniq_alternative")]


class ExerciseVideo(models.Model):
    """A candidate or approved demonstration. Only approved + available videos ever reach a page."""

    STATES = [("candidate", "Candidate (not reviewed)"), ("approved", "Approved"), ("rejected", "Rejected")]
    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE, related_name="videos")
    provider = models.CharField(max_length=20, default="youtube")
    provider_id = models.CharField(max_length=32)
    variant = models.CharField(max_length=40, blank=True)
    title = models.CharField(max_length=200, blank=True)
    channel = models.CharField(max_length=120, blank=True)
    start_seconds = models.PositiveIntegerField(default=0)
    rank = models.PositiveSmallIntegerField(default=1)
    review_state = models.CharField(max_length=12, choices=STATES, default="candidate")
    reviewed_by = models.CharField(max_length=80, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    technique_notes = models.TextField(blank=True)
    is_ai_generated = models.BooleanField(default=False)
    available = models.BooleanField(default=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    skip_count = models.PositiveIntegerField(default=0)
    language = models.CharField(max_length=10, default="en")

    class Meta:
        ordering = ["exercise", "rank"]
        constraints = [models.UniqueConstraint(fields=["exercise", "provider", "provider_id"], name="uniq_video_per_exercise")]

    def __str__(self):
        return f"{self.exercise.slug} #{self.rank} {self.provider_id}"


class UserVideoChoice(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    exercise = models.ForeignKey(Exercise, on_delete=models.CASCADE)
    video = models.ForeignKey(ExerciseVideo, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "exercise"], name="uniq_video_choice")]


class PlanVersion(models.Model):
    """A user's plan at one point in time. `template` is the weekly prescription; revisions create a new version."""

    SOURCES = [("starter", "Starter plan"), ("settings", "Settings change"), ("adjust", "Suggested adjustment"),
               ("import", "Imported revision"), ("rollback", "Rollback"), ("stage", "Stage change"), ("program", "Own program")]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="plan_versions")
    number = models.PositiveIntegerField()
    stage = models.PositiveSmallIntegerField(default=1)
    source = models.CharField(max_length=12, choices=SOURCES, default="starter")
    template = models.JSONField(default=dict)
    rationale = models.TextField(blank=True)
    effective_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [models.UniqueConstraint(fields=["user", "number"], name="uniq_plan_version")]


class Program(models.Model):
    """A member's own program (#66, training/programs.py). `answers` is what they told us for the prompt, `data` the checked
    file in its canonical form. Private: nothing here is shown to anyone else."""

    STATUSES = [("draft", "Draft"), ("active", "Active"), ("ended", "Ended")]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="programs")
    status = models.CharField(max_length=10, choices=STATUSES, default="draft")
    answers = models.JSONField(default=dict, blank=True)
    data = models.JSONField(default=dict, blank=True)  # empty until a file passed the check
    previous = models.JSONField(default=dict, blank=True)  # the days, length and focus to go back to
    starts = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [models.UniqueConstraint(fields=["user", "status"], condition=~Q(status="ended"), name="one_open_program")]

    def __str__(self):
        return f"program {self.pk}"


class SharedProgram(models.Model):
    """A copy of a member's program they chose to make public (training/shared.py). `data` is the file only. The copy never changes:
    a newer version is a new row with its own review. `key` is the public address, so nothing points to an account."""

    STATUSES = [("pending", "Waiting for review"), ("approved", "Public"), ("rejected", "Not accepted"), ("hidden", "Hidden by an admin"),
                ("withdrawn", "Taken down")]
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="shared_programs")
    key = models.CharField(max_length=20, unique=True)
    alias = models.CharField(max_length=40)
    description = models.CharField(max_length=300)
    data = models.JSONField()
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-pk"]

    def __str__(self):
        return self.data.get("name", "program")


class SharedReport(models.Model):
    """A member's report of a shared program. Admins decide; a report hides nothing by itself."""

    REASONS = [("unsafe", "Looks unsafe"), ("misleading", "Misleading or not what it says"), ("inappropriate", "Inappropriate or personal content"),
               ("other", "Something else")]
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    listing = models.ForeignKey(SharedProgram, on_delete=models.CASCADE, related_name="reports")
    reason = models.CharField(max_length=14, choices=REASONS, default="other")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "listing"], name="uniq_shared_report")]


class ScheduledSession(models.Model):
    """A planned day and, once started, its actual record. Scheduled date and actual timestamps are separate."""

    KINDS = [("strength", "Strength"), ("mobility", "Mobility")]
    STATUSES = [("planned", "Planned"), ("in_progress", "In progress"), ("paused", "Paused"), ("partial", "Partial"),
                ("completed", "Completed"), ("skipped", "Skipped")]
    DIFFICULTY = [("easy", "Easy"), ("moderate", "Moderate"), ("hard", "Hard")]
    DISCOMFORT = [("none", "None"), ("mild", "Mild"), ("stopped", "Had to stop")]
    PLACES = [("indoor", "Indoor"), ("bodyweight", "Bodyweight only")]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sessions")
    plan_version = models.ForeignKey(PlanVersion, on_delete=models.PROTECT, related_name="sessions")
    date = models.DateField()
    original_date = models.DateField(null=True, blank=True)  # set when postponed
    kind = models.CharField(max_length=10, choices=KINDS)
    title = models.CharField(max_length=80)
    week = models.PositiveSmallIntegerField()
    day_number = models.PositiveSmallIntegerField()
    seq = models.PositiveIntegerField()  # order within the kind, so postponing keeps the sequence
    minutes = models.PositiveSmallIntegerField(default=15)
    short = models.BooleanField(default=False)
    # Indoor alternative (training/indoor.py). Empty = as planned. `planned` keeps the original prescription, to switch back.
    place = models.CharField(max_length=10, choices=PLACES, blank=True, default="")
    planned = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default="planned")
    status_reason = models.CharField(max_length=20, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    paused_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    difficulty = models.CharField(max_length=10, choices=DIFFICULTY, blank=True)
    discomfort = models.CharField(max_length=10, choices=DISCOMFORT, blank=True)
    note = models.TextField(blank=True, max_length=2000)
    next_day_feeling = models.CharField(max_length=10, blank=True)

    class Meta:
        ordering = ["date", "kind"]
        constraints = [models.UniqueConstraint(fields=["user", "date"], name="one_session_per_day")]
        indexes = [models.Index(fields=["user", "status", "date"])]

    def __str__(self):
        return f"session {self.pk} {self.date}"

    @property
    def is_started(self):
        return self.started_at is not None

    @property
    def is_open(self):
        return self.status in ("in_progress", "paused")


class SessionExercise(models.Model):
    """One exercise in a session: an immutable snapshot of the prescription plus what was actually done."""

    REASONS = [("equipment", "Equipment"), ("comfort", "Not comfortable"), ("too_hard", "Too hard"), ("other", "Other")]
    INDOOR = "indoor"  # substitution_reason set by an indoor alternative; not one of the reasons a member picks from
    STATUSES = [("pending", "To do"), ("completed", "Done"), ("partial", "Partial"), ("skipped", "Skipped"), ("stopped", "Stopped")]
    session = models.ForeignKey(ScheduledSession, on_delete=models.CASCADE, related_name="attempts")
    order = models.PositiveSmallIntegerField()
    exercise = models.ForeignKey(Exercise, on_delete=models.PROTECT, related_name="+")
    substituted_from = models.ForeignKey(Exercise, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    substitution_reason = models.CharField(max_length=12, blank=True)
    sets_planned = models.PositiveSmallIntegerField()
    target = models.PositiveSmallIntegerField()
    unit = models.CharField(max_length=10, choices=UNIT_CHOICES, default="reps")
    # Weighted full-body exercises only (training/loads.py): the planned weight, empty until a working weight is set, and
    # the one the member picked instead for this session.
    load = models.CharField(max_length=40, blank=True)
    load_chosen = models.CharField(max_length=40, blank=True)
    rest_seconds = models.PositiveSmallIntegerField(default=75)
    resting_until = models.DateTimeField(null=True, blank=True)  # set after a set is logged; never auto-cleared
    note = models.TextField(blank=True, max_length=1000)
    stop_reason = models.CharField(max_length=12, blank=True)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"{self.exercise.slug} in session {self.session_id}"

    @property
    def status(self):
        sets = list(self.sets.all())
        statuses = {s.status for s in sets}
        if not sets or statuses == {"pending"}:
            return "pending"
        if "stopped" in statuses:
            return "stopped"
        if "pending" in statuses:
            return "partial"
        if statuses == {"skipped"}:
            return "skipped"
        if statuses <= {"completed"}:
            return "completed"
        return "partial"

    def get_status_display(self):
        return dict(self.STATUSES)[self.status]

    @property
    def weight(self):
        return self.load_chosen or self.load


class SetResult(models.Model):
    STATUSES = [("pending", "To do"), ("completed", "Done"), ("partial", "Partial"), ("skipped", "Skipped"), ("stopped", "Stopped")]
    attempt = models.ForeignKey(SessionExercise, on_delete=models.CASCADE, related_name="sets")
    number = models.PositiveSmallIntegerField()
    target = models.PositiveSmallIntegerField()
    actual = models.PositiveSmallIntegerField(null=True, blank=True)  # null = not logged; 0 = logged zero
    load = models.CharField(max_length=40, blank=True)  # the weight this set was done with, when it had one
    status = models.CharField(max_length=10, choices=STATUSES, default="pending")
    is_extra = models.BooleanField(default=False)
    started_at = models.DateTimeField(null=True, blank=True)  # timed holds
    logged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["attempt", "number"], name="uniq_set_number"),
            models.CheckConstraint(condition=Q(status="pending") | Q(logged_at__isnull=False), name="logged_has_time"),
        ]

    @property
    def unit(self):
        return self.attempt.unit


class ClientReceipt(models.Model):
    """Exactly-once acknowledgement for queued (offline) submissions, keyed by the client's UUID."""

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    client_id = models.CharField(max_length=64)
    set_result = models.ForeignKey(SetResult, on_delete=models.SET_NULL, null=True, blank=True)
    # What this id was first used for: the exact set and value. A replay must match both.
    set_pk = models.PositiveIntegerField(null=True)
    payload = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "client_id"], name="uniq_client_id")]


class PullupTest(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="pullup_tests")
    date = models.DateField()
    count = models.PositiveSmallIntegerField()
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["date", "pk"]


class ImportAudit(models.Model):
    STATUSES = [("previewed", "Previewed"), ("applied", "Applied"), ("rejected", "Rejected")]
    KINDS = [("plan", "Plan revision"), ("wellness", "Optional features")]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="imports")
    kind = models.CharField(max_length=10, choices=KINDS, default="plan")
    token = models.CharField(max_length=64, unique=True)
    filename = models.CharField(max_length=120)
    payload = models.JSONField(default=dict)  # emptied when a "wellness" import is applied: see wellness/exchange.py
    summary = models.JSONField(default=dict)  # "wellness": how many rows each section added, changed or removed
    base_version = models.PositiveIntegerField(null=True)
    status = models.CharField(max_length=10, choices=STATUSES, default="previewed")
    created_version = models.ForeignKey(PlanVersion, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)


class AdjustmentDecision(models.Model):
    """The user's answer to one suggestion. The key names the evidence, so an answered suggestion never returns
    for the same sessions; new sessions make a new key."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="adjustment_decisions")
    key = models.CharField(max_length=120)
    decision = models.CharField(max_length=10, choices=[("accepted", "Accepted"), ("dismissed", "Dismissed")])
    plan_version = models.ForeignKey(PlanVersion, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="uniq_adjustment_key")]


class VideoReport(models.Model):
    """A user's 'this video isn't right' report. Admins decide; a report never changes what others see by itself."""

    REASONS = [("wrong", "Wrong movement or variant"), ("unsafe", "Looks unsafe"), ("broken", "Doesn't play"),
               ("other", "Other")]
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    video = models.ForeignKey(ExerciseVideo, on_delete=models.CASCADE, related_name="reports")
    reason = models.CharField(max_length=10, choices=REASONS, default="other")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "video"], name="uniq_video_report")]
