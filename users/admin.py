from django import forms
from django.contrib import admin

from .backgrounds import background_filenames
from .models import Background, User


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
