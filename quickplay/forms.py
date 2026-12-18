import unicodedata

from django import forms

from .models import QuickPlayer


class NicknameForm(forms.Form):
    """Проверяет игровой ник и готовит ключ для сравнения ников."""
    nickname = forms.CharField(max_length=50)

    def clean_nickname(self):
        """Проверяет ник и сохраняет нормализованный ключ для сравнения."""
        nickname = self.cleaned_data['nickname']
        normalized = unicodedata.normalize('NFKC', nickname)
        normalized = ' '.join(normalized.split()).casefold()
        if not normalized or len(normalized) > 255:
            raise forms.ValidationError('Введите другой игровой ник.')
        self.cleaned_data['normalized_nickname'] = normalized
        return nickname


class JoinForm(NicknameForm):
    """Требует ник и иконку для нового участника."""

    icon_key = forms.ChoiceField(choices=QuickPlayer.Icon.choices)


class RoundIndexForm(forms.Form):
    """Проверяет индекс раунда для отметки готовности, запуска или перехода дальше."""
    round_index = forms.IntegerField(min_value=0)


class RejoinForm(NicknameForm):
    """Проверяет прежний ник и индекс раунда для запроса на перенос."""
    round_index = forms.IntegerField(min_value=0)


class RejoinDecisionForm(forms.Form):
    """Проверяет решение ведущего о подтверждении или отклонении переноса."""
    decision = forms.ChoiceField(choices=[('approve', 'Подтвердить'), ('reject', 'Отклонить')])


class AnswerForm(forms.Form):
    """Проверяет ID варианта, отправленного игроком для текущего вопроса."""

    option_id = forms.IntegerField(min_value=1)
