"""Проверка протокола Quickplay без Chrome и внешних сетевых подключений."""
from contextlib import AsyncExitStack, asynccontextmanager

from channels.db import database_sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from quickplay.models import QuickPlayer
from quickplay.services import begin_quiz, open_room, start_round
from quickplay.snapshots import current_snapshot_question
from quiz_project.testing import TEST_SETTINGS

from .fixtures import make_quickplay


@override_settings(**TEST_SETTINGS, ALLOWED_HOSTS=['localhost', 'testserver'])
class QuickplaySocketTests(TransactionTestCase):
    def setUp(self):
        host, series = make_quickplay()
        self.client.force_login(host)
        room = open_room(host=host, series_id=series.pk)
        token = room.invite_token
        self.host_path = f'/ws/quickplay/room/{room.pk}/'
        self.guest_path = f'/ws/quickplay/invite/{token}/'
        self.first, self.second = Client(), Client()
        for index, guest in enumerate((self.first, self.second)):
            response = guest.post(reverse('quickplay:join', args=[token]), {
                'nickname': f'Гость {index}',
                'icon_key': QuickPlayer.Icon.values[index],
            })
            self.assertEqual(response.status_code, 200)
        begin_quiz(host=host, room_id=room.pk)
        for guest in (self.first, self.second):
            response = guest.post(reverse('quickplay:ready', args=[token]), {'round_index': 0})
            self.assertEqual(response.status_code, 200)
        room = start_round(host=host, room_id=room.pk, round_index=0)
        # Пропускаем только фазу чтения вопроса, без ожидания по таймеру.
        room.answers_opened_at = timezone.now()
        room.save(update_fields=['answers_opened_at'])
        question = current_snapshot_question(room)
        self.answer_url = reverse('quickplay:answer', args=[token, question['id']])
        self.correct = next(o['id'] for o in question['options'] if o['is_correct'])

    @asynccontextmanager
    async def socket(self, client, path):
        from quiz_project.asgi import application

        session = client.cookies[settings.SESSION_COOKIE_NAME]
        cookie = f'{session.key}={session.coded_value}'
        ws = WebsocketCommunicator(application, path, headers=[
            (b'origin', b'http://localhost'), (b'cookie', cookie.encode('ascii')),
        ])
        connected, _ = await ws.connect()
        self.assertTrue(connected)
        try:
            yield ws
        finally:
            await ws.disconnect()

    async def state(self, ws):
        frame = await ws.receive_json_from(timeout=3)
        self.assertEqual(frame['type'], 'state')
        return frame['state']

    async def test_host_push_private_verdict_and_reconnect(self):
        async with AsyncExitStack() as stack:
            host = await stack.enter_async_context(self.socket(self.client, self.host_path))
            second = await stack.enter_async_context(self.socket(self.second, self.guest_path))
            initial = await self.state(host)
            self.assertFalse(any(player['has_answered'] for player in initial['players']))
            other = await self.state(second)
            async with self.socket(self.first, self.guest_path) as first:
                player = await self.state(first)
                response = await database_sync_to_async(self.first.post)(
                    self.answer_url, {'option_id': self.correct},
                )
                self.assertEqual(response.status_code, 200)
                verdict = response.json()
                score = verdict.pop('score')
                self.assertTrue(verdict['is_correct'])
                self.assertEqual(verdict['option_id'], self.correct)
                self.assertEqual(score, verdict['points_awarded'])
                # Ведущий не запрашивает refresh и не опрашивает HTTP.
                pushed = await self.state(host)
                self.assertEqual(
                    {p['id']: p['has_answered'] for p in pushed['players']},
                    {player['player_id']: True, other['player_id']: False},
                )
                self.assertTrue(await second.receive_nothing())
                await second.send_to(text_data='refresh')
                refreshed = await self.state(second)
                self.assertNotEqual(refreshed.pop('server_time'), other.pop('server_time'))
                self.assertEqual(refreshed, other)
                self.assertNotIn('verdict', other)
            async with self.socket(self.first, self.guest_path) as restored:
                state = await self.state(restored)
                self.assertEqual(state['player_id'], player['player_id'])
                self.assertEqual(state['verdict'], verdict)
                self.assertEqual(state['score'], score)
