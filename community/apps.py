from django.apps import AppConfig


class CommunityConfig(AppConfig):
    name = "community"

    def ready(self):
        from . import kinds, signals  # noqa: F401
        kinds.register("members", kinds.Members())
