from django.apps import AppConfig


class QuizzesConfig(AppConfig):
    name = 'quizzes'

    def ready(self):
        """Регистрирует очистку вложений при удалении вопросов."""
        from . import media_cleanup  # noqa: F401
