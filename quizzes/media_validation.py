import json
import logging
import subprocess
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from .models import Question


logger = logging.getLogger(__name__)

IMAGE_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
HEIF_SUFFIXES = {".heic", ".heif"}
VIDEO_SUFFIXES = {".mp4", ".mov"}
MP4_BRANDS = {"isom", "iso2", "mp41", "mp42", "avc1", "M4V"}
H264_CODECS = [[("video", "h264")], [("audio", "aac"), ("video", "h264")]]
HEVC_CODECS = [[("video", "hevc")], [("audio", "aac"), ("video", "hevc")]]
MEGABYTE = 1024 * 1024
MAX_VIDEO_SIZE_MB = 30
MAX_DURATION_SECONDS = 30


def validate_question_media(upload):
    """Возвращает готовый к сохранению файл, тип вложения и длительность в мс."""
    started_at = monotonic()
    suffix = Path(upload.name).suffix.lower()
    try:
        if suffix not in IMAGE_FORMATS and suffix not in HEIF_SUFFIXES | VIDEO_SUFFIXES | {".mp3"}:
            raise ValidationError("Загрузите фото JPEG, PNG, WebP или HEIC/HEIF, аудио MP3 либо видео MP4/MOV.")

        max_size = MAX_VIDEO_SIZE_MB if suffix in VIDEO_SUFFIXES else 5
        if upload.size > max_size * MEGABYTE:
            raise ValidationError(f"Файл должен весить не больше {max_size} МБ.")

        if suffix in IMAGE_FORMATS:
            prepared = _validate_image(upload, IMAGE_FORMATS[suffix])
            kind, duration_ms = Question.MediaKind.IMAGE, None
        elif suffix in HEIF_SUFFIXES:
            prepared, kind, duration_ms = _convert_heif(upload), Question.MediaKind.IMAGE, None
        else:
            prepared, kind, duration_ms = _validate_clip(upload, suffix)
    except ValidationError as exc:
        logger.info(
            "Вложение отклонено: расширение=%r, размер=%s байт, проверка=%.0f мс, причина=%r",
            suffix, upload.size, (monotonic() - started_at) * 1000, exc.messages[0],
        )
        raise
    finally:
        upload.seek(0)

    logger.info(
        "Вложение прошло проверку: расширение=%r, размер=%s байт, "
        "расширение результата=%r, размер результата=%s байт, "
        "длительность клипа=%s мс, преобразовано=%s, обработка=%.0f мс",
        suffix, upload.size, Path(prepared.name).suffix.lower(), prepared.size,
        duration_ms, "да" if prepared is not upload else "нет", (monotonic() - started_at) * 1000,
    )
    return prepared, kind, duration_ms


def _validate_image(upload, expected_format):
    """Проверяет фото и обрабатывает MPO и WebP, загруженные с расширением JPEG."""
    try:
        with Image.open(upload) as image:
            if expected_format == "JPEG" and image.format == "MPO":
                logger.info("Распознано фото MPO, сохраняем первый кадр как JPEG")
                return _save_as_jpeg(upload.name, image)

            webp_with_jpeg_suffix = expected_format == "JPEG" and image.format == "WEBP"
            is_animated = getattr(image, "is_animated", False)
            if is_animated or (image.format != expected_format and not webp_with_jpeg_suffix):
                logger.info(
                    "Фото отклонено: ожидался формат=%s, распознан формат=%s, "
                    "анимация=%s, ширина=%s, высота=%s",
                    expected_format, image.format, is_animated, image.width, image.height,
                )
                raise ValidationError("Формат фото должен совпадать с расширением. Допустимо одно статичное изображение.")
            if image.width * image.height > 25_000_000:
                raise ValidationError("Размер фото не должен превышать 25 мегапикселей.")
            image.verify()
        upload.seek(0)
        with Image.open(upload) as image:
            image.load()
        if webp_with_jpeg_suffix:
            upload.seek(0)
            return SimpleUploadedFile(
                Path(upload.name).with_suffix(".webp").name,
                upload.read(),
                content_type="image/webp",
            )
        return upload
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError("Не удалось прочитать изображение.") from exc


def _convert_heif(upload):
    """Декодирует основное изображение HEIF и сохраняет его как JPEG."""
    register_heif_opener()
    try:
        with Image.open(upload, formats=["HEIF"]) as image:
            return _save_as_jpeg(upload.name, image)
    except (OSError, ValueError, RuntimeError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError("Не удалось преобразовать фото HEIC/HEIF.") from exc


def _save_as_jpeg(filename, image):
    """Сохраняет текущее изображение как JPEG с учётом ориентации."""
    if image.width * image.height > 25_000_000:
        raise ValidationError("Размер фото не должен превышать 25 мегапикселей.")
    image = ImageOps.exif_transpose(image).convert("RGB")
    with BytesIO() as output:
        image.save(output, format="JPEG", quality=85, icc_profile=image.info.get("icc_profile"))
        if output.tell() > 5 * MEGABYTE:
            raise ValidationError("После преобразования фото весит больше 5 МБ.")
        return SimpleUploadedFile(
            Path(filename).with_suffix(".jpg").name,
            output.getvalue(),
            content_type="image/jpeg",
        )


def _probe_clip(path, container, *, ignore_data_streams=False):
    """Проверяет длительность и возвращает метаданные контейнера и дорожек."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-protocol_whitelist", "file",
                "-format_whitelist", container,
                "-show_entries",
                "format=duration:format_tags=major_brand:"
                "stream=codec_type,codec_name,width,height,color_transfer",
                "-of", "json",
                path,
            ],
            capture_output=True,
            check=True,
            timeout=5,
        )
    except FileNotFoundError as exc:
        logger.error("Не найден ffprobe для проверки вложения вопроса")
        raise ValidationError("Проверка аудио и видео временно недоступна.") from exc
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValidationError("Не удалось прочитать аудио или видео.") from exc

    stage = "чтение ответа ffprobe"
    try:
        metadata = json.loads(result.stdout)
        stage = "чтение длительности"
        duration = Decimal(metadata["format"]["duration"])
        stage = "чтение кодеков дорожек"
        codecs = []
        ignored_streams = 0
        for stream in metadata["streams"]:
            if ignore_data_streams and stream["codec_type"] == "data":
                ignored_streams += 1
                continue
            codecs.append((stream["codec_type"], stream["codec_name"]))
    except (ValueError, KeyError, TypeError, InvalidOperation) as exc:
        logger.info(
            "Не удалось разобрать метаданные вложения: этап=%s, тип ошибки=%s",
            stage, type(exc).__name__,
        )
        raise ValidationError("Не удалось определить формат или длительность файла.") from exc

    if ignored_streams:
        logger.info("При проверке MOV пропущено служебных дорожек: %s", ignored_streams)

    if not duration.is_finite() or duration <= 0 or duration > MAX_DURATION_SECONDS:
        raise ValidationError("Длительность фрагмента должна быть больше нуля и не больше 30 секунд.")

    duration_ms = int((duration * 1000).to_integral_value(rounding=ROUND_CEILING))
    return metadata, sorted(codecs), duration_ms


def _validate_clip(upload, suffix):
    """Проверяет аудио и видео и подготавливает MP4 из MOV или HEVC."""
    is_video = suffix in VIDEO_SUFFIXES
    with NamedTemporaryFile(suffix=suffix) as source:
        for chunk in upload.chunks():
            source.write(chunk)
        source.flush()
        metadata, codecs, duration_ms = _probe_clip(
            source.name, "mov" if is_video else "mp3", ignore_data_streams=suffix == ".mov",
        )

        if not is_video:
            if codecs != [("audio", "mp3")]:
                raise ValidationError("Загрузите MP3 с одной аудиодорожкой без встроенной обложки.")
            return upload, Question.MediaKind.AUDIO, duration_ms

        brand = metadata["format"].get("tags", {}).get("major_brand", "").strip()
        if suffix == ".mp4" and brand in MP4_BRANDS and codecs in H264_CODECS:
            return upload, Question.MediaKind.VIDEO, duration_ms

        allowed_brands = MP4_BRANDS | {"qt"} if suffix == ".mov" else MP4_BRANDS
        if brand not in allowed_brands or codecs not in H264_CODECS + HEVC_CODECS:
            logger.info("Видео отклонено: расширение=%s, контейнер=%r, дорожки=%r", suffix, brand, codecs)
            raise ValidationError("Загрузите MP4 или MOV с видео H.264 либо HEVC и, если есть звук, дорожкой AAC.")

        video = next(stream for stream in metadata["streams"] if stream["codec_type"] == "video")
        prepared_upload, duration_ms = _convert_video(upload.name, source.name, video)
        return prepared_upload, Question.MediaKind.VIDEO, duration_ms


def _convert_video(filename, source_path, video):
    """Перепаковывает H.264 или перекодирует HEVC в совместимый MP4."""
    video_args = ["-c:v", "copy"]
    if video["codec_name"] == "hevc":
        width, height = video.get("width", 0), video.get("height", 0)
        if not (0 < width <= 4096 and 0 < height <= 4096 and width * height <= 4096 * 2160):
            raise ValidationError("Разрешение видео HEVC превышает допустимый размер 4K.")

        scale = "scale=1920:1920:force_original_aspect_ratio=decrease:force_divisible_by=2"
        color_args = []
        if video.get("color_transfer") in {"arib-std-b67", "smpte2084"}:
            scale = (
                "zscale=transfer=linear:npl=100,format=gbrpf32le,"
                "zscale=primaries=bt709,tonemap=mobius,"
                "zscale=transfer=bt709:matrix=bt709:range=limited," + scale
            )
            color_args = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
        video_args = [
            "-vf", scale, "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "23", "-pix_fmt", "yuv420p", "-threads", "2", *color_args,
        ]

    max_bytes = MAX_VIDEO_SIZE_MB * MEGABYTE
    with NamedTemporaryFile(suffix=".mp4") as output:
        try:
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-protocol_whitelist", "file", "-threads", "2",
                    "-filter_threads", "1", "-f", "mov", "-i", source_path,
                    "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1",
                    "-map_chapters", "-1",
                    *video_args, "-c:a", "copy", "-movflags", "+faststart",
                    output.name,
                ],
                capture_output=True,
                check=True,
                timeout=15,
            )
        except FileNotFoundError as exc:
            logger.error("Не найден FFmpeg для преобразования видео")
            raise ValidationError("Преобразование видео временно недоступно.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValidationError("Не удалось преобразовать видео за 15 секунд. Попробуйте клип меньшего разрешения.") from exc
        except subprocess.CalledProcessError as exc:
            raise ValidationError("Не удалось преобразовать видео в MP4.") from exc

        data = output.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValidationError(f"После преобразования видео весит больше {MAX_VIDEO_SIZE_MB} МБ.")
        _, _, duration_ms = _probe_clip(output.name, "mov")
        return SimpleUploadedFile(
            Path(filename).with_suffix(".mp4").name, data, content_type="video/mp4"
        ), duration_ms
