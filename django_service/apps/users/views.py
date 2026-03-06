from django.shortcuts import render
from django.contrib.auth import login
from django.contrib.auth.forms import AuthenticationForm
from django.shortcuts import render, redirect
from .forms import RegistrationForm
from .utils import encode_jwt

def login_view(request): # вход пользователя
    if request.method == 'POST': 
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            
            # Генерация JWT и установка Cookie
            token = encode_jwt(user)
            response = redirect('home')
            response.set_cookie(
                'access_token', 
                token, 
                httponly=True,  # Защита от XSS (недоступно из JS)
                samesite='Lax'  # Защита от CSRF
            )
            return response
    else:
        form = AuthenticationForm()
    return render(request, 'users/login.html', {'form': form})


def register_view(request): # регистрация пользователя 
    if request.method == "POST": 
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            
            # Генерация JWT и установка Cookie
            token = encode_jwt(user)
            response = redirect('home')
            response.set_cookie(
                'access_token', 
                token, 
                httponly=True,
                samesite='Lax'
            )
            return response
    else:
        form = RegistrationForm()
    return render(request, "users/register.html", {"form": form})