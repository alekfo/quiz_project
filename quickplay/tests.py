from unittest.mock import patch
from uuid import uuid4

from django.http import HttpResponse
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from quiz_project.testing import BaseTestCase, make_series, make_user

from .models import QuickPlayer, QuickRoom
from .notifications import host_group_name, room_group_name
from .services import begin_quiz, open_room, start_round, submit_answer
from .snapshots import current_snapshot_question


class AnswerNotificationTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        host = make_user('notification-host')
        room = open_room(host=host, series_id=make_series(host).pk)
        self.players = [
            QuickPlayer.objects.create(
                room=room,
                nickname=name,
                normalized_nickname=name.lower(),
                is_ready=True,
            )
            for name in ('Анна', 'Иван')
        ]
        begin_quiz(host=host, room_id=room.pk)
        self.room = start_round(host=host, room_id=room.pk, round_index=0)
        self.room.answers_opened_at = timezone.now()
        self.room.save(update_fields=['answers_opened_at'])
        self.question = current_snapshot_question(self.room)

    def test_transfer_during_question_preserves_answer_and_revokes_old_browser(self):
        from .services import request_rejoin, decide_rejoin, claim_rejoin
        from .state import host_state, player_state

        player = self.players[0]
        self.answer(player)
        token = self.room.invite_token
        binding = uuid4()
        transfer = request_rejoin(invite_token=token, normalized_nickname=player.normalized_nickname,
                                  round_index=0, browser_binding=binding)
        self.assertEqual(host_state(self.room)['rejoin_requests'][0]['id'], transfer.pk)
        self.answer(self.players[1])
        decide_rejoin(host=self.room.host, room_id=self.room.pk, request_id=transfer.pk, approve=True)
        restored = claim_rejoin(invite_token=token, request_id=transfer.pk, browser_binding=binding).player
        self.assertEqual(restored.pk, player.pk)
        self.assertEqual(restored.access_version, player.access_version + 1)
        self.assertEqual(player_state(restored)['verdict']['option_id'], self.question['options'][0]['id'])
        with self.assertRaises(QuickPlayer.DoesNotExist):
            self.answer(player)

    def test_old_snapshot_keeps_text_only_fact(self):
        from .state import host_state, player_state

        self.question.pop('media_fact_name', None)
        self.question.pop('media_fact_kind', None)
        self.question['fact'] = 'Text only'
        self.room.save(update_fields=['snapshot'])
        self.answer(self.players[0])
        self.players[0].refresh_from_db()
        verdict = player_state(self.players[0])['verdict']
        self.assertNotIn('fact', verdict)
        self.answer(self.players[1])
        self.room.refresh_from_db()
        self.assertEqual(host_state(self.room)['question']['fact'], 'Text only')
        self.assertNotIn('media_fact_url', verdict)

    def test_fact_only_for_host_after_closing(self):
        from .state import host_state, player_state

        self.question.update(media_fact_name='fact.mp4', media_fact_kind='video', fact='')
        self.room.save(update_fields=['snapshot'])
        player = self.players[0]
        token = self.room.invite_token
        session = self.client.session
        session[f'quickplay_player_{token}'] = {'player_id': player.pk, 'access_version': player.access_version}
        session.save()
        url = reverse('quickplay:answer', args=[token, self.question['id']]).replace('/answer/', '/fact/')
        host = Client()
        host.force_login(self.room.host)
        host_url = reverse('quickplay:host_fact_media', args=[self.room.pk, self.question['id']])
        self.assertNotIn('media_fact_url', host_state(self.room)['question'])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(host.get(host_url).status_code, 404)
        for _ in range(2):
            response = self.client.post(reverse('quickplay:answer', args=[token, self.question['id']]), {
                'option_id': self.question['options'][0]['id'],
            })
            self.assertFalse({'fact', 'media_fact_url', 'media_fact_kind'} & response.json().keys())
        player.refresh_from_db()
        self.assertNotIn('media_fact_url', player_state(player)['verdict'])
        self.assertEqual(Client().get(url).status_code, 404)
        with patch('quickplay.views.question_media_response_by_name', return_value=HttpResponse(b'fact')):
            self.assertEqual(self.client.get(url).status_code, 404)
            self.answer(self.players[1])
            self.room.refresh_from_db()
            self.assertEqual(host_state(self.room)['question']['media_fact_url'], host_url)
            result = host_state(self.room)
            self.assertNotIn('correct_option_id', result['question'])
            self.assertEqual(len(result['overall_standings']), len(self.players))
            self.assertNotIn('overall_standings', player_state(player))
            self.assertEqual(self.client.get(host_url).status_code, 404)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(host.get(host_url).content, b'fact')

    def answer(self, player):
        return submit_answer(
            invite_token=self.room.invite_token,
            session_binding={
                'player_id': player.pk,
                'access_version': player.access_version,
            },
            question_id=self.question['id'],
            option_id=self.question['options'][0]['id'],
        )

    @patch('quickplay.notifications._send_update')
    def test_intermediate_answer_notifies_only_host_after_commit(self, send):
        with self.captureOnCommitCallbacks(execute=True):
            self.answer(self.players[0])
            send.assert_not_called()
        send.assert_called_once_with(host_group_name(self.room.pk))

    @patch('quickplay.notifications._send_update')
    def test_last_answer_notifies_whole_room(self, send):
        self.answer(self.players[0])
        with self.captureOnCommitCallbacks(execute=True):
            self.answer(self.players[1])
        send.assert_called_once_with(room_group_name(self.room.pk))
        self.room.refresh_from_db()
        self.assertEqual(self.room.phase, QuickRoom.Phase.QUESTION_VERDICT)

    @patch('quickplay.notifications._send_update')
    def test_duplicate_answer_sends_no_notification(self, send):
        self.answer(self.players[0])
        with self.captureOnCommitCallbacks(execute=True):
            self.answer(self.players[0])
        send.assert_not_called()


class JoinIconTests(BaseTestCase):
    """Проверяет повторный выбор иконки после конфликта при входе."""

    def test_taken_icon_returns_fresh_choices_and_keeps_nickname(self):
        host = make_user('quickplay-icon-host')
        room = open_room(host=host, series_id=make_series(host).pk)
        url = reverse('quickplay:join', args=[room.invite_token])
        first = self.client.post(url, {'nickname': 'Саша', 'icon_key': 'fox'}, HTTP_ACCEPT='text/html')
        self.assertEqual(first.status_code, 302)

        second = Client().post(url, {'nickname': 'Женя', 'icon_key': 'fox'}, HTTP_ACCEPT='text/html')
        self.assertContains(second, 'Эта иконка уже занята. Выберите другую.', status_code=409)
        state = second.context['initial_state']
        self.assertEqual(state['nickname'], 'Женя')
        self.assertEqual(
            {icon['key'] for icon in state['available_icons']},
            set(QuickPlayer.Icon.values) - {'fox'},
        )
        self.assertEqual(list(room.players.values_list('nickname', 'icon_key')), [('Саша', 'fox')])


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
