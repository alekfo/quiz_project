import logging
import uuid
from time import perf_counter, time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST, require_safe

from quizzes.media_delivery import question_media_response_by_name
from quizzes.models import QuizSeries

from .forms import AnswerForm, JoinForm, RejoinDecisionForm, RejoinForm, RoundIndexForm
from .models import QuickPlayer, QuickRejoinRequest, QuickRoom
from .services import (
    ActiveQuickRoomExists,
    IconTaken,
    InvalidAnswerOption,
    NicknameTaken,
    NoActivePlayers,
    NoPlayableRounds,
    PlayersNotReady,
    RoomFull,
    RoomPhaseConflict,
    advance_question,
    advance_round,
    begin_quiz,
    claim_rejoin,
    close_question,
    decide_rejoin,
    exclude_player,
    finish_question_media,
    finish_room,
    join_room,
    mark_ready,
    open_room,
    request_rejoin,
    start_round,
    submit_answer,
)
from .snapshots import current_snapshot_question
from .state import (
    answer_verdict,
    get_host_room,
    get_invited_room,
    get_player_for_session,
    host_state,
    player_score,
    player_state,
)


JOIN_ATTEMPTS_PER_MINUTE = 60
REJOIN_ATTEMPTS_PER_MINUTE = 30
logger = logging.getLogger(__name__)


def _screen_response(request, *, screen, state, token=None, status=200):
    """Отдаёт HTML для навигации браузера и JSON для запросов состояния."""
    if 'text/html' not in request.headers.get('Accept', ''):
        return JsonResponse(state, status=status)
    return render(request, 'quickplay/screen.html', {
        'screen': screen,
        'initial_state': state,
        'invite_token': token,
    }, status=status)


@login_required
@require_POST
def start(request, pk):
    """Обрабатывает запуск квиза и перенаправляет ведущего в комнату или на превью."""
    try:
        room = open_room(host=request.user, series_id=pk)
    except QuizSeries.DoesNotExist as exc:
        raise Http404 from exc
    except ActiveQuickRoomExists:
        messages.error(
            request,
            'У вас уже идёт быстрая игра. Вернитесь в комнату по ссылке в главном меню',
        )
    except NoPlayableRounds:
        messages.error(request, 'Невозможно начать квиз без раундов с вопросами.')
    else:
        return redirect('quickplay:host_room', pk=room.pk)

    return redirect('quizzes:quizzes_preview', pk=pk)


@login_required
@require_safe
@never_cache
def host_room(request, pk):
    """Возвращает состояние комнаты авторизованному ведущему."""
    try:
        room = get_host_room(host=request.user, room_id=pk)
    except QuickRoom.DoesNotExist as exc:
        raise Http404 from exc
    state = host_state(room)
    if 'title' not in state:
        state['title'] = room.series.title
    return _screen_response(request, screen='host', state=state)


@require_safe
@never_cache
def player_room(request, token):
    """Возвращает состояние игры браузеру с действующей сессией игрока."""
    try:
        player = get_player_for_session(
            invite_token=token,
            session_binding=request.session.get(f'quickplay_player_{token}'),
        )
    except QuickPlayer.DoesNotExist as exc:
        raise Http404 from exc
    response = _screen_response(request, screen='player', state=player_state(player), token=token)
    if 'text/html' in request.headers.get('Accept', ''):
        logger.info('Экран игрока Quickplay: room_id=%s player_id=%s phase=%s',
                    player.room_id, player.pk, player.room.phase)
    return response


@require_safe
@never_cache
@ensure_csrf_cookie
def invitation(request, token):
    """Выдаёт гостю состояние приглашения и CSRF-cookie для входа или переноса."""
    return _invitation_response(request, token)


def _invitation_response(request, token, *, nickname='', status=200):
    """Показывает актуальную форму входа, сохраняя ник при повторном выборе."""
    is_html = 'text/html' in request.headers.get('Accept', '')
    started_at = perf_counter()
    try:
        room = get_invited_room(token)
    except QuickRoom.DoesNotExist as exc:
        if is_html:
            logger.info('Приглашение Quickplay недоступно: status=404')
        raise Http404 from exc

    player_url = None
    binding = request.session.get(f'quickplay_player_{token}')
    if binding:
        try:
            get_player_for_session(invite_token=token, session_binding=binding)
        except QuickPlayer.DoesNotExist:
            pass
        else:
            player_url = reverse('quickplay:player_room', kwargs={'token': token})

    state = {
        'title': room.snapshot['title'] if room.snapshot else room.series.title,
        'phase': room.phase,
        'round_index': room.current_round_index,
        'can_join': room.phase == QuickRoom.Phase.LOBBY,
        'can_rejoin': room.phase == QuickRoom.Phase.ROUND_READY,
        'player_url': player_url,
    }
    if state['can_join'] and player_url is None:
        taken_icons = set(
            room.players.filter(status=QuickPlayer.Status.ACTIVE)
            .values_list('icon_key', flat=True)
        )
        state['available_icons'] = [
            {'key': key, 'label': label}
            for key, label in QuickPlayer.Icon.choices
            if key not in taken_icons
        ]
        state['nickname'] = nickname
    response = _screen_response(request, screen='invitation', state=state, token=token, status=status)
    if is_html:
        logger.info(
            'Открыто приглашение Quickplay: room_id=%s phase=%s can_join=%s '
            'can_rejoin=%s has_player=%s elapsed_ms=%.1f',
            room.pk, room.phase, state['can_join'], state['can_rejoin'],
            player_url is not None, (perf_counter() - started_at) * 1000,
        )
    return response


@login_required
@require_POST
def begin(request, pk):
    """Запускает квиз в лобби комнаты и перенаправляет ведущего обратно в комнату."""
    try:
        begin_quiz(host=request.user, room_id=pk)
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return HttpResponse('Квиз уже запущен.', status=409)
    except (NoActivePlayers, NoPlayableRounds) as exc:
        message = (
            'Для начала квиза нужен хотя бы один игрок.'
            if isinstance(exc, NoActivePlayers)
            else 'Невозможно начать квиз без раундов с вопросами.'
        )
        if request.headers.get('Accept') == 'application/json':
            return JsonResponse({'error': message}, status=409)
        messages.error(request, message)
    return redirect('quickplay:host_room', pk=pk)


def _invitation_retry_after(request, *, action, limit):
    """Учитывает запрос по IP и возвращает время ожидания при превышении лимита."""
    ip = request.META.get('HTTP_X_REAL_IP') or request.META.get('REMOTE_ADDR', '')
    minute, seconds = divmod(int(time()), 60)
    remaining = 60 - seconds
    rate_key = f'quickplay_{action}_{ip}_{minute}'
    attempts = cache.get(rate_key, 0)
    if attempts >= limit:
        return remaining
    cache.set(rate_key, attempts + 1, timeout=remaining)
    return None


def _join_error(request, token, *, reason, message, status, errors=None, headers=None, nickname=None):
    """Показывает ошибку входа на приглашении или возвращает её как JSON."""
    is_html = 'text/html' in request.headers.get('Accept', '')
    logger.info('Вход в Quickplay отклонён: reason=%s mode=%s status=%s',
                reason, 'html' if is_html else 'json', 302 if is_html and nickname is None else status)
    if is_html:
        messages.error(request, message)
        if nickname is not None:
            return _invitation_response(request, token, nickname=nickname, status=status)
        return redirect('quickplay:invitation', token=token)
    payload = {'errors': errors} if errors is not None else {'error': message}
    return JsonResponse(payload, status=status, headers=headers)


@require_POST
@never_cache
def join(request, token):
    """Принимает ник и иконку по приглашению и привязывает игрока к сессии."""
    retry_after = _invitation_retry_after(
        request, action='join', limit=JOIN_ATTEMPTS_PER_MINUTE,
    )
    if retry_after is not None:
        return _join_error(
            request, token,
            reason='rate_limited',
            message='Слишком много попыток входа. Попробуйте позже.',
            status=429,
            headers={'Retry-After': str(retry_after)},
        )

    form = JoinForm(request.POST)
    if not form.is_valid():
        if 'nickname' in form.errors:
            return _join_error(
                request, token, reason='invalid_nickname',
                message='Введите допустимый игровой ник.', status=400, errors=form.errors,
            )
        return _join_error(
            request, token, reason='invalid_icon',
            message='Выберите иконку.', status=400, errors=form.errors,
            nickname=form.cleaned_data['nickname'],
        )

    session_key = f'quickplay_player_{token}'
    try:
        player = join_room(
            invite_token=token,
            nickname=form.cleaned_data['nickname'],
            normalized_nickname=form.cleaned_data['normalized_nickname'],
            icon_key=form.cleaned_data['icon_key'],
            session_binding=request.session.get(session_key),
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        logger.info('Вход в Quickplay отклонён: reason=room_unavailable status=404')
        raise Http404 from exc
    except RoomPhaseConflict:
        return _join_error(request, token, reason='lobby_closed', message='Набор игроков закрыт.', status=409)
    except RoomFull:
        return _join_error(request, token, reason='room_full', message='В комнате уже 20 игроков.', status=409)
    except NicknameTaken:
        return _join_error(request, token, reason='nickname_taken', message='Этот ник уже занят.', status=409)
    except IconTaken:
        return _join_error(
            request, token, reason='icon_taken',
            message='Эта иконка уже занята. Выберите другую.', status=409,
            nickname=form.cleaned_data['nickname'],
        )

    request.session[session_key] = {
        'player_id': player.pk,
        'access_version': player.access_version,
    }
    is_html = 'text/html' in request.headers.get('Accept', '')
    logger.info('Игрок вошёл в Quickplay: room_id=%s player_id=%s mode=%s',
                player.room_id, player.pk, 'html' if is_html else 'json')
    if is_html:
        return redirect('quickplay:player_room', token=token)
    return JsonResponse({'player_id': player.pk, 'nickname': player.nickname})


@require_POST
def ready(request, token):
    """Принимает отметку готовности игрока для указанного раунда."""
    form = RoundIndexForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)

    try:
        mark_ready(
            invite_token=token,
            session_binding=request.session.get(f'quickplay_player_{token}'),
            round_index=form.cleaned_data['round_index'],
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist, QuickPlayer.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Этот раунд уже недоступен для отметки готовности.'}, status=409)

    return JsonResponse({'is_ready': True})


@login_required
@require_POST
def exclude(request, pk, player_pk):
    """Принимает команду ведущего об исключении игрока из комнаты."""
    try:
        exclude_player(host=request.user, room_id=pk, player_id=player_pk)
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist, QuickPlayer.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Партия уже завершена.'}, status=409)

    return HttpResponse(status=204)


@require_POST
def rejoin(request, token):
    """Регистрирует запрос переноса и сохраняет его привязку к браузеру."""
    retry_after = _invitation_retry_after(
        request, action='rejoin', limit=REJOIN_ATTEMPTS_PER_MINUTE,
    )
    if retry_after is not None:
        return JsonResponse(
            {'error': 'Слишком много попыток восстановления. Попробуйте позже.'},
            status=429,
            headers={'Retry-After': str(retry_after)},
        )

    form = RejoinForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)

    session_key = f'quickplay_rejoin_{token}'
    browser_binding = request.session.get(session_key) or str(uuid.uuid4())
    try:
        pending = request_rejoin(
            invite_token=token,
            normalized_nickname=form.cleaned_data['normalized_nickname'],
            round_index=form.cleaned_data['round_index'],
            browser_binding=browser_binding,
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist, QuickPlayer.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Восстановление сейчас недоступно.'}, status=409)

    request.session[session_key] = browser_binding
    return JsonResponse({'request_id': pending.pk, 'status': pending.status}, status=202)


@login_required
@require_POST
def rejoin_decision(request, pk, request_id):
    """Принимает решение ведущего по запросу на перенос участия."""
    form = RejoinDecisionForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)

    try:
        transfer = decide_rejoin(
            host=request.user,
            room_id=pk,
            request_id=request_id,
            approve=form.cleaned_data['decision'] == 'approve',
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist, QuickRejoinRequest.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Запрос на восстановление уже недоступен.'}, status=409)

    return JsonResponse({'status': transfer.status})


@require_POST
def rejoin_claim(request, token, request_id):
    """Возвращает статус запроса и после одобрения записывает доступ в сессию."""
    try:
        transfer = claim_rejoin(
            invite_token=token,
            request_id=request_id,
            browser_binding=request.session.get(f'quickplay_rejoin_{token}'),
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist, QuickRejoinRequest.DoesNotExist) as exc:
        raise Http404 from exc

    payload = {'status': transfer.status}
    if transfer.status == QuickRejoinRequest.Status.APPROVED:
        player = transfer.player
        request.session[f'quickplay_player_{token}'] = {
            'player_id': player.pk,
            'access_version': player.access_version,
        }
        payload.update(player_id=player.pk, nickname=player.nickname)
    return JsonResponse(payload)


@login_required
@require_POST
def launch_round(request, pk):
    """Принимает команду ведущего запустить текущий раунд и возвращает его фазу."""
    form = RoundIndexForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)

    try:
        room = start_round(
            host=request.user,
            room_id=pk,
            round_index=form.cleaned_data['round_index'],
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Этот раунд уже недоступен для запуска.'}, status=409)
    except PlayersNotReady:
        return JsonResponse({'error': 'Для запуска нужен хотя бы один игрок, и все должны быть готовы.'}, status=409)

    return JsonResponse({'phase': room.phase, 'round_index': room.current_round_index})


@login_required
@require_POST
def media_finished(request, pk, question_id):
    """Принимает сигнал ведущего о завершении или пропуске медиа и возвращает дедлайн."""
    try:
        room = finish_question_media(host=request.user, room_id=pk, question_id=question_id)
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Этот вопрос уже недоступен для открытия ответов.'}, status=409)

    return JsonResponse({'phase': room.phase, 'answer_deadline': room.answer_deadline})


@login_required
@require_safe
def question_media(request, pk, question_id):
    """Отдаёт ведущему вложение текущего вопроса до перехода к следующему."""
    try:
        room = get_host_room(host=request.user, room_id=pk)
    except QuickRoom.DoesNotExist as exc:
        raise Http404 from exc
    if room.phase not in (
        QuickRoom.Phase.QUESTION_MEDIA,
        QuickRoom.Phase.QUESTION_OPEN,
        QuickRoom.Phase.QUESTION_VERDICT,
    ):
        raise Http404

    question = current_snapshot_question(room)
    if question is None or question['id'] != question_id:
        raise Http404
    return question_media_response_by_name(question['media_name'])


@require_safe
def fact_media(request, question_id, *, pk=None, token=None):
    try:
        if token is None:
            if not request.user.is_authenticated:
                raise Http404
            room = get_host_room(host=request.user, room_id=pk)
            if room.phase != QuickRoom.Phase.QUESTION_VERDICT:
                raise Http404
        else:
            player = get_player_for_session(
                invite_token=token, session_binding=request.session.get(f'quickplay_player_{token}'),
            )
            room = player.room
            if room.phase not in (QuickRoom.Phase.QUESTION_OPEN, QuickRoom.Phase.QUESTION_VERDICT):
                raise Http404
            if not player.answers.filter(snapshot_question_id=question_id).exists():
                raise Http404
    except (QuickRoom.DoesNotExist, QuickPlayer.DoesNotExist, QuizSeries.DoesNotExist) as exc:
        raise Http404 from exc
    question = current_snapshot_question(room)
    if not question or question['id'] != question_id or not question.get('media_fact_name'):
        raise Http404
    return question_media_response_by_name(question['media_fact_name'])


@require_POST
def answer(request, token, question_id):
    """Принимает вариант игрока и возвращает его личный вердикт."""
    form = AnswerForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)

    try:
        accepted, question = submit_answer(
            invite_token=token,
            session_binding=request.session.get(f'quickplay_player_{token}'),
            question_id=question_id,
            option_id=form.cleaned_data['option_id'],
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist, QuickPlayer.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Приём ответов на этот вопрос закрыт.'}, status=409)
    except InvalidAnswerOption:
        return JsonResponse({'error': 'Этот вариант не относится к текущему вопросу.'}, status=400)
    if accepted is None:
        return JsonResponse({'error': 'Время на ответ истекло.'}, status=409)

    payload = answer_verdict(accepted, question=question)
    payload['score'] = player_score(
        accepted.player, round_index=accepted.player.room.current_round_index,
    )
    return JsonResponse(payload)


@login_required
@require_POST
def question_close(request, pk, question_id):
    """Принимает подтверждённую на экране ведущего команду закрыть вопрос."""
    try:
        room = close_question(host=request.user, room_id=pk, question_id=question_id)
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Этот вопрос сейчас нельзя закрыть.'}, status=409)

    return JsonResponse({'phase': room.phase})


@login_required
@require_POST
def question_next(request, pk, question_id):
    """Принимает команду перейти к следующему вопросу или итогам раунда."""
    try:
        room = advance_question(host=request.user, room_id=pk, question_id=question_id)
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Переход с этого вопроса сейчас недоступен.'}, status=409)

    return JsonResponse({'phase': room.phase})


@login_required
@require_POST
def round_next(request, pk):
    """Принимает команду перейти к следующему раунду или итогу партии."""
    form = RoundIndexForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors}, status=400)

    try:
        room = advance_round(
            host=request.user,
            room_id=pk,
            round_index=form.cleaned_data['round_index'],
        )
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        raise Http404 from exc
    except RoomPhaseConflict:
        return JsonResponse({'error': 'Переход с этого раунда сейчас недоступен.'}, status=409)

    return JsonResponse({'phase': room.phase, 'round_index': room.current_round_index})


@login_required
@require_POST
def finish(request, pk):
    """Принимает подтверждённую на экране ведущего команду завершить партию."""
    try:
        room = finish_room(host=request.user, room_id=pk)
    except (QuizSeries.DoesNotExist, QuickRoom.DoesNotExist) as exc:
        raise Http404 from exc

    return JsonResponse({'phase': room.phase})
