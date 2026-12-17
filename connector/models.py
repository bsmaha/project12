"""One row per MCP tool call, refused ones included: who, which app, which tool, when and whether it worked. Never the
arguments or the result, so no training notes or health values are copied here. Shown to the member as "last used"."""
from django.conf import settings
from django.db import models


class ConnectorCall(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="connector_calls")
    application = models.ForeignKey(settings.OAUTH2_PROVIDER_APPLICATION_MODEL, on_delete=models.SET_NULL, null=True,
                                    related_name="+")
    tool = models.CharField(max_length=40)
    ok = models.BooleanField()
    error = models.CharField(max_length=30, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["user", "application", "-at"])]
