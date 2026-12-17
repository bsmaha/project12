"""Fixed-window rate limit on the shared Django cache (same approach as HashCP's sign-in limits, written fresh)."""
import hashlib
import time

from django.core.cache import cache


def client_ip(request):
    return request.META.get("REMOTE_ADDR", "?")


def rate_limited(bucket, key, limit, window_s):
    """True when this call is over the limit."""
    slot = int(time.time() // window_s)
    k = f"rl:{bucket}:{hashlib.sha256(str(key).encode()).hexdigest()[:32]}:{slot}"
    cache.add(k, 0, timeout=window_s)
    try:
        n = cache.incr(k)
    except ValueError:
        cache.set(k, 1, timeout=window_s)
        n = 1
    return n > limit
