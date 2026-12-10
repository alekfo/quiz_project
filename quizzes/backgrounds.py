from django.conf import settings


QUIZ_BACKGROUND_DIRECTORY = "img/quiz_backgrounds"
QUIZ_BACKGROUND_EXTENSIONS = {".webp", ".png", ".jpg", ".jpeg", ".avif"}


def quiz_background_filenames():
    directory = settings.BASE_DIR / "static" / QUIZ_BACKGROUND_DIRECTORY
    return sorted(
        path.name
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in QUIZ_BACKGROUND_EXTENSIONS
    ) if directory.is_dir() else []
