import json
import logging
import subprocess
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

from .models import Question


logger = logging.getLogger(__name__)

IMAGE_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
MEGABYTE = 1024 * 1024
MAX_DURATION_SECONDS = 30


def validate_question_media(upload):
    """Проверяет загрузку и возвращает тип вложения и длительность в мс. Для фото длительность равна None."""
    suffix = Path(upload.name).suffix.lower()
    if suffix not in IMAGE_FORMATS and suffix not in {".mp3", ".mp4"}:
        raise ValidationError("Загрузите фото JPEG, PNG или WebP, аудио MP3 либо видео MP4.")

    max_size = 20 if suffix == ".mp4" else 5
    if upload.size > max_size * MEGABYTE:
        raise ValidationError(f"Файл должен весить не больше {max_size} МБ.")

    try:
        if suffix in IMAGE_FORMATS:
            _validate_image(upload, IMAGE_FORMATS[suffix])
            return Question.MediaKind.IMAGE, None
        return _validate_clip(upload, suffix)
    finally:
        upload.seek(0)


def _validate_image(upload, expected_format):
    """Проверяет, что фото статичное, читается и соответствует формату и лимиту пикселей."""
    try:
        with Image.open(upload) as image:
            if image.format != expected_format or getattr(image, "is_animated", False):
                raise ValidationError("Формат фото должен совпадать с расширением. Допустимо одно статичное изображение.")
            if image.width * image.height > 25_000_000:
                raise ValidationError("Размер фото не должен превышать 25 мегапикселей.")
            image.verify()
        upload.seek(0)
        with Image.open(upload) as image:
            image.load()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError("Не удалось прочитать изображение.") from exc


def _validate_clip(upload, suffix):
    """Читает метаданные через ffprobe и проверяет контейнер, кодеки и длительность."""
    is_video = suffix == ".mp4"
    container = "mov" if is_video else "mp3"
    with NamedTemporaryFile(suffix=suffix) as source:
        for chunk in upload.chunks():
            source.write(chunk)
        source.flush()
        try:
            result = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-protocol_whitelist", "file",
                    "-format_whitelist", container,
                    "-show_entries",
                    "format=duration:format_tags=major_brand:stream=codec_type,codec_name",
                    "-of", "json",
                    source.name,
                ],
                capture_output=True,
                check=True,
                timeout=5,
            )
        except FileNotFoundError as exc:
            logger.error("ffprobe is unavailable for question media validation")
            raise ValidationError("Проверка аудио и видео временно недоступна.") from exc
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValidationError("Не удалось прочитать аудио или видео.") from exc

    try:
        metadata = json.loads(result.stdout)
        duration = Decimal(metadata["format"]["duration"])
        codecs = [
            (stream["codec_type"], stream["codec_name"])
            for stream in metadata["streams"]
        ]
    except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
        raise ValidationError("Не удалось определить формат или длительность файла.") from exc

    if not duration.is_finite() or duration <= 0 or duration > MAX_DURATION_SECONDS:
        raise ValidationError("Длительность фрагмента должна быть больше нуля и не больше 30 секунд.")

    if is_video:
        brand = metadata["format"].get("tags", {}).get("major_brand", "").strip()
        supported_codecs = [
            [("video", "h264")],
            [("audio", "aac"), ("video", "h264")],
        ]
        if brand not in {"isom", "iso2", "mp41", "mp42", "avc1"} or sorted(codecs) not in supported_codecs:
            raise ValidationError("Загрузите MP4 с видео H.264 и, если есть звук, дорожкой AAC.")
        kind = Question.MediaKind.VIDEO
    else:
        if codecs != [("audio", "mp3")]:
            raise ValidationError("Загрузите MP3 с одной аудиодорожкой без встроенной обложки.")
        kind = Question.MediaKind.AUDIO

    duration_ms = int((duration * 1000).to_integral_value(rounding=ROUND_CEILING))
    return kind, duration_ms
