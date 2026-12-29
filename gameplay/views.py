import logging
from datetime import timedelta

from django.db.models import Count
from django.shortcuts import render, redirect, reverse
from django.http import HttpRequest, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.db import transaction, IntegrityError
from django.utils import timezone
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import F, Q
from django.contrib.auth.decorators import login_required
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.views.decorators.http import require_POST, require_http_methods, require_safe
from django.contrib.auth import get_user_model

from .models import GameSession, GameParticipant, GameAnswer, SeriesRun
from quizzes.media_delivery import question_media_response
from quizzes.models import AnswerOption, Question, QuizSeries, Quiz
from multiplayer.views import _notify_room
from .services import (
    MEDIA_WARNING_SECONDS,
    expire_media_answers,
    get_answer_opens_at,
    get_answer_stats,
    get_media_load_deadline,
    get_media_room_controls,
    get_media_state,
    get_role,
    get_series_progress,
    is_room_player,
)
from quiz_statistics.services import (
    complete_round,
    finalize_round_participation,
    record_answer_rating,
    register_round_start,
)
from quiz_statistics.models import AnswerRating, RoundParticipation
from quiz_statistics.selectors import (
    get_exit_rating_context,
    get_participation_result,
    get_round_rating_statuses,
)

User = get_user_model()
logger = logging.getLogger(__name__)

def _notify_session(session: GameSession) -> None:
    """
    Сигнал "что-то в сессии изменилось" всем открытым WebSocket-соединениям
    этой сессии — сам
    HTML не передаём, каждый подключённый рендерит фрагмент под себя.
    """
    channel_layer = get_channel_layer()
    async_to_sync(channel_layer.group_send)(
        f"session_{session.pk}",
        {"type": "session.update"},
    )

def _get_points_awarded(quiz: Quiz, elapsed: int) -> int:
    """
    Функция для расчета очков за конкретный GameAnswer.
    В зависимости от затраченного времени на ответ elapsed в секундах
    вычисляется скоростной процент speed_procentage, который зависит от
    заданного в модели Quiz time_limit_seconds. Чем ниже процент - тем быстрее
    игрок ответил на вопрос.
    Возвращаем int значение очков, которое в дальнейшем присовится в answ.points_awarded
    """

    #исходные настройки для дальнейшей корректировки
    max_points = 4
    middle_points = 2
    min_points = 1

    if quiz.dynamic_scoring_mode:
        #вычисляем скорость ответа: чем ниже процент, тем больше points
        speed_percentage = elapsed / quiz.time_limit_seconds * 100
        if speed_percentage <= 30:
            return max_points
        elif speed_percentage <= 70:
            return middle_points
        else:
            return min_points
    else:
        return quiz.points_per_correct

def _update_gameAnswer(answer_pk, opt: AnswerOption, session:GameSession, request: HttpRequest) -> tuple[GameAnswer, float, bool]:
    """
    Получаем GameAnswer по pk, обновляем его данные по AnswerOption, сохраняем
    :param answer_pk: pk текущего ответа на вопрос от пользователя
    :param opt: вариант ответа для определения параметра is_correct у GameAnswer
    :return: возвращаем GameAnswer
    """

    answ = get_object_or_404(
        GameAnswer,
        pk=answer_pk,
        participant__user=request.user,
        participant__session=session
    )
    quiz = session.quiz
    time_limit_seconds = quiz.time_limit_seconds

    #проверяем не пришел ли ответ на вопрос, который уже переключен
    if answ.question_id != session.current_question_id:
        raise PermissionDenied

    if answ.answered_at or answ.is_skipped:
        raise PermissionDenied("На этот вопрос уже отвечали или он был пропущен")

    #фиксируем время отвера
    answered_at = timezone.now()

    #вычисляем время, затраченное на вопрос для дальнейшего определения is_skipped и points_awarded
    opens_at = get_answer_opens_at(answ, has_media=bool(session.current_question.media))
    if opens_at is None or answered_at < opens_at:
        raise PermissionDenied("Время для ответа ещё не началось.")
    elapsed = (answered_at - opens_at).total_seconds()

    #определяем наличие таймаута
    timed_out = elapsed > time_limit_seconds

    if opt and opt.question_id != answ.question_id:
        raise PermissionDenied
    with transaction.atomic():
        answ.chosen_option = opt
        answ.is_skipped = opt is None or timed_out
        answ.is_correct = opt is not None and opt.is_correct and not timed_out
        answ.answered_at = answered_at

        #если ответ правильный - вычисляем новое значение points_awarded, иначе - останется прежним по умолчанию
        if answ.is_correct:
            points_awarded = _get_points_awarded(quiz, elapsed)
            answ.points_awarded = points_awarded

        answ.save()
        transaction.on_commit(lambda: _notify_session(session))
    return answ, elapsed, timed_out

def _update_total_score(sess: GameSession, req: HttpRequest, answer: GameAnswer) -> GameParticipant:
    """
    Функция для изменения score у текущего GameParticipant
    :param session: текущая сессия
    :param request: данные запроса для получения USER
    :return: возвращает текущий GameParticipant
    """

    participant = get_object_or_404(GameParticipant, session=sess, user=req.user)
    #меняем значение score прямо в БД (на вермя выполнения update другие транзакции не доступны)
    GameParticipant.objects.filter(pk=participant.pk).update(score=F('score') + answer.points_awarded)
    #нужно синхронизировать participant с БД, т.к мы меняли score в обход него
    participant.refresh_from_db(fields=["score"])
    return participant


def _check_and_make_complete(sess: GameSession) -> GameSession:
    """
    Проверяем всех participant данной sess, если хоть у одного есть незавершенность участия в этой сессии (if not participant.finished_at) -
    прерываем цикл и возвращаем сессию без изменения
    :param sess: сессия для проверки завершенности
    :return: возвращает сессию (либо с измененным status на completed ли бо такую же
    """
    #если current_question is None считаем что сессия завершена
    if sess.current_question is None:
        with transaction.atomic():
            #проставляем время завершения у всех участников сессии
            for participant in sess.participants.all():
                if not participant.finished_at:
                    participant.finished_at = timezone.now()
                    participant.save()

                #регистрируем завершения участия RoundParticipation и RatingAttempt
                participation = finalize_round_participation(
                    participant,
                    status="completed",
                    finished_at=participant.finished_at,
                )

                # Рейтинг: учитываем завершённый раунд в общем прогрессе игрока по серии.
                if participation is not None and participation.status == "completed":
                    complete_round(participation)

            #меняем статус сессии на completed
            sess.status = "completed"
            sess.save(update_fields=["status"])

            #продвигаем раунд в series_run
            if sess.series_run is not None:
                curr_series_run = _advance_series_run(sess.series_run, completed_round_order=sess.quiz.round_order)

            if sess.room_id:
                #меняем статус комнаты с in_progress на waiting
                #и сбрасываем current_game_session у комнаты
                sess.room.status = "waiting"
                sess.room.current_game_session = None
                sess.room.save(update_fields=["status", "current_game_session"])

                #переключаем готовность у всех членов комнаты
                sess.room.room_players.update(is_ready=False)

                #если после продвижения раунда в series_run в _advance_series_run серия приняла статус completed,
                #то у комнаты удаляем current_series и current_series_run
                if sess.series_run.status == "completed":
                    sess.room.current_series = None
                    sess.room.current_series_run = None
                    sess.room.save(update_fields=["current_series", "current_series_run"])

                transaction.on_commit(lambda: _notify_room(sess.room))


            # on_commit, а не прямой вызов: этот notify всё ещё внутри
            # транзакции, а WS-консьюмер читает БД через отдельное
            # соединение — без on_commit он может успеть выполнить свой
            # запрос раньше, чем эта транзакция закоммитится, и увидеть
            # старый status/current_question. С on_commit колбэк
            # _notify_session откладывается и реально выполняется только
            # после того, как транзакция под этим with transaction.atomic()
            # (внешняя, если это вложенный вызов) успешно закоммитится —
            # то есть уже по гарантированно свежим данным.
            transaction.on_commit(lambda: _notify_session(sess))

    return sess


def _advance_series_run(series_run: SeriesRun, completed_round_order: int) -> SeriesRun:
    """
    продвигает раунд в SeriesRun в соло
    """
    with transaction.atomic():
        #__gt — это field lookup Django ORM ("greater than"), транслируется в WHERE order > значение на уровне SQL. В _check_and_advance_round:
        #Логика: "найди среди вопросов те, у которых order строго больше текущего, отсортируй по возрастанию, возьми первый" — то есть ближайший следующий по значению, а не по позиции в списке.
        next_round = series_run.series.rounds.filter(
            round_order__gt=completed_round_order
        ).order_by("round_order").first()

        if next_round:
            series_run.current_round_index = next_round.round_order
        else:
            series_run.current_round_index = None
            series_run.status = "completed"
            series_run.finished_at = timezone.now()

        series_run.save(update_fields=["current_round_index", "status", "finished_at"])
        return series_run


def _record_expired_media_answers(session: GameSession):
    """Записывает нулевой рейтинг за новые пропуски и уведомляет комнату после коммита."""
    expired = expire_media_answers(session, timezone.now())
    limit = session.quiz.time_limit_seconds
    for answer in expired:
        record_answer_rating(
            answer,
            elapsed_seconds=0 if answer.media_failed else limit,
            time_limit_seconds=limit,
            timed_out=not answer.media_failed,
        )
    if expired:
        transaction.on_commit(lambda: _notify_session(session))


def _play_multiplayer_or_solo(request: HttpRequest, session: GameSession, participant: GameParticipant, role: str):

    # проверяем для mode=multiplayer, завершена ли для всех сессия
    if session.current_question == None:
        # проверяем, завершена ли GameSession в целом для всех GameParticipant, т.к как нет текущего вопроса
        session = _check_and_make_complete(session)
        if session.status == "completed":
            #считаем что сессия завершена у всех GameParticipant
            return  redirect("gameplay:result", pk=session.pk)

    answer_rating = None
    if session.current_question.media:
        _record_expired_media_answers(session)

    if role == "player":
        current_answer, _ = GameAnswer.objects.get_or_create(
            participant=participant,
            question=session.current_question
        )

        already_answered = bool(current_answer and (current_answer.answered_at or current_answer.is_skipped))

        opens_at = get_answer_opens_at(
            current_answer, has_media=bool(session.current_question.media)
        )
        now = timezone.now()
        remaining_seconds = None
        if opens_at is not None and opens_at <= now:
            elapsed = (now - opens_at).total_seconds()
            remaining_seconds = max(0, int(session.quiz.time_limit_seconds - elapsed))

        points_gained = current_answer.points_awarded if current_answer.is_correct else 0

        #получаем сохраненный при POST AnswerRating если already_answered
        if already_answered:
            answer_rating = AnswerRating.objects.filter(original_answer_id=current_answer.pk).first()


    #вспомогательные переменные и is_last_question
    questions = list(session.quiz.questions.all())  # уже по order, из prefetch
    current_index = next(i for i, q in enumerate(questions) if q.pk == session.current_question_id)
    question_number = current_index + 1
    is_last_question = current_index == len(questions) - 1

    answers_progress = []
    streak = 0
    if role == "player":
        answers_by_question = {a.question_id: a for a in participant.participants_answers.all()}
        # свежий current_answer из get_or_create — prefetch мог его не застать
        answers_by_question[current_answer.question_id] = current_answer

        # определеяем прогресс каждого вопроса из questions
        for q in questions:
            a = answers_by_question.get(q.pk)
            if a is None or not (a.answered_at or a.is_skipped):
                state = "current" if q.pk == session.current_question_id else "pending"
            elif a.is_correct:
                state = "correct"
            elif a.is_skipped:
                state = "skipped"
            else:
                state = "wrong"
            answers_progress.append({"question": q, "state": state})

        #Определяем streak
        # серия: с текущего вопроса назад, до первого неверного
        for item in reversed(answers_progress[:current_index + 1]):
            if item["state"] == "current":  # текущий без ответа — не считается и не прерывает
                continue
            if item["state"] != "correct":
                break
            streak += 1

    #показывать ли кнопку Следующий вопрос
    if session.mode == "solo":
        can_advance = already_answered
    elif session.mode == "multiplayer":
        can_advance = (session.room.host_id == request.user.id) and (role == "host_observer" or already_answered)


    context = {
        "mode": session.mode,
        "role": role,
        "current_session": session,
        "current_question": session.current_question,
        "question_number": question_number,
        "question_count": len(questions),
        "is_last_question": is_last_question,
        "current_answer": current_answer if role == "player" else None,
        "already_answered": already_answered if role == "player" else None,
        "points_gained": points_gained if role == "player" else None,
        "score": participant.score if role == "player" else None,
        "streak": streak if role == "player" else None,
        "answers_progress": answers_progress if role == "player" else None,
        "remaining_seconds": remaining_seconds if role == "player" else None,
        "can_advance": can_advance,
        "answer_rating": answer_rating,
        # Рейтинг: показываем уже сохранённую оценку принятого ответа.
        "rating_gained": answer_rating.points if answer_rating is not None else None,
        "rating_reason": answer_rating.reason if answer_rating is not None else None,
    }

    # получаем необходимый контекст подсчета ответтов (participants_count, answered_count, all_answered)
    # из функции get_answer_stats
    answer_context = get_answer_stats(session)
    context.update(answer_context)

    question = session.current_question
    media_state = get_media_state(session, current_answer, now) if question.media and role == "player" else None
    context["media_state"] = media_state
    context["question_options"] = (
        question.options.all()
        if media_state is None or media_state["phase"] in {"answer", "finished"}
        else ()
    )
    if question.media:
        media_args = [session.pk, question.pk]
        context["question_media"] = {
            "kind": question.media_kind,
            "duration_ms": question.media_duration_ms,
            "url": reverse("gameplay:session_question_media", args=media_args),
            "start_url": reverse("gameplay:start_question_media", args=media_args),
        }
        if session.mode == "multiplayer":
            controls = get_media_room_controls(
                session,
                is_host=session.room.host_id == request.user.pk,
                all_answered=answer_context["all_answered"],
            )
            context.update(controls)

    return render(request, "gameplay/play.html", context=context)

def _check_series_run(sr: SeriesRun, request: HttpRequest) -> HttpResponseRedirect:
    """
    Функция необходима для проверки SeriesRun в режиме соло (в start и solo_room) на предмет наличия активной GameSession
    и отсутствия режима multiplayer. В зависимости от результата проверок - соответствующий редирект
    """

    # если найденный SeriesRun из multiplayer - запрет
    if sr.mode == "multiplayer":
        messages.error(request, "Уже идет игра в режиме мультиплеер по жтому квизу")
        url = reverse("quizzes:quizzes_preview", kwargs={"pk": sr.series_id})
        return redirect(url)

    # пытаемся найти GameSession (уже точно в solo) у данного SeriesRun
    game_session_in_progress = (GameSession.objects
                                .filter(mode="solo", status="in_progress", created_by=request.user, series_run=sr)
                                .first())

    # если есть активный раунд (есть GameSession) - переходим в игру сразу
    if game_session_in_progress:
        url = reverse("gameplay:play", kwargs={"pk": game_session_in_progress.pk})
        return redirect(url)

    # иначе уходим в solo_room
    url = reverse("gameplay:solo_room", kwargs={"pk": sr.pk})
    return redirect(url)

@login_required
@require_POST
def start(request: HttpRequest, pk: int):
    """
    Стартовая вьюха для соло прохождения

    Серия ищется через visible_to(request.user): сыграть можно любую публичную серию
    или свою приватную. pk серии приходит прямо из URL, поэтому без этого фильтра
    чужую приватную серию можно было бы запустить, просто подставив её pk (IDOR) -
    и через SeriesRun/GameSession увидеть все её вопросы.
    """

    with transaction.atomic():
        # Рейтинг: старт и удаление сериализуются на строке серии.
        series = get_object_or_404(
            QuizSeries.objects.visible_to(request.user).select_for_update(no_key=True),
            pk=pk,
        )
        first_round = series.rounds.order_by("round_order").first()
        if first_round is None:
            messages.error(request, "Невозможно начать квиз без раундов. Обратитесь к автору квиза.")
            return redirect("quizzes:quizzes_preview", pk=series.pk)
        user = User.objects.select_for_update().get(pk=request.user.pk)
        # Проверяем, нет ли активной серии (SeriesRun),
        # а также у найденного SeriesRun провверяем, нет ли активной GameSession с помощью вспомогательной функции check_series_run
        series_run_in_progress = SeriesRun.objects.filter(series=series, created_by=request.user, status="in_progress").first()
        if series_run_in_progress:
            return _check_series_run(series_run_in_progress, request)

        # проверяем наличие учаcтия в мультплеере
        if is_room_player(user):
            messages.error(request, "Невозможно начать квиз будучи участником активной комнаты")
            url = reverse("quizzes:quizzes_preview", kwargs={"pk": series.pk})
            return redirect(url)

        #перед созданием прогона (series_run) проверяем на наличие IntegrityError в транзакции,
        # если было - сессия in_progress уже существует, забираем ее и идем на gameplay:play
        try:
            with transaction.atomic():
                series_run = SeriesRun.objects.create(
                    series=series,
                    mode="solo",
                    room=None,
                    created_by=user,
                    current_round_index=first_round.round_order,
                )
                logger.info("Пользователем %s создана соло комната №%s для квиза №%s",series_run.created_by.username, series_run.pk, series.pk)
        except IntegrityError:
            series_run = SeriesRun.objects.filter(series=series, created_by=user, status="in_progress").first()
            if not series_run:
                raise

        #тут также как и выше определяем редирект в зависимости от результатов проверки в _check_series_run
        return _check_series_run(series_run, request)

@login_required
def solo_room(request: HttpRequest, pk: int):

    # ==========POST часть===================
    if request.method == "POST":
        with transaction.atomic():
            # Рейтинг: берём ту же блокировку, что и при удалении раунда или серии.
            series_id = get_object_or_404(
                SeriesRun.objects.only("series_id"), pk=pk, mode="solo", created_by=request.user,
            ).series_id
            get_object_or_404(QuizSeries.objects.select_for_update(no_key=True), pk=series_id)
            user = User.objects.select_for_update().get(pk=request.user.pk)  # блокируем пользователя (чтобы везде он заблокировался)
            series_run = get_object_or_404(
                SeriesRun.objects
                .select_related("series", "created_by", "room")
                .prefetch_related("series__rounds__questions", "game_sessions__quiz", "game_sessions__participants", "room__room_players__user")
                .select_for_update(of=("self",)),
                pk=pk,
                mode="solo",
                created_by=request.user
            )
            if series_run.status != "in_progress":
                raise PermissionDenied

            # получаем curr_quiz с блокироввкой в бд
            curr_quiz = series_run.series.rounds.select_for_update().filter(round_order=series_run.current_round_index).first()

            if curr_quiz is None:
                #текущий раунд удалён - прогон прерываем ("abandoned", как при смене серии/закрытии комнаты),
                #иначе он навсегда остался бы in_progress и start() каждый раз возвращал бы в эту же комнату
                series_run.status = "abandoned"
                series_run.finished_at = timezone.now()
                series_run.save(update_fields=["status", "finished_at"])
                messages.error(request, "Похоже раунд был удален. Прохождение прервано, квиз можно начать заново")
                url = reverse("quizzes:quizzes_preview", kwargs={"pk": series_run.series.pk})
                return redirect(url)

            # проверяем на наличие IntegrityError в транзакции, если было - сессия in_progress уже существует, забираем ее и идем на gameplay:play
            try:
                with transaction.atomic():

                    if not curr_quiz.questions.all():
                        messages.error(request,"Невозможно начать раунд - нет ни одного вопроса")
                        url = reverse("gameplay:solo_room", kwargs={"pk": series_run.pk})
                        return redirect(url)

                    session = GameSession.objects.create(
                        quiz=curr_quiz,
                        mode="solo",
                        created_by=user,
                        series_run=series_run,
                        current_question=curr_quiz.questions.first(),
                        current_question_assigned_at=timezone.now(),
                    )
            except IntegrityError:
                session = get_object_or_404 (
                    GameSession,
                    series_run=series_run,
                    mode="solo",
                    created_by=user,
                    status="in_progress"
                )
            else:
                participant = GameParticipant.objects.create(
                    session=session,
                    user=user
                )

                # регистрируем раунд в рейтинговой системе
                register_round_start(participant)

                logger.info("Сессия %s квиза %s создана и начата пользователем %s", session.pk, curr_quiz.pk,
                            session.created_by.username)

            url = reverse("gameplay:play", kwargs={"pk": session.pk})
            return redirect(url)

    #==========GET часть===================
    series_run = get_object_or_404(
        SeriesRun.objects.select_related("series", "created_by", "room").prefetch_related("series__rounds",
                                                                                          "game_sessions__quiz",
                                                                                          "game_sessions__participants",
                                                                                          "room__room_players__user"),
        pk=pk,
        mode="solo",
        created_by=request.user
    )

    #проверяем, нет ли активной game_sessions
    game_session_in_progress = next((g for g in series_run.game_sessions.all() if g.status == "in_progress"), None)
    if game_session_in_progress:
        url = reverse("gameplay:play", kwargs={"pk": game_session_in_progress.pk})
        return redirect(url)

    context = get_series_progress(series_run)
    # Рейтинг: доступность попытки рассчитывается для владельца соло-прогона.
    context["round_rating_statuses"] = get_round_rating_statuses(request.user, series_run.series)

    return render(request, "gameplay/solo_room.html", context=context)

@login_required
def play(request: HttpRequest, pk: int):

    # ===================POST часть ==========================
    if request.method == "POST":
        #достаем все необходимое из POST
        option = None
        chosen_option_pk = request.POST.get("chosen_option_id", "")
        current_answer_pk = request.POST.get("current_answer_id", "")

        #получаем AnswerOption по chosen_option_pk
        if chosen_option_pk:
            option = get_object_or_404(AnswerOption, pk=chosen_option_pk)

        with transaction.atomic():

            # получаем сессию для редиректа на gameplay:play
            # используем select_for_update для того, чтобы заблокировать запись в БД для других операций
            User.objects.select_for_update().get(pk=request.user.pk)
            session = get_object_or_404(
                GameSession.objects
                .select_for_update(of=("self",))
                .select_related("quiz"),
                pk=pk
            )

            #проверяем на участие
            game_part = GameParticipant.objects.filter(
                session=session,
                user=request.user
            ).first()
            if not game_part:
                raise PermissionDenied

            if session.status == "completed":
                url = reverse("gameplay:result", kwargs={"pk": session.pk})
                return redirect(url)

            if session.status == "abandoned" and session.mode == "solo" and session.series_run_id:
                url = reverse("gameplay:solo_room", kwargs={"pk": session.series_run_id})
                return redirect(url)
            elif session.status != "in_progress":
                raise PermissionDenied

            # проверяем, не завершилось ли участие для данного GameParticipant в рейтинге
            if RoundParticipation.objects.filter(
                    original_participant_id=game_part.pk,
                    status="abandoned",
            ).exists():
                raise PermissionDenied

            #получаем, обновляем и сохраняем GameAnswer
            answer, elapsed, timed_out = _update_gameAnswer(current_answer_pk, option, session, request)

            #если answer is correct - обновляем score
            if answer.is_correct:
                participant = _update_total_score(session, request, answer)

            # фиксируем результат в рейтинговой record_answer_rating
            record_answer_rating(
                answer,
                elapsed_seconds=elapsed,
                time_limit_seconds=session.quiz.time_limit_seconds,
                timed_out=timed_out,
            )

        url = reverse("gameplay:play", kwargs={"pk": session.pk})
        return redirect(url)

    #===================GET часть ==========================
    with transaction.atomic():
        User.objects.select_for_update().get(pk=request.user.pk) #чтобы избежать конкуренции с finish_solo
        session = get_object_or_404(
            GameSession.objects.select_related(
                "quiz",# time_limit_seconds, points_per_correct
                "room",# host_id — роль и can_advance
                "current_question",# текст вопроса, факт; без него — отдельный запрос
                "series_run",# нужен _check_and_make_complete
            ).prefetch_related(
                "participants__user",# имена в списке игроков
                "participants__participants_answers",# статистика, прогресс, серия
                "quiz__questions__options",# список вопросов и варианты
            )
            .select_for_update(of=("self",)),
            pk=pk)

        #получаем роль пользователя в текущей сессии
        role, participant = get_role(session, request.user.id)
        if role == "undefined":
            raise PermissionDenied

        if session.status == "completed":
            url = reverse("gameplay:result", kwargs={"pk": session.pk})
            return redirect(url)

        if session.status == "abandoned":
            if session.mode != "solo" or session.series_run_id is None:
                raise PermissionDenied
            url = reverse("gameplay:solo_room", kwargs={"pk": session.series_run_id})
            return redirect(url)

        return _play_multiplayer_or_solo(request, session, participant, role)

@login_required
@require_safe
def session_question_media(request, pk, question_pk, *, fact=False):
    """Отдаёт медиа текущего вопроса игроку или ведущему активной сессии."""
    session = get_object_or_404(
        GameSession.objects.select_related("room", "current_question"),
        pk=pk,
        status="in_progress",
        current_question_id=question_pk,
    )
    role, participant = get_role(session, request.user.pk)
    if role == "undefined":
        raise PermissionDenied
    if fact and role != "host_observer":
        answer = GameAnswer.objects.filter(participant=participant, question_id=question_pk).first()
        if not answer or not (answer.answered_at or answer.is_skipped):
            raise PermissionDenied
    return question_media_response(session.current_question, fact=fact)


@login_required
@require_POST
@transaction.atomic
def start_question_media(request, pk, question_pk):
    """Один раз фиксирует готовность фото или начало показа клипа у игрока."""
    User.objects.select_for_update().get(pk=request.user.pk)
    session = get_object_or_404(
        GameSession.objects.select_related("current_question").select_for_update(of=("self",)),
        pk=pk,
        status="in_progress",
        current_question_id=question_pk,
    )
    participant = get_object_or_404(GameParticipant, session=session, user=request.user)
    if RoundParticipation.objects.filter(
        original_participant_id=participant.pk, status="abandoned"
    ).exists():
        raise PermissionDenied

    question = session.current_question
    is_photo = question.media_kind == Question.MediaKind.IMAGE
    is_clip = question.media_kind in {Question.MediaKind.AUDIO, Question.MediaKind.VIDEO}
    if not question.media or not (is_photo or (is_clip and question.media_duration_ms)):
        return JsonResponse({"error": "media_unavailable"}, status=409)

    answer = get_object_or_404(GameAnswer, participant=participant, question=question)
    if answer.answered_at or answer.is_skipped:
        return JsonResponse({"error": "question_closed"}, status=409)

    now = timezone.now()
    if answer.media_answer_opens_at is None:
        if now >= get_media_load_deadline(session, answer):
            return JsonResponse({"error": "media_deadline_passed"}, status=409)
        if is_clip and now < answer.shown_at + timedelta(seconds=MEDIA_WARNING_SECONDS):
            return JsonResponse({"error": "media_warning_active"}, status=409)
        answer.media_started_at = now if is_clip else None
        answer.media_answer_opens_at = now + timedelta(
            milliseconds=question.media_duration_ms if is_clip else 0
        )
        answer.save(update_fields=["media_started_at", "media_answer_opens_at"])
        transaction.on_commit(lambda: _notify_session(session))

    return JsonResponse({
        "server_now": now.isoformat(),
        "media_started_at": (
            answer.media_started_at.isoformat() if answer.media_started_at else None
        ),
        "answer_opens_at": answer.media_answer_opens_at.isoformat(),
    })


@login_required
@require_POST
def next_question(request: HttpRequest, pk: int):

    with transaction.atomic():
        User.objects.select_for_update().get(pk=request.user.pk) #чтобы избежать конкуренции с finish_solo
        session = get_object_or_404(
            (GameSession.objects
             .select_for_update(of=("self",))
             .select_related("quiz", "room", "current_question", "series_run")
             .prefetch_related("participants", "participants__participants_answers")),
            pk=pk
        )

        role, participant = get_role(session, request.user.id)
        is_host = session.room_id is not None and session.room.host_id == request.user.id

        # соло — переключает сам игрок, мультиплеер — только хост
        if session.mode == "solo" and participant is None:
            raise PermissionDenied
        if session.mode == "multiplayer" and not is_host:
            raise PermissionDenied

        if session.status == "completed":
            url = reverse("gameplay:result", kwargs={"pk": session.pk})
            return redirect(url)

        if session.status == "abandoned":
            if session.mode != "solo" or session.series_run_id is None:
                raise PermissionDenied
            url = reverse("gameplay:solo_room", kwargs={"pk": session.series_run.pk})
            return redirect(url)


        curr_question = session.current_question
        if curr_question is None:  # вопросы кончились, но раунд не закрыт
            _check_and_make_complete(session)
            return redirect("gameplay:result", pk=session.pk)

        #если session.current_question_id не равно question_id из формы - считаем,
        # что вопрос уже кто-то продвинул и просто редиректимся на play (двойной клик)
        if str(curr_question.pk) != request.POST.get("question_id"):
            url = reverse("gameplay:play", kwargs={"pk": session.pk})
            return redirect(url)

        if curr_question.media:
            _record_expired_media_answers(session)
            if session.mode == "multiplayer":
                force = request.POST.get("force") == "1"
                if not force and not get_answer_stats(session)["all_answered"]:
                    return redirect("gameplay:play", pk=session.pk)
            elif not GameAnswer.objects.filter(
                participant=participant, question=curr_question,
            ).filter(Q(answered_at__isnull=False) | Q(is_skipped=True)).exists():
                return redirect("gameplay:play", pk=session.pk)
        # Для обычного вопроса играющий ведущий или соло-игрок сначала отвечает.
        elif participant is not None:
            own = next((a for a in participant.participants_answers.all()
                        if a.question_id == curr_question.pk), None)
            if own is None or not (own.answered_at or own.is_skipped):
                raise PermissionDenied

        #продвигаем у каждого GameParticipant ответ
        if session.mode == "multiplayer":
            for gp in session.participants.all():
                cur_ans, _ = GameAnswer.objects.get_or_create(
                    participant=gp,
                    question=curr_question
                )
                if not cur_ans.answered_at and not cur_ans.is_skipped:
                    cur_ans.is_skipped = True
                    cur_ans.save(update_fields=["is_skipped"])

        #вычисляем новый вопрос и присваиваем его сессии
        next_q = session.quiz.questions.filter(order__gt=curr_question.order).order_by("order").first()
        session.current_question = next_q
        session.current_question_assigned_at = timezone.now() if next_q is not None else None
        session.save(update_fields=["current_question", "current_question_assigned_at"])
        if next_q is None:
            session = _check_and_make_complete(session)
            return redirect("gameplay:result", pk=session.pk)

        transaction.on_commit(lambda: _notify_session(session))

    url = reverse("gameplay:play", kwargs={"pk": session.pk})
    return redirect(url)

@login_required
def result(request: HttpRequest, pk: int):
    session = get_object_or_404(
        GameSession.objects.select_related(
            "quiz",
            "created_by",
            "room"
        ).prefetch_related(
            "participants",
            "participants__user",
            "quiz__questions",
            "quiz__questions__options",
            "participants__participants_answers__question",
            "participants__participants_answers__chosen_option",
            "room__host"
        ),
        pk=pk)

    #хоста пропускаем даже если он не участник (может смотреть результаты)
    is_host = session.room.host == request.user if session.room else False

    # Получаем всех участников из кэша (без дополнительного запроса)
    participants = session.participants.all()

    # Находим нужного. Останавливаемся на первом найденном за счет next
    curr_participant = next((p for p in participants if p.user_id == request.user.id), None)

    if curr_participant is None and not is_host:
        raise PermissionDenied

    #считаем количество верных ответов
    correct_answer_count = 0
    if curr_participant is not None:
        correct_answer_count = sum(1 for pa in curr_participant.participants_answers.all() if pa.is_correct)

    context = {
        "curr_participant": curr_participant,
        "session": session,
        "question_count": len(session.quiz.questions.all()),
        "correct_answer_count": correct_answer_count,
    }
    # Рейтинг: ведущий-наблюдатель и старые игры могут не иметь записи участия.
    context.update(rating_total_this_participation=0, personal_best=None, rating_mode=None)
    if curr_participant is not None:
        participation = RoundParticipation.objects.filter(participant=curr_participant).first()
        if participation is not None:
            context.update(get_participation_result(participation))
    return render(request, "gameplay/result.html", context=context)

@login_required
@require_http_methods(["GET", "POST"])
def finish_solo(request: HttpRequest, pk: int):

    # ===============POST часть======================
    if request.method == "POST":
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk) # блокируем пользователя (чтобы везде он заблокировался)
            finished_at = timezone.now()
            series_run = get_object_or_404(
                SeriesRun.objects
                .select_related("series")
                .select_for_update(of=("self",)), #за счет of=("self",) не распространяется на запросы из select_related
                pk=pk,
                mode="solo",
                created_by=user
            )
            if series_run.status != "in_progress":
                messages.error(request, "Соло игра уже была завершена")
                url = reverse("quizzes:quizzes_preview", kwargs={"pk": series_run.series.pk})
                return redirect(url)

            #list() выполняет запрос — в этот момент строки сессий блокируются за счет select_for_update
            #Блокировки прогона и сессий удерживаются до завершения общей транзакции
            # Здесь .filter() делает новый запрос, поэтому мы не подгружаем в prefetch_related("game_sessions")
            # это необходимо чтобы с помщью select_for_update заблокировать все сессии прогона
            active_sessions = list(
                series_run.game_sessions
                .filter(mode="solo", status="in_progress")
                .order_by("pk")
                .select_for_update(of=("self",))
            )
            #меняем статус у всех невершенных сессий
            for act_sess in active_sessions:
                act_sess.status = "abandoned"
                act_sess.finished_at = finished_at
                act_sess.save(update_fields=["status", "finished_at"])

            #ставим время у всех участников активных сессий
            for participant in GameParticipant.objects.filter(session__in=active_sessions):
                if participant.finished_at is None:
                    participant.finished_at = finished_at
                    participant.save(update_fields=["finished_at"])

                #регистрируем завершение участия для рейтинговой системы
                finalize_round_participation(
                    participant,
                    status="abandoned",
                    finished_at=finished_at,
                )

            #меняем статус самого пргона
            series_run.status = "abandoned"
            series_run.finished_at = finished_at
            series_run.current_round_index = None
            series_run.save(update_fields=["status", "finished_at", "current_round_index"])

            messages.success(request, "Соло-прохождение завершено. Результаты завершённых раундов сохранены")
            url = reverse("quizzes:quizzes_preview", kwargs={"pk": series_run.series.pk})
            return redirect(url)

    #===============GET часть======================
    #получаем отдельно series_run, чтобы не блокировать строку series_run в GET
    series_run = get_object_or_404(
        SeriesRun.objects
        .select_related("series")
        .prefetch_related("game_sessions", "series__rounds")
        .annotate(rounds_count=Count("series__rounds")),
        pk=pk,
        mode="solo",
        created_by=request.user
    )
    if series_run.status != "in_progress":
        messages.error(request, "Соло игра уже была завершена")
        url = reverse("quizzes:quizzes_preview", kwargs={"pk": series_run.series.pk})
        return redirect(url)

    game_sessions = series_run.game_sessions.all()
    active_session_ids = [session.pk for session in game_sessions if session.status == "in_progress"]
    context = {
        "series_run": series_run,
        "completed_rounds": sum(gs.status == "completed" for gs in game_sessions),
        "rounds_count": series_run.rounds_count,
        "has_active_round": bool(active_session_ids),
    }
    # Рейтинг: подтверждение показывает, что будет с текущей попыткой и очками.
    context.update(get_exit_rating_context(request.user, session_ids=active_session_ids))

    return render(request, "gameplay/finish_solo_confirm.html", context=context)
