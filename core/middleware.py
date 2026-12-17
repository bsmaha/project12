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


class SecurityHeadersMiddleware:
    """No inline or third-party script anywhere; the only embed is the click-to-load youtube-nocookie player.
    Inline style attributes come from the design templates, so styles allow 'unsafe-inline' (scripts never do)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not request.path.startswith("/admin/"):
            response.setdefault("Content-Security-Policy", CSP)
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response
