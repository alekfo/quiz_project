from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction


def room_group_name(room_id):
    """Возвращает имя WebSocket-группы комнаты Quickplay."""
    return f'quickplay.room.{room_id}'


def host_group_name(room_id):
    """Возвращает имя WebSocket-группы ведущего."""
    return f'quickplay.host.{room_id}'


def notify_room(room_id):
    """Планирует отправку сигнала обновления после коммита транзакции."""
    transaction.on_commit(
        lambda: _send_update(room_group_name(room_id)), robust=True,
    )


def notify_host(room_id):
    """Обновляет только экраны ведущего после коммита транзакции."""
    transaction.on_commit(
        lambda: _send_update(host_group_name(room_id)), robust=True,
    )


def _send_update(group_name):
    """Отправляет сигнал обновления подписчикам комнаты без игровых данных."""
    channel_layer = get_channel_layer()
    async_to_sync(channel_layer.group_send)(group_name, {'type': 'room.update'})
