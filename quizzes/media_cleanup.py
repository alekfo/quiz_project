from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Question


def schedule_media_cleanup(name, *, using):
    """После коммита удаляет файл, если ни один вопрос на него больше не ссылается."""
    if not name:
        return

    def delete_if_unused():
        """Проверяет ссылки в той же базе и удаляет файл из приватного хранилища."""
        if not Question.objects.using(using).filter(Q(media=name) | Q(media_fact=name)).exists():
            Question._meta.get_field("media").storage.delete(name)

    transaction.on_commit(delete_if_unused, using=using, robust=True)


@receiver(post_delete, sender=Question)
def cleanup_deleted_question_media(sender, instance, using, **kwargs):
    """Планирует очистку файла удалённого вопроса, в том числе при каскаде."""
    schedule_media_cleanup(instance.media.name, using=using)
    schedule_media_cleanup(instance.media_fact.name, using=using)
