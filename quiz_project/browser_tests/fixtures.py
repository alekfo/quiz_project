"""Данные сценариев создаются после подготовки тестовой БД."""

from quiz_project.testing import make_series, make_user


def make_quickplay():
    host = make_user("TestHost")
    host.set_unusable_password()
    host.save(update_fields=["password"])
    series = make_series(host, title="Проверка Quickplay", rounds=1, questions=2)
    return host, series


def make_awards(host):
    from django.utils import timezone
    from quiz_statistics.models import AchievementAward
    from quiz_statistics.services import _award_thresholds

    _award_thresholds(
        kind=AchievementAward.Kind.PLAYER_COMPLETED_SERIES,
        thresholds=(1, 5, 10, 25), count=25, recipient_id=host.pk, event_time=timezone.now(),
    )
