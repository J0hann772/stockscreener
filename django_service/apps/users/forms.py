from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User


class RegistrationForm(UserCreationForm):
    """форма регистрации нового пользователя."""

    # поле emal (его нет в бд user)
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ("username", "email", "password1", "password2")

    def save(self, commit=True):
        # создаём объект пользователя без записи в БД 
        user = super().save(commit=False)
        # сохраняем email из формы (пароль уже хешируется в super().save())
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user

