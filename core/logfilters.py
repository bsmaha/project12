"""Tokens in verification and reset links must never reach logs (pattern from HashCP's RedactSecrets)."""
import logging
import re

_SECRET_PATHS = re.compile(r"(/verify/|/reset/)[^\s?'\"]+")


def redact(text):
    return _SECRET_PATHS.sub(r"\1[redacted]", text)


class RedactSecrets(logging.Filter):
    def filter(self, record):
        record.msg = redact(str(record.msg))
        if record.args:
            args = record.args if isinstance(record.args, tuple) else (record.args,)
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in args)
        if getattr(record, "request", None) is not None:
            record.request = None
        return True
