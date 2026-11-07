# MarketView (stockscreener)

Командный учебный проект: веб-приложение для скрининга акций по техническим индикаторам.
Пользователь добавляет тикеры, собирает стратегию из условий (RSI, EMA, SMA, MACD, Stochastic и других) и запускает проверку. Результат показывается списком и свечными графиками.

**Стек:** Django, FastAPI, Celery, PostgreSQL, Redis, Docker Compose, Lightweight Charts, данные с Yahoo Finance (yfinance).

## Архитектура

- **Django** — пользователи, тикеры, стратегии, история анализов, веб-интерфейс.
- **FastAPI** — расчёт индикаторов, анализ по стратегии, данные для графиков.
- **Celery + Redis** — анализ выполняется в фоне, интерфейс не блокируется.
- **PostgreSQL** — основная база.

Django и FastAPI общаются по HTTP. Пользовательский вход защищён JWT (RSA-ключи), вызовы между сервисами — внутренним ключом.

## Возможности

- поиск акции по тикеру, страница с графиком и индикаторами;
- свой список тикеров (одиночное и массовое добавление, проверка через Yahoo Finance);
- конструктор стратегий с условиями AND/OR;
- запуск анализа по стратегии, история запусков;
- свечные графики для тикеров из списка или из результата анализа.

## Скриншоты

Список тикеров пользователя:

![Мои тикеры](docs/screenshots/tickers.png)

Страница акции: свечной график, индикаторы под графиком, прогон через стратегию, фундаментальные показатели:

![Страница акции](docs/screenshots/stock-page.png)

Результат анализа по стратегии: какие тикеры прошли и по каким условиям:

![Анализ](docs/screenshots/analysis.png)

Графики тикеров, прошедших стратегию:

![Графики](docs/screenshots/charts.png)

## Структура

```
django_service/    веб-приложение (apps: analysis, strategies, tickers, users)
fastapi_service/   сервис аналитики (indicators, schemas, auth, data)
docs/              документация Sphinx
generate_keys.py   генерация RSA-ключей
patterns.txt       описание использованных паттернов проектирования
```

## Запуск

1. Создать файл `.env` в корне:

   ```env
   SECRET_KEY=change-me
   DEBUG=True

   DB_NAME=my_db
   DB_USER=db_user
   DB_PASSWORD=change-me
   DB_HOST=postgres
   DB_PORT=5432

   REDIS_URL=redis://redis:6379/0
   INTERNAL_API_KEY=change-me
   FASTAPI_URL=http://fastapi:8001
   ```

2. Запустить:

   ```
   docker compose up --build
   ```

   Для запуска без hot reload: `docker compose -f docker-compose.yml up --build`.

3. При первом запуске применить миграции и создать администратора:

   ```
   docker compose exec django python manage.py migrate
   docker compose exec django python manage.py createsuperuser
   ```

RSA-ключи генерируются автоматически при первом старте.

| Адрес | Что там |
|-------|---------|
| http://localhost:8000 | сайт |
| http://localhost:8000/admin/ | админка |
| http://localhost:8001/docs | Swagger FastAPI |

PostgreSQL доступен с хоста на порту `5434`.

## FastAPI

| Метод | URL | Доступ | Описание |
|-------|-----|--------|----------|
| POST | `/analyze/` | внутренний ключ | поставить анализ в очередь |
| GET | `/analyze/status/{task_id}` | внутренний ключ | статус задачи |
| POST | `/analyze-one/` | внутренний ключ | анализ одного тикера |
| GET | `/chart-data/{ticker}` | открыт | свечи OHLCV |
| GET | `/stock-info/{ticker}` | открыт | информация об акции |

## Паттерны проектирования

Подробнее в [patterns.txt](patterns.txt).

- Factory Method — `IndicatorFactory.create()` создаёт индикатор по имени.
- Template Method — `BaseIndicator` задаёт общий интерфейс индикаторов.
- Strategy — торговая стратегия как набор взаимозаменяемых условий.

## Тесты

```
# Django
docker compose exec django python manage.py test apps

# FastAPI
docker compose exec fastapi python -m unittest discover -s tests -p "test_*.py" -v
```

Покрытие: `coverage run manage.py test apps` и `coverage report` (аналогично для FastAPI с `coverage run -m unittest discover -s tests`).

## Документация

Генерируется Sphinx из docstring-ов:

```
pip install sphinx
cd docs
sphinx-build -b html . _build/html
```

## Команда

Список участников и правила работы с ветками — в [CONTRIBUTING.md](CONTRIBUTING.md).
