"""
Представления для запуска анализа и просмотра истории.

Сквозной путь: Django → FastAPI → результаты → сохранение в БД.
"""
import httpx
import logging
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from apps.strategies.models import Strategy
from apps.tickers.models import Ticker

from .models import AnalysisRun, TelegramAlertRequest

logger = logging.getLogger('apps.analysis')

BACKTEST_PRESETS = [
    {
        'id': 'preset_rsi_trend',
        'name': 'RSI в тренде (Close > SMA 200)',
        'config': {
            'required_conditions': [
                {
                    'name': 'Close > SMA(200)',
                    'indicator': 'close',
                    'params': {},
                    'operator': '>',
                    'value': None,
                    'compare_to_indicator': 'sma',
                    'compare_to_params': {'window': 200},
                },
                {
                    'name': 'RSI(14) < 35',
                    'indicator': 'rsi',
                    'params': {'window': 14},
                    'operator': '<',
                    'value': 35,
                },
            ],
            'optional_groups': [],
            'exit_conditions': [
                {'name': 'RSI(14) > 70', 'indicator': 'rsi', 'params': {'window': 14}, 'operator': '>', 'value': 70},
            ],
        },
    },
    {
        'id': 'preset_rsi_bounce',
        'name': 'Отскок RSI (35 → 70)',
        'config': {
            'required_conditions': [
                {'name': 'RSI(14) < 35', 'indicator': 'rsi', 'params': {'window': 14}, 'operator': '<', 'value': 35},
            ],
            'optional_groups': [],
            'exit_conditions': [
                {'name': 'RSI(14) > 70', 'indicator': 'rsi', 'params': {'window': 14}, 'operator': '>', 'value': 70},
            ],
        },
    },
    {
        'id': 'preset_ema_cross',
        'name': 'Золотой крест EMA 20/50',
        'config': {
            'required_conditions': [
                {
                    'name': 'EMA(20) cross_up EMA(50)',
                    'indicator': 'ema',
                    'params': {'window': 20},
                    'operator': 'cross_up',
                    'value': None,
                    'compare_to_indicator': 'ema',
                    'compare_to_params': {'window': 50},
                },
            ],
            'optional_groups': [],
            'exit_conditions': [
                {
                    'name': 'EMA(20) cross_down EMA(50)',
                    'indicator': 'ema',
                    'params': {'window': 20},
                    'operator': 'cross_down',
                    'value': None,
                    'compare_to_indicator': 'ema',
                    'compare_to_params': {'window': 50},
                },
            ],
        },
    },
    {
        'id': 'preset_ema_adx',
        'name': 'Тренд EMA + сила ADX',
        'config': {
            'required_conditions': [
                {
                    'name': 'EMA(20) > EMA(50)',
                    'indicator': 'ema',
                    'params': {'window': 20},
                    'operator': '>',
                    'value': None,
                    'compare_to_indicator': 'ema',
                    'compare_to_params': {'window': 50},
                },
                {
                    'name': 'ADX(14) > 25',
                    'indicator': 'adx',
                    'params': {'window': 14},
                    'operator': '>',
                    'value': 25,
                },
            ],
            'optional_groups': [],
            'exit_conditions': [
                {
                    'name': 'EMA(20) cross_down EMA(50)',
                    'indicator': 'ema',
                    'params': {'window': 20},
                    'operator': 'cross_down',
                    'value': None,
                    'compare_to_indicator': 'ema',
                    'compare_to_params': {'window': 50},
                },
            ],
        },
    },
    {
        'id': 'preset_bb_revert',
        'name': 'Возврат по Bollinger (20, 2)',
        'config': {
            'required_conditions': [
                {
                    'name': 'Close < BB Lower(20, 2)',
                    'indicator': 'close',
                    'params': {},
                    'operator': '<',
                    'value': None,
                    'compare_to_indicator': 'bb_lower',
                    'compare_to_params': {'window': 20, 'std': 2},
                },
            ],
            'optional_groups': [],
            'exit_conditions': [
                {
                    'name': 'Close > BB Mid(20)',
                    'indicator': 'close',
                    'params': {},
                    'operator': '>',
                    'value': None,
                    'compare_to_indicator': 'bb_mid',
                    'compare_to_params': {'window': 20},
                },
            ],
        },
    },
    {
        'id': 'preset_macd_impulse',
        'name': 'Импульс MACD + EMA 50',
        'config': {
            'required_conditions': [
                {'name': 'MACD(12,26) > 0', 'indicator': 'macd', 'params': {'fast': 12, 'slow': 26}, 'operator': '>', 'value': 0},
                {
                    'name': 'Close > EMA(50)',
                    'indicator': 'close',
                    'params': {},
                    'operator': '>',
                    'value': None,
                    'compare_to_indicator': 'ema',
                    'compare_to_params': {'window': 50},
                },
            ],
            'optional_groups': [],
            'exit_conditions': [
                {'name': 'RSI(14) > 72', 'indicator': 'rsi', 'params': {'window': 14}, 'operator': '>', 'value': 72},
            ],
        },
    },
]
BACKTEST_PRESETS_MAP = {p['id']: p for p in BACKTEST_PRESETS}


@login_required
def charts_view(request):
    """
    Страница просмотра графиков.
    Данные сериализуются для JS, который управляет отображением, пагинацией
    и подгрузкой данных (через Lightweight Charts).
    Принимает GET-параметр ?tickers=AAPL,NVDA для предзаполнения тикеров из истории.
    """
    import json

    profile_rows = list(request.user.tickers.values_list('symbol', 'market'))
    profile_tickers = [sym for sym, _ in profile_rows]
    profile_ticker_markets = {sym: mkt for sym, mkt in profile_rows}

    analyses = AnalysisRun.objects.filter(
        user=request.user, tickers_matched__gt=0
    ).order_by('-created_at')[:15]

    preload_tickers_param = request.GET.get('tickers', '')
    preload_tickers = [t.strip().upper() for t in preload_tickers_param.split(',') if t.strip()]

    return render(request, 'analysis/charts.html', {
        'profile_tickers': profile_tickers,
        'profile_ticker_markets_json': json.dumps(profile_ticker_markets),
        'analyses': analyses,
        'preload_tickers': preload_tickers,
    })

@login_required
def run_analysis(request):
    """
    Страница запуска анализа и просмотра истории.

    GET — рендерит страницу с двумя вкладками:
        · «Запустить» — выбор стратегии и кнопка запуска.
        · «История» — список прошлых запусков с возможностью очистки.

    Args:
        request (HttpRequest): HTTP-запрос.

    Returns:
        HttpResponse: HTML-страница.
    """
    strategies = Strategy.objects.filter(user=request.user, is_active=True)
    history = AnalysisRun.objects.filter(user=request.user).order_by('-created_at')[:50]
    return render(request, 'analysis/run.html', {
        'strategies': strategies,
        'history': history,
    })


@login_required
@require_POST
def api_run_analysis(request):
    """
    AJAX-endpoint запуска анализа.

    Читает strategy_id из тела запроса, формирует конфиг стратегии,
    получает тикеры пользователя и отправляет запрос в FastAPI.
    Результат сохраняется в AnalysisRun и возвращается клиенту.

    Args:
        request (HttpRequest): POST-запрос с JSON-телом {'strategy_id': int}.

    Returns:
        JsonResponse: результаты анализа или сообщение об ошибке.
    """
    import json
    try:
        body = json.loads(request.body)
    except (ValueError, json.JSONDecodeError):
        return JsonResponse({'success': False, 'error': 'Некорректный запрос'}, status=400)

    strategy_id = body.get('strategy_id')
    if not strategy_id:
        return JsonResponse({'success': False, 'error': 'Не указана стратегия'}, status=400)

    strategy = get_object_or_404(Strategy, pk=strategy_id, user=request.user)

    # Получаем тикеры пользователя вместе с биржами
    user_tickers = list(
        Ticker.objects.filter(user=request.user).values_list('symbol', 'market')
    )
    if not user_tickers:
        return JsonResponse({'success': False, 'error': 'У вас нет тикеров для анализа'}, status=400)

    seen_syms = set()
    dup_syms = set()
    for sym, _ in user_tickers:
        if sym in seen_syms:
            dup_syms.add(sym)
        seen_syms.add(sym)

    tickers = []
    ticker_markets = {}
    for sym, mkt in user_tickers:
        if sym in dup_syms:
            tickers.append(f'{mkt}:{sym}')
        else:
            tickers.append(sym)
            ticker_markets[sym] = mkt

    # Формируем конфиг стратегии
    strategy_config = strategy.to_fastapi_config()

    # Отправляем запрос в FastAPI
    fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
    internal_key = getattr(settings, 'INTERNAL_API_KEY', '')

    try:
        response = httpx.post(
            f'{fastapi_url}/analyze/',
            json={
                'tickers': tickers,
                'strategy_config': strategy_config,
                'ticker_markets': ticker_markets,
            },
            headers={'X-Internal-Key': internal_key},
            timeout=10.0,
        )
        response.raise_for_status()
        data = response.json()
        logger.info("Анализ поставлен в очередь: user=%s, strategy=%s, tickers=%d, task_id=%s",
                    request.user.username, strategy.name, len(tickers), data.get('task_id'))
    except Exception as e:
        logger.error("Ошибка подключения к FastAPI: user=%s, error=%s", request.user.username, e)
        return JsonResponse({'success': False, 'error': f'Ошибка подключения к бэкенду анализа: {str(e)}'}, status=502)

    return JsonResponse({'success': True, 'task_id': data.get('task_id'), 'strategy_id': strategy_id})


@login_required
@require_POST
def api_status_analysis(request):
    import json
    try:
        body = json.loads(request.body)
    except Exception:
        return JsonResponse({'success': False, 'error': 'Invalid payload'}, status=400)
        
    task_id = body.get('task_id')
    strategy_id = body.get('strategy_id')
    if not task_id or not strategy_id:
        return JsonResponse({'success': False, 'error': 'Missing parameters'}, status=400)

    fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
    internal_key = getattr(settings, 'INTERNAL_API_KEY', '')

    try:
        resp = httpx.get(
            f'{fastapi_url}/analyze/status/{task_id}',
            headers={'X-Internal-Key': internal_key},
            timeout=5.0
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        return JsonResponse({'success': False, 'error': f'Ошибка поллинга статуса: {str(e)}'}, status=502)

    if data.get('status') == 'pending':
        return JsonResponse({'success': True, 'status': 'pending'})

    if data.get('status') == 'failed':
        return JsonResponse({'success': False, 'error': data.get('error', 'Task failed')})

    # Успех
    result = data.get('result', {})
    matched = result.get('matched', [])
    details = result.get('details', [])

    strategy = get_object_or_404(Strategy, pk=strategy_id, user=request.user)
    tickers_count = len(details)

    # Сохраняем историю
    run = AnalysisRun.objects.create(
        user=request.user,
        strategy=strategy,
        strategy_name=strategy.name,
        tickers_analyzed=tickers_count,
        tickers_matched=len(matched),
        matched_tickers=matched,
        details=details,
    )
    logger.info("Результат анализа сохранён: user=%s run_id=%d, прошло %d/%d",
                request.user.username, run.id, len(matched), tickers_count)

    return JsonResponse({
        'success': True,
        'status': 'completed',
        'run_id': run.id,
        'strategy_name': strategy.name,
        'tickers_analyzed': tickers_count,
        'tickers_matched': len(matched),
        'matched': matched,
        'details': details,
    })


@login_required
@require_POST
def clear_history(request):
    """
    Очищает всю историю анализов пользователя.

    Args:
        request (HttpRequest): POST-запрос.

    Returns:
        JsonResponse: {'success': True, 'deleted': N}.
    """
    deleted, _ = AnalysisRun.objects.filter(user=request.user).delete()
    return JsonResponse({'success': True, 'deleted': deleted})


@login_required
@require_POST
def delete_run(request, pk):
    """
    Удаляет одну запись истории анализа.

    Args:
        request (HttpRequest): POST-запрос.
        pk (int): ID записи.

    Returns:
        JsonResponse: {'success': True}.
    """
    run = get_object_or_404(AnalysisRun, pk=pk, user=request.user)
    run.delete()
    return JsonResponse({'success': True})


@login_required
@require_POST
def api_analyze_single(request):
    """
    AJAX-endpoint анализа одного тикера через выбранную стратегию.
    Используется на странице детальной информации об акции.

    Args:
        request (HttpRequest): POST-запрос с JSON {'ticker': str, 'strategy_id': int}.

    Returns:
        JsonResponse: результаты анализа одного тикера.
    """
    import json
    try:
        body = json.loads(request.body)
    except Exception:
        return JsonResponse({'success': False, 'error': 'Некорректный запрос'}, status=400)

    ticker = body.get('ticker', '').strip().upper()
    market = (body.get('market') or 'US').strip().upper()
    if market not in ('MOEX', 'US'):
        market = 'US'
    strategy_id = body.get('strategy_id')

    if not ticker or not strategy_id:
        return JsonResponse({'success': False, 'error': 'Не указан тикер или стратегия'}, status=400)

    strategy = get_object_or_404(Strategy, pk=strategy_id, user=request.user)
    strategy_config = strategy.to_fastapi_config()

    fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
    internal_key = getattr(settings, 'INTERNAL_API_KEY', '')

    try:
        resp = httpx.post(
            f'{fastapi_url}/analyze-one/',
            json={'ticker': ticker, 'market': market, 'strategy_config': strategy_config},
            headers={'X-Internal-Key': internal_key},
            timeout=30.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        return JsonResponse({'success': False, 'error': f'Ошибка анализа: {str(e)}'}, status=502)

    return JsonResponse({
        'success': True,
        'strategy_name': strategy.name,
        'matched': data.get('matched', []),
        'details': data.get('details', []),
    })


@login_required
def backtest_view(request):
    """Страница честного бэктестера стратегий (Analytics Cockpit)."""
    strategies = Strategy.objects.filter(user=request.user, is_active=True)
    user_tickers = list(Ticker.objects.filter(user=request.user).values_list('symbol', 'market'))
    moex_first = [pair for pair in user_tickers if pair[1] == 'MOEX']
    default_pair = moex_first[0] if moex_first else (user_tickers[0] if user_tickers else ('SBER', 'MOEX'))
    default_ticker = request.GET.get('ticker', '').strip().upper() or default_pair[0]
    default_market = request.GET.get('market', '').strip().upper()
    if default_market not in ('MOEX', 'US'):
        default_market = default_pair[1]

    default_strategy = request.GET.get('strategy', '').strip()

    return render(request, 'analysis/backtest.html', {
        'strategies': strategies,
        'presets': BACKTEST_PRESETS,
        'user_tickers': user_tickers,
        'default_ticker': default_ticker,
        'default_market': default_market,
        'default_strategy': default_strategy,
    })


@login_required
@require_POST
def api_run_backtest(request):
    """AJAX-endpoint запуска честного исторического бэктеста через FastAPI."""
    import json

    try:
        body = json.loads(request.body)
    except Exception:
        return JsonResponse({'success': False, 'error': 'Некорректный JSON'}, status=400)

    ticker = (body.get('ticker') or '').strip().upper()
    market = (body.get('market') or 'MOEX').strip().upper()
    if market not in ('MOEX', 'US'):
        market = 'MOEX'
    period = body.get('period') or '3y'
    if period not in ('1y', '2y', '3y', '5y'):
        period = '3y'
    tf = (body.get('tf') or '1d').strip().lower()
    if tf not in ('1h', '4h', '1d', '1w'):
        tf = '1d'
    if tf == '1h' and period != '1y':
        period = '1y'
    elif tf == '4h' and period in ('3y', '5y'):
        period = '2y'

    if not ticker:
        return JsonResponse({'success': False, 'error': 'Укажите тикер'}, status=400)

    strategy_ref = str(body.get('strategy_id') or '')
    if strategy_ref in BACKTEST_PRESETS_MAP:
        preset = BACKTEST_PRESETS_MAP[strategy_ref]
        strategy_name = preset['name']
        strategy_config = preset['config']
    elif strategy_ref.isdigit():
        strategy = get_object_or_404(Strategy, pk=int(strategy_ref), user=request.user)
        strategy_name = strategy.name
        strategy_config = strategy.to_fastapi_config()
    else:
        return JsonResponse({'success': False, 'error': 'Выберите стратегию или пресет'}, status=400)

    try:
        take_profit_pct = float(body.get('take_profit_pct', 10.0))
        stop_loss_pct = float(body.get('stop_loss_pct', 5.0))
        trailing_stop_pct = float(body.get('trailing_stop_pct', 0.0))
        max_hold_bars = int(body.get('max_hold_bars', 20))
        commission_pct = float(body.get('commission_pct', 0.05))
        slippage_pct = float(body.get('slippage_pct', 0.05))
        initial_capital = float(body.get('initial_capital', 100000.0))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Некорректные числовые параметры'}, status=400)

    fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
    internal_key = getattr(settings, 'INTERNAL_API_KEY', '')

    try:
        resp = httpx.post(
            f'{fastapi_url}/backtest/',
            json={
                'ticker': ticker,
                'market': market,
                'period': period,
                'tf': tf,
                'strategy_config': strategy_config,
                'take_profit_pct': take_profit_pct,
                'stop_loss_pct': stop_loss_pct,
                'trailing_stop_pct': trailing_stop_pct,
                'max_hold_bars': max_hold_bars,
                'commission_pct': commission_pct,
                'slippage_pct': slippage_pct,
                'initial_capital': initial_capital,
            },
            headers={'X-Internal-Key': internal_key},
            timeout=30.0,
        )
        if resp.status_code >= 400:
            detail = 'Ошибка бэктеста'
            try:
                detail = resp.json().get('detail', detail)
            except Exception:
                pass
            return JsonResponse({'success': False, 'error': detail}, status=resp.status_code if resp.status_code < 500 else 502)
        data = resp.json()
    except Exception as e:
        logger.error("Ошибка бэктеста user=%s ticker=%s: %s", request.user.username, ticker, e)
        return JsonResponse({'success': False, 'error': f'Сервис анализа недоступен: {e}'}, status=502)

    data['success'] = True
    data['strategy_name'] = strategy_name
    return JsonResponse(data)


@login_required
@require_POST
def api_run_batch_backtest(request):
    """AJAX-endpoint пакетного бэктеста прошедших тикеров (равные доли капитала)."""
    import json

    try:
        body = json.loads(request.body)
    except Exception:
        return JsonResponse({'success': False, 'error': 'Некорректный JSON'}, status=400)

    raw_tickers = body.get('tickers') or []
    tickers = []
    seen = set()
    for t in raw_tickers:
        sym = str(t or '').strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            tickers.append(sym)
        if len(tickers) >= 30:
            break

    if not tickers:
        return JsonResponse({'success': False, 'error': 'Нет тикеров для проверки'}, status=400)

    period = body.get('period') or '3y'
    if period not in ('1y', '2y', '3y', '5y'):
        period = '3y'
    tf = (body.get('tf') or '1d').strip().lower()
    if tf not in ('1h', '4h', '1d', '1w'):
        tf = '1d'
    if tf == '1h' and period != '1y':
        period = '1y'
    elif tf == '4h' and period in ('3y', '5y'):
        period = '2y'

    # Определяем стратегию по ID, пресету или имени (для карточек «Истории»)
    strategy_ref = str(body.get('strategy_id') or '').strip()
    strategy_name_ref = str(body.get('strategy_name') or '').strip()
    strategy_id_out = ''

    if strategy_ref in BACKTEST_PRESETS_MAP:
        preset = BACKTEST_PRESETS_MAP[strategy_ref]
        strategy_name = preset['name']
        strategy_config = preset['config']
        strategy_id_out = strategy_ref
    elif strategy_ref.isdigit():
        strategy = get_object_or_404(Strategy, pk=int(strategy_ref), user=request.user)
        strategy_name = strategy.name
        strategy_config = strategy.to_fastapi_config()
        strategy_id_out = str(strategy.id)
    elif strategy_name_ref:
        strategy = Strategy.objects.filter(user=request.user, name=strategy_name_ref).first()
        if not strategy:
            return JsonResponse(
                {'success': False, 'error': f'Стратегия «{strategy_name_ref}» не найдена (возможно, она была удалена)'},
                status=404,
            )
        strategy_name = strategy.name
        strategy_config = strategy.to_fastapi_config()
        strategy_id_out = str(strategy.id)
    else:
        return JsonResponse({'success': False, 'error': 'Не указана стратегия'}, status=400)

    try:
        take_profit_pct = float(body.get('take_profit_pct', 10.0))
        stop_loss_pct = float(body.get('stop_loss_pct', 5.0))
        trailing_stop_pct = float(body.get('trailing_stop_pct', 0.0))
        max_hold_bars = int(body.get('max_hold_bars', 20))
        commission_pct = float(body.get('commission_pct', 0.05))
        slippage_pct = float(body.get('slippage_pct', 0.05))
        initial_capital = float(body.get('initial_capital', 100000.0))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Некорректные числовые параметры'}, status=400)

    # Карта рынков из сохранённых тикеров пользователя (с fallback на MOEX_TOP_20 / US)
    from apps.tickers.views import MOEX_TOP_20
    user_map = dict(
        Ticker.objects.filter(user=request.user, symbol__in=tickers).values_list('symbol', 'market')
    )
    ticker_markets = {
        sym: user_map.get(sym) or ('MOEX' if sym in MOEX_TOP_20 else 'US')
        for sym in tickers
    }

    fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
    internal_key = getattr(settings, 'INTERNAL_API_KEY', '')

    try:
        resp = httpx.post(
            f'{fastapi_url}/backtest-batch/',
            json={
                'tickers': tickers,
                'ticker_markets': ticker_markets,
                'period': period,
                'tf': tf,
                'strategy_config': strategy_config,
                'take_profit_pct': take_profit_pct,
                'stop_loss_pct': stop_loss_pct,
                'trailing_stop_pct': trailing_stop_pct,
                'max_hold_bars': max_hold_bars,
                'commission_pct': commission_pct,
                'slippage_pct': slippage_pct,
                'initial_capital': initial_capital,
            },
            headers={'X-Internal-Key': internal_key},
            timeout=60.0,
        )
        if resp.status_code >= 400:
            detail = 'Ошибка пакетного бэктеста'
            try:
                detail = resp.json().get('detail', detail)
            except Exception:
                pass
            return JsonResponse({'success': False, 'error': detail}, status=resp.status_code if resp.status_code < 500 else 502)
        data = resp.json()
    except Exception as e:
        logger.error("Ошибка пакетного бэктеста user=%s: %s", request.user.username, e)
        return JsonResponse({'success': False, 'error': f'Сервис анализа недоступен: {e}'}, status=502)

    data['success'] = True
    data['strategy_name'] = strategy_name
    data['strategy_id'] = strategy_id_out
    return JsonResponse(data)


@login_required
@require_POST
def api_tg_interest(request):
    """Сохраняет заявку пользователя на Telegram-алерты (Fake Door тест спроса)."""
    import json

    try:
        body = json.loads(request.body)
    except Exception:
        return JsonResponse({'success': False, 'error': 'Некорректный JSON'}, status=400)

    handle = (body.get('telegram_handle') or '').strip()
    if not handle or len(handle) < 3:
        return JsonResponse({'success': False, 'error': 'Укажите ваш Telegram (@username)'}, status=400)
    if not handle.startswith('@'):
        handle = f'@{handle}'

    obj = TelegramAlertRequest.objects.create(
        user=request.user,
        telegram_handle=handle[:64],
        strategy_name=(body.get('strategy_name') or '')[:120],
        ticker=(body.get('ticker') or '').strip().upper()[:15],
        market=(body.get('market') or '').strip().upper()[:10],
    )
    logger.info("Fake Door TG alert interest saved: id=%d user=%s handle=%s", obj.id, request.user.username, handle)
    return JsonResponse({
        'success': True,
        'message': f'Заявка для {handle} сохранена — сообщим, когда запустим Telegram-бота!',
    })


@login_required
def ops_dashboard_view(request):
    """Панель мониторинга нагрузки API, пользователей и запусков (только superuser)."""
    from datetime import timedelta
    from django.contrib.auth.models import User
    from django.http import HttpResponseForbidden
    from django.utils import timezone

    if not request.user.is_superuser:
        return HttpResponseForbidden('Доступ разрешён только администратору.')

    now = timezone.now()
    total_users = User.objects.count()
    active_24h = User.objects.filter(last_login__gte=now - timedelta(hours=24)).count()
    active_7d = User.objects.filter(last_login__gte=now - timedelta(days=7)).count()
    new_7d = User.objects.filter(date_joined__gte=now - timedelta(days=7)).count()

    tg_count = TelegramAlertRequest.objects.count()
    recent_tg = TelegramAlertRequest.objects.select_related('user').all()[:15]

    total_screeners = AnalysisRun.objects.count()
    screeners_24h = AnalysisRun.objects.filter(created_at__gte=now - timedelta(hours=24)).count()
    recent_screeners = AnalysisRun.objects.select_related('user').all()[:15]

    fastapi_url = getattr(settings, 'FASTAPI_URL', 'http://fastapi:8001')
    internal_key = getattr(settings, 'INTERNAL_API_KEY', '')
    ops_error = None
    ops_stats = {
        'today_date': now.strftime('%Y-%m-%d'),
        'today': {
            'moex_calls': 0, 'moex_cache_hits': 0,
            'yahoo_calls': 0, 'yahoo_cache_hits': 0, 'yahoo_errors': 0,
            'backtest_runs': 0, 'batch_runs': 0, 'screener_runs': 0,
        },
        'week': {
            'moex_calls': 0, 'moex_cache_hits': 0,
            'yahoo_calls': 0, 'yahoo_cache_hits': 0, 'yahoo_errors': 0,
            'backtest_runs': 0, 'batch_runs': 0, 'screener_runs': 0,
        },
        'cache_hit_rate_today': {'moex': 0.0, 'yahoo': 0.0},
        'daily': [],
        'events': [],
        'redis_keys': 0,
    }

    try:
        resp = httpx.get(
            f'{fastapi_url}/ops-stats/',
            headers={'X-Internal-Key': internal_key},
            timeout=5.0,
        )
        if resp.status_code == 200:
            ops_stats = resp.json()
        else:
            ops_error = f'Сервис аналитики вернул HTTP {resp.status_code}'
    except Exception as exc:
        ops_error = f'Не удалось получить статистику API: {exc}'

    return render(request, 'analysis/ops.html', {
        'total_users': total_users,
        'active_24h': active_24h,
        'active_7d': active_7d,
        'new_7d': new_7d,
        'tg_count': tg_count,
        'recent_tg': recent_tg,
        'total_screeners': total_screeners,
        'screeners_24h': screeners_24h,
        'recent_screeners': recent_screeners,
        'ops': ops_stats,
        'ops_error': ops_error,
    })