from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from quizzes.models import QuizSeries

from .models import QuickAnswer, QuickPlayer, QuickRejoinRequest, QuickRoom
from .notifications import notify_host, notify_room
from .snapshots import build_snapshot, current_snapshot_question


ROOM_LIFETIME = timedelta(hours=24)
REJOIN_REQUEST_LIFETIME = timedelta(minutes=5)
QUESTION_READING_TIME = timedelta(seconds=5)


class ActiveQuickRoomExists(Exception):
    """У ведущего уже есть действующая комната для другого квиза."""

    pass


class NoPlayableRounds(Exception):
    """В квизе нет раундов с вопросами."""

    pass


class RoomPhaseConflict(Exception):
    """Текущее состояние комнаты не позволяет выполнить действие."""

    pass


class RoomFull(Exception):
    """Достигнут лимит действующих игроков в комнате."""

    pass


class NicknameTaken(Exception):
    """Нормализованный ник уже занят действующим игроком."""

    pass


class IconTaken(Exception):
    """Выбранная иконка уже занята действующим игроком."""


class PlayersNotReady(Exception):
    """Раунд ждёт хотя бы одного действующего игрока и готовности всех участников."""


class NoActivePlayers(Exception):
    """В комнате нет действующих игроков для начала квиза."""


class InvalidAnswerOption(Exception):
    """В снимке текущего вопроса нет присланного варианта ответа."""


@transaction.atomic
def open_room(*, host, series_id):
    """Открывает комнату для доступного квиза или возвращает действующую комнату."""
    series = (
        QuizSeries.objects.visible_to(host)
        .select_for_update(no_key=True)
        .get(pk=series_id)
    )
    get_user_model().objects.select_for_update().get(pk=host.pk)
    current_room = (
        QuickRoom.objects.select_for_update()
        .filter(host=host)
        .exclude(phase__in=[QuickRoom.Phase.FINISHED, QuickRoom.Phase.EXPIRED])
        .first()
    )
    now = timezone.now()

    if current_room is not None and current_room.expires_at > now:
        if current_room.series_id == series.pk:
            return current_room
        raise ActiveQuickRoomExists

    if not series.rounds.filter(questions__isnull=False).exists():
        raise NoPlayableRounds

    if current_room is not None:
        current_room.phase = QuickRoom.Phase.EXPIRED
        current_room.save(update_fields=['phase'])
        notify_room(current_room.pk)

    return QuickRoom.objects.create(
        host=host,
        series=series,
        expires_at=now + ROOM_LIFETIME,
    )


def _lock_host_room(*, host, room_id):
    """Проверяет доступ ведущего и срок комнаты, блокируя сначала квиз, затем комнату."""
    series_id = QuickRoom.objects.filter(pk=room_id, host=host).values('series_id')
    series = (
        QuizSeries.objects.visible_to(host)
        .select_for_update(no_key=True)
        .get(pk__in=series_id)
    )
    room = QuickRoom.objects.select_for_update().get(
        pk=room_id,
        host=host,
        series=series,
    )
    now = timezone.now()
    if room.expires_at <= now or room.phase == QuickRoom.Phase.EXPIRED:
        raise QuickRoom.DoesNotExist
    return room, series, now


@transaction.atomic
def begin_quiz(*, host, room_id):
    """Сохраняет снимок квиза, закрывает набор и открывает готовность первого раунда."""
    room, series, _ = _lock_host_room(host=host, room_id=room_id)
    if room.phase != QuickRoom.Phase.LOBBY:
        raise RoomPhaseConflict
    if not room.players.filter(status=QuickPlayer.Status.ACTIVE).exists():
        raise NoActivePlayers

    snapshot = build_snapshot(series)
    if not snapshot['rounds']:
        raise NoPlayableRounds

    room.snapshot = snapshot
    room.current_round_index = 0
    room.phase = QuickRoom.Phase.ROUND_READY
    room.expires_at = timezone.now() + ROOM_LIFETIME
    room.save(update_fields=['snapshot', 'current_round_index', 'phase', 'expires_at'])
    notify_room(room.pk)
    return room


def _lock_invited_room(invite_token):
    """Находит комнату по токену, блокирует квиз и комнату и проверяет срок доступа."""
    invitation = QuickRoom.objects.select_related('host').get(invite_token=invite_token)
    series = (
        QuizSeries.objects.visible_to(invitation.host)
        .select_for_update(no_key=True)
        .get(pk=invitation.series_id)
    )
    room = QuickRoom.objects.select_for_update().get(
        pk=invitation.pk,
        series=series,
        host_id=invitation.host_id,
        invite_token=invite_token,
    )
    now = timezone.now()
    if room.expires_at <= now or room.phase == QuickRoom.Phase.EXPIRED:
        raise QuickRoom.DoesNotExist
    return room, now


@transaction.atomic
def join_room(*, invite_token, nickname, normalized_nickname, icon_key, session_binding):
    """Возвращает игрока по действующей сессии или добавляет его в открытое лобби."""
    room, now = _lock_invited_room(invite_token)
    active_players = room.players.filter(status=QuickPlayer.Status.ACTIVE)
    if session_binding:
        player = active_players.filter(
            pk=session_binding['player_id'],
            access_version=session_binding['access_version'],
        ).first()
        if player is not None:
            return player

    if room.phase != QuickRoom.Phase.LOBBY:
        raise RoomPhaseConflict
    if active_players.count() >= 20:
        raise RoomFull
    if active_players.filter(normalized_nickname=normalized_nickname).exists():
        raise NicknameTaken
    if active_players.filter(icon_key=icon_key).exists():
        raise IconTaken

    player = QuickPlayer.objects.create(
        room=room,
        nickname=nickname,
        normalized_nickname=normalized_nickname,
        icon_key=icon_key,
    )
    room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=['expires_at'])
    notify_room(room.pk)
    return player


@transaction.atomic
def mark_ready(*, invite_token, session_binding, round_index):
    """Отмечает действующего игрока готовым, если прислан индекс текущего раунда."""
    if not session_binding:
        raise QuickPlayer.DoesNotExist

    room, now = _lock_invited_room(invite_token)
    player = room.players.get(
        pk=session_binding['player_id'],
        access_version=session_binding['access_version'],
        status=QuickPlayer.Status.ACTIVE,
    )
    if room.phase != QuickRoom.Phase.ROUND_READY or room.current_round_index != round_index:
        raise RoomPhaseConflict

    if not player.is_ready:
        player.is_ready = True
        player.save(update_fields=['is_ready'])
        room.expires_at = now + ROOM_LIFETIME
        room.save(update_fields=['expires_at'])
        notify_room(room.pk)


@transaction.atomic
def exclude_player(*, host, room_id, player_id):
    """Исключает игрока, отзывает доступ и отменяет ожидающие запросы на перенос."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    if room.phase == QuickRoom.Phase.FINISHED:
        raise RoomPhaseConflict

    player = room.players.get(pk=player_id)
    if player.status == QuickPlayer.Status.EXCLUDED:
        return

    player.status = QuickPlayer.Status.EXCLUDED
    player.is_ready = False
    player.access_version += 1
    player.save(update_fields=['status', 'is_ready', 'access_version'])
    player.rejoin_requests.filter(
        status=QuickRejoinRequest.Status.PENDING,
    ).update(status=QuickRejoinRequest.Status.CANCELLED)
    if room.phase == QuickRoom.Phase.QUESTION_OPEN:
        question = current_snapshot_question(room)
        if now > room.answer_deadline or _all_active_players_answered(room, question['id']):
            room.phase = QuickRoom.Phase.QUESTION_VERDICT
    room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=['phase', 'expires_at'])
    notify_room(room.pk)


@transaction.atomic
def request_rejoin(*, invite_token, normalized_nickname, round_index, browser_binding):
    """Создаёт или возвращает ожидающий запрос переноса из того же браузера."""
    room, now = _lock_invited_room(invite_token)
    if room.phase != QuickRoom.Phase.ROUND_READY or room.current_round_index != round_index:
        raise RoomPhaseConflict

    player = room.players.get(
        normalized_nickname=normalized_nickname,
        status=QuickPlayer.Status.ACTIVE,
    )
    pending = player.rejoin_requests.filter(
        browser_binding=browser_binding,
        requested_access_version=player.access_version,
        status=QuickRejoinRequest.Status.PENDING,
        expires_at__gt=now,
    ).first()
    if pending is not None:
        return pending

    transfer = player.rejoin_requests.create(
        browser_binding=browser_binding,
        requested_access_version=player.access_version,
        expires_at=min(now + REJOIN_REQUEST_LIFETIME, room.expires_at),
    )
    notify_room(room.pk)
    return transfer


@transaction.atomic
def decide_rejoin(*, host, room_id, request_id, approve):
    """Отклоняет запрос или отзывает прежний доступ и сбрасывает готовность игрока."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    transfer = QuickRejoinRequest.objects.select_related('player').get(
        pk=request_id,
        player__room=room,
    )
    player = transfer.player
    if (
        room.phase != QuickRoom.Phase.ROUND_READY
        or transfer.status != QuickRejoinRequest.Status.PENDING
        or transfer.expires_at <= now
        or player.status != QuickPlayer.Status.ACTIVE
        or transfer.requested_access_version != player.access_version
    ):
        raise RoomPhaseConflict

    if approve:
        player.access_version += 1
        player.is_ready = False
        player.save(update_fields=['access_version', 'is_ready'])
        transfer.status = QuickRejoinRequest.Status.APPROVED
        player.rejoin_requests.filter(
            status=QuickRejoinRequest.Status.PENDING,
        ).exclude(pk=transfer.pk).update(status=QuickRejoinRequest.Status.CANCELLED)
    else:
        transfer.status = QuickRejoinRequest.Status.REJECTED

    transfer.save(update_fields=['status'])
    notify_room(room.pk)
    return transfer


@transaction.atomic
def claim_rejoin(*, invite_token, request_id, browser_binding):
    """Возвращает статус переноса браузеру-заявителю и проверяет одобренный доступ."""
    if not browser_binding:
        raise QuickRejoinRequest.DoesNotExist

    room, now = _lock_invited_room(invite_token)
    transfer = QuickRejoinRequest.objects.select_related('player').get(
        pk=request_id,
        player__room=room,
        browser_binding=browser_binding,
        expires_at__gt=now,
    )
    if transfer.status == QuickRejoinRequest.Status.APPROVED and (
        transfer.player.status != QuickPlayer.Status.ACTIVE
        or transfer.player.access_version != transfer.requested_access_version + 1
    ):
        raise QuickRejoinRequest.DoesNotExist
    return transfer


def _set_answer_window(room, *, now):
    """Задаёт фазу приёма ответов и вычисляет дедлайн из лимита текущего раунда."""
    current_round = room.snapshot['rounds'][room.current_round_index]
    room.phase = QuickRoom.Phase.QUESTION_OPEN
    room.answers_opened_at = now
    room.answer_deadline = now + timedelta(seconds=current_round['time_limit_seconds'])


def _show_question(room, *, question_index, now):
    """Назначает вопрос и откладывает открытие ответов для чтения текста."""
    current_round = room.snapshot['rounds'][room.current_round_index]
    question = current_round['questions'][question_index]
    room.current_question_index = question_index
    if question['media_name']:
        room.phase = QuickRoom.Phase.QUESTION_MEDIA
        room.answers_opened_at = None
        room.answer_deadline = None
    else:
        _set_answer_window(room, now=now + QUESTION_READING_TIME)
    room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=[
        'current_question_index', 'phase', 'answers_opened_at', 'answer_deadline', 'expires_at',
    ])


@transaction.atomic
def start_round(*, host, room_id, round_index):
    """Проверяет готовность игроков и открывает первый вопрос текущего раунда."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    if room.phase != QuickRoom.Phase.ROUND_READY or room.current_round_index != round_index:
        raise RoomPhaseConflict

    active_players = room.players.filter(status=QuickPlayer.Status.ACTIVE)
    if not active_players.exists() or active_players.filter(is_ready=False).exists():
        raise PlayersNotReady

    QuickRejoinRequest.objects.filter(
        player__room=room,
        status=QuickRejoinRequest.Status.PENDING,
    ).update(status=QuickRejoinRequest.Status.CANCELLED)
    _show_question(room, question_index=0, now=now)
    notify_room(room.pk)
    return room


@transaction.atomic
def finish_question_media(*, host, room_id, question_id):
    """Открывает ответы после показа или пропуска медиа текущего вопроса."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    question = current_snapshot_question(room)
    if question is None or question['id'] != question_id:
        raise RoomPhaseConflict
    if room.phase == QuickRoom.Phase.QUESTION_OPEN and question['media_name']:
        return room
    if room.phase != QuickRoom.Phase.QUESTION_MEDIA:
        raise RoomPhaseConflict

    _set_answer_window(room, now=now)
    room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=['phase', 'answers_opened_at', 'answer_deadline', 'expires_at'])
    notify_room(room.pk)
    return room


def _answer_points(current_round, *, is_correct, elapsed):
    """Начисляет очки по правилам снимка с включительными границами блица."""
    if not is_correct:
        return 0
    if not current_round['dynamic_scoring_mode']:
        return current_round['points_per_correct']

    limit = timedelta(seconds=current_round['time_limit_seconds'])
    if elapsed * 10 <= limit * 3:
        return 4
    if elapsed * 10 <= limit * 7:
        return 2
    return 1


def _all_active_players_answered(room, question_id):
    """Проверяет, остались ли действующие игроки без ответа на вопрос."""
    answered_players = QuickAnswer.objects.filter(
        player__room=room,
        snapshot_question_id=question_id,
    ).values('player_id')
    return not room.players.filter(
        status=QuickPlayer.Status.ACTIVE,
    ).exclude(pk__in=answered_players).exists()


def settle_question_deadline(room):
    """Пытается закрыть просроченный вопрос и сообщает, когда нужно перечитать комнату."""
    now = timezone.now()
    if room.phase != QuickRoom.Phase.QUESTION_OPEN or now <= room.answer_deadline:
        return False

    updated = QuickRoom.objects.filter(
        pk=room.pk,
        phase=QuickRoom.Phase.QUESTION_OPEN,
        current_round_index=room.current_round_index,
        current_question_index=room.current_question_index,
        answer_deadline=room.answer_deadline,
        expires_at__gt=now,
    ).update(phase=QuickRoom.Phase.QUESTION_VERDICT)
    if updated:
        notify_room(room.pk)
    return True


@transaction.atomic
def submit_answer(*, invite_token, session_binding, question_id, option_id):
    """Принимает ответ в серверном окне, возвращает сохранённый повтор или закрывает просроченный вопрос."""
    if not session_binding:
        raise QuickPlayer.DoesNotExist

    room, now = _lock_invited_room(invite_token)
    player = room.players.get(
        pk=session_binding['player_id'],
        access_version=session_binding['access_version'],
        status=QuickPlayer.Status.ACTIVE,
    )
    question = current_snapshot_question(room)
    if question is None or question['id'] != question_id:
        raise RoomPhaseConflict

    previous_answer = player.answers.filter(snapshot_question_id=question_id).first()
    if room.phase == QuickRoom.Phase.QUESTION_OPEN and now > room.answer_deadline:
        room.phase = QuickRoom.Phase.QUESTION_VERDICT
        room.save(update_fields=['phase'])
        notify_room(room.pk)
        if previous_answer is None:
            return None, ''
    if previous_answer is not None:
        return previous_answer, question['fact']
    if room.phase != QuickRoom.Phase.QUESTION_OPEN or now < room.answers_opened_at:
        raise RoomPhaseConflict

    option = next((option for option in question['options'] if option['id'] == option_id), None)
    if option is None:
        raise InvalidAnswerOption

    current_round = room.snapshot['rounds'][room.current_round_index]
    answer = QuickAnswer.objects.create(
        player=player,
        snapshot_question_id=question_id,
        snapshot_option_id=option_id,
        received_at=now,
        is_correct=option['is_correct'],
        points_awarded=_answer_points(
            current_round,
            is_correct=option['is_correct'],
            elapsed=now - room.answers_opened_at,
        ),
    )
    if _all_active_players_answered(room, question_id):
        room.phase = QuickRoom.Phase.QUESTION_VERDICT
    room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=['phase', 'expires_at'])
    if room.phase == QuickRoom.Phase.QUESTION_VERDICT:
        notify_room(room.pk)
    else:
        notify_host(room.pk)
    return answer, question['fact']


@transaction.atomic
def close_question(*, host, room_id, question_id):
    """Закрывает текущий открытый вопрос по команде ведущего и сохраняет принятые ответы."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    question = current_snapshot_question(room)
    if question is None or question['id'] != question_id:
        raise RoomPhaseConflict
    if room.phase == QuickRoom.Phase.QUESTION_VERDICT:
        return room
    if room.phase != QuickRoom.Phase.QUESTION_OPEN or now < room.answers_opened_at:
        raise RoomPhaseConflict

    room.phase = QuickRoom.Phase.QUESTION_VERDICT
    if now <= room.answer_deadline:
        room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=['phase', 'expires_at'])
    notify_room(room.pk)
    return room


@transaction.atomic
def advance_question(*, host, room_id, question_id):
    """Переходит от вердикта к следующему вопросу или к итогам раунда."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    if room.phase != QuickRoom.Phase.QUESTION_VERDICT:
        raise RoomPhaseConflict
    question = current_snapshot_question(room)
    if question is None or question['id'] != question_id:
        raise RoomPhaseConflict

    next_index = room.current_question_index + 1
    current_round = room.snapshot['rounds'][room.current_round_index]
    if next_index < len(current_round['questions']):
        _show_question(room, question_index=next_index, now=now)
    else:
        room.phase = QuickRoom.Phase.ROUND_RESULTS
        room.current_question_index = None
        room.answers_opened_at = None
        room.answer_deadline = None
        room.expires_at = now + ROOM_LIFETIME
        room.save(update_fields=[
            'phase', 'current_question_index', 'answers_opened_at', 'answer_deadline', 'expires_at',
        ])
    notify_room(room.pk)
    return room


@transaction.atomic
def advance_round(*, host, room_id, round_index):
    """Переходит от итогов раунда к новой готовности или завершает партию."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    if room.phase != QuickRoom.Phase.ROUND_RESULTS or room.current_round_index != round_index:
        raise RoomPhaseConflict

    next_index = round_index + 1
    if next_index < len(room.snapshot['rounds']):
        room.players.filter(status=QuickPlayer.Status.ACTIVE).update(is_ready=False)
        room.current_round_index = next_index
        room.phase = QuickRoom.Phase.ROUND_READY
    else:
        room.phase = QuickRoom.Phase.FINISHED
    room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=['phase', 'current_round_index', 'expires_at'])
    notify_room(room.pk)
    return room


@transaction.atomic
def finish_room(*, host, room_id):
    """Завершает комнату по команде ведущего и сохраняет набранные очки."""
    room, _, now = _lock_host_room(host=host, room_id=room_id)
    if room.phase == QuickRoom.Phase.FINISHED:
        return room

    QuickRejoinRequest.objects.filter(
        player__room=room,
        status=QuickRejoinRequest.Status.PENDING,
    ).update(status=QuickRejoinRequest.Status.CANCELLED)
    room.phase = QuickRoom.Phase.FINISHED
    room.current_question_index = None
    room.answers_opened_at = None
    room.answer_deadline = None
    room.expires_at = now + ROOM_LIFETIME
    room.save(update_fields=[
        'phase', 'current_question_index', 'answers_opened_at', 'answer_deadline', 'expires_at',
    ])
    notify_room(room.pk)
    return room
