"""Данные сценариев создаются после подготовки тестовой БД."""

from quiz_project.testing import make_series, make_user


def make_quickplay():
    host = make_user("TestHost")
    host.set_unusable_password()
    host.save(update_fields=["password"])
    series = make_series(host, title="Проверка Quickplay", rounds=1, questions=2)
    return host, series
