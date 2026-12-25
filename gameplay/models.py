from django.db import models
from django.conf import settings

from quizzes.models import Quiz, Question, AnswerOption

MODE_CHOICES = [
        ('solo', 'Одиночная игра'),
        ('multiplayer', 'Групповая игра'),
]

STATUS_CHOICES = [
    ('in_progress', 'В процессе'),
    ('completed', 'Завершена'),
    ('abandoned', 'Заброшена'),
]

class SeriesRun(models.Model):
    series = models.ForeignKey('quizzes.QuizSeries', on_delete=models.CASCADE, related_name='runs')
    mode = models.CharField(max_length=50, choices=MODE_CHOICES)
    room = models.ForeignKey('multiplayer.Room', on_delete=models.SET_NULL, null=True, blank=True, related_name='series_runs')  # только для mode=multiplayer
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='series_runs')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_progress')
    current_round_index = models.PositiveIntegerField(null=True, blank=True, default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)

    # невозможно создать инстанс с сочитанием одинаковых "series", "created_by" при status="in_progress"
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["series", "created_by"],
                condition=models.Q(status="in_progress"),
                name="unique_in_progress_session_run_per_user_series",
            )
        ]

class GameSession(models.Model):

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="game_sessions")
    room = models.ForeignKey("multiplayer.Room", on_delete=models.SET_NULL, null=True, blank=True, default=None, related_name="game_sessions")
    mode = models.CharField(max_length=50, choices=MODE_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_progress')
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_game_sessions")
    current_question = models.ForeignKey(Question, on_delete=models.SET_NULL, null=True, default=None)
    current_question_assigned_at = models.DateTimeField(null=True, blank=True)
    series_run = models.ForeignKey(SeriesRun, on_delete=models.CASCADE, null=True, blank=True, related_name='game_sessions')

    #невозможно создать инстанс с сочитанием одинаковых "quiz", "created_by" при status="in_progress"
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["quiz", "created_by"],
                condition=models.Q(status="in_progress"),
                name="unique_in_progress_session_per_user_quiz",
            )
        ]

class GameParticipant(models.Model):

    session = models.ForeignKey(GameSession, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="participants")
    score = models.IntegerField(default=0)
    joined_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "user"], name="unique_session_participant")
        ]

class GameAnswer(models.Model):

    participant = models.ForeignKey(GameParticipant, on_delete=models.CASCADE, related_name="participants_answers")
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="participants_answers")
    #делаем on_delete=models.SET_NULL т.к при редактирвание квиза и редактировании ответов - старые удаляются из БД, что привело бы к удалению GameAnswer при CASCADE
    chosen_option = models.ForeignKey(AnswerOption, on_delete=models.SET_NULL, related_name="participants_answers", null=True)
    is_correct = models.BooleanField(default=False)
    is_skipped = models.BooleanField(default=False)
    shown_at = models.DateTimeField(auto_now_add=True)
    media_started_at = models.DateTimeField(null=True, blank=True)
    media_answer_opens_at = models.DateTimeField(null=True, blank=True)
    media_failed = models.BooleanField(default=False)
    answered_at = models.DateTimeField(null=True)
    points_awarded = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["participant", "question"], name="unique_question_participant")
        ]
