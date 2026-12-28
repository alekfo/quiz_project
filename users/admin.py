from django import forms
from django.contrib import admin

from .backgrounds import background_filenames
from .models import Background, RegistrationConsent, User


class BackgroundAdminForm(forms.ModelForm):
    filename = forms.ChoiceField(label="Файл")

    class Meta:
        model = Background
        fields = ("name", "filename")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["filename"].choices = [
            (filename, filename)
            for filename in background_filenames()
            if len(filename) <= Background._meta.get_field("filename").max_length
        ]


@admin.register(Background)
class BackgroundAdmin(admin.ModelAdmin):
    form = BackgroundAdminForm
    list_display = ("name", "filename")

@admin.register(User)
class UserAdmin(admin.ModelAdmin):

    list_display = "pk", "username", "first_name", "last_name", "is_superuser", "email", "email_confirmed",
    ordering = ("pk",)


@admin.register(RegistrationConsent)
class RegistrationConsentAdmin(admin.ModelAdmin):
    """История принятия документов заполняется только при регистрации."""

    list_display = ("user", "accepted_at", "policy_version", "offer_version", "consent_version")
    list_select_related = ("user",)
    search_fields = ("user__username", "user__email")
    list_filter = ("accepted_at",)
    ordering = ("-accepted_at",)
    readonly_fields = list_display

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
