from django.shortcuts import render
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.shortcuts import render, redirect
from .forms import RegistrationForm
from .utils import encode_jwt

def login_view(request):
    if request.method == 'POST': 
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            
            # Генерация JWT и установка Cookie
            token = encode_jwt(user)
            response = redirect('ticker_list')
            response.set_cookie(
                'access_token', 
                token, 
                httponly=True,
                samesite='Lax'
            )
            return response
    else:
        form = AuthenticationForm()
    return render(request, 'users/login.html', {'form': form})


def register_view(request):
    if request.method == "POST": 
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            
            # Генерация JWT и установка Cookie
            token = encode_jwt(user)
            response = redirect('ticker_list')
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


def logout_view(request):
    logout(request)
    response = redirect('login')
    response.delete_cookie('access_token')
    return response
