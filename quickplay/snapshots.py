from django.db.models import Prefetch

from quizzes.models import AnswerOption, Question, Quiz


def build_snapshot(series):
    """Собирает снимок квиза с правилами, вопросами и вариантами игровых раундов."""
    options = AnswerOption.objects.order_by('order', 'pk')
    questions = Question.objects.order_by('order', 'pk').prefetch_related(
        Prefetch('options', queryset=options, to_attr='snapshot_options'),
    )
    rounds = Quiz.objects.filter(series=series).order_by(
        'round_order', 'pk',
    ).prefetch_related(
        Prefetch('questions', queryset=questions, to_attr='snapshot_questions'),
    )
    snapshot_rounds = []
    for round_ in rounds:
        if not round_.snapshot_questions:
            continue
        snapshot_rounds.append({
            'subject': round_.subject,
            'time_limit_seconds': round_.time_limit_seconds,
            'points_per_correct': round_.points_per_correct,
            'dynamic_scoring_mode': round_.dynamic_scoring_mode,
            'questions': [
                {
                    'id': question.pk,
                    'text': question.text,
                    'fact': question.fact,
                    'media_fact_name': question.media_fact.name or '',
                    'media_fact_kind': question.media_fact_kind,
                    'media_name': question.media.name or '',
                    'media_kind': question.media_kind,
                    'media_duration_ms': question.media_duration_ms,
                    'options': [
                        {
                            'id': option.pk,
                            'text': option.text,
                            'is_correct': option.is_correct,
                        }
                        for option in question.snapshot_options
                    ],
                }
                for question in round_.snapshot_questions
            ],
        })
    return {
        'title': series.title,
        'description': series.description,
        'rounds': snapshot_rounds,
    }


def current_snapshot_question(room):
    """Возвращает назначенный вопрос из снимка или None до начала вопроса."""
    if room.current_round_index is None or room.current_question_index is None:
        return None
    return room.snapshot['rounds'][room.current_round_index]['questions'][room.current_question_index]
