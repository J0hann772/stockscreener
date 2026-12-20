"""
Представления (views) для работы с тикерами.

Поддерживает оба рынка: MOEX (MOEX ISS API) и US (Yahoo Finance),
а также загрузку пресета «Топ-20 MOEX» в один клик.
"""
import re

import httpx
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from .forms import TickerForm
from .models import Ticker

MAX_TICKERS = 50
SUPPORTED_MARKETS = ('MOEX', 'US')
MOEX_TOP_20 = [
    'SBER', 'GAZP', 'LKOH', 'YDEX', 'T',
    'ROSN', 'NVTK', 'GMKN', 'PLZL', 'TATN',
    'SNGS', 'CHMF', 'NLMK', 'MTSS', 'MAGN',
    'ALRS', 'AFLT', 'MOEX', 'VTBR', 'HEAD',
]
US_TOP_20 = [
    'AAPL', 'MSFT', 'NVDA', 'AMZN', 'GOOGL',
    'META', 'TSLA', 'AVGO', 'JPM', 'V',
    'UNH', 'MA', 'HD', 'COST', 'NFLX',
    'AMD', 'CRM', 'ORCL', 'KO', 'PEP',
]


def _normalize_market(market: str, default: str = 'US') -> str:
    m = (market or '').strip().upper()
    return m if m in SUPPORTED_MARKETS else default


def _validate_ticker_on_yahoo(symbol: str) -> bool:
    """
    Проверяет существование тикера через Yahoo Finance API.

    При сетевой ошибке возвращает True (fail-open).
    """
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=5d"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'application/json',
    }
    try:
        response = httpx.get(url, timeout=8, follow_redirects=True, headers=headers)
        if response.status_code != 200:
            return False
        data = response.json()
        chart = data.get('chart', {})
        if chart.get('error') is not None:
            return False
        return bool(chart.get('result'))
    except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError):
        return True
    except Exception:
        return True


def _validate_ticker_on_moex(symbol: str) -> bool:
    """
    Проверяет существование тикера на MOEX (TQBR) через FastAPI (с Redis-кэшем).

    При сетевой ошибке возвращает True (fail-open).
    """
    fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
    try:
        response = httpx.get(
            f'{fastapi_url}/validate-ticker/{symbol}',
            params={'market': 'MOEX'},
            timeout=8.0,
        )
        if response.status_code != 200:
            return True
        data = response.json()
        if data.get('valid') is False:
            return False
        return True
    except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError):
        return True
    except Exception:
        return True


def _validate_ticker(symbol: str, market: str) -> bool:
    """Маршрутизирует проверку тикера на нужную биржу."""
    if _normalize_market(market, 'US') == 'MOEX':
        return _validate_ticker_on_moex(symbol)
    return _validate_ticker_on_yahoo(symbol)


@login_required
def ticker_list(request):
    """
    Показывает список тикеров и обрабатывает добавление нового (одиночного).
    """
    tickers = Ticker.objects.filter(user=request.user)

    if request.method == 'POST':
        form = TickerForm(request.POST)
        if form.is_valid():
            if tickers.count() >= MAX_TICKERS:
                return JsonResponse(
                    {'success': False, 'message': f'Достигнут лимит {MAX_TICKERS} тикеров'},
                    status=400,
                )
            symbol = form.cleaned_data['symbol']
            market = form.cleaned_data['market']

            if Ticker.objects.filter(user=request.user, symbol=symbol, market=market).exists():
                return JsonResponse(
                    {'success': False, 'message': f'Тикер {symbol} ({market}) уже есть в списке'},
                    status=400,
                )

            if not _validate_ticker(symbol, market):
                exchange_name = 'MOEX' if market == 'MOEX' else 'Yahoo Finance'
                return JsonResponse(
                    {'success': False, 'message': f'Тикер «{symbol}» не найден на {exchange_name}.'},
                    status=400,
                )
            ticker = form.save(commit=False)
            ticker.user = request.user
            ticker.market = market
            ticker.save()
            return JsonResponse({'success': True, 'message': f'Тикер {symbol} ({market}) добавлен'})
        return JsonResponse({'success': False, 'message': 'Некорректный символ'}, status=400)

    form = TickerForm()
    return render(request, 'tickers/list.html', {'tickers': tickers, 'form': form})


@login_required
def add_bulk_tickers(request):
    """
    Обрабатывает массовое добавление тикеров из строки для выбранной биржи.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Метод не разрешён'}, status=405)

    raw = request.POST.get('tickers_raw', '')
    market = _normalize_market(request.POST.get('market', 'US'), default='US')

    symbols = [s.upper() for s in re.split(r'[^A-Za-z0-9]+', raw) if s.strip()]
    seen = set()
    unique_symbols = [s for s in symbols if not (s in seen or seen.add(s))]

    current_count = Ticker.objects.filter(user=request.user).count()
    added = []
    skipped_exists = []
    skipped_invalid = []
    skipped_limit = []

    for symbol in unique_symbols:
        if not symbol or len(symbol) > 15:
            skipped_invalid.append(symbol)
            continue

        if current_count >= MAX_TICKERS:
            skipped_limit.append(symbol)
            continue

        if Ticker.objects.filter(user=request.user, symbol=symbol, market=market).exists():
            skipped_exists.append(symbol)
            continue

        if not _validate_ticker(symbol, market):
            skipped_invalid.append(symbol)
            continue

        Ticker.objects.create(user=request.user, symbol=symbol, market=market)
        added.append(symbol)
        current_count += 1

    return JsonResponse({
        'success': True,
        'market': market,
        'added': added,
        'skipped_exists': skipped_exists,
        'skipped_invalid': skipped_invalid,
        'skipped_limit': skipped_limit,
        'message': f'Добавлено ({market}): {len(added)}, пропущено (нет на бирже): {len(skipped_invalid)}',
    })


def _add_preset_tickers(request, market: str, symbols: list, label: str):
    """Добавляет список ликвидных акций выбранной биржи одним кликом."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Метод не разрешён'}, status=405)

    current_count = Ticker.objects.filter(user=request.user).count()
    existing = set(
        Ticker.objects.filter(user=request.user, market=market).values_list('symbol', flat=True)
    )
    added = []
    skipped_exists = []
    skipped_limit = []

    for symbol in symbols:
        if symbol in existing:
            skipped_exists.append(symbol)
            continue
        if current_count >= MAX_TICKERS:
            skipped_limit.append(symbol)
            continue
        Ticker.objects.create(user=request.user, symbol=symbol, market=market)
        added.append(symbol)
        existing.add(symbol)
        current_count += 1

    return JsonResponse({
        'success': True,
        'market': market,
        'added': added,
        'skipped_exists': skipped_exists,
        'skipped_limit': skipped_limit,
        'message': (
            f'{label}: добавлено {len(added)}, '
            f'уже было {len(skipped_exists)}'
            + (f', не поместилось из-за лимита {MAX_TICKERS}: {len(skipped_limit)}' if skipped_limit else '')
        ),
    })


@login_required
def add_moex_top20(request):
    """Добавляет пресет из 20 самых ликвидных акций MOEX (TQBR) одним кликом."""
    return _add_preset_tickers(request, 'MOEX', MOEX_TOP_20, 'Топ-20 MOEX')


@login_required
def add_us_top20(request):
    """Добавляет пресет из 20 популярных акций США одним кликом."""
    return _add_preset_tickers(request, 'US', US_TOP_20, 'Топ-20 US')


@login_required
def delete_ticker(request, pk):
    """Удаляет тикер из списка пользователя."""
    ticker = get_object_or_404(Ticker, pk=pk, user=request.user)
    if request.method == 'POST':
        ticker.delete()
    return redirect('ticker_list')


@login_required
def stocks_search(request):
    """
    Страница поиска акций по тикеру (MOEX по умолчанию или US).
    """
    query = request.GET.get('q', '').strip().upper()
    market = _normalize_market(request.GET.get('market', 'MOEX'), default='MOEX')
    result = None
    error = None

    if query:
        fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
        try:
            resp = httpx.get(
                f'{fastapi_url}/stock-info/{query}',
                params={'market': market},
                timeout=15.0,
            )
            if resp.status_code == 200:
                result = resp.json()
            elif resp.status_code == 404:
                error = f'Тикер «{query}» не найден на бирже ({market}).'
            else:
                error = 'Ошибка при получении данных об акции.'
        except Exception as e:
            error = f'Ошибка соединения с сервером анализа: {e}'

    return render(request, 'tickers/stocks_search.html', {
        'query': query,
        'market': market,
        'result': result,
        'error': error,
    })


@login_required
def stock_detail(request, symbol):
    """Детальная страница акции с графиком, индикаторами и прогоном через стратегию."""
    symbol = symbol.upper()
    raw_market = (request.GET.get('market') or '').strip().upper()

    if raw_market in SUPPORTED_MARKETS:
        market = raw_market
    else:
        user_ticker = Ticker.objects.filter(user=request.user, symbol=symbol).first()
        if user_ticker:
            market = user_ticker.market
        elif symbol in MOEX_TOP_20:
            market = 'MOEX'
        else:
            market = 'US'

    from apps.strategies.models import Strategy
    strategies = Strategy.objects.filter(user=request.user, is_active=True)

    return render(request, 'tickers/stock_detail.html', {
        'symbol': symbol,
        'market': market,
        'strategies': strategies,
        'fastapi_url': getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001'),
    })
