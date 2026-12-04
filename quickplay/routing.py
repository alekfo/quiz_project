from channels.security.websocket import AllowedHostsOriginValidator
from django.urls import path

from .consumers import QuickRoomConsumer


quick_room_socket = AllowedHostsOriginValidator(QuickRoomConsumer.as_asgi())

websocket_urlpatterns = [
    path('ws/quickplay/room/<int:room_id>/', quick_room_socket),
    path('ws/quickplay/invite/<slug:token>/', quick_room_socket),
]
