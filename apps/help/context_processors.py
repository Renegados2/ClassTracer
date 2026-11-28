from django.conf import settings


def help_settings(request):
    """How the help widgets get updates: a WebSocket ping (with a slow safety poll) or polling."""
    return {
        "help_realtime": settings.HELP_REALTIME,
        "help_poll_seconds": settings.HELP_POLL_SECONDS,
    }
