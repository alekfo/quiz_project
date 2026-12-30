from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse

from .storage import QuestionMediaStorage


CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
}


def question_media_response(question, *, fact=False):
    """Отдаёт вложение после проверки доступа вызывающей вьюхой."""
    file = question.media_fact if fact else question.media
    return question_media_response_by_name(file.name, storage=file.storage)


def question_media_response_by_name(filename, *, storage=None):
    """Отдаёт приватный файл вопроса по имени после проверки доступа вызывающей вьюхой."""
    if not filename or Path(filename).name != filename:
        raise Http404
    content_type = CONTENT_TYPES.get(Path(filename).suffix.lower())
    if content_type is None:
        raise Http404
    if settings.QUESTION_MEDIA_USE_NGINX:
        response = HttpResponse(content_type=content_type)
        response["X-Accel-Redirect"] = f"/_quiz_question_media/{quote(filename, safe='')}"
    else:
        if storage is None:
            storage = QuestionMediaStorage()
        try:
            source = storage.open(filename, "rb")
        except FileNotFoundError as exc:
            raise Http404 from exc
        response = FileResponse(source, content_type=content_type)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
