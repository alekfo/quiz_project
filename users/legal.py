"""Публичные реквизиты и редакции документов QuizCrowd."""

from datetime import date


OPERATOR = "Шленсков Алексей Александрович"
INN = "501499283316"
EMAIL = "alekfo1@yandex.ru"

POLICY_VERSION = date(2026, 12, 28)
OFFER_VERSION = date(2026, 12, 28)
CONSENT_VERSION = date(2026, 12, 28)


def registration_versions():
    return {
        "policy_version": POLICY_VERSION,
        "offer_version": OFFER_VERSION,
        "consent_version": CONSENT_VERSION,
    }


def revision_key():
    return "|".join(version.isoformat() for version in registration_versions().values())
