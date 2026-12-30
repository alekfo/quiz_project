from django.contrib import admin

from .models import QuickAnswer, QuickPlayer, QuickRejoinRequest, QuickRoom


class QuickplayReadOnlyAdmin(admin.ModelAdmin):
    """Даёт сотрудникам с правом просмотра доступ к записям Quickplay."""

    def has_add_permission(self, request):
        """Отключает ручное создание игровых записей через админку."""
        return False

    def has_change_permission(self, request, obj=None):
        """Отключает ручное изменение игрового состояния через админку."""
        return False

    def has_delete_permission(self, request, obj=None):
        """Оставляет удаление игровых записей штатной команде очистки."""
        return False


@admin.register(QuickRoom)
class QuickRoomAdmin(QuickplayReadOnlyAdmin):
    """Показывает комнаты, ведущих, квизы, фазы и сроки."""

    list_display = ('id', 'host', 'series', 'phase', 'expires_at')
    list_filter = ('phase',)
    list_select_related = ('host', 'series')
    search_fields = ('=id', 'host__username', 'series__title')
    ordering = ('-pk',)
    exclude = ('invite_token',)


@admin.register(QuickPlayer)
class QuickPlayerAdmin(QuickplayReadOnlyAdmin):
    """Показывает игроков, их статус и готовность по комнатам."""

    list_display = ('id', 'room', 'nickname', 'status', 'is_ready')
    list_filter = ('status', 'is_ready')
    list_select_related = ('room',)
    search_fields = ('=room__id', 'nickname')
    ordering = ('-pk',)


@admin.register(QuickAnswer)
class QuickAnswerAdmin(QuickplayReadOnlyAdmin):
    """Показывает принятые варианты, результаты и начисленные очки."""

    list_display = ('id', 'player', 'snapshot_question_id', 'snapshot_option_id', 'is_correct', 'points_awarded', 'received_at')
    list_filter = ('is_correct',)
    list_select_related = ('player',)
    search_fields = ('player__nickname', '=player__room__id', '=snapshot_question_id')
    ordering = ('-received_at', '-pk')


@admin.register(QuickRejoinRequest)
class QuickRejoinRequestAdmin(QuickplayReadOnlyAdmin):
    """Показывает запросы переноса, их статусы и сроки действия."""

    list_display = ('id', 'player', 'status', 'expires_at')
    list_filter = ('status',)
    list_select_related = ('player',)
    search_fields = ('player__nickname', '=player__room__id')
    ordering = ('-expires_at', '-pk')
    exclude = ('browser_binding',)
