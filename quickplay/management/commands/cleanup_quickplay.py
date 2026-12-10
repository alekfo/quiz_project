import logging
from functools import partial

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from quickplay.models import QuickRoom
from quickplay.notifications import notify_room


BATCH_SIZE = 200
logger = logging.getLogger(__name__)


class Command(BaseCommand):
    """Удаляет просроченные комнаты Quickplay и их зависимые записи."""

    help = 'Удаляет просроченные комнаты быстрой игры.'

    def handle(self, *args, **options):
        """Обходит комнаты с истёкшим к началу запуска сроком и печатает число удалённых."""
        cutoff = timezone.now()
        last_pk = 0
        deleted_rooms = 0

        while True:
            batch = list(
                QuickRoom.objects.filter(pk__gt=last_pk, expires_at__lte=cutoff)
                .order_by('pk')
                .values_list('pk', flat=True)[:BATCH_SIZE]
            )
            if not batch:
                break

            for room_id in batch:
                with transaction.atomic():
                    room = QuickRoom.objects.select_for_update().filter(pk=room_id).first()
                    if room is None or room.expires_at > cutoff:
                        continue
                    log_deletion = partial(
                        logger.info,
                        'Удалена просроченная комната Quickplay: room_id=%s host_id=%s '
                        'series_id=%s phase=%s expires_at=%s',
                        room_id, room.host_id, room.series_id, room.phase, room.expires_at.isoformat(),
                    )
                    room.delete()
                    transaction.on_commit(log_deletion, robust=True)
                    notify_room(room_id)
                    deleted_rooms += 1
            last_pk = batch[-1]

        self.stdout.write(f'Удалено комнат Quickplay: {deleted_rooms}')
