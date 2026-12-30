import secrets
import uuid

from django.conf import settings
from django.db import models


def generate_invite_token():
    """Создаёт случайный URL-безопасный токен приглашения в комнату."""
    return secrets.token_urlsafe(32)


class QuickRoom(models.Model):
    """Хранит комнату, снимок квиза, текущую фазу и игровые сроки."""

    class Phase(models.TextChoices):
        """Перечисляет фазы комнаты от лобби до завершения или истечения срока."""

        LOBBY = 'lobby', 'Лобби'
        ROUND_READY = 'round_ready', 'Готовность к раунду'
        QUESTION_MEDIA = 'question_media', 'Показ медиа'
        QUESTION_OPEN = 'question_open', 'Приём ответов'
        QUESTION_VERDICT = 'question_verdict', 'Вердикт'
        ROUND_RESULTS = 'round_results', 'Итоги раунда'
        FINISHED = 'finished', 'Партия завершена'
        EXPIRED = 'expired', 'Срок истёк'

    @property
    def can_rejoin(self):
        return self.phase in (
            self.Phase.ROUND_READY, self.Phase.QUESTION_MEDIA,
            self.Phase.QUESTION_OPEN, self.Phase.QUESTION_VERDICT,
        )

    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='hosted_quick_rooms',
    )
    series = models.ForeignKey(
        'quizzes.QuizSeries',
        on_delete=models.CASCADE,
        related_name='quick_rooms',
    )
    invite_token = models.CharField(
        max_length=43,
        unique=True,
        default=generate_invite_token,
        editable=False,
    )
    phase = models.CharField(
        max_length=16,
        choices=Phase.choices,
        default=Phase.LOBBY,
    )
    snapshot = models.JSONField(null=True, blank=True)
    current_round_index = models.PositiveIntegerField(null=True, blank=True)
    current_question_index = models.PositiveIntegerField(null=True, blank=True)
    answers_opened_at = models.DateTimeField(null=True, blank=True)
    answer_deadline = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        """Ограничивает ведущего одной активной комнатой."""

        constraints = [
            models.UniqueConstraint(
                fields=['host'],
                condition=~models.Q(phase__in=['finished', 'expired']),
                name='quickplay_one_active_room_per_host',
            ),
        ]


class QuickPlayer(models.Model):
    """Хранит ник, иконку, готовность, статус и версию доступа игрока."""

    class Icon(models.TextChoices):
        """Ключи и подписи иконок из согласованного набора."""

        FOX = 'fox', 'Лиса'
        PANDA = 'panda', 'Панда'
        CAT = 'cat', 'Кот'
        DOG = 'dog', 'Пёс'
        FROG = 'frog', 'Лягушка'
        PENGUIN = 'penguin', 'Пингвин'
        OWL = 'owl', 'Сова'
        OCTOPUS = 'octopus', 'Осьминог'
        TURTLE = 'turtle', 'Черепаха'
        BUTTERFLY = 'butterfly', 'Бабочка'
        UNICORN = 'unicorn', 'Единорог'
        DRAGON = 'dragon', 'Дракон'
        ROBOT = 'robot', 'Робот'
        GHOST = 'ghost', 'Привидение'
        ROCKET = 'rocket', 'Ракета'
        PLANET = 'planet', 'Планета'
        BOLT = 'bolt', 'Молния'
        CLOVER = 'clover', 'Клевер'
        WATERMELON = 'watermelon', 'Арбуз'
        MUSHROOM = 'mushroom', 'Гриб'

    class Status(models.TextChoices):
        """Различает действующих и исключённых игроков."""

        ACTIVE = 'active', 'Играет'
        EXCLUDED = 'excluded', 'Исключён'

    room = models.ForeignKey(
        QuickRoom,
        on_delete=models.CASCADE,
        related_name='players',
    )
    nickname = models.CharField(max_length=50)
    normalized_nickname = models.CharField(max_length=255)
    icon_key = models.CharField(max_length=10, choices=Icon.choices, null=True, blank=True)
    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    is_ready = models.BooleanField(default=False)
    access_version = models.PositiveIntegerField(default=1)

    class Meta:
        """Требует уникальные ники и выбранные иконки среди действующих игроков."""

        constraints = [
            models.UniqueConstraint(
                fields=['room', 'normalized_nickname'],
                condition=models.Q(status='active'),
                name='quickplay_unique_active_nickname',
            ),
            models.UniqueConstraint(
                fields=['room', 'icon_key'],
                condition=models.Q(status='active', icon_key__isnull=False),
                name='quickplay_unique_active_icon',
            ),
        ]


class QuickAnswer(models.Model):
    """Хранит принятый ответ игрока на вопрос из снимка и начисленные очки."""

    player = models.ForeignKey(
        QuickPlayer,
        on_delete=models.CASCADE,
        related_name='answers',
    )
    snapshot_question_id = models.PositiveIntegerField()
    snapshot_option_id = models.PositiveIntegerField()
    received_at = models.DateTimeField()
    is_correct = models.BooleanField()
    points_awarded = models.PositiveIntegerField()

    class Meta:
        """Разрешает сохранить только один ответ игрока на каждый вопрос."""

        constraints = [
            models.UniqueConstraint(
                fields=['player', 'snapshot_question_id'],
                name='quickplay_unique_player_answer',
            ),
        ]


class QuickRejoinRequest(models.Model):
    """Хранит запрос переноса игрока в новый браузер, его статус и срок действия."""

    class Status(models.TextChoices):
        """Перечисляет состояния запроса на перенос участия."""

        PENDING = 'pending', 'Ожидает подтверждения'
        APPROVED = 'approved', 'Подтверждён'
        REJECTED = 'rejected', 'Отклонён'
        CANCELLED = 'cancelled', 'Отменён'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    player = models.ForeignKey(
        QuickPlayer,
        on_delete=models.CASCADE,
        related_name='rejoin_requests',
    )
    browser_binding = models.UUIDField(editable=False)
    requested_access_version = models.PositiveIntegerField()
    status = models.CharField(
        max_length=9,
        choices=Status.choices,
        default=Status.PENDING,
    )
    expires_at = models.DateTimeField()
