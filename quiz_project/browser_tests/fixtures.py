"""Данные сценариев создаются после подготовки тестовой БД."""

from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image

from quiz_project.testing import make_series, make_user


def make_quickplay():
    host = make_user("TestHost")
    host.set_unusable_password()
    host.save(update_fields=["password"])
    series = make_series(host, title="Проверка Quickplay", rounds=1, questions=2)
    return host, series


def add_fact_image(series):
    question = series.rounds.get().questions.get(order=0)
    image = BytesIO()
    Image.new("RGB", (480, 240), "teal").save(image, format="PNG")
    question.fact = ""
    question.media_fact_kind = "image"
    question.media_fact.save("fact.png", ContentFile(image.getvalue()))


def make_awards(host):
    from django.utils import timezone
    from quiz_statistics.models import AchievementAward
    from quiz_statistics.services import _award_thresholds

    _award_thresholds(
        kind=AchievementAward.Kind.PLAYER_COMPLETED_SERIES,
        thresholds=(1, 5, 10, 25), count=25, recipient_id=host.pk, event_time=timezone.now(),
    )
