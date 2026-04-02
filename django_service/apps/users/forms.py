"""
Формы для регистрации пользователей.
"""
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User


class RegistrationForm(UserCreationForm):
    """
    Форма регистрации нового пользователя.

    Расширяет стандартную UserCreationForm, добавляя обязательное
    поле email. Убирает подсказки (help_text) у всех полей.
    """

    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ("username", "email")
        
    def __init__(self, *args, **kwargs):
        """
        Убирает help_text у всех полей формы.
        """
        super().__init__(*args, **kwargs)

        for field in self.fields.values():
            field.help_text = ''

    def save(self, commit=True):
        """
        Сохраняет пользователя с указанным email.

        Args:
            commit (bool): сохранять ли объект в базу данных (по умолчанию True).

        Returns:
            User: созданный объект пользователя.
        """
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user
