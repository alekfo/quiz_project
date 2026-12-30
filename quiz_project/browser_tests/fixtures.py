"""Данные сценариев создаются после подготовки тестовой БД."""

from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image

from quiz_project.testing import make_series, make_user


def make_quickplay(questions=2):
    host = make_user("TestHost")
    host.set_unusable_password()
    host.save(update_fields=["password"])
    series = make_series(host, title="Проверка Quickplay", rounds=1, questions=questions)
    return host, series


def add_quickplay_media(series):
    series.description = "Описание для проверки готовности"
    series.save(update_fields=["description"])
    question = series.rounds.get().questions.get(order=0)
    image = BytesIO()
    Image.new("RGB", (480, 240), "teal").save(image, format="PNG")
    question.fact = "Факт только для ведущего"
    question.media_fact_kind = "image"
    question.media_fact.save("fact.png", ContentFile(image.getvalue()))

    second = series.rounds.get().questions.get(order=1)
    # Пустые кадры MPEG-1 Layer III (128 кбит/с, 44,1 кГц), около двух секунд тишины.
    audio = (bytes.fromhex("ff fb 90 64") + bytes(413)) * 77
    second.media_kind = second.media_fact_kind = "audio"
    second.media.save("question.mp3", ContentFile(audio), save=False)
    second.fact = ""
    second.media_fact.save("fact.mp3", ContentFile(audio))

    # Клип создаёт браузер на лету и подставляет в ответ на запрос файла.
    third = series.rounds.get().questions.get(order=2)
    third.media_fact_kind = "video"
    third.media_fact.save("browser-test.mp4", ContentFile(b""))


def make_awards(host):
    from django.utils import timezone
    from quiz_statistics.models import AchievementAward
    from quiz_statistics.services import _award_thresholds

    _award_thresholds(
        kind=AchievementAward.Kind.PLAYER_COMPLETED_SERIES,
        thresholds=(1, 5, 10, 25), count=25, recipient_id=host.pk, event_time=timezone.now(),
    )
