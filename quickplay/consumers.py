import json

from asgiref.sync import async_to_sync
from channels.generic.websocket import WebsocketConsumer
from django.core.serializers.json import DjangoJSONEncoder

from .models import QuickPlayer, QuickRoom
from .notifications import room_group_name
from .state import get_host_room, get_player_for_session, host_state, player_state


class QuickRoomConsumer(WebsocketConsumer):
    """Отдаёт состояние Quickplay ведущему или игроку после проверки доступа."""

    def connect(self):
        """Проверяет доступ, подписывается на комнату и отдаёт актуальное состояние."""
        try:
            room_id, _ = self._get_state()
        except (QuickRoom.DoesNotExist, QuickPlayer.DoesNotExist):
            self.close()
            return

        self.group_name = room_group_name(room_id)
        async_to_sync(self.channel_layer.group_add)(self.group_name, self.channel_name)
        self.accept()
        self._send_current_state()

    def disconnect(self, close_code):
        """Удаляет закрывшееся соединение из группы комнаты."""
        if hasattr(self, 'group_name'):
            async_to_sync(self.channel_layer.group_discard)(self.group_name, self.channel_name)

    def receive(self, text_data=None, bytes_data=None):
        """Перечитывает состояние по запросу клиента, например на дедлайне."""
        if text_data == 'refresh':
            self._send_current_state()

    def room_update(self, event):
        """Перечитывает состояние при уведомлении об изменении комнаты."""
        self._send_current_state()

    def _get_state(self):
        """Проверяет роль соединения и собирает доступное ей состояние комнаты."""
        params = self.scope['url_route']['kwargs']
        if 'room_id' in params:
            host = self.scope['user']
            if not host.is_authenticated:
                raise QuickRoom.DoesNotExist
            room = get_host_room(host=host, room_id=params['room_id'])
            return room.pk, host_state(room)

        token = params['token']
        player = get_player_for_session(
            invite_token=token,
            session_binding=self.scope['session'].get(f'quickplay_player_{token}'),
        )
        return player.room_id, player_state(player)

    def _send_current_state(self):
        """Отправляет свежий JSON или закрывает соединение при потере доступа."""
        try:
            _, state = self._get_state()
        except (QuickRoom.DoesNotExist, QuickPlayer.DoesNotExist):
            self.close(code=4404)
            return
        self.send(text_data=json.dumps({'type': 'state', 'state': state}, cls=DjangoJSONEncoder))
