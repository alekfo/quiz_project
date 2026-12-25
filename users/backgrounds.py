from django.conf import settings


BACKGROUND_DIRECTORY = "img/backgrounds"
BACKGROUND_EXTENSIONS = {".webp", ".png", ".jpg", ".jpeg", ".avif"}


def background_filenames():
    directory = settings.BASE_DIR / "static" / BACKGROUND_DIRECTORY
    return sorted(
        path.name
        for path in directory.glob("*")
        if path.is_file() and path.suffix.lower() in BACKGROUND_EXTENSIONS
    )
