class NoStorePrivateMiddleware:
    """Private pages must never be cached by a browser, proxy or service worker."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not request.path.startswith("/static/"):
            response["Cache-Control"] = "no-store, private"
        return response


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://i.ytimg.com; "
       "font-src 'self'; frame-src https://www.youtube-nocookie.com; connect-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self' https://checkout.stripe.com; frame-ancestors 'none'")


# Added only to a response that loads the visitor-approved tag (core.launch). Origins from Google's CSP guidance for
# Tag Manager and Google Analytics 4.
ANALYTICS_SRC = {
    "script-src": "https://*.googletagmanager.com",
    "img-src": "https://*.google-analytics.com https://*.googletagmanager.com",
    "connect-src": "https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com",
}


# Only on the pages with progress or meal photos (photos.views): the browser reads and saves photos in the member's own Drive itself.
DRIVE_SRC = {"img-src": "blob:", "connect-src": "https://www.googleapis.com", "form-action": "https://accounts.google.com"}


def csp_with(extra):
    parts = []
    for d in CSP.split("; "):
        name = d.split(" ", 1)[0]
        parts.append(f"{d} {extra[name]}" if name in extra else d)
    return "; ".join(parts)


def csp_for(request):
    # The consent page for an AI app (connector.oauth): browsers apply form-action to the redirect back to the app too.
    if getattr(request, "p12_form_origin", ""):
        return csp_with({"form-action": request.p12_form_origin})
    if getattr(request, "p12_analytics", False):
        return csp_with(ANALYTICS_SRC)
    return csp_with(DRIVE_SRC) if getattr(request, "p12_drive", False) else CSP


class SecurityHeadersMiddleware:
    """No inline or third-party script anywhere; the only embed is the click-to-load youtube-nocookie player.
    Inline style attributes come from the design templates, so styles allow 'unsafe-inline' (scripts never do)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not request.path.startswith("/admin/"):
            response.setdefault("Content-Security-Policy", csp_for(request))
        # Only the public marketing pages may be indexed. Not access control: private pages still require sign-in.
        from core.launch import is_public_page
        if "html" in response.get("Content-Type", "") and not is_public_page(request):
            response.setdefault("X-Robots-Tag", "noindex, nofollow")
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response
