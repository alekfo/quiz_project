import json
from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from ai_generator.models import GenerationRequest
from gameplay.models import GameSession, SeriesRun
from quiz_project.testing import BaseTestCase, make_category, make_round, make_series, make_user
from quiz_statistics.models import AchievementAward, RoundParticipation
from quiz_statistics.selectors import with_card_stats
from quiz_statistics.services import get_round_identity
from social.models import QuizSeriesLike, SavedQuizSeries

from .media_validation import validate_question_media
from .models import AnswerOption, Question, Quiz, QuizSeries
from .services import create_quiz_from_any_data


def question_formset_data(questions: list[dict], initial: int = 0) -> dict:
    """POST-данные формсета вопросов (prefix 'questions' - related_name FK Question.quiz)."""
    data = {
        "questions-TOTAL_FORMS": str(len(questions)),
        "questions-INITIAL_FORMS": str(initial),
        "questions-MIN_NUM_FORMS": "0",
        "questions-MAX_NUM_FORMS": "1000",
    }
    for i, question in enumerate(questions):
        fields = {
            "text": f"Вопрос {i}",
            "order": str(i),
            "fact": "",
            "option_1": "A",
            "option_2": "B",
            "option_3": "C",
            "option_4": "D",
            "correct_index": "0",
        }
        fields.update(question)
        for name, value in fields.items():
            data[f"questions-{i}-{name}"] = value
    return data


def round_data(**kwargs) -> dict:
    data = {
        "subject": "Тема раунда",
        "level": "common",
        "style": "serious",
        "audience": "common",
        "time_limit_seconds": "30",
        "points_per_correct": "3",
    }
    data.update(kwargs)
    return data


class M4VValidationTests(BaseTestCase):
    def validate_clip(self, audio=None):
        streams = [{"codec_type": "video", "codec_name": "h264"}]
        if audio:
            streams.append({"codec_type": "audio", "codec_name": audio})
        upload = SimpleUploadedFile("clip.mp4", b"fixture", content_type="video/mp4")
        with patch("quizzes.media_validation.subprocess.run") as probe:
            probe.return_value.stdout = json.dumps({
                "format": {"duration": "7.5", "tags": {"major_brand": "M4V "}},
                "streams": streams,
            })
            return validate_question_media(upload)

    def test_mp4_with_m4v_brand_accepts_silent_and_aac_video(self):
        for audio in (None, "aac"):
            with self.subTest(audio=audio):
                upload, kind, duration = self.validate_clip(audio)
                self.assertEqual((upload.name, kind, duration), ("clip.mp4", Question.MediaKind.VIDEO, 7500))

    def test_m4v_brand_does_not_bypass_audio_check(self):
        with self.assertRaises(ValidationError):
            self.validate_clip("opus")


class QuizSeriesQuerySetTests(BaseTestCase):
    """Три правила доступа к серии: visible_to / saved_by_user / available_to."""

    def setUp(self):
        super().setUp()
        self.author = make_user("author")
        self.reader = make_user("reader")
        self.public = make_series(self.author, status="public", title="public")
        self.private = make_series(self.author, status="private", title="private")

    def test_visible_to_author_sees_own_private_and_public(self):
        self.assertCountEqual(QuizSeries.objects.visible_to(self.author), [self.public, self.private])

    def test_visible_to_other_user_sees_only_public(self):
        self.assertCountEqual(QuizSeries.objects.visible_to(self.reader), [self.public])

    def test_visible_to_anonymous_sees_only_public(self):
        self.assertCountEqual(QuizSeries.objects.visible_to(AnonymousUser()), [self.public])

    def test_saved_by_user_returns_saved_public_series(self):
        SavedQuizSeries.objects.create(user=self.reader, series=self.public)
        self.assertCountEqual(QuizSeries.objects.saved_by_user(self.reader), [self.public])
        self.assertCountEqual(QuizSeries.objects.saved_by_user(self.author), [])

    def test_saved_series_hidden_while_private_and_back_when_public_again(self):
        SavedQuizSeries.objects.create(user=self.reader, series=self.public)
        QuizSeries.objects.filter(pk=self.public.pk).update(status="private")
        self.assertCountEqual(QuizSeries.objects.saved_by_user(self.reader), [])
        self.assertCountEqual(QuizSeries.objects.available_to(self.reader), [])
        # строка сохранения не удаляется - серия возвращается, как только снова стала публичной
        self.assertTrue(SavedQuizSeries.objects.filter(user=self.reader, series=self.public).exists())
        QuizSeries.objects.filter(pk=self.public.pk).update(status="public")
        self.assertCountEqual(QuizSeries.objects.saved_by_user(self.reader), [self.public])

    def test_available_to_is_own_plus_saved_public(self):
        own = make_series(self.reader, status="private", title="own")
        SavedQuizSeries.objects.create(user=self.reader, series=self.public)
        self.assertCountEqual(QuizSeries.objects.available_to(self.reader), [own, self.public])

    def test_available_to_excludes_public_series_that_was_not_saved(self):
        self.assertCountEqual(QuizSeries.objects.available_to(self.reader), [])

    def test_available_to_has_no_duplicates_when_own_series_saved_by_several_users(self):
        for name in ("u1", "u2", "u3"):
            SavedQuizSeries.objects.create(user=make_user(name), series=self.public)
        available = list(QuizSeries.objects.available_to(self.author))
        self.assertEqual(len(available), 2)
        self.assertCountEqual(available, [self.public, self.private])

    def test_saved_and_available_are_empty_for_anonymous(self):
        self.assertFalse(QuizSeries.objects.saved_by_user(AnonymousUser()).exists())
        self.assertFalse(QuizSeries.objects.available_to(AnonymousUser()).exists())


class LoginRequiredTests(BaseTestCase):
    def test_pages_redirect_anonymous_to_login(self):
        series = make_series(make_user("author"), status="public")
        round_ = series.rounds.first()
        urls = [
            reverse("quizzes:quizzes_list"),
            reverse("quizzes:quizzes_create"),
            reverse("quizzes:quizzes_create_for_series", kwargs={"series_id": series.pk}),
            reverse("quizzes:quizzes_preview", kwargs={"pk": series.pk}),
            reverse("quizzes:quizzes_details", kwargs={"pk": series.pk}),
            reverse("quizzes:quiz_update_main_info", kwargs={"pk": series.pk}),
            reverse("quizzes:quiz_delete", kwargs={"pk": series.pk}),
            reverse("quizzes:round_update", kwargs={"pk": round_.pk}),
            reverse("quizzes:round_delete", kwargs={"pk": round_.pk}),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertLoginRequired(self.client.get(url))

    def test_menu_is_open_for_anonymous(self):
        self.assertEqual(self.client.get(reverse("quizzes:menu")).status_code, 200)

    def test_root_redirects_to_menu(self):
        response = self.client.get("/")
        self.assertRedirects(response, reverse("quizzes:menu"), fetch_redirect_response=False)


class MenuShowcaseTests(BaseTestCase):
    """Гостевая витрина и популярные квизы каталога."""

    def setUp(self):
        super().setUp()
        self.author = make_user("author")
        self.reader = make_user("reader")
        self.url = reverse("quizzes:menu")

    def showcase(self, user=None) -> list:
        if user is not None:
            self.client.force_login(user)
            response = self.client.get(reverse("quizzes:quizzes_list"))
            return list(response.context["discover_series"])
        return list(self.client.get(self.url).context["showcase_series"])

    def test_authenticated_menu_has_no_showcase(self):
        self.client.force_login(self.reader)
        response = self.client.get(self.url)
        self.assertNotIn("showcase_series", response.context)

    def test_shows_only_foreign_public_unsaved_series_with_rounds(self):
        shown = make_series(self.author, status="public", title="показывается")
        make_series(self.author, status="private", title="приватная")
        make_series(self.author, status="public", rounds=0, title="без раундов")
        make_series(self.reader, status="public", title="своя")
        saved = make_series(self.author, status="public", title="уже сохранена")
        SavedQuizSeries.objects.create(user=self.reader, series=saved)

        self.assertEqual(self.showcase(self.reader), [shown])

    def test_series_saved_by_another_user_is_still_shown(self):
        series = make_series(self.author, status="public")
        SavedQuizSeries.objects.create(user=make_user("other"), series=series)
        self.assertEqual(self.showcase(self.reader), [series])

    def test_anonymous_sees_all_public_series_with_rounds(self):
        first = make_series(self.author, status="public", title="A")
        second = make_series(self.reader, status="public", title="B")
        make_series(self.author, status="private", title="приватная")
        make_series(self.author, status="public", rounds=0, title="без раундов")
        self.assertCountEqual(self.showcase(), [first, second])

    def test_counters_are_not_multiplied_by_joins(self):
        """Два Count по разным связям без distinct=True дали бы 3*2=6 в обоих счётчиках."""
        series = make_series(self.author, status="public", rounds=3)
        for name in ("u1", "u2"):
            QuizSeriesLike.objects.create(series=series, user=make_user(name))
        [shown] = self.showcase(self.reader)
        self.assertEqual((shown.rounds_count, shown.like_count), (3, 2))

    def test_ordered_by_likes_then_newest(self):
        old = make_series(self.author, status="public", title="старая")
        liked = make_series(self.author, status="public", title="с лайком")
        new = make_series(self.author, status="public", title="новая")
        QuizSeriesLike.objects.create(series=liked, user=make_user("fan"))
        # created_at задаём явно: в тесте серии создаются почти одновременно
        now = timezone.now()
        QuizSeries.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=2))
        QuizSeries.objects.filter(pk=liked.pk).update(created_at=now - timedelta(days=3))
        QuizSeries.objects.filter(pk=new.pk).update(created_at=now - timedelta(days=1))

        self.assertEqual(self.showcase(self.reader), [liked, new, old])

    def test_limited_to_twelve_series(self):
        for i in range(14):
            make_series(self.author, status="public", title=f"Квиз {i}")
        self.assertEqual(len(self.showcase(self.reader)), 12)

    def test_page_renders_cards_with_links_to_preview(self):
        series = make_series(self.author, status="public", title="Космос")
        for client_user in (None, self.reader):
            with self.subTest(user=client_user):
                if client_user:
                    self.client.force_login(client_user)
                url = reverse("quizzes:quizzes_list") if client_user else self.url
                response = self.client.get(url)
                self.assertContains(response, "Космос")
                self.assertContains(response, reverse("quizzes:quizzes_preview", kwargs={"pk": series.pk}))


class QuizCatalogTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.author = make_user("author")
        self.reader = make_user("reader")
        self.client.force_login(self.reader)
        self.url = reverse("quizzes:quizzes_list")

    def record_round(self, quiz, number, *, mode="solo", status="completed", player=None):
        return RoundParticipation.objects.create(
            player=player or self.reader, round_identity=get_round_identity(quiz),
            original_participant_id=number, original_session_id=number,
            status=status, mode=mode, rating_mode="rated", questions_count=2,
            started_at=timezone.now(), finished_at=timezone.now(),
        )

    def test_card_progress_counts_current_rounds_once_in_both_modes(self):
        series = make_series(self.author, status="public", rounds=2)
        first, second = series.rounds.order_by("round_order")
        self.record_round(first, 1)
        self.record_round(first, 2)
        self.record_round(second, 3, status="abandoned")
        self.record_round(second, 4, player=self.author)
        self.assertContains(self.client.get(self.url), 'class="quiz-stamp is-partial"', count=1)
        self.record_round(second, 5, mode="multiplayer")
        self.assertContains(self.client.get(self.url), 'class="quiz-stamp"', count=1)
        make_round(series, round_order=2)
        first.delete()
        card = with_card_stats(QuizSeries.objects.all(), self.reader).get(pk=series.pk)
        self.assertEqual((card.completed_rounds, card.rounds_count), (1, 2))

    def test_card_stats_are_one_query_and_keep_popularity_independent(self):
        series = make_series(self.author, status="public", rounds=2)
        empty = make_series(self.reader, rounds=0)
        identity = self.record_round(series.rounds.first(), 1).round_identity
        for threshold in (1, 5):
            AchievementAward.objects.create(
                series_identity=identity.series_identity, kind=AchievementAward.Kind.SERIES_AUDIENCE,
                threshold=threshold, awarded_at=timezone.now(), notification_owner=self.author,
            )
        for user in (self.reader, self.author):
            QuizSeriesLike.objects.create(series=series, user=user)
        with self.assertNumQueries(1):
            cards = {s.pk: s for s in with_card_stats(QuizSeries.objects.all(), self.reader)}
        card = cards[series.pk]
        self.assertEqual((card.like_count, card.rounds_count, card.completed_rounds, card.popularity_level),
                         (2, 2, 1, 5))
        self.assertEqual((cards[empty.pk].completed_rounds, cards[empty.pk].rounds_count), (0, 0))
        guest_cards = with_card_stats(QuizSeries.objects.filter(status="public"), AnonymousUser())
        self.assertNotIn("roundparticipation", str(guest_cards.query).lower())
        self.assertEqual(guest_cards.get().popularity_level, 5)

    def test_stamp_belongs_to_viewer_on_saved_and_profile_cards(self):
        series = make_series(self.author, status="public")
        SavedQuizSeries.objects.create(series=series, user=self.reader)
        profile = reverse("users:user_detail", args=[self.author.pk])
        self.record_round(series.rounds.get(), 1, player=self.author)
        self.assertNotContains(self.client.get(profile), 'class="quiz-stamp')
        self.record_round(series.rounds.get(), 2)
        for url in (profile, self.url):
            self.assertContains(self.client.get(url), 'class="quiz-stamp"', count=1)

    def test_popular_is_default_and_excludes_own_and_saved(self):
        shown = make_series(self.author, status="public")
        make_series(self.reader, status="public")
        saved = make_series(self.author, status="public")
        SavedQuizSeries.objects.create(user=self.reader, series=saved)

        context = self.client.get(self.url).context
        self.assertEqual(context["catalog_mode"], "popular")
        self.assertEqual(list(context["discover_series"]), [shown])
        self.assertIsNone(context["discover_page"])

    def test_all_includes_own_and_saved_public_series(self):
        own = make_series(self.reader, status="public")
        saved = make_series(self.author, status="public")
        SavedQuizSeries.objects.create(user=self.reader, series=saved)
        make_series(self.author, status="private")
        make_series(self.reader, status="private")
        make_series(self.author, status="public", rounds=0)

        context = self.client.get(self.url, {"mode": "all"}).context
        self.assertCountEqual(context["discover_series"], [own, saved])

    def test_category_filters_both_modes(self):
        first = make_category("История")
        second = make_category("Спорт")
        shown = make_series(self.author, status="public", category=first)
        make_series(self.author, status="public", category=second)

        for mode in ("popular", "all"):
            with self.subTest(mode=mode):
                context = self.client.get(self.url, {
                    "mode": mode,
                    "category": first.pk,
                }).context
                self.assertEqual(context["selected_category"], first.pk)
                self.assertEqual(list(context["discover_series"]), [shown])

    def test_all_is_paginated_and_popular_is_limited(self):
        for i in range(13):
            make_series(self.author, status="public", title=f"Квиз {i}")

        popular = self.client.get(self.url).context
        self.assertEqual(len(popular["discover_series"]), 12)

        context = self.client.get(self.url, {
            "mode": "all",
            "page": 2,
        }).context
        self.assertEqual(context["discover_page"].number, 2)
        self.assertEqual(context["discover_page"].paginator.num_pages, 2)
        self.assertEqual(len(context["discover_series"]), 1)


class SeriesInProgressTests(BaseTestCase):
    """Признак "у пользователя есть незавершённый прогон серии": аннотация in_progress
    (with_in_progress) в карточках и флаг has_run_in_progress на превью."""

    def setUp(self):
        super().setUp()
        self.author = make_user("author")
        self.reader = make_user("reader")
        self.series = make_series(self.author, status="public", title="public")

    def make_run(self, user, status="in_progress") -> SeriesRun:
        return SeriesRun.objects.create(series=self.series, mode="solo", created_by=user, status=status)

    def in_progress_for(self, user) -> bool:
        return QuizSeries.objects.with_in_progress(user).get(pk=self.series.pk).in_progress

    def test_true_only_for_own_unfinished_run(self):
        self.assertIs(self.in_progress_for(self.reader), False)
        self.make_run(self.reader)
        self.assertIs(self.in_progress_for(self.reader), True)
        # чужой прогон на меня не влияет
        self.assertIs(self.in_progress_for(self.author), False)

    def test_finished_runs_do_not_count(self):
        for status in ("completed", "abandoned"):
            with self.subTest(status=status):
                self.make_run(self.reader, status=status)
                self.assertIs(self.in_progress_for(self.reader), False)

    def test_anonymous_gets_false_without_error(self):
        self.make_run(self.reader)
        self.assertIs(self.in_progress_for(AnonymousUser()), False)

    def test_several_finished_runs_do_not_duplicate_series(self):
        """Exists, а не JOIN: серия с несколькими прогонами остаётся одной строкой."""
        self.make_run(self.reader, status="completed")
        self.make_run(self.reader, status="abandoned")
        self.make_run(self.reader)
        found = QuizSeries.objects.with_in_progress(self.reader).filter(pk=self.series.pk)
        self.assertEqual(len(found), 1)

    def test_catalog_marks_started_series_and_menu_works_for_anonymous(self):
        self.make_run(self.reader)
        url = reverse("quizzes:menu")
        [shown] = self.client.get(url).context["showcase_series"]
        self.assertIs(shown.in_progress, False)

        self.client.force_login(self.reader)
        response = self.client.get(reverse("quizzes:quizzes_list"))
        [shown] = response.context["discover_series"]
        self.assertIs(shown.in_progress, True)
        self.assertContains(response, "Идёт игра")

    def test_list_marks_own_and_saved_series(self):
        own = make_series(self.reader, title="own")
        SeriesRun.objects.create(series=own, mode="solo", created_by=self.reader)
        SavedQuizSeries.objects.create(user=self.reader, series=self.series)
        self.client.force_login(self.reader)
        response = self.client.get(reverse("quizzes:quizzes_list"))
        [own_shown] = response.context["object_list"]
        [saved_shown] = response.context["saved_series"]
        self.assertIs(own_shown.in_progress, True)
        self.assertIs(saved_shown.in_progress, False)

    def test_preview_flag_and_button_label(self):
        url = reverse("quizzes:quizzes_preview", kwargs={"pk": self.series.pk})
        self.client.force_login(self.reader)
        response = self.client.get(url)
        self.assertIs(response.context["has_run_in_progress"], False)
        self.assertContains(response, "Играть")
        self.assertNotContains(response, "Продолжить")

        self.make_run(self.reader)
        response = self.client.get(url)
        self.assertIs(response.context["has_run_in_progress"], True)
        self.assertContains(response, "Продолжить")

    def test_preview_flag_ignores_finished_and_foreign_runs(self):
        self.make_run(self.reader, status="completed")
        self.make_run(self.author)
        self.client.force_login(self.reader)
        response = self.client.get(reverse("quizzes:quizzes_preview", kwargs={"pk": self.series.pk}))
        self.assertIs(response.context["has_run_in_progress"], False)

    def test_multiplayer_run_is_not_personal_solo_progress(self):
        SeriesRun.objects.create(series=self.series, mode="multiplayer", created_by=self.reader)
        self.assertIs(self.in_progress_for(self.reader), False)
        self.client.force_login(self.reader)
        response = self.client.get(reverse("quizzes:quizzes_preview", kwargs={"pk": self.series.pk}))
        self.assertIs(response.context["has_run_in_progress"], False)

    def test_preview_starts_solo_with_post_form(self):
        self.client.force_login(self.reader)
        response = self.client.get(reverse("quizzes:quizzes_preview", kwargs={"pk": self.series.pk}))
        start = reverse("gameplay:start", kwargs={"pk": self.series.pk})
        self.assertContains(response, f'<form method="post" action="{start}">')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertNotContains(response, f'href="{start}"')
        self.assertContains(response, "с на ответ")
        self.assertContains(response, "Как играть")

    def test_room_player_cannot_start_new_solo_from_preview(self):
        from multiplayer.models import Room, RoomPlayer

        room = Room.objects.create(title="Комната", token="previewroom", host=self.author)
        RoomPlayer.objects.create(room=room, user=self.reader)
        self.client.force_login(self.reader)
        response = self.client.get(reverse("quizzes:quizzes_preview", kwargs={"pk": self.series.pk}))
        self.assertTrue(response.context["is_player"])
        self.assertContains(response, 'class="btn btn-primary btn-lg" disabled')
        self.assertContains(response, "сначала выйдите из неё")


class SeriesReadAccessTests(BaseTestCase):
    """Список/превью/детали: кто какую серию видит."""

    def setUp(self):
        super().setUp()
        self.author = make_user("author")
        self.reader = make_user("reader")
        self.public = make_series(self.author, status="public", title="public")
        self.private = make_series(self.author, status="private", title="private")
        self.client.force_login(self.reader)

    def test_list_shows_only_own_series_and_saved_in_separate_section(self):
        own = make_series(self.reader, title="own")
        SavedQuizSeries.objects.create(user=self.reader, series=self.public)
        response = self.client.get(reverse("quizzes:quizzes_list"))
        self.assertEqual(response.status_code, 200)
        self.assertCountEqual(response.context["object_list"], [own])
        self.assertCountEqual(response.context["saved_series"], [self.public])

    def test_preview_of_foreign_public_series_is_available(self):
        response = self.client.get(reverse("quizzes:quizzes_preview", kwargs={"pk": self.public.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["nums_of_rounds"], 1)
        self.assertFalse(response.context["is_my_series"])

    def test_preview_of_foreign_private_series_is_404(self):
        response = self.client.get(reverse("quizzes:quizzes_preview", kwargs={"pk": self.private.pk}))
        self.assertEqual(response.status_code, 404)

    def test_details_of_foreign_series_is_404_even_if_public(self):
        response = self.client.get(reverse("quizzes:quizzes_details", kwargs={"pk": self.public.pk}))
        self.assertEqual(response.status_code, 404)

    def test_author_opens_preview_and_details_of_private_series(self):
        self.client.force_login(self.author)
        for name in ("quizzes:quizzes_preview", "quizzes:quizzes_details"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name, kwargs={"pk": self.private.pk}))
                self.assertEqual(response.status_code, 200)


class SeriesOwnerOnlyTests(BaseTestCase):
    """Редактирование и удаление серии/раунда - только автор, чужой pk даёт 404."""

    def setUp(self):
        super().setUp()
        self.author = make_user("author")
        self.stranger = make_user("stranger")
        self.category = make_category("Наука")
        self.series = make_series(self.author, status="public", rounds=2, title="Старое")
        self.round = self.series.rounds.order_by("round_order").first()

    def test_author_updates_main_info_including_status(self):
        self.client.force_login(self.author)
        url = reverse("quizzes:quiz_update_main_info", kwargs={"pk": self.series.pk})
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, {
            "title": "Новое",
            "description": "Описание",
            "category": self.category.pk,
            "status": "private",
        })
        self.assertRedirects(
            response, reverse("quizzes:quizzes_preview", kwargs={"pk": self.series.pk}),
            fetch_redirect_response=False,
        )
        self.series.refresh_from_db()
        self.assertEqual(self.series.title, "Новое")
        self.assertEqual(self.series.description, "Описание")
        self.assertEqual(self.series.category, self.category)
        self.assertEqual(self.series.status, "private")

    def test_stranger_cannot_update_main_info(self):
        self.client.force_login(self.stranger)
        url = reverse("quizzes:quiz_update_main_info", kwargs={"pk": self.series.pk})
        self.assertEqual(self.client.get(url).status_code, 404)
        response = self.client.post(url, {"title": "Взлом", "category": self.category.pk, "status": "private"})
        self.assertEqual(response.status_code, 404)
        self.series.refresh_from_db()
        self.assertEqual(self.series.title, "Старое")

    def test_author_deletes_series_with_all_rounds(self):
        self.client.force_login(self.author)
        response = self.client.post(reverse("quizzes:quiz_delete", kwargs={"pk": self.series.pk}))
        self.assertRedirects(response, reverse("quizzes:quizzes_list"), fetch_redirect_response=False)
        self.assertFalse(QuizSeries.objects.filter(pk=self.series.pk).exists())
        self.assertFalse(Quiz.objects.exists())
        self.assertFalse(Question.objects.exists())

    def test_stranger_cannot_delete_series(self):
        self.client.force_login(self.stranger)
        url = reverse("quizzes:quiz_delete", kwargs={"pk": self.series.pk})
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertTrue(QuizSeries.objects.filter(pk=self.series.pk).exists())

    def test_author_deletes_single_round_and_series_stays(self):
        self.client.force_login(self.author)
        response = self.client.post(reverse("quizzes:round_delete", kwargs={"pk": self.round.pk}))
        self.assertRedirects(
            response, reverse("quizzes:quizzes_details", kwargs={"pk": self.series.pk}),
            fetch_redirect_response=False,
        )
        self.assertFalse(Quiz.objects.filter(pk=self.round.pk).exists())
        self.assertEqual(self.series.rounds.count(), 1)

    def test_author_cannot_delete_round_with_active_session(self):
        """Отказ удаления сохраняет активную игровую сессию."""
        self.client.force_login(self.author)
        session = GameSession.objects.create(
            quiz=self.round, mode="solo", created_by=self.author,
        )

        response = self.client.post(reverse("quizzes:round_delete", args=[self.round.pk]))

        self.assertRedirects(
            response, reverse("quizzes:quizzes_details", args=[self.series.pk]),
            fetch_redirect_response=False,
        )
        self.assertTrue(Quiz.objects.filter(pk=self.round.pk).exists())
        self.assertTrue(GameSession.objects.filter(pk=session.pk, status="in_progress").exists())

    def test_author_cannot_delete_series_or_expected_round_between_sessions(self):
        """Незавершённый прогон защищает серию и ожидаемый раунд."""
        self.client.force_login(self.author)
        run = SeriesRun.objects.create(
            series=self.series, mode="solo", created_by=self.author,
            current_round_index=self.round.round_order,
        )
        for name, pk in (("round_delete", self.round.pk), ("quiz_delete", self.series.pk)):
            with self.subTest(name=name):
                response = self.client.post(reverse(f"quizzes:{name}", args=[pk]))
                self.assertRedirects(
                    response, reverse("quizzes:quizzes_details", args=[self.series.pk]),
                    fetch_redirect_response=False,
                )
                self.assertTrue(Quiz.objects.filter(pk=self.round.pk).exists())
                self.assertTrue(SeriesRun.objects.filter(pk=run.pk, status="in_progress").exists())

    def test_stranger_cannot_delete_or_update_round(self):
        self.client.force_login(self.stranger)
        for name in ("quizzes:round_delete", "quizzes:round_update"):
            with self.subTest(name=name):
                url = reverse(name, kwargs={"pk": self.round.pk})
                self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(self.client.post(url, round_data()).status_code, 404)
        self.assertTrue(Quiz.objects.filter(pk=self.round.pk).exists())


class QuizCreateViewTests(BaseTestCase):
    """Ручное создание: новая серия с первым раундом и раунд в существующую серию."""

    def setUp(self):
        super().setUp()
        self.user = make_user("author")
        self.category = make_category()
        self.client.force_login(self.user)

    def series_data(self, **kwargs) -> dict:
        data = round_data(title="Мой квиз", category=self.category.pk, description="Описание", status="public")
        data.update(kwargs)
        return data

    def test_get_renders_form_with_question_formset(self):
        response = self.client.get(reverse("quizzes:quizzes_create"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("question_formset", response.context)

    def test_manual_create_forms_save_blitz_without_fixed_points(self):
        series = make_series(self.user, rounds=0)
        scenarios = (
            (reverse("quizzes:quizzes_create"), self.series_data(dynamic_scoring_mode="on")),
            (reverse("quizzes:quizzes_create_for_series", kwargs={"series_id": series.pk}),
             round_data(dynamic_scoring_mode="on")),
        )
        for url, data in scenarios:
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, 'name="dynamic_scoring_mode"')
                self.assertContains(page, 'js/ai-generation-form.js')
                data.pop("points_per_correct")
                data.update(question_formset_data([{}, {}]))
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 302)
                quiz = Quiz.objects.latest("pk")
                self.assertTrue(quiz.dynamic_scoring_mode)
                self.assertEqual(quiz.points_per_correct, 1)

    def test_preview_and_details_mark_blitz_and_regular_rounds(self):
        series = make_series(self.user, rounds=0)
        make_round(series, dynamic_scoring_mode=True)
        make_round(series, round_order=1, points_per_correct=7)
        for name in ("quizzes_preview", "quizzes_details"):
            with self.subTest(name=name):
                response = self.client.get(reverse(f"quizzes:{name}", kwargs={"pk": series.pk}))
                self.assertContains(response, "Блиц-раунд", count=1)
                self.assertContains(response, "очки за скорость")
                self.assertNotContains(response, "+1 за верный ответ")
                self.assertNotContains(response, "Очков за ответ: 1")
                self.assertContains(response, "Очков за ответ: 7" if name == "quizzes_details"
                                    else "+7 за верный ответ")

    def test_creates_series_round_questions_and_options(self):
        data = self.series_data()
        data.update(question_formset_data([{"correct_index": "2"}, {"correct_index": "0"}]))
        response = self.client.post(reverse("quizzes:quizzes_create"), data)

        series = QuizSeries.objects.get()
        self.assertRedirects(
            response, reverse("quizzes:quizzes_preview", kwargs={"pk": series.pk}),
            fetch_redirect_response=False,
        )
        self.assertEqual((series.title, series.user, series.status, series.category),
                         ("Мой квиз", self.user, "public", self.category))

        quiz = Quiz.objects.get()
        self.assertEqual((quiz.series, quiz.user, quiz.type, quiz.round_order, quiz.time_limit_seconds,
                          quiz.points_per_correct),
                         (series, self.user, "by_user", 0, 30, 3))
        self.assertEqual(quiz.questions.count(), 2)
        self.assertEqual(AnswerOption.objects.count(), 8)

        first_question = quiz.questions.get(order=0)
        self.assertEqual(first_question.options.count(), 4)
        correct = first_question.options.get(is_correct=True)
        self.assertEqual((correct.order, correct.text), (2, "C"))

    def test_adds_round_to_existing_series_with_next_round_order(self):
        series = make_series(self.user, rounds=1)
        data = round_data()
        data.update(question_formset_data([{}, {}]))
        response = self.client.post(
            reverse("quizzes:quizzes_create_for_series", kwargs={"series_id": series.pk}), data,
        )
        self.assertRedirects(
            response, reverse("quizzes:quizzes_details", kwargs={"pk": series.pk}),
            fetch_redirect_response=False,
        )
        self.assertEqual(QuizSeries.objects.count(), 1)
        new_round = series.rounds.order_by("round_order").last()
        self.assertEqual((new_round.round_order, new_round.subject), (1, "Тема раунда"))

    def test_less_than_two_questions_is_rejected(self):
        data = self.series_data()
        data.update(question_formset_data([{}]))
        response = self.client.post(reverse("quizzes:quizzes_create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(QuizSeries.objects.exists())
        self.assertFalse(Quiz.objects.exists())

    def test_duplicate_question_order_is_rejected(self):
        data = self.series_data()
        data.update(question_formset_data([{"order": "1"}, {"order": "1"}]))
        response = self.client.post(reverse("quizzes:quizzes_create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Quiz.objects.exists())

    def test_invalid_main_form_creates_nothing(self):
        data = self.series_data(title="")
        data.update(question_formset_data([{}, {}]))
        response = self.client.post(reverse("quizzes:quizzes_create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(QuizSeries.objects.exists())
        self.assertFalse(Question.objects.exists())

    def test_points_per_correct_out_of_range_is_rejected(self):
        for points in ("0", "-5", "1000", ""):
            with self.subTest(points=points):
                data = self.series_data(points_per_correct=points)
                data.update(question_formset_data([{}, {}]))
                response = self.client.post(reverse("quizzes:quizzes_create"), data)
                self.assertEqual(response.status_code, 200)
                self.assertIn("points_per_correct", response.context["form"].errors)
                self.assertFalse(Quiz.objects.exists())

    def test_points_per_correct_range_is_1_to_100_inclusive(self):
        series = make_series(self.user, rounds=0)
        url = reverse("quizzes:quizzes_create_for_series", kwargs={"series_id": series.pk})
        for points, accepted in (("1", True), ("100", True), ("101", False)):
            with self.subTest(points=points):
                data = round_data(points_per_correct=points)
                data.update(question_formset_data([{}, {}]))
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 302 if accepted else 200)
                self.assertEqual(series.rounds.filter(points_per_correct=int(points)).exists(), accepted)

    def test_question_marked_for_delete_is_not_saved(self):
        data = self.series_data()
        data.update(question_formset_data([{}, {}, {"DELETE": "on"}]))
        self.client.post(reverse("quizzes:quizzes_create"), data)
        self.assertEqual(Question.objects.count(), 2)
        self.assertEqual(AnswerOption.objects.count(), 8)


class RoundUpdateViewTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("author")
        self.series = make_series(self.user, rounds=1, questions=2)
        self.round = self.series.rounds.get()
        self.url = reverse("quizzes:round_update", kwargs={"pk": self.round.pk})
        self.client.force_login(self.user)

    def existing_questions_data(self, **first_question_overrides) -> dict:
        questions = []
        for question in self.round.questions.order_by("order"):
            questions.append({
                "id": str(question.pk),
                "quiz": str(self.round.pk),
                "text": question.text,
                "order": str(question.order),
            })
        questions[0].update(first_question_overrides)
        return question_formset_data(questions, initial=len(questions))

    def test_saves_webp_uploaded_with_jpeg_suffix(self):
        question = self.round.questions.first()
        image = BytesIO()
        Image.new("RGB", (4, 4)).save(image, format="WEBP")
        image_bytes = image.getvalue()

        with TemporaryDirectory() as root, override_settings(QUESTION_MEDIA_ROOT=root):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url, {
                    **round_data(),
                    **self.existing_questions_data(
                        media=SimpleUploadedFile("photo.jpg", image_bytes, content_type="image/jpeg"),
                    ),
                })

            self.assertEqual(response.status_code, 302)
            question.refresh_from_db()
            self.assertEqual(question.media_kind, Question.MediaKind.IMAGE)
            self.assertTrue(question.media.name.endswith(".webp"))
            with question.media.open("rb") as saved_image:
                self.assertEqual(saved_image.read(), image_bytes)

    def test_fact_and_question_uploads_are_independent(self):
        question = self.round.questions.first()
        image = BytesIO()
        Image.new("RGB", (4, 4)).save(image, format="PNG")
        with TemporaryDirectory() as root, override_settings(QUESTION_MEDIA_ROOT=root):
            with patch("quizzes.views.charge_media_upload", return_value=False) as charge:
                response = self.client.post(self.url, {
                    **round_data(), **self.existing_questions_data(
                        media=SimpleUploadedFile("prompt.png", image.getvalue()),
                        media_fact=SimpleUploadedFile("fact.png", image.getvalue()),
                    ),
                })
                self.assertEqual(response.status_code, 302)
                self.assertEqual(charge.call_args.args[1], 2 * len(image.getvalue()))
            question.refresh_from_db()
            self.assertEqual(question.media_fact_kind, "image")
            original = question.media.name
            fact = question.media_fact.name
            self.assertNotEqual(original, fact)
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url, {
                    **round_data(), **self.existing_questions_data(
                        media_fact=SimpleUploadedFile("second.png", image.getvalue()),
                    ),
                })
            self.assertEqual(response.status_code, 302)
            question.refresh_from_db()
            self.assertFalse(question.media.storage.exists(fact))
            self.assertEqual(question.media.name, original)
            fact = question.media_fact.name
            self.assertContains(self.client.get(self.url), reverse("quizzes:author_fact_media", args=[question.pk]))
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url, {
                    **round_data(), **self.existing_questions_data(remove_media_fact="on"),
                })
            self.assertEqual(response.status_code, 302)
            question.refresh_from_db()
            self.assertFalse(question.media_fact)
            self.assertFalse(question.media.storage.exists(fact))
            self.assertTrue(question.media.storage.exists(original))

    def test_replace_and_remove_question_media(self):
        question = self.round.questions.first()
        with TemporaryDirectory() as root, override_settings(QUESTION_MEDIA_ROOT=root):
            image = BytesIO()
            Image.new("RGB", (4, 4)).save(image, format="PNG")

            names = []
            for filename in ("first.png", "replacement.png"):
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(self.url, {
                        **round_data(),
                        **self.existing_questions_data(
                            media=SimpleUploadedFile(filename, image.getvalue(), content_type="image/png"),
                        ),
                    })
                self.assertEqual(response.status_code, 302)
                question.refresh_from_db()
                self.assertEqual(question.media_kind, Question.MediaKind.IMAGE)
                self.assertTrue(question.media.storage.exists(question.media.name))
                names.append(question.media.name)

            self.assertNotEqual(names[0], names[1])
            self.assertFalse(question.media.storage.exists(names[0]))

            invalid = self.client.post(self.url, {
                **round_data(subject=""),
                **self.existing_questions_data(remove_media="on"),
            })
            self.assertContains(invalid, reverse("quizzes:author_question_media", args=[question.pk]))
            self.assertTrue(invalid.context["question_formset"].forms[0]["remove_media"].value())
            question.refresh_from_db()
            self.assertEqual(question.media.name, names[1])
            self.assertTrue(question.media.storage.exists(names[1]))

            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url, {
                    **round_data(), **self.existing_questions_data(remove_media="on"),
                })
            self.assertEqual(response.status_code, 302)
            question.refresh_from_db()
            self.assertFalse(question.media)
            self.assertFalse(question.media.storage.exists(names[1]))

    def test_get_prefills_options_of_existing_questions(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # форма раунда, а не серии: полей серии в ней быть не должно
        self.assertIn("subject", response.context["form"].fields)
        self.assertNotIn("title", response.context["form"].fields)
        first_form = response.context["question_formset"].forms[0]
        self.assertEqual(first_form.fields["option_1"].initial, "Вариант 0")
        self.assertEqual(first_form.fields["correct_index"].initial, 0)

    def test_switch_round_between_blitz_and_regular(self):
        for dynamic in (True, False):
            with self.subTest(dynamic=dynamic):
                data = round_data()
                if dynamic:
                    data["dynamic_scoring_mode"] = "on"
                    data.pop("points_per_correct")
                data.update(self.existing_questions_data())
                self.assertEqual(self.client.post(self.url, data).status_code, 302)
                self.round.refresh_from_db()
                self.assertEqual(self.round.dynamic_scoring_mode, dynamic)
                self.assertEqual(self.round.points_per_correct, 1 if dynamic else 3)
                page = self.client.get(self.url)
                self.assertEqual(page.context["form"]["dynamic_scoring_mode"].value(), dynamic)
                self.assertContains(page, 'js/ai-generation-form.js')

    def test_turning_off_blitz_requires_fixed_points(self):
        self.round.dynamic_scoring_mode = True
        self.round.save(update_fields=["dynamic_scoring_mode"])
        data = round_data()
        data.pop("points_per_correct")
        data.update(self.existing_questions_data())
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("points_per_correct", response.context["form"].errors)
        self.round.refresh_from_db()
        self.assertTrue(self.round.dynamic_scoring_mode)

    def test_updates_round_fields_and_rebuilds_options(self):
        data = round_data(subject="Новая тема", time_limit_seconds="15", points_per_correct="7")
        data.update(self.existing_questions_data(text="Новый текст", option_1="Новый A", correct_index="3"))
        response = self.client.post(self.url, data)
        self.assertRedirects(
            response, reverse("quizzes:quizzes_details", kwargs={"pk": self.series.pk}),
            fetch_redirect_response=False,
        )
        self.round.refresh_from_db()
        self.assertEqual((self.round.subject, self.round.time_limit_seconds, self.round.points_per_correct),
                         ("Новая тема", 15, 7))
        # серия и позиция раунда не меняются
        self.assertEqual((self.round.series, self.round.round_order), (self.series, 0))

        self.assertEqual(self.round.questions.count(), 2)
        first_question = self.round.questions.get(order=0)
        self.assertEqual(first_question.text, "Новый текст")
        # варианты пересоздаются, а не добавляются к старым
        self.assertEqual(first_question.options.count(), 4)
        self.assertEqual(first_question.options.get(order=0).text, "Новый A")
        self.assertEqual(first_question.options.get(is_correct=True).order, 3)
        self.assertEqual(AnswerOption.objects.count(), 8)

    def test_deleting_question_below_minimum_is_rejected(self):
        data = round_data()
        data.update(self.existing_questions_data(DELETE="on"))
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.round.questions.count(), 2)


class CreateQuizFromAnyDataTests(BaseTestCase):
    """quizzes.services.create_quiz_from_any_data - сохранение результата AI-генерации."""

    QUESTIONS = [
        {"text": "Q1", "fact": "F1", "options": ["a", "b", "c", "d"], "correct_index": 1},
        {"text": "Q2", "fact": "", "options": ["e", "f", "g", "h"], "correct_index": 3},
    ]

    def setUp(self):
        super().setUp()
        self.user = make_user("author")
        self.gen_request = GenerationRequest.objects.create(
            user=self.user, title="AI квиз", subject="Космос", category=make_category(),
            description="Описание", questions=2, level="pro", audience="teens", style="humorous",
            quiz_status="public", time_limit_seconds=20, points_per_correct=4,
        )

    def test_creates_new_series_with_round(self):
        quiz = create_quiz_from_any_data(self.gen_request, self.QUESTIONS)
        series = quiz.series
        self.assertEqual((series.title, series.user, series.status, series.description),
                         ("AI квиз", self.user, "public", "Описание"))
        self.assertEqual(
            (quiz.type, quiz.subject, quiz.level, quiz.audience, quiz.style, quiz.time_limit_seconds,
             quiz.points_per_correct, quiz.round_order),
            ("ai", "Космос", "pro", "teens", "humorous", 20, 4, 0),
        )
        first, second = quiz.questions.order_by("order")
        self.assertEqual((first.text, first.fact), ("Q1", "F1"))
        self.assertEqual(first.options.get(is_correct=True).text, "b")
        self.assertEqual(second.options.get(is_correct=True).text, "h")
        self.assertEqual(first.options.count(), 4)

    def test_adds_round_to_existing_series(self):
        series = make_series(self.user, rounds=2)
        quiz = create_quiz_from_any_data(self.gen_request, self.QUESTIONS, series_id=series.pk)
        self.assertEqual(quiz.series, series)
        self.assertEqual(quiz.round_order, 2)
        self.assertEqual(QuizSeries.objects.count(), 1)

    def test_foreign_series_id_is_rejected_and_nothing_is_created(self):
        foreign = make_series(make_user("stranger"), rounds=1)
        with self.assertRaises(QuizSeries.DoesNotExist):
            create_quiz_from_any_data(self.gen_request, self.QUESTIONS, series_id=foreign.pk)
        self.assertEqual(foreign.rounds.count(), 1)
        self.assertEqual(Quiz.objects.count(), 1)
