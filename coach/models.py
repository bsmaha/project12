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
    consent_provider = models.CharField(max_length=20, blank=True)  # consent is for this provider only
    last_success_at = models.DateTimeField(null=True, blank=True)

    @property
    def has_key(self):
        return bool(self.key_blob)


class CoachReview(models.Model):
    """A coach answer the member chose to keep. Records what produced it, not the full request."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="coach_reviews")
    created_at = models.DateTimeField(auto_now_add=True)
    question = models.CharField(max_length=300)
    answer = models.JSONField()
    provider = models.CharField(max_length=20)
    model = models.CharField(max_length=60)
    context_version = models.CharField(max_length=40)
    data_used = models.JSONField(default=dict)

    class Meta:
        ordering = ["-created_at"]


class CoachProposal(models.Model):
    STATUS = [("pending", "Waiting for you"), ("applied", "Applied"), ("rejected", "Declined"), ("stale", "No longer applies")]
    SOURCES = [("byok", "AI Coach"), ("mcp", "Connected AI")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="coach_proposals")
    source = models.CharField(max_length=8, choices=SOURCES)
    idempotency_key = models.CharField(max_length=64)
    plan_version = models.PositiveIntegerField()
    rationale = models.TextField(max_length=1000)
    operations = models.JSONField()  # only operations that passed validation
    refused = models.JSONField(default=list)  # [{"op", "reason"}] shown to the member, never applied
    status = models.CharField(max_length=8, choices=STATUS, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["user", "idempotency_key"], name="one_proposal_per_key")]
