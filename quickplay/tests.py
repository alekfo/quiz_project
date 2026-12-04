from django.urls import reverse

from quiz_project.testing import BaseTestCase, make_series, make_user

from .models import QuickPlayer, QuickRoom
from .services import open_room


class BeginQuizTests(BaseTestCase):
    """Проверяет минимальный состав комнаты при начале квиза."""

    def test_begin_requires_an_active_player(self):
        """Пустое лобби и лобби с исключённым игроком остаются открытыми."""
        host = make_user('quickplay-host')
        room = open_room(host=host, series_id=make_series(host).pk)
        self.client.force_login(host)
        url = reverse('quickplay:begin', args=[room.pk])

        for excluded_only in (False, True):
            with self.subTest(excluded_only=excluded_only):
                if excluded_only:
                    QuickPlayer.objects.create(
                        room=room,
                        nickname='Исключённый',
                        normalized_nickname='исключённый',
                        status=QuickPlayer.Status.EXCLUDED,
                    )
                response = self.client.post(url, HTTP_ACCEPT='application/json')
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()['error'], 'Для начала квиза нужен хотя бы один игрок.')
                room.refresh_from_db()
                self.assertEqual(room.phase, QuickRoom.Phase.LOBBY)
                self.assertIsNone(room.snapshot)

        QuickPlayer.objects.create(room=room, nickname='Игрок', normalized_nickname='игрок')
        response = self.client.post(url, HTTP_ACCEPT='application/json')
        self.assertRedirects(response, reverse('quickplay:host_room', args=[room.pk]), fetch_redirect_response=False)
        room.refresh_from_db()
        self.assertEqual(room.phase, QuickRoom.Phase.ROUND_READY)
        self.assertIsNotNone(room.snapshot)
