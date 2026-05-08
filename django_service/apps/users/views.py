from django.shortcuts import render, redirect
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.http import JsonResponse
from .forms import RegistrationForm, ProfileUpdateForm, BalanceUpdateForm, BalanceTopUpForm
from .models import Profile
from .utils import encode_jwt
from django.views.decorators.http import require_http_methods
import logging

logger = logging.getLogger('apps.users')

"""
Модуль с представлениями (views) для авторизации и регистрации пользователей.

Содержит views для входа, регистрации и выхода из аккаунта.
При входе/регистрации генерируется JWT токен и сохраняется в cookie.
"""
from django.shortcuts import render
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.shortcuts import render, redirect
from .forms import RegistrationForm
from .utils import encode_jwt


def login_view(request):
    """
    Обрабатывает вход пользователя в систему.

    GET-запрос — показывает форму входа.
    POST-запрос — проверяет логин/пароль, при успехе создаёт
    JWT токен и ставит его в cookie.

    Args:
        request (HttpRequest): объект запроса Django.

    Returns:
        HttpResponse: редирект на список тикеров при успехе,
            либо страница с формой входа.
    """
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
    """
    Обрабатывает регистрацию нового пользователя.

    GET-запрос — показывает форму регистрации.
    POST-запрос — создаёт нового пользователя, логинит его
    и ставит JWT токен в cookie.

    Args:
        request (HttpRequest): объект запроса Django.

    Returns:
        HttpResponse: редирект на список тикеров при успехе,
            либо страница с формой регистрации.
    """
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
    """
    Выход пользователя из системы.

    Завершает сессию и удаляет JWT cookie.

def login_view(request):
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            token = encode_jwt(user)
            response = redirect('ticker_list')
            response.set_cookie('access_token', token, httponly=True, samesite='Lax')
            return response
    else:
        form = AuthenticationForm()
    return render(request, 'users/login.html', {'form': form})
    Args:
        request (HttpRequest): объект запроса Django.

    Returns:
        HttpResponse: редирект на страницу входа.
    """
    logout(request)
    response = redirect('login')
    response.delete_cookie('access_token')
    return response


def register_view(request):
    if request.method == "POST":
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            token = encode_jwt(user)
            response = redirect('ticker_list')
            response.set_cookie('access_token', token, httponly=True, samesite='Lax')
            return response
    else:
        form = RegistrationForm()
    return render(request, "users/register.html", {"form": form})


def logout_view(request):
    logout(request)
    response = redirect('login')
    response.delete_cookie('access_token')
    return response


@login_required
def profile_view(request):
    profile, created = Profile.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

        if 'update_profile' in request.POST:
            form = ProfileUpdateForm(request.POST, instance=profile, user=request.user)
            if form.is_valid():
                form.save()
                if is_ajax:
                    return JsonResponse({'success': True, 'message': 'Профиль обновлён'})
                messages.success(request, 'Профиль обновлён')
                return redirect('profile')
            else:
                if is_ajax:
                    return JsonResponse({'success': False, 'message': 'Ошибка в форме', 'errors': form.errors},
                                        status=400)
                return redirect('profile')

        elif 'update_balance' in request.POST:
            form = BalanceUpdateForm(request.POST, instance=profile)
            if form.is_valid():
                form.save()
                if is_ajax:
                    return JsonResponse({'success': True, 'message': 'Баланс обновлён'})
                return redirect('profile')
            else:
                if is_ajax:
                    return JsonResponse({'success': False, 'message': 'Ошибка в форме', 'errors': form.errors},
                                        status=400)
                return redirect('profile')

        elif 'topup_balance' in request.POST:
            form = BalanceTopUpForm(request.POST)
            if form.is_valid():
                amount = form.cleaned_data['amount']
                profile.balance += amount
                profile.save()
                if is_ajax:
                    return JsonResponse({'success': True, 'message': f'Баланс пополнен на {amount} ₽'})
                return redirect('profile')
            else:
                if is_ajax:
                    return JsonResponse({'success': False, 'message': 'Неверная сумма', 'errors': form.errors},
                                        status=400)
                return redirect('profile')

        elif 'change_password' in request.POST:
            form = PasswordChangeForm(user=request.user, data=request.POST)
            if form.is_valid():
                user = form.save()
                update_session_auth_hash(request, user)
                if is_ajax:
                    return JsonResponse({'success': True, 'message': 'Пароль успешно изменён'})
                messages.success(request, 'Пароль изменён')
                return redirect('profile')
            else:
                if is_ajax:
                    errors = {field: error[0] for field, error in form.errors.items()}
                    return JsonResponse({'success': False, 'message': 'Ошибка смены пароля', 'errors': errors},
                                        status=400)
                return redirect('profile')

        else:
            return JsonResponse({'success': False, 'message': 'Неизвестное действие'}, status=400)

    # GET
    profile_form = ProfileUpdateForm(instance=profile, user=request.user)
    balance_form = BalanceUpdateForm(instance=profile)
    topup_form = BalanceTopUpForm()
    password_form = PasswordChangeForm(user=request.user)

    context = {
        'profile': profile,
        'profile_form': profile_form,
        'balance_form': balance_form,
        'topup_form': topup_form,
        'password_form': password_form,
    }
    return render(request, 'users/profile.html', context)
@login_required
def update_profile(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Метод не разрешён'}, status=405)
    profile = request.user.profile
    form = ProfileUpdateForm(request.POST, instance=profile, user=request.user)
    if form.is_valid():
        form.save()
        return JsonResponse({'success': True, 'message': 'Профиль обновлён'})
    errors = {field: error[0] for field, error in form.errors.items()}
    return JsonResponse({'success': False, 'errors': errors}, status=400)

@login_required
def topup_balance(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Метод не разрешён'}, status=405)
    profile = request.user.profile
    form = BalanceTopUpForm(request.POST)
    if form.is_valid():
        amount = form.cleaned_data['amount']
        profile.balance += amount
        profile.save()
        return JsonResponse({'success': True, 'message': f'Баланс пополнен на {amount} ₽'})
    return JsonResponse({'success': False, 'errors': form.errors}, status=400)

@login_required
def set_balance(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Метод не разрешён'}, status=405)
    profile = request.user.profile
    form = BalanceUpdateForm(request.POST, instance=profile)
    if form.is_valid():
        form.save()
        return JsonResponse({'success': True, 'message': 'Баланс обновлён'})
    return JsonResponse({'success': False, 'errors': form.errors}, status=400)

@login_required
@require_http_methods(["POST"])
def change_password(request):
    print("=== change_password POST data:", request.POST)
    form = PasswordChangeForm(user=request.user, data=request.POST)
    if form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        return JsonResponse({'success': True, 'message': 'Пароль успешно изменён'})
    else:
        errors = {field: error[0] for field, error in form.errors.items()}
        print("Form errors:", errors)
        return JsonResponse({'success': False, 'errors': errors}, status=400)


@login_required
@require_http_methods(["POST"])
def change_username(request):
    import json
    try:
        data = json.loads(request.body)
    except Exception:
        data = request.POST
    new_username = (data.get('username') or '').strip()
    if not new_username:
        return JsonResponse({'success': False, 'message': 'Имя не может быть пустым'}, status=400)
    if len(new_username) < 3:
        return JsonResponse({'success': False, 'message': 'Минимум 3 символа'}, status=400)
    if User.objects.filter(username=new_username).exclude(pk=request.user.pk).exists():
        return JsonResponse({'success': False, 'message': 'Это имя уже занято'}, status=400)
    request.user.username = new_username
    request.user.save()
    return JsonResponse({'success': True, 'message': 'Имя изменено'})