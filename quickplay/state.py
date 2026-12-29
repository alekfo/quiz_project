from django.db.models import F, Q, Sum
from django.urls import reverse
from django.utils import timezone

from quizzes.models import QuizSeries

from .models import QuickAnswer, QuickPlayer, QuickRejoinRequest, QuickRoom
from .services import settle_question_deadline
from .snapshots import current_snapshot_question


def active_host_room_id(host):
    """Возвращает ID действующей комнаты с доступным квизом для ссылки в меню."""
    return QuickRoom.objects.filter(
        host=host,
        expires_at__gt=timezone.now(),
        series__in=QuizSeries.objects.visible_to(host),
    ).exclude(
        phase__in=[QuickRoom.Phase.FINISHED, QuickRoom.Phase.EXPIRED],
    ).values_list('pk', flat=True).first()


def get_invited_room(invite_token):
    """Находит комнату по приглашению и проверяет срок и доступ ведущего к квизу."""
    room = QuickRoom.objects.select_related('host', 'series').filter(
        expires_at__gt=timezone.now(),
    ).exclude(phase=QuickRoom.Phase.EXPIRED).get(invite_token=invite_token)
    if not QuizSeries.objects.visible_to(room.host).filter(pk=room.series_id).exists():
        raise QuickRoom.DoesNotExist
    return room


def get_host_room(*, host, room_id):
    """Проверяет доступ ведущего и возвращает комнату с учётом дедлайна вопроса."""
    rooms = QuickRoom.objects.filter(
        host=host,
        pk=room_id,
        expires_at__gt=timezone.now(),
        series__in=QuizSeries.objects.visible_to(host),
    ).exclude(phase=QuickRoom.Phase.EXPIRED)
    room = rooms.get()
    if settle_question_deadline(room):
        return rooms.filter(expires_at__gt=timezone.now()).get()
    return room


def get_player_for_session(*, invite_token, session_binding):
    """Проверяет сессию игрока и возвращает его состояние с учётом дедлайна."""
    if not session_binding:
        raise QuickPlayer.DoesNotExist

    players = QuickPlayer.objects.select_related('room__host').filter(
        status=QuickPlayer.Status.ACTIVE,
        room__invite_token=invite_token,
        room__expires_at__gt=timezone.now(),
        pk=session_binding['player_id'],
        access_version=session_binding['access_version'],
    ).exclude(room__phase=QuickRoom.Phase.EXPIRED)
    player = players.get()
    visible_series = QuizSeries.objects.visible_to(player.room.host).filter(pk=player.room.series_id)
    if not visible_series.exists():
        raise QuickPlayer.DoesNotExist
    if settle_question_deadline(player.room):
        return players.filter(
            room__expires_at__gt=timezone.now(),
            room__series__in=visible_series,
        ).get()
    return player


def _room_state(room):
    """Собирает общую фазу и правила текущего раунда без содержимого вопросов."""
    payload = {
        'room_id': room.pk,
        'phase': room.phase,
        'round_index': room.current_round_index,
    }
    if room.snapshot and room.current_round_index is not None:
        rounds = room.snapshot['rounds']
        current_round = rounds[room.current_round_index]
        payload.update(
            title=room.snapshot['title'],
            description=room.snapshot['description'],
            round_count=len(rounds),
            round={
                'subject': current_round['subject'],
                'question_count': len(current_round['questions']),
                'time_limit_seconds': current_round['time_limit_seconds'],
                'points_per_correct': current_round['points_per_correct'],
                'dynamic_scoring_mode': current_round['dynamic_scoring_mode'],
            },
        )
    return payload


def _question_state(room, *, include_prompt):
    """Показывает текущий вопрос и раскрывает общий вердикт ведущему после закрытия."""
    if room.phase not in (
        QuickRoom.Phase.QUESTION_MEDIA,
        QuickRoom.Phase.QUESTION_OPEN,
        QuickRoom.Phase.QUESTION_VERDICT,
    ):
        return {}

    question = current_snapshot_question(room)
    payload = {'id': question['id']}
    if include_prompt:
        payload.update(
            text=question['text'],
            media_kind=question['media_kind'] if question['media_name'] else '',
        )
        if question['media_name']:
            payload['media_url'] = reverse(
                'quickplay:question_media',
                kwargs={'pk': room.pk, 'question_id': question['id']},
            )
    if room.phase == QuickRoom.Phase.QUESTION_OPEN and timezone.now() < room.answers_opened_at:
        return {
            'phase': 'question_reading',
            'question': payload,
            'answers_opened_at': room.answers_opened_at,
        }
    if room.phase == QuickRoom.Phase.QUESTION_OPEN or (
        include_prompt and room.phase == QuickRoom.Phase.QUESTION_VERDICT
    ):
        payload['options'] = [
            {'id': option['id'], 'text': option['text']}
            for option in question['options']
        ]
    if include_prompt and room.phase == QuickRoom.Phase.QUESTION_VERDICT:
        payload['correct_option_id'] = next(
            (option['id'] for option in question['options'] if option['is_correct']),
            None,
        )
        payload.update(_fact_payload(question, room, host=True))
    return {'question': payload, 'answer_deadline': room.answer_deadline}


def _fact_payload(question, room, *, host=False):
    payload = {'fact': question['fact']}
    if question.get('media_fact_name'):
        route = 'quickplay:host_fact_media' if host else 'quickplay:player_fact_media'
        payload.update(
            media_fact_kind=question['media_fact_kind'],
            media_fact_url=reverse(route, args=[room.pk if host else room.invite_token, question['id']]),
        )
    return payload


def answer_verdict(answer, *, question):
    """Собирает личный вердикт по сохранённому ответу или отмечает пропуск."""
    if answer is None:
        return {'is_skipped': True, 'points_awarded': 0}
    return {
        'option_id': answer.snapshot_option_id,
        'is_correct': answer.is_correct,
        'is_skipped': False,
        'points_awarded': answer.points_awarded,
        **_fact_payload(question, answer.player.room),
    }


def _standings(room, *, round_index=None, player_id=None):
    """Возвращает суммы очков за раунд или партию, включая исключённых игроков."""
    players = room.players.all()
    if player_id is not None:
        players = players.filter(pk=player_id)

    answer_filter = None
    if round_index is not None:
        questions = room.snapshot['rounds'][round_index]['questions']
        answer_filter = Q(answers__snapshot_question_id__in=[question['id'] for question in questions])
    return players.annotate(
        points=Sum('answers__points_awarded', filter=answer_filter, default=0),
    ).order_by('-points', 'pk').values('id', 'nickname', 'icon_key', 'status', 'points')


def host_state(room):
    """Возвращает состояние ведущего, включая игроков, текущий вопрос или таблицы очков."""
    payload = _room_state(room)
    payload.update(_question_state(room, include_prompt=True))
    payload['players'] = list(
        room.players.order_by('pk').values('id', 'nickname', 'icon_key', 'status', 'is_ready'),
    )
    if room.phase == QuickRoom.Phase.LOBBY or room.can_rejoin:
        payload['invite_url'] = reverse('quickplay:invitation', kwargs={'token': room.invite_token})
    if room.phase in (QuickRoom.Phase.QUESTION_OPEN, QuickRoom.Phase.QUESTION_VERDICT):
        answered_ids = set(QuickAnswer.objects.filter(
            player__room=room,
            snapshot_question_id=payload['question']['id'],
        ).values_list('player_id', flat=True))
        for player in payload['players']:
            player['has_answered'] = player['id'] in answered_ids
    if room.can_rejoin:
        pending = QuickRejoinRequest.objects.filter(
            player__room=room,
            player__status=QuickPlayer.Status.ACTIVE,
            requested_access_version=F('player__access_version'),
            status=QuickRejoinRequest.Status.PENDING,
            expires_at__gt=timezone.now(),
        ).order_by('expires_at', 'pk').values('id', nickname=F('player__nickname'))
        payload['rejoin_requests'] = list(pending)
        if room.phase == QuickRoom.Phase.ROUND_READY and room.current_round_index > 0:
            payload['overall_standings'] = list(_standings(room))
    if room.phase == QuickRoom.Phase.ROUND_RESULTS:
        payload['round_standings'] = list(_standings(room, round_index=room.current_round_index))
    if room.phase == QuickRoom.Phase.FINISHED:
        payload['overall_standings'] = list(_standings(room))
    return payload


def player_score(player, *, round_index=None):
    """Суммирует очки игрока за партию или указанный раунд."""
    answers = player.answers.all()
    if round_index is not None:
        questions = player.room.snapshot['rounds'][round_index]['questions']
        answers = answers.filter(snapshot_question_id__in=[question['id'] for question in questions])
    return answers.aggregate(points=Sum('points_awarded', default=0))['points']


def player_state(player):
    """Возвращает игроку состояние вопроса, личный вердикт или результат."""
    payload = _room_state(player.room)
    if 'title' not in payload:
        payload['title'] = player.room.series.title
    payload.update(_question_state(player.room, include_prompt=False))
    round_index = None
    if player.room.phase in (
        QuickRoom.Phase.QUESTION_MEDIA,
        QuickRoom.Phase.QUESTION_OPEN,
        QuickRoom.Phase.QUESTION_VERDICT,
        QuickRoom.Phase.ROUND_RESULTS,
    ):
        round_index = player.room.current_round_index
    payload.update(
        player_id=player.pk,
        nickname=player.nickname,
        icon_key=player.icon_key,
        is_ready=player.is_ready,
        score=player_score(player, round_index=round_index),
    )
    if player.room.phase in (QuickRoom.Phase.QUESTION_OPEN, QuickRoom.Phase.QUESTION_VERDICT):
        question = current_snapshot_question(player.room)
        answer = player.answers.filter(snapshot_question_id=question['id']).first()
        if answer is not None or player.room.phase == QuickRoom.Phase.QUESTION_VERDICT:
            payload['verdict'] = answer_verdict(answer, question=question)
    if player.room.phase == QuickRoom.Phase.ROUND_RESULTS:
        payload['round_result'] = _standings(
            player.room, round_index=player.room.current_round_index, player_id=player.pk,
        ).get()
    if player.room.phase == QuickRoom.Phase.FINISHED:
        payload['overall_result'] = _standings(player.room, player_id=player.pk).get()
    return payload
