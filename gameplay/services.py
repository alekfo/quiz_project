from datetime import timedelta
from typing import List

from django.db.models import Sum
from django.db.models import Q
from django.contrib.auth import get_user_model
from django.utils import timezone

from gameplay.models import GameAnswer, GameParticipant, SeriesRun, GameSession
from multiplayer.models import Room, RoomPlayer

User = get_user_model()

MEDIA_WARNING_SECONDS = 2
MEDIA_LOAD_SECONDS = 10
ROOM_MEDIA_LOAD_SECONDS = 15


def get_media_load_deadline(session: GameSession, answer: GameAnswer | None):
    """Возвращает предельное время готовности медиа для игрока."""
    player_deadline = (
        answer.shown_at + timedelta(seconds=MEDIA_LOAD_SECONDS)
        if answer is not None
        else None
    )
    if session.mode == "solo":
        return player_deadline

    assigned_at = session.current_question_assigned_at or session.started_at
    room_deadline = assigned_at + timedelta(seconds=ROOM_MEDIA_LOAD_SECONDS)
    if player_deadline is None:
        return room_deadline
    return min(player_deadline, room_deadline)


def get_answer_opens_at(answer: GameAnswer, *, has_media: bool):
    """Возвращает начало отсчёта для ответа или None, пока медиа не готово."""
    return answer.media_answer_opens_at if has_media else answer.shown_at


def get_media_state(session: GameSession, answer: GameAnswer, now):
    """Готовит для игрока стадию показа и серверные отметки времени."""
    opens_at = answer.media_answer_opens_at
    if answer.media_failed:
        phase = "failed"
    elif answer.answered_at or answer.is_skipped:
        phase = "finished"
    elif opens_at is not None and now >= opens_at:
        phase = "answer"
    elif answer.media_started_at is not None:
        phase = "playing"
    else:
        phase = "loading"

    return {
        "phase": phase,
        "server_now": now.isoformat(),
        "load_deadline": get_media_load_deadline(session, answer).isoformat(),
        "warning_ends_at": (
            answer.shown_at + timedelta(seconds=MEDIA_WARNING_SECONDS)
        ).isoformat(),
        "started_at": answer.media_started_at.isoformat() if answer.media_started_at else None,
        "answer_opens_at": opens_at.isoformat() if opens_at else None,
    }


def get_media_room_controls(session: GameSession, *, is_host: bool, all_answered: bool):
    """Возвращает ведущему разрешённые действия и время следующего обновления."""
    if not is_host:
        return {"can_advance": False, "can_force_advance": False, "refresh_at": None}

    if all_answered:
        return {"can_advance": True, "can_force_advance": False, "refresh_at": None}

    answers = {
        answer.participant_id: answer
        for answer in GameAnswer.objects.filter(
            participant__session=session, question_id=session.current_question_id,
        )
    }
    now = timezone.now()
    deadlines = []
    for participant in session.participants.all():
        answer = answers.get(participant.pk)
        if answer is not None and (answer.answered_at or answer.is_skipped):
            continue
        if answer is not None and answer.media_answer_opens_at is not None:
            deadline = answer.media_answer_opens_at + timedelta(
                seconds=session.quiz.time_limit_seconds, microseconds=1,
            )
        else:
            deadline = get_media_load_deadline(session, answer)
        deadlines.append(max(now, deadline))

    return {
        "can_advance": False,
        "can_force_advance": True,
        "refresh_at": min(deadlines).isoformat() if deadlines else None,
    }


def expire_media_answers(session: GameSession, now):
    """Под блокировкой сессии фиксирует пропуски и возвращает новые записи пропусков."""
    answers = {
        answer.participant_id: answer
        for answer in GameAnswer.objects.filter(
            participant__session=session, question_id=session.current_question_id
        )
    }
    expired = []
    for participant in session.participants.all():
        answer = answers.get(participant.pk)
        if answer is not None and (answer.answered_at or answer.is_skipped):
            continue

        opens_at = answer.media_answer_opens_at if answer is not None else None
        if opens_at is None:
            deadline = get_media_load_deadline(session, answer)
            if deadline is None or now < deadline:
                continue
        elif now <= opens_at + timedelta(seconds=session.quiz.time_limit_seconds):
            continue

        if answer is None:
            answer = GameAnswer(participant=participant, question_id=session.current_question_id)
        answer.is_skipped = True
        answer.media_failed = opens_at is None
        answer.answered_at = now
        if answer.pk is None:
            answer.save()
        else:
            answer.save(update_fields=["is_skipped", "media_failed", "answered_at"])
        expired.append(answer)

    return expired


def get_series_progress(series_run: SeriesRun) -> dict:
    completed_sessions = [
        game_session
        for game_session in series_run.game_sessions.all()
        if game_session.status == "completed"
    ]
    current_round = series_run.series.rounds.filter(round_order=series_run.current_round_index).first()

    is_completed = series_run.status != "in_progress"

    #получаем список инстансов GameParticipant для данной series_run, группируем их
    #с помощью values по user_id а второй столбец будет просчитанной суммой score у всех одинаковых user_id
    scores = list(
        GameParticipant.objects
        .filter(session__series_run=series_run, session__status="completed")
        .values("user_id")
        .annotate(total_score=Sum("score"))
        .order_by("-total_score")
    )

    #формируем словарь {"user_id": user_instance}
    users_by_id = User.objects.in_bulk([row["user_id"] for row in scores])

    #формируем конечный список из (user_instance, total_score)
    leaderboard = [(users_by_id[row["user_id"]], row["total_score"]) for row in scores]

    #проверяем в процессе ли текущий current_round
    is_current_round_is_in_progress = any(
        gs for gs in series_run.game_sessions.all()
        if gs.quiz == current_round and gs.status == "in_progress"
    )

    #все раунды прогона
    rounds = sorted(series_run.series.rounds.all(), key=lambda r: r.round_order)

    #словарь завершенных сессиий прогона где ключ - quiz_id текущей завершенной сессии, значение - сама текущая завершенная сессия
    completed_by_quiz = {s.quiz_id: s for s in completed_sessions}

    rounds_progress = []
    for r in rounds:
        session = completed_by_quiz.get(r.pk)
        if session:
            state = "completed"
        elif r.round_order == series_run.current_round_index:
            state = "current"
        else:
            state = "pending"
        rounds_progress.append({"round": r, "state": state, "session": session})

    return {
        "series_run": series_run,
        "completed_sessions": completed_sessions,
        "rounds_progress": rounds_progress,
        "rounds_count": len(rounds),
        "current_round": current_round,
        "is_completed": is_completed,
        "leaderboard": leaderboard,
        "is_current_round_is_in_progress": is_current_round_is_in_progress,
    }

def get_answer_stats(session: GameSession) -> dict:
    if session.current_question_id is None:
        return {"participants_count": 0, "answered_count": 0, "all_answered": False}

    #вычисляем количество участников в сессии
    participants_count = len(session.participants.all())

    if session.current_question.media:
        answered_count = GameAnswer.objects.filter(
            participant__session=session, question_id=session.current_question_id,
        ).filter(Q(answered_at__isnull=False) | Q(is_skipped=True)).count()
        return {
            "participants_count": participants_count,
            "answered_count": answered_count,
            "all_answered": answered_count == participants_count,
        }

    #вычисляем количество уже ответивших на наш вопрос (session.current_question)
    answered_count = 0
    for p in session.participants.all():
        for pa in p.participants_answers.all():
            if pa.question_id == session.current_question_id and (pa.answered_at or pa.is_skipped):
                answered_count += 1

    #флаг "ответили все участники"
    all_answered = answered_count == participants_count

    return {
        "participants_count": participants_count,
        "answered_count": answered_count,
        "all_answered": all_answered,
    }

def get_role(session: GameSession, user_id) -> tuple[str, GameParticipant | None]:
    participant = next((p for p in session.participants.all() if p.user_id == user_id), None)
    if participant:
        role = "player"
    elif session.room and session.room.host_id == user_id:
        role = "host_observer"
    else:
        role = "undefined"
    return role, participant

def is_room_player(user: User) -> bool:
    """
    если пользователь является участником игры в активной комнате - True,
    иначе - False
    """
    self_players = RoomPlayer.objects.filter(user=user).select_related("room")
    is_player = any(1 for i_player in self_players.all() if i_player.room.status != "finished")
    return is_player

def get_room_history(room: Room, user: User) -> List[dict]:
    games_history = []

    #формируем список завершенных прогонов для данной комнаты и сортируем по started_at и pk
    completed_series_run = [
        sr
        for sr in room.series_runs.all()
        if sr.status in ["completed", "abandoned"]
    ]
    sorted_series_run = sorted(completed_series_run, key=lambda x: (x.started_at, x.pk), reverse=True)

    for run in sorted_series_run:
        #для каждого прогона формируем список ЗАВЕРШЕННЫЙ сессий и сортируем по session.quiz.round_order, затем pk.
        completed_sessions = [
            gs
            for gs in run.game_sessions.all()
            if gs.status == "completed"
        ]
        sorted_sessions = sorted(completed_sessions, key=lambda x: (x.quiz.round_order, x.pk))
        rounds = []
        temp_leaderboard_dict = {}
        for sess in sorted_sessions:
            game_parts = sess.participants.all()

            #определяем can_view_result для сессии
            can_view_result = user.id == room.host_id or any(1 for gp in game_parts if gp.user_id == user.id)

            #формируем ключ rounds для конечного словаря по текущему run
            rounds.append({"session": sess, "can_view_result": can_view_result})

            #формируем врменный словарь из participants и их очков за каждую сессию
            for gp in game_parts:
                temp_leaderboard_dict.setdefault(gp.user, 0)
                temp_leaderboard_dict[gp.user] += gp.score

        #формируем конечный список games_history по текущей run
        leaderboard = sorted(
            temp_leaderboard_dict.items(),
            key=lambda item: (-item[1], item[0].pk),
        )
        games_history.append(
            {
                "run": run,
                "rounds": rounds,
                "leaderboard": leaderboard,
            }
        )

    return games_history


