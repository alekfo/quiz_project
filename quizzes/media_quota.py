from django.core.exceptions import ValidationError
from django.db.models import F
from django.utils import timezone

from .media_validation import MEGABYTE
from .models import DailyMediaUpload


def charge_media_upload(user, upload_bytes):
    """В транзакции сохранения списывает объём и возвращает факт достижения порога пользователя."""
    if not upload_bytes:
        return False

    limit_bytes = user.media_upload_daily_limit_mb * MEGABYTE
    warning_bytes = user.media_upload_warning_mb * MEGABYTE
    if not limit_bytes:
        raise ValidationError("Для вашего аккаунта загрузка медиа недоступна.")
    limit_error = (
        f"Эта загрузка превысит ваш суточный лимит медиа ({user.media_upload_daily_limit_mb} МБ). "
        "Выберите файлы меньшего размера или попробуйте завтра."
    )
    if upload_bytes > limit_bytes:
        raise ValidationError(limit_error)

    usage, _ = DailyMediaUpload.objects.get_or_create(user=user, day=timezone.localdate())
    updated = DailyMediaUpload.objects.filter(
        pk=usage.pk, bytes_uploaded__lte=limit_bytes - upload_bytes,
    ).update(bytes_uploaded=F("bytes_uploaded") + upload_bytes)
    if not updated:
        raise ValidationError(limit_error)

    usage.refresh_from_db(fields=["bytes_uploaded"])
    return usage.bytes_uploaded - upload_bytes < warning_bytes <= usage.bytes_uploaded
