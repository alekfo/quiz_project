from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class QuestionMediaStorage(FileSystemStorage):
    """Хранит файлы вопросов вне каталога публичной раздачи Django."""

    @property
    def base_location(self):
        """Возвращает путь к приватному каталогу из настроек Django."""
        return settings.QUESTION_MEDIA_ROOT

    def url(self, name):
        """Запрещает прямую ссылку. Файлы выдаются маршрутом с проверкой доступа."""
        raise NotImplementedError("Question media requires an authorized URL.")


def question_media_upload_to(instance, filename):
    """Создаёт уникальное имя файла с расширением исходной загрузки."""
    suffix = Path(filename).suffix.lower()
    return f"{uuid4().hex}{suffix}"
