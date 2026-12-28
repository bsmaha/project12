"""Optional AI coaching. CoachKey and CoachReview belong to the in-site coach (BYOK, issue #5); CoachProposal is shared
with the external MCP route (#6): any AI can only DRAFT a proposal, and only the member applies it, on the website."""
from django.conf import settings
from django.db import models


class CoachSettings(models.Model):
    """One per member. Consents are timestamps (None = not given) and are separate for training data, notes and
    sleep/heart rate. The key is stored encrypted (coach.vault) with a secret that is not in the database."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="coach")
    provider = models.CharField(max_length=20, default="openai")
    model = models.CharField(max_length=60, blank=True)
    key_blob = models.BinaryField(null=True, blank=True, editable=False)
    key_hint = models.CharField(max_length=8, blank=True)  # last 4 characters, to recognise the key
    key_saved_at = models.DateTimeField(null=True, blank=True)
    consent_training_at = models.DateTimeField(null=True, blank=True)
    consent_notes_at = models.DateTimeField(null=True, blank=True)
    consent_health_at = models.DateTimeField(null=True, blank=True)
    # Optional features shared with AI, e.g. ["nutrition:read", "nutrition:draft"]: the codes in wellness/ai.py. Read them
    # through hooks.feature_scopes, which leaves out features that are off.
    features = models.JSONField(default=list, blank=True)
    # Goes up each time the member takes something back, so an answer asked for before that is thrown away (hooks.withdraw).
    sharing_version = models.PositiveIntegerField(default=0)
    consent_provider = models.CharField(max_length=20, blank=True)  # consent is for this provider only
    last_success_at = models.DateTimeField(null=True, blank=True)
    consent_version = models.CharField(max_length=10, blank=True)  # the notice version agreed to
    daily_limit = models.PositiveSmallIntegerField(null=True, blank=True)  # member's own cap; None = no limit

    @property
    def has_key(self):
        return bool(self.key_blob)


class ConsentRecord(models.Model):
    """Every change to what AI may see: when, what, which notice and which provider (#5 B)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_consents")
    at = models.DateTimeField(auto_now_add=True)
    training = models.BooleanField()
    notes = models.BooleanField()
    health = models.BooleanField()
    features = models.JSONField(default=list, blank=True)
    notice_version = models.CharField(max_length=10)
    provider = models.CharField(max_length=20)


class CoachAnswer(models.Model):
    """One coach request and its result. Unsaved answers are temporary: unreachable after ANSWER_TTL and deleted on
    cancel, key removal, consent revocation, turning AI off and account deletion. Saved ones stay until deleted.
    Holds the parsed answer and what was shared, never the raw request."""

    KINDS = [("weekly", "Weekly review"), ("question", "Question")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="coach_answers")
    created_at = models.DateTimeField(auto_now_add=True)
    kind = models.CharField(max_length=10, choices=KINDS)
    question = models.CharField(max_length=500, blank=True)
    failure = models.CharField(max_length=20, blank=True)  # a coach state key when the request failed
    result = models.JSONField(default=dict)  # {title, evidence[{session_id, text}], went_well, cant_tell, suggestions, safety}
    used = models.JSONField(default=dict)
    limited_data = models.BooleanField(default=False)
    provider = models.CharField(max_length=20, default="openai")
    model = models.CharField(max_length=60, blank=True)
    context_version = models.CharField(max_length=40, blank=True)
    tokens = models.PositiveIntegerField(null=True, blank=True)
    proposal = models.ForeignKey("CoachProposal", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    saved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class CoachProposal(models.Model):
    STATUS = [("pending", "Waiting for you"), ("applied", "Applied"), ("rejected", "Declined"), ("stale", "No longer applies")]
    SOURCES = [("byok", "AI Coach"), ("mcp", "Connected AI")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="coach_proposals")
    source = models.CharField(max_length=8, choices=SOURCES)
    app = models.CharField(max_length=40, blank=True)  # the id of the connected app that drafted it; empty for the coach
    idempotency_key = models.CharField(max_length=64)
    module = models.CharField(max_length=20, blank=True)  # the optional feature it is about; empty = the workout plan
    plan_version = models.PositiveIntegerField()  # 0 for an optional feature
    rationale = models.TextField(max_length=1000)
    operations = models.JSONField()  # only operations that passed validation
    refused = models.JSONField(default=list)  # [{"op", "reason"}] shown to the member, never applied
    status = models.CharField(max_length=8, choices=STATUS, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["user", "source", "app", "module", "idempotency_key"], name="one_proposal_per_key")]
