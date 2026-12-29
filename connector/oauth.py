"""The OAuth 2.1 authorization server for AI apps (#6), adapted from Dogear Studio's (bsmaha/dogear,
studio/ai/oauth.py): django-oauth-toolkit does the protocol (PKCE S256, code and refresh grants, refresh rotation with
replay detection, hashed tokens, RFC 8414 / RFC 9728 metadata, `iss`). This module holds what is Project12's:

- **Off unless switched on.** Every endpoint here, and `/mcp`, is a 404 unless AI is on (`P12_COACH_ENABLED`) and the
  connector is on (`P12_MCP_ENABLED`).
- **Consent is the member, signed in, every time.** The page says what each permission shares. Training read is the
  base; drafting plan changes and sleep/heart rate are separate opt-ins the member can untick. Optional features (#27)
  are listed only while they are on, start unticked, and still need the member's switch under What AI can see.
- **One audience, always bound** (RFC 8707). Grants and tokens carry exactly this site's `/mcp`; another resource is
  refused and an omitted one is bound to `/mcp`. `/mcp` accepts no other token.
- **No open registration.** Clients are added with `manage.py mcp_client`, or register dynamically only with redirect
  URIs on an exact allowlist (`P12_MCP_DCR_REDIRECT_URIS`), or present a Client ID Metadata Document from an
  allowlisted host (`P12_MCP_CIMD_HOSTS`). None of these grants anything until a member consents.
"""
from __future__ import annotations

import json
from functools import wraps
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from oauth2_provider import views as dot
from oauth2_provider.oauth2_validators import OAuth2Validator
from oauthlib.oauth2.rfc6749 import errors as oauth_errors

from accounts import terms
from wellness import ai

from . import tools


def resource_uri() -> str:
    return settings.PUBLIC_BASE_URL + "/mcp"


def flagged(view):
    @wraps(view)
    def inner(request, *args, **kwargs):
        if not tools.enabled():
            raise Http404
        return view(request, *args, **kwargs)
    return inner


def _asked(request) -> list:
    asked = getattr(request, "resource", None) or []
    return [asked] if isinstance(asked, str) else list(asked)


def _refuse_target(request):
    raise oauth_errors.CustomOAuth2Error(error="invalid_target", description=f"Tokens here are only for {resource_uri()}.",
                                         request=request)


class Project12Validator(OAuth2Validator):
    """Binds every grant and token to this site's /mcp. django-oauth-toolkit reads an empty resource list as
    "unrestricted"; here there is no such thing."""

    def _create_authorization_code(self, request, code, expires=None):
        if any(r != resource_uri() for r in _asked(request)):
            _refuse_target(request)
        request.resource = [resource_uri()]
        return super()._create_authorization_code(request, code, expires)

    def _check_and_set_request_resource(self, request):
        super()._check_and_set_request_resource(request)
        if any(r != resource_uri() for r in request.resource):
            _refuse_target(request)
        request.resource = [resource_uri()]


class ConsentView(dot.AuthorizationView):
    """The member's consent page. Optional permissions are checkboxes; what isn't ticked isn't granted."""
    template_name = "project12/app/settings/ai/authorize.html"

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if user.is_authenticated:
            if not user.email_verified_at:
                return redirect("verify_sent")
            if not terms.accepted(user):
                return redirect(f"{reverse('accept_terms')}?next={quote(request.get_full_path())}")
            profile = getattr(user, "profile", None)
            if profile is None or not profile.onboarded_at:
                return redirect("onboarding")
            asked = request.GET.getlist("resource") if request.method == "GET" else request.POST.get("resource", "").split()
            if any(r != resource_uri() for r in asked):
                return self.render_to_response({"error": {"error": "invalid_target",
                                                          "description": f"This sign-in is only for {resource_uri()}."}},
                                               status=400)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        if form.cleaned_data.get("allow"):
            requested = set((form.cleaned_data.get("scope") or "").split()) - tools.not_offered(self.request.user)
            ticked = set(self.request.POST.getlist("grant"))
            granted = (requested - tools.OPTIONAL_SCOPES) | (requested & tools.OPTIONAL_SCOPES & ticked)
            granted -= {s for s in granted & tools.FEATURE_SCOPES if ai.BY_SCOPE[s].also and ai.BY_SCOPE[s].also not in granted}
            form.cleaned_data["scope"] = " ".join(sorted(granted | {"training:read"}))
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if ctx.get("application"):  # validated: this redirect URI is registered for this app
            back = urlsplit(ctx["redirect_uri"])
            ctx["returns_to"] = back.hostname
            self.request.p12_form_origin = f"{back.scheme}://{back.netloc}"
        asked = ctx.get("scopes") or []
        hidden = tools.not_offered(self.request.user) if self.request.user.is_authenticated else set()
        ctx["permissions"] = [{"scope": s, "text": tools.SCOPES[s], "optional": s in tools.OPTIONAL_SCOPES, "ticked": s not in tools.FEATURE_SCOPES}
                              for s in sorted(asked, key=lambda s: (s in tools.OPTIONAL_SCOPES, s in tools.FEATURE_SCOPES, s))
                              if s in tools.SCOPES and s not in hidden]
        ctx["alcohol_notes"] = any(p["scope"] == ai.ALCOHOL_NOTES for p in ctx["permissions"])
        return ctx


class AllowlistedDCRPermission:
    """Dynamic registration only when every redirect URI is on the exact allowlist. Registering grants nothing."""

    def has_permission(self, request) -> bool:
        allowed = set(getattr(settings, "P12_MCP_DCR_REDIRECT_URIS", []))
        if not allowed:
            return False
        try:
            body = json.loads(request.body or b"{}")
        except ValueError:
            return False
        uris = body.get("redirect_uris") if isinstance(body, dict) else None
        return isinstance(uris, list) and bool(uris) and all(isinstance(u, str) and u in allowed for u in uris)


authorize = flagged(ConsentView.as_view())
token = flagged(dot.TokenView.as_view())
revoke = flagged(dot.RevokeTokenView.as_view())
server_metadata = flagged(dot.OAuthServerMetadataView.as_view())
resource_metadata = flagged(dot.OAuthProtectedResourceMetadataView.as_view())
register = flagged(dot.DynamicClientRegistrationView.as_view())
