from django.contrib.auth.models import AbstractUser
from django.db import models

from .backgrounds import BACKGROUND_DIRECTORY, background_filenames


class Background(models.Model):
    name = models.CharField("Название", max_length=100)
    filename = models.CharField("Файл", max_length=255, unique=True)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "Фон"
        verbose_name_plural = "Фоны"

    def __str__(self):
        return self.name

    @property
    def static_path(self):
        return f"{BACKGROUND_DIRECTORY}/{self.filename}"

def avatar_directory_path(instance: "User", filename: str) -> str:
    """Путь для сохранения аватара: media/users/<pk>/avatar/<filename>.

    К этому моменту имя файла уже сгенерировано как UUID (см.
    ProfileUpdateForm.clean_avatar) — лишней санитизации не нужно, коллизий
    между пользователями не будет из-за подпапки с pk.
    """
    return f"users/{instance.pk}/avatar/{filename}"

class User(AbstractUser):
    email = models.EmailField(unique=True)
    ai_quizzes_generated = models.PositiveIntegerField(default=0)
    ai_quizzes_limit_per_day = models.PositiveSmallIntegerField(default=10)
    media_upload_warning_mb = models.PositiveIntegerField(
        "Порог предупреждения о загрузке медиа, МБ в день",
        default=200,
        help_text="0 отключает предупреждение.",
    )
    media_upload_daily_limit_mb = models.PositiveIntegerField(
        "Лимит загрузки медиа, МБ в день",
        default=400,
        help_text="0 запрещает загрузку новых вложений.",
    )
    is_subscribed = models.BooleanField(default=False)
    is_premium = models.BooleanField(default=False)
    email_confirmed = models.BooleanField(default=False)
    subscription_expires_at = models.DateTimeField(null=True, blank=True)
    # null=True не добавляем: конвенция Django для File/ImageField - отсутствие файла
    # хранить как '', а не NULL, иначе filter(avatar="") и filter(avatar__isnull=True)
    # расходятся на два разных "пусто".
    avatar = models.ImageField(blank=True, upload_to=avatar_directory_path)
    background = models.ForeignKey(
        Background,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Фон сайта",
    )

    @property
    def background_static_path(self):
        background = self.background
        if background and background.filename in background_filenames():
            return background.static_path
        return ""

    class Meta:
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'
        constraints = [
            models.CheckConstraint(
                condition=models.Q(media_upload_warning_mb__lte=models.F("media_upload_daily_limit_mb")),
                name="user_media_warning_within_daily_limit",
            ),
        ]


class RegistrationConsent(models.Model):
    """Редакции, подтверждённые при регистрации через форму QuizCrowd."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="registration_consent")
    accepted_at = models.DateTimeField(auto_now_add=True)
    policy_version = models.DateField()
    offer_version = models.DateField()
    consent_version = models.DateField()
