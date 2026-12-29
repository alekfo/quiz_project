import logging

from django.shortcuts import render
from django.http import HttpResponse, HttpRequest, HttpResponseRedirect
from django.views.generic import ListView, DetailView, CreateView, UpdateView, DeleteView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.db import transaction
from django.contrib import messages
from django.db.models import Count, Max
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_safe

from .models import Category, Quiz, AnswerOption, QuizSeries, Question
from .forms import QuizForm, QuestionFormSet, QuizFormWithSeriesId, QuizSeriesUpdateForm
from .limits import MAX_ROUNDS_PER_SERIES, ROUND_LIMIT_MESSAGE
from .media_cleanup import schedule_media_cleanup
from .media_delivery import question_media_response
from .media_quota import charge_media_upload
from gameplay.services import is_room_player
from multiplayer.models import Room
from quickplay.state import active_host_room_id
from quiz_statistics.delivery import pending_queue
from social.services import get_like_context, get_save_context
from quiz_statistics.selectors import (
    get_author_quiz_stats,
    get_personal_series_progress,
    get_round_rating_statuses,
    get_series_card_stats,
    get_top_quiz_results,
)
from quiz_statistics.services import delete_round, delete_series, ensure_round_editable
from quiz_statistics.models import RoundParticipation

logger = logging.getLogger(__name__)

def menu(request: HttpRequest):
    """Главная страница с активными комнатами и витриной для гостей."""
    context = {}
    if request.user.is_authenticated:
        context["award_queue"] = pending_queue(request.user)
        context["active_quick_room_id"] = active_host_room_id(request.user)
        context["rooms"] = Room.objects.filter(
            room_players__user=request.user,
            status__in=["waiting", "in_progress"]
        ).prefetch_related("room_players__user")

        return render(request, "quizzes/quizzes_menu.html", context=context)

    series = (QuizSeries.objects
                  .showcase_series(request.user)
                  .select_related("category", "user", "background")
                  .annotate(like_count=Count("likes", distinct=True))
                  .annotate(rounds_count=Count("rounds", distinct=True))
                  .filter(rounds_count__gt=0)
                  .with_in_progress(request.user)
                  .order_by("-like_count", "-created_at")[:12])
    context["showcase_series"] = series
    # Рейтинг: получаем показатели для всех карточек витрины одним вызовом.
    context["series_card_stats"] = get_series_card_stats([item.pk for item in series])

    return render(request, "quizzes/quizzes_menu.html", context=context)

class QuizDetailView(LoginRequiredMixin, DetailView):
    """
    Детальная страница КВИЗА-СЕРИИ (QuizSeries), а не отдельного раунда (Quiz).
    "rounds" - это related_name у Quiz.series, поэтому object.rounds.all() и даёт
    список раундов текущей серии. prefetch_related подтягивает разом все раунды
    вместе с их вопросами и вариантами ответов - без этого шаблон, перебирающий
    раунды/вопросы, бил бы в БД по отдельному запросу на каждый уровень вложенности.
    """

    def get_context_data(self, **kwargs):
        """
        len(...), а не .rounds.count() - count() всегда шлёт отдельный SQL-запрос,
        а len() на уже вызванном .all() использует кэш, который заполнил prefetch_related
        в queryset выше.
        """
        context = super().get_context_data(**kwargs)
        context.setdefault("nums_of_rounds", len(self.object.rounds.all()))
        # Рейтинг: аналитика доступна владельцу через текущий queryset.
        period = self.request.GET.get("period", "all")
        if period not in {"month", "all"}:
            period = "all"
        context["author_stats_period"] = period
        context["author_quiz_stats"] = get_author_quiz_stats(
            self.object, period=period, now=timezone.now(),
        )
        return context

    def get_queryset(self):
        return (
            QuizSeries.objects
            .select_related("user")
            .prefetch_related("rounds__questions__options")
            .filter(user=self.request.user)
        )

class QuizPreviewView(LoginRequiredMixin, DetailView):
    """
    Превью серии (QuizSeries) перед стартом игры - тоже про серию целиком, не про
    один раунд. В отличие от QuizDetailView (только автор), превью открыто всем,
    кто вправе видеть серию - отсюда можно лайкнуть и запустить чужую публичную серию.
    """
    template_name = "quizzes/quizseries_preview.html"

    def get_context_data(self, **kwargs):
        """Добавляет данные квиза для превью, запуска и личного прогресса."""
        context = super().get_context_data(**kwargs)
        context["nums_of_rounds"] = self.object.rounds.count()
        context["can_start_quickplay"] = self.object.rounds.filter(questions__isnull=False).exists()
        # Рейтинг: общий показатель квиза и личный статус каждого раунда.
        context["public_stats"] = get_series_card_stats([self.object.pk])[self.object.pk]
        context["personal_progress"] = None
        context["round_rating_statuses"] = {}
        context["active_solo_run"] = None
        if self.request.user.is_authenticated:
            progress = get_personal_series_progress(self.request.user, self.object)
            context["personal_progress"] = progress
            context["round_rating_statuses"] = get_round_rating_statuses(self.request.user, self.object)
            context["active_solo_run"] = progress["active_run"]
        context["has_run_in_progress"] = context["active_solo_run"] is not None

        #отдельный флаг конфликта для превью - показываем что идет мультиплеер и сейчас соло начать нельзя
        context["is_player"] = is_room_player(self.request.user)

        #получаем в контекст рекорд по очкам в каждом раунде
        rounds_ids = [r.pk for r in self.object.rounds.all()]
        completed_attempts = RoundParticipation.objects.filter(
            player=self.request.user,
            status="completed",
            round_identity__quiz_id__in=rounds_ids,
        )
        bests_by_round = completed_attempts.values("round_identity__quiz_id")#группируем попытки по round_identity__quiz_id
        bests_by_round = bests_by_round.annotate(best_score=Max("score"))#получаем макс score для каждой round_identity__quiz_id
        round_score_pairs = bests_by_round.values_list(
            "round_identity__quiz_id", "best_score"
        )
        context["round_personal_bests"] = dict(round_score_pairs)
        context["top_quiz_results"] = get_top_quiz_results(self.object)

        context.update(get_like_context(self.request.user, self.object))
        context.update(get_save_context(self.request.user, self.object))
        return context

    def get_queryset(self):
        """
        visible_to(user) - превью доступно не только автору, но и другим пользователям
        (чтобы лайкнуть/сыграть чужой квиз), но только для публичных серий + своих.
        Без этого фильтра по подобранному pk в URL открывалось бы превью чужой
        приватной серии (IDOR). Не заменяй на filter(user=...) - это правило
        "только владелец", оно для QuizDetailView/редактирования, а не для превью.
        """
        return (
            QuizSeries.objects
            .visible_to(self.request.user)
            .select_related("category", "background")
            .prefetch_related("rounds")
        )

class QuizListView(LoginRequiredMixin, ListView):
    """Личные, добавленные и доступные для поиска квизы."""

    def get_queryset(self):
        """По той же причине, что и в QuizPreviewView, - фильтр по владельцу
        возможен только через метод, не через атрибут класса."""
        return (
            QuizSeries.objects
            .select_related("category", "background")
            .annotate(like_count=Count("likes", distinct=True))
            .annotate(rounds_count=Count("rounds", distinct=True))
            .filter(user=self.request.user)
            .with_in_progress(self.request.user)
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["saved_series"] = (QuizSeries.objects
                                   .saved_by_user(self.request.user)
                                   .with_in_progress(self.request.user)
                                   .select_related("user", "category", "background")
                                   .annotate(like_count=Count("likes", distinct=True))
                                   .annotate(rounds_count=Count("rounds", distinct=True))
                                   )
        categories = list(Category.objects.order_by("title", "pk"))
        category_id = self.request.GET.get("category")
        selected_category = next(
            (category.pk for category in categories
             if str(category.pk) == category_id),
            None,
        )
        mode = "all" if self.request.GET.get("mode") == "all" else "popular"

        if mode == "popular":
            series = QuizSeries.objects.showcase_series(self.request.user)
        else:
            series = QuizSeries.objects.filter(status="public")

        if selected_category is not None:
            series = series.filter(category_id=selected_category)

        series = (
            series.select_related("category", "user", "background")
            .annotate(
                like_count=Count("likes", distinct=True),
                rounds_count=Count("rounds", distinct=True),
            )
            .filter(rounds_count__gt=0)
            .with_in_progress(self.request.user)
        )

        page = None
        if mode == "popular":
            discover_series = series.order_by(
                "-like_count", "-created_at", "-pk"
            )[:12]
        else:
            paginator = Paginator(series.order_by("-created_at", "-pk"), 12)
            page = paginator.get_page(self.request.GET.get("page"))
            discover_series = page.object_list

        context.update({
            "categories": categories,
            "selected_category": selected_category,
            "catalog_mode": mode,
            "discover_series": discover_series,
            "discover_page": page,
        })

        # Рейтинг для всех трёх вкладок.
        context["series_card_stats"] = get_series_card_stats([
            series.pk
            for group in (
                context["object_list"],
                context["saved_series"],
                discover_series,
            )
            for series in group
        ])
        return context

def _check_media_upload_quota(request, form, question_formset):
    """Считает новые файлы валидного формсета и добавляет ошибку при превышении квоты."""
    upload_bytes = sum(
        question_form.cleaned_data[field].size
        for question_form in question_formset.forms
        for field in ("media", "media_fact")
        if question_form.cleaned_data.get(field) and not question_form.cleaned_data.get("DELETE")
    )
    user = request.user
    try:
        reached_warning = charge_media_upload(user, upload_bytes)
    except ValidationError as exc:
        logger.info(
            "Превышена дневная квота медиа: пользователь=%s, размер загрузки=%s байт",
            user.pk, upload_bytes,
        )
        form.add_error(None, exc)
        return False

    if reached_warning:
        transaction.on_commit(lambda: messages.warning(
            request,
            f"За сегодня вы загрузили {user.media_upload_warning_mb} МБ медиа или больше. "
            f"Ваш суточный лимит — {user.media_upload_daily_limit_mb} МБ.",
        ))
    return True


def _log_editor_rejection(operation, user_id, series_id, round_id, form, question_formset=None):
    """Записывает расположение ошибок редактора без значений полей."""
    question_fields = {}
    formset_errors = 0
    if question_formset is not None:
        formset_errors = len(question_formset.non_form_errors())
        question_fields = {
            index: list(question_form.errors)
            for index, question_form in enumerate(question_formset.forms, start=1)
            if question_form.errors and not question_form.cleaned_data.get("DELETE")
        }
    logger.info(
        "Редактор отклонил форму: операция=%s, пользователь=%s, квиз=%s, раунд=%s, "
        "поля с ошибками=%s, общих ошибок набора вопросов=%s, ошибки полей по вопросам=%s",
        operation, user_id, series_id, round_id, list(form.errors), formset_errors, question_fields,
    )


def _round_validation_message(form, question_formset):
    """Возвращает первую причину отказа для красной плашки."""
    for errors in (form.non_field_errors(), question_formset.non_form_errors()):
        if errors:
            return errors[0]

    for field in form:
        if field.errors:
            return f"{field.label} — {field.errors[0]}"

    question_number = 0
    for question_form in question_formset:
        if question_form.cleaned_data.get("DELETE"):
            continue
        question_number += 1
        location = f"Вопрос {question_number}"
        errors = question_form.non_field_errors()
        if errors:
            return f"{location} — {errors[0]}"
        for field in question_form:
            if field.errors:
                return f"{location}, {field.label} — {field.errors[0]}"

    return "Проверьте ошибки в форме."


class QuizCreateView(LoginRequiredMixin, CreateView):
    """
    Одна вьюха на два сценария - создаётся объект model=Quiz (раунд) в обоих
    случаях, а разница в том, к какой QuizSeries он привязывается:
      - URL 'quizzes_create' (без параметров)        -> создаём новую QuizSeries
      - URL 'quizzes_create_for_series' (series_id)   -> раунд добавляется в неё
    Само переключение живёт в self.kwargs.get("series_id") внутри forms_valid/
    get_success_url - оба маршрута указывают на один и тот же класс (см. urls.py).
    """
    model = Quiz

    def get(self, request, *args, **kwargs):
        series_id = self.kwargs.get("series_id")
        if series_id:
            series = get_object_or_404(QuizSeries, pk=series_id, user=request.user)
            if series.rounds.count() >= MAX_ROUNDS_PER_SERIES:
                messages.error(request, ROUND_LIMIT_MESSAGE)
                return HttpResponseRedirect(reverse("quizzes:quizzes_details", args=[series.pk]))
        return super().get(request, *args, **kwargs)

    def get_form_class(self):
        if self.kwargs.get("series_id"):
            return QuizFormWithSeriesId
        return QuizForm

    def get_context_data(self, **kwargs):
        """"тут переопределяем то, что пойдет в контекст шаблона по GET,
        наша уже объявленная form_class = QuizForm уже будет в
        context = super().get_context_data(**kwargs)
        """
        context = super().get_context_data(**kwargs)
        context.setdefault("page_title", "Quiz Creating")
        context.setdefault("page_header", "Создай новый квиз/раунд")
        context.setdefault("page_for_questions", "Создайте вопросы")
        context.setdefault("submit_label", "Создать")
        context.setdefault("question_formset", QuestionFormSet())
        return context

    def post(self, request, *args, **kwargs):
        """
        переопределяем POST, проверяем валидацию сразу двух форм: QuizForm и QuestionFormSet;
        при успехе валидации уходим в методы forms_valid, при ошибке валидации - в forms_invalid
        """
        self.object = None
        form = self.get_form()
        question_formset = QuestionFormSet(request.POST, request.FILES)
        if form.is_valid() and question_formset.is_valid():
            return self.forms_valid(form, question_formset)
        return self.forms_invalid(form, question_formset)

    @transaction.atomic
    def forms_valid(self, form, question_formset):
        """
        после успешной валидации обеих форм создаем все необходимые инстансы моделей для квиза,
        в question_formset.instance = self.object мы призваиваем каждому вопросу в pk наш уже сохраненный
        self.object = form.save() - объект класса Quiz

        Логика series здесь же, а не в QuizForm - "series"/"round_order" нет
        в QuizForm.Meta.fields (это не то, что пользователь заполняет руками),
        поэтому оба поля проставляются на form.instance напрямую, как и type/user.
        Если series_id пришёл в URL - раунд подсоединяется к чужой(нет, своей же,
        .get(..., user=self.request.user) это и проверяет) уже существующей серии,
        иначе - создаётся новая QuizSeries специально под этот квиз.
        round_order = series.rounds.count() - минимальный способ пронумеровать
        раунд следующим по порядку без отдельного поля-счётчика на QuizSeries.
        """
        series_id = self.kwargs.get("series_id", None)
        round_order = 0
        if series_id:
            series = get_object_or_404(
                QuizSeries.objects.select_for_update(no_key=True),
                pk=series_id,
                user=self.request.user,
            )
            round_order = series.rounds.count()
            if round_order >= MAX_ROUNDS_PER_SERIES:
                logger.info(
                    "Ручное добавление раунда отклонено по лимиту: пользователь=%s, квиз=%s, раундов=%s",
                    self.request.user.pk, series.pk, round_order,
                )
                messages.error(self.request, ROUND_LIMIT_MESSAGE)
                return HttpResponseRedirect(reverse("quizzes:quizzes_details", args=[series.pk]))

        if not _check_media_upload_quota(self.request, form, question_formset):
            return self.forms_invalid(form, question_formset)

        if not series_id:
            series = QuizSeries.objects.create(
                title=form.cleaned_data["title"],
                user=self.request.user,
                category=form.cleaned_data["category"], # уже инстанс Category, не pk
                description=form.cleaned_data["description"],
                status=form.cleaned_data["status"],
            )
        #сохраняем Quiz
        form.instance.type = "by_user"
        form.instance.user = self.request.user
        form.instance.series = series
        form.instance.round_order = round_order
        self.object = form.save()

        #ссохраняем все Question из question_formset
        question_formset.instance = self.object
        #на этом этапе сохранятся все объекты из формсета, у которых не было пометки в чекбоксе delete,
        # это происходит за счет метода save_new_objects в BaseModelFormSet, в случае с update будет срабатывать
        #save_existing_objects, который при DELETE вызывает self.delete_existing(obj, commit=commit) — то есть уже сохранённый в БД Question будет
        #физически удалён
        question_formset.save()

        #сохраняем все AnswerOption из question_formset.form.cleaned_data
        for question_form in question_formset.forms:
            if not question_form.has_changed() or question_form.cleaned_data.get("DELETE"):
                continue
            question = question_form.instance #уже сохранён, с реальным pk — formset.save() его проставил
            correct_index = int(question_form.cleaned_data["correct_index"])
            options = [
                question_form.cleaned_data["option_1"],
                question_form.cleaned_data["option_2"],
                question_form.cleaned_data["option_3"],
                question_form.cleaned_data["option_4"],
            ]
            for i_option, options_text in enumerate(options):
                AnswerOption.objects.create(
                    question=question,
                    text=options_text,
                    is_correct=(i_option == correct_index),
                    order=i_option
                )
        transaction.on_commit(lambda: logger.info(
            "Раунд создан вручную: пользователь=%s, квиз=%s, раунд=%s, вопросов=%s",
            self.request.user.pk, self.object.series_id, self.object.pk, len(question_formset.new_objects),
        ))
        return HttpResponseRedirect(self.get_success_url())

    def forms_invalid(self, form, question_formset):
        """Повторно показывает заполненную форму и причину отказа."""
        heading = (
            "Не удалось добавить раунд"
            if self.kwargs.get("series_id")
            else "Не удалось создать квиз"
        )
        reason = _round_validation_message(form, question_formset)
        _log_editor_rejection(
            "добавление раунда" if self.kwargs.get("series_id") else "создание квиза",
            self.request.user.pk, self.kwargs.get("series_id"), None, form, question_formset,
        )
        messages.error(self.request, f"{heading}. {reason}")
        return self.render_to_response(
            self.get_context_data(form=form, question_formset=question_formset)
        )

    def get_success_url(self):
        """
        если был прнят series_id = self.kwargs.get("series_id", None),
        то отправляем на quizzes_details (потому что пришли мы сюда именно с quizzes_details,
        если series_id=None подразумевается что мы только создали квиз поэтому идем на quizzes_preview

        Важно: kwargs={"pk": self.object.series_id}, НЕ self.object.series -
        квиз_details/preview ждут pk серии числом, а self.object.series - это уже
        загруженный инстанс QuizSeries (reverse() не умеет привести его к int,
        падает NoReverseMatch). series_id - attname FK-поля, уже готовое число,
        без похода в БД.
        """
        series_id = self.kwargs.get("series_id", None)
        if series_id:
            messages.success(self.request, "Новый раунд успешно создан")
            return reverse("quizzes:quizzes_details", kwargs={"pk": self.object.series_id})
        else:
            messages.success(self.request, "Новый квиз успешно создан")
            return reverse("quizzes:quizzes_preview", kwargs={"pk": self.object.series_id})

class QuizDeleteView(LoginRequiredMixin, DeleteView):
    """
    Удаляет ВСЮ серию (QuizSeries) целиком - и все её раунды вместе с ней,
    т.к. Quiz.series стоит на on_delete=CASCADE. Не путать с RoundDeleteView
    ниже, который удаляет один конкретный раунд, не трогая остальную серию.
    """
    model = QuizSeries
    template_name = "quizzes/quiz_confirm_delete.html"

    def get_queryset(self):
        """Без этого self.get_object() искал бы QuizSeries по pk среди ВСЕХ пользователей"""
        return QuizSeries.objects.filter(user=self.request.user)

    def form_valid(self, form):
        """Удаляет серию через сервис сохранения рейтинговой истории."""
        # Рейтинг: сохраняем итоги участий до каскадного удаления серии.
        try:
            delete_series(self.object)
        except ValidationError as exc:
            messages.error(self.request, exc.messages[0])
            return HttpResponseRedirect(reverse("quizzes:quizzes_details", args=[self.object.pk]))
        return HttpResponseRedirect(self.get_success_url())

    def get_success_url(self):
        logger.info("Пользователь %s успешно удалил квиз №%s", self.request.user.username, self.object.pk)
        messages.success(self.request, "Квиз успешно удален")
        return reverse("quizzes:quizzes_list")

class RoundDeleteView(LoginRequiredMixin, DeleteView):
    """Удаляет один раунд (Quiz) внутри серии, сама QuizSeries и остальные её
    раунды не затрагиваются."""
    model = Quiz
    template_name = "quizzes/round_confirm_delete.html"

    def get_queryset(self):
        """Без этого self.get_object() искал бы Quiz по pk среди ВСЕХ пользователей"""
        return Quiz.objects.filter(user=self.request.user)

    def form_valid(self, form):
        """Удаляет раунд через сервис накопительного прогресса."""
        # Рейтинг: пересматриваем условия завершения серии после удаления раунда.
        try:
            delete_round(self.object)
        except ValidationError as exc:
            messages.error(self.request, exc.messages[0])
            return HttpResponseRedirect(reverse("quizzes:quizzes_details", args=[self.object.series_id]))
        return HttpResponseRedirect(self.get_success_url())

    def get_success_url(self):
        logger.info("Пользователь %s успешно удалил раунд №%s", self.request.user.username, self.object.pk)
        messages.success(self.request, "Раунд успешно удален")
        return reverse("quizzes:quizzes_details", kwargs={"pk": self.object.series_id})

class QuizSeriesUpdateView(LoginRequiredMixin, UpdateView):
    """
    Редактирование общей информации квиза (на модели QuizSeries)
    """
    model = QuizSeries
    form_class = QuizSeriesUpdateForm
    template_name = "quizzes/quizseries_update.html"

    def get_queryset(self):
        """Без этого self.get_object() искал бы QuizSeries по pk среди ВСЕХ пользователей -
        чужой pk в URL позволил бы отредактировать чужой QuizSeries (IDOR). filter(user=...)
        сужает выборку до своих же, чужой pk даёт закономерный 404."""
        return QuizSeries.objects.filter(user=self.request.user)

    def form_invalid(self, form):
        _log_editor_rejection("редактирование квиза", self.request.user.pk, self.object.pk, None, form)
        return super().form_invalid(form)

    def get_success_url(self):
        """
        Редиректим на страницу превью
        """
        transaction.on_commit(lambda: logger.info(
            "Квиз обновлён: пользователь=%s, квиз=%s", self.request.user.pk, self.object.pk,
        ))
        messages.success(self.request, "Информация о квизе обновлена")
        return reverse("quizzes:quizzes_preview", kwargs={"pk": self.object.pk})


@login_required
@require_safe
def author_question_media(request, pk, *, fact=False):
    """Отдаёт вложение вопроса автору раунда для просмотра в редакторе."""
    question = get_object_or_404(Question, pk=pk, quiz__user=request.user)
    return question_media_response(question, fact=fact)


class RoundUpdateView(LoginRequiredMixin, UpdateView):
    """Редактирование одного раунда (Quiz). series/round_order не входят
    в QuizForm.Meta.fields, поэтому form.save() их не трогает - раунд остаётся
    в той же серии и на той же позиции, меняется только его содержимое."""
    model = Quiz
    form_class = QuizFormWithSeriesId
    template_name = "quizzes/quiz_form.html"

    def get_queryset(self):
        """Без этого self.get_object() искал бы Quiz по pk среди ВСЕХ пользователей -
        чужой pk в URL позволил бы отредактировать чужой раунд (IDOR). filter(user=...)
        сужает выборку до своих же, чужой pk даёт закономерный 404."""
        return Quiz.objects.filter(user=self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        #тут формсет будет со всеми Question из базы, но не будут заполнены option_.. из формы
        question_formset = QuestionFormSet(instance=self.object)

        #вручную дозаполняем все формы в формсете
        for form in question_formset.forms:
            if form.instance.pk:
                #берем из базы все объекты options у текущего Question из формсета
                options = list(form.instance.options.order_by("order"))
                for i_opt, opt in enumerate(options):
                    #добавляем в текущую форму Question текущую option
                    form.fields[f"option_{i_opt+1}"].initial = opt.text
                    if opt.is_correct:
                        form.fields["correct_index"].initial = i_opt

        context.setdefault("question_formset", question_formset)
        context.setdefault("page_title", "Quiz Updating")
        context.setdefault("page_header", "Обнови раунд")
        context.setdefault("page_for_questions", "Обновите/Создайте вопросы")
        context.setdefault("submit_label", "Обновить")
        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form()
        question_formset = QuestionFormSet(request.POST, request.FILES, instance=self.object)
        if form.is_valid() and question_formset.is_valid():
            return self.forms_valid(form, question_formset)
        return self.forms_invalid(form, question_formset)

    @transaction.atomic
    def forms_valid(self, form, question_formset):
        #блокируем Quiz который меняем с помощью select_for_update
        locked_quiz = get_object_or_404(
            self.get_queryset().select_for_update(),
            pk=self.object.pk,
        )

        #проверяем на наличии активной сессии по этому квизу и если она есть - уходим в forms_invalid
        try:
            ensure_round_editable(locked_quiz)
        except ValidationError as exc:
            form.add_error(None, exc)
            return self.forms_invalid(form, question_formset)

        # Формсет проверялся до блокировки раунда. Берём актуальное вложение
        # для вопросов, где пользователь менял только другие поля.
        current_questions = locked_quiz.questions.in_bulk()
        for question_form in question_formset.initial_forms:
            if not question_form.has_changed():
                continue
            current = current_questions.get(question_form.instance.pk)
            if current is None:
                question_form.add_error(None, "Вопрос был удалён. Обновите страницу.")
                return self.forms_invalid(form, question_formset)
            if question_form.cleaned_data.get("DELETE"):
                question_form.instance.media = current.media.name
                question_form.instance.media_fact = current.media_fact.name
                continue
            if question_form.cleaned_data.get("media_fact") or question_form.cleaned_data.get("remove_media_fact"):
                schedule_media_cleanup(current.media_fact.name, using=locked_quiz._state.db)
            else:
                question_form.instance.media_fact = current.media_fact.name
                question_form.instance.media_fact_kind = current.media_fact_kind
            if question_form.cleaned_data.get("media") or question_form.cleaned_data.get("remove_media"):
                schedule_media_cleanup(current.media.name, using=locked_quiz._state.db)
            else:
                question_form.instance.media = current.media.name
                question_form.instance.media_kind = current.media_kind
                question_form.instance.media_duration_ms = current.media_duration_ms

        if not _check_media_upload_quota(self.request, form, question_formset):
            return self.forms_invalid(form, question_formset)

        # сохраняем измененный Quiz
        self.object = form.save()
        # сохраняем измененный формсет из QuestionForm - реальный update существующих Question
        question_formset.save()

        #тут мы пересобираем все options в бд по новому формсету
        for question_form in question_formset.forms:
            if not question_form.has_changed() or question_form.cleaned_data.get("DELETE"):
                continue
            question = question_form.instance #уже сохранён, с реальным pk — formset.save() его проставил
            #удаляем все существующие в бд options у нашего Question (проще пересобрать из cleaned_data,
            # чем ковыряться и определять с помощью question_form.has_changed(), что изменялось, а что нет
            question.options.all().delete()
            #просто пересобираем новые AnswerOption в БД из cleaned_data
            correct_index = int(question_form.cleaned_data["correct_index"])
            options = [
                question_form.cleaned_data["option_1"],
                question_form.cleaned_data["option_2"],
                question_form.cleaned_data["option_3"],
                question_form.cleaned_data["option_4"],
            ]
            for i_option, options_text in enumerate(options):
                AnswerOption.objects.create(
                    question=question,
                    text=options_text,
                    is_correct=(i_option == correct_index),
                    order=i_option
                )

        transaction.on_commit(lambda: logger.info(
            "Раунд обновлён: пользователь=%s, квиз=%s, раунд=%s, "
            "вопросов добавлено=%s, изменено=%s, удалено=%s",
            self.request.user.pk, self.object.series_id, self.object.pk,
            len(question_formset.new_objects), len(question_formset.changed_objects),
            len(question_formset.deleted_objects),
        ))
        return HttpResponseRedirect(self.get_success_url())

    def forms_invalid(self, form, question_formset):
        """Повторно показывает заполненную форму и причину отказа."""
        reason = _round_validation_message(form, question_formset)
        _log_editor_rejection(
            "редактирование раунда", self.request.user.pk, self.object.series_id,
            self.object.pk, form, question_formset,
        )
        messages.error(self.request, f"Не удалось сохранить раунд. {reason}")
        return self.render_to_response(
            self.get_context_data(form=form, question_formset=question_formset)
        )

    def get_success_url(self):
        """
        Редиректим на страницу СЕРИИ (quizzes_details), а не самого раунда - у Quiz
        нет своей детальной страницы, раунд просматривается только внутри серии.
        self.object.series_id - готовое число (attname FK), а не self.object.series
        (это инстанс QuizSeries, reverse() с ним падает - см. QuizCreateView.get_success_url).
        """
        return reverse("quizzes:quizzes_details", kwargs={"pk": self.object.series_id})
