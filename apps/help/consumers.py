"""WebSocket endpoint /ws/help/ (only used when Django Channels is installed and enabled).

Teachers join their own group on connect. Anyone may then send {"subscribe": <request id>}
to follow one request they are allowed to see. Events are pings ({"kind", "request_id",
"status"}); the browser refetches the request over HTTP.
"""

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from . import realtime


@database_sync_to_async
def _may_follow(user, request_id) -> bool:
    from . import services
    from .models import HelpRequest

    help_request = HelpRequest.objects.select_related("activity").filter(pk=request_id).first()
    return bool(help_request and services.can_view_request(user, help_request))


class HelpConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        self.joined = set()
        if getattr(user, "is_teacher", False):
            await self._join(realtime.teacher_group(user.pk))
        await self.accept()

    async def _join(self, group):
        if group not in self.joined:
            await self.channel_layer.group_add(group, self.channel_name)
            self.joined.add(group)

    async def receive_json(self, content, **kwargs):
        request_id = content.get("subscribe") if isinstance(content, dict) else None
        if isinstance(request_id, int) and not isinstance(request_id, bool):
            if await _may_follow(self.scope["user"], request_id):
                await self._join(realtime.request_group(request_id))
                await self.send_json({"subscribed": request_id})
            else:
                await self.send_json({"error": "not found", "request_id": request_id})
        # --- classroom (begin): {"announcements": <activity id>} follows the class banner pings ---
        activity_id = content.get("announcements") if isinstance(content, dict) else None
        if isinstance(activity_id, int) and not isinstance(activity_id, bool):
            from apps.classroom.realtime import activity_group, may_follow_activity

            if await database_sync_to_async(may_follow_activity)(self.scope["user"], activity_id):
                await self._join(activity_group(activity_id))
                await self.send_json({"announcements": activity_id})
            else:
                await self.send_json({"error": "not found", "activity_id": activity_id})
        # --- classroom (end) ---

    async def help_event(self, message):
        await self.send_json(message["event"])

    async def disconnect(self, code):
        for group in getattr(self, "joined", ()):
            await self.channel_layer.group_discard(group, self.channel_name)
