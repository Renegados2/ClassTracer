"""ASGI entry point: `uvicorn config.asgi:application` (needed for live help-chat WebSockets).

HTTP goes to Django as usual. When HELP_REALTIME is "channels", /ws/help/ is served by
apps.help.consumers.HelpConsumer with the logged-in user from the session cookie.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

django_asgi_app = get_asgi_application()  # sets Django up before the imports below

from django.conf import settings  # noqa: E402

http_app = django_asgi_app
if settings.DEBUG:  # serve /static/ like runserver does
    from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler

    http_app = ASGIStaticFilesHandler(django_asgi_app)

if settings.HELP_REALTIME == "channels":
    from channels.auth import AuthMiddlewareStack
    from channels.routing import ProtocolTypeRouter, URLRouter
    from channels.security.websocket import AllowedHostsOriginValidator
    from django.urls import path

    from apps.help.consumers import HelpConsumer

    application = ProtocolTypeRouter({
        "http": http_app,
        "websocket": AllowedHostsOriginValidator(AuthMiddlewareStack(URLRouter([
            path("ws/help/", HelpConsumer.as_asgi()),
        ]))),
    })
else:
    application = http_app
