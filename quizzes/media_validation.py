import json
import logging
import subprocess
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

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
MP4_BRANDS = {"isom", "iso2", "mp41", "mp42", "avc1"}
H264_CODECS = [[("video", "h264")], [("audio", "aac"), ("video", "h264")]]
HEVC_CODECS = [[("video", "hevc")], [("audio", "aac"), ("video", "hevc")]]
MEGABYTE = 1024 * 1024
MAX_VIDEO_SIZE_MB = 30
MAX_DURATION_SECONDS = 30


def validate_question_media(upload):
    """Возвращает готовый к сохранению файл, тип вложения и длительность в мс."""
    suffix = Path(upload.name).suffix.lower()
    if suffix not in IMAGE_FORMATS and suffix not in HEIF_SUFFIXES | VIDEO_SUFFIXES | {".mp3"}:
        raise ValidationError("Загрузите фото JPEG, PNG, WebP или HEIC/HEIF, аудио MP3 либо видео MP4/MOV.")

    max_size = MAX_VIDEO_SIZE_MB if suffix in VIDEO_SUFFIXES else 5
    if upload.size > max_size * MEGABYTE:
        raise ValidationError(f"Файл должен весить не больше {max_size} МБ.")

    try:
        if suffix in IMAGE_FORMATS:
            _validate_image(upload, IMAGE_FORMATS[suffix])
            return upload, Question.MediaKind.IMAGE, None
        if suffix in HEIF_SUFFIXES:
            return _convert_heif(upload), Question.MediaKind.IMAGE, None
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


def _convert_heif(upload):
    """Декодирует основное изображение HEIF и сохраняет его как JPEG."""
    register_heif_opener()
    try:
        with Image.open(upload, formats=["HEIF"]) as image:
            if image.width * image.height > 25_000_000:
                raise ValidationError("Размер фото не должен превышать 25 мегапикселей.")
            image = ImageOps.exif_transpose(image).convert("RGB")
            with BytesIO() as output:
                image.save(output, format="JPEG", quality=85, icc_profile=image.info.get("icc_profile"))
                if output.tell() > 5 * MEGABYTE:
                    raise ValidationError("После преобразования фото весит больше 5 МБ.")
                return SimpleUploadedFile(
                    Path(upload.name).with_suffix(".jpg").name,
                    output.getvalue(),
                    content_type="image/jpeg",
                )
    except (OSError, ValueError, RuntimeError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError("Не удалось преобразовать фото HEIC/HEIF.") from exc


def _probe_clip(path, container):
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

    duration_ms = int((duration * 1000).to_integral_value(rounding=ROUND_CEILING))
    return metadata, sorted(codecs), duration_ms


def _validate_clip(upload, suffix):
    """Проверяет аудио и видео и подготавливает MP4 из MOV или HEVC."""
    is_video = suffix in VIDEO_SUFFIXES
    with NamedTemporaryFile(suffix=suffix) as source:
        for chunk in upload.chunks():
            source.write(chunk)
        source.flush()
        metadata, codecs, duration_ms = _probe_clip(source.name, "mov" if is_video else "mp3")

        if not is_video:
            if codecs != [("audio", "mp3")]:
                raise ValidationError("Загрузите MP3 с одной аудиодорожкой без встроенной обложки.")
            return upload, Question.MediaKind.AUDIO, duration_ms

        brand = metadata["format"].get("tags", {}).get("major_brand", "").strip()
        if suffix == ".mp4" and brand in MP4_BRANDS and codecs in H264_CODECS:
            return upload, Question.MediaKind.VIDEO, duration_ms

        allowed_brands = MP4_BRANDS | {"qt"} if suffix == ".mov" else MP4_BRANDS
        if brand not in allowed_brands or codecs not in H264_CODECS + HEVC_CODECS:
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
                    *video_args, "-c:a", "copy", "-movflags", "+faststart",
                    output.name,
                ],
                capture_output=True,
                check=True,
                timeout=15,
            )
        except FileNotFoundError as exc:
            logger.error("ffmpeg is unavailable for question media conversion")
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
