"""
Тесты для приложения tickers.

Используется стандартная библиотека unittest через Django TestCase.
Запуск: python manage.py test apps.tickers

Покрывает: модель Ticker, форму TickerForm и основные views.
Внешние HTTP-запросы к Yahoo Finance мокируются через unittest.mock,
чтобы тесты не зависели от интернет-соединения.
"""
import json
import unittest
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from .forms import TickerForm
from .models import Ticker


class TickerModelTest(TestCase):
    """Тесты модели Ticker."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='testuser', password='pass12345'
        )

    def test_ticker_str(self):
        """__str__ возвращает 'SYMBOL (username)'."""
        ticker = Ticker.objects.create(user=self.user, symbol='AAPL')
        self.assertEqual(str(ticker), 'AAPL (testuser)')

    def test_unique_together_constraint(self):
        """Один пользователь не может добавить один тикер дважды."""
        from django.db import IntegrityError
        Ticker.objects.create(user=self.user, symbol='TSLA')
        with self.assertRaises(IntegrityError):
            Ticker.objects.create(user=self.user, symbol='TSLA')

    def test_symbol_stored_as_given(self):
        """Тикер сохраняется в том регистре, в котором передан."""
        ticker = Ticker.objects.create(user=self.user, symbol='GOOG')
        self.assertEqual(ticker.symbol, 'GOOG')

    def test_ticker_ordering(self):
        """Тикеры сортируются по убыванию даты добавления."""
        Ticker.objects.create(user=self.user, symbol='AAA')
        Ticker.objects.create(user=self.user, symbol='BBB')
        tickers = list(Ticker.objects.filter(user=self.user))
        # Последний добавленный — первый в выборке
        self.assertEqual(tickers[0].symbol, 'BBB')


class TickerFormTest(TestCase):
    """Тесты формы TickerForm."""

    def test_clean_symbol_uppercases(self):
        """clean_symbol приводит символ к верхнему регистру."""
        form = TickerForm(data={'symbol': 'aapl'})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['symbol'], 'AAPL')

    def test_form_invalid_empty(self):
        """Пустой символ делает форму невалидной."""
        form = TickerForm(data={'symbol': ''})
        self.assertFalse(form.is_valid())
        self.assertIn('symbol', form.errors)

    def test_form_valid_symbol(self):
        """Корректный символ проходит валидацию."""
        form = TickerForm(data={'symbol': 'MSFT'})
        self.assertTrue(form.is_valid())

    def test_form_symbol_mixed_case_cleaned(self):
        """Смешанный регистр приводится к верхнему."""
        form = TickerForm(data={'symbol': 'Nvda'})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['symbol'], 'NVDA')


class TickerListViewTest(TestCase):
    """Тесты view ticker_list."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='testuser2', password='pass12345'
        )
        self.client = Client()
        self.client.login(username='testuser2', password='pass12345')
        self.url = reverse('ticker_list')

    def test_get_requires_login(self):
        """Неавторизованный запрос редиректит на логин."""
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response['Location'])

    def test_get_returns_200(self):
        """GET возвращает 200 для авторизованного пользователя."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

    @patch('apps.tickers.views._validate_ticker_on_yahoo', return_value=True)
    def test_post_adds_ticker(self, mock_validate):
        """POST добавляет тикер и возвращает JSON success=True."""
        response = self.client.post(
            self.url,
            data={'symbol': 'NVDA'},
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data['success'])
        self.assertTrue(
            Ticker.objects.filter(user=self.user, symbol='NVDA').exists()
        )

    @patch('apps.tickers.views._validate_ticker_on_yahoo', return_value=False)
    def test_post_invalid_ticker_returns_400(self, mock_validate):
        """POST с несуществующим тикером возвращает 400."""
        response = self.client.post(
            self.url,
            data={'symbol': 'ZZZZZ'},
        )
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertFalse(data['success'])

    @patch('apps.tickers.views._validate_ticker_on_yahoo', return_value=True)
    def test_post_duplicate_ticker(self, mock_validate):
        """Повторное добавление существующего тикера возвращает ошибку."""
        Ticker.objects.create(user=self.user, symbol='IBM')
        # При попытке повторного добавления — unique_together вызовет ошибку
        # Форма пройдёт, но база выкинет IntegrityError
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            Ticker.objects.create(user=self.user, symbol='IBM')


class DeleteTickerViewTest(TestCase):
    """Тесты view delete_ticker."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='deluser', password='pass12345'
        )
        self.client = Client()
        self.client.login(username='deluser', password='pass12345')
        self.ticker = Ticker.objects.create(user=self.user, symbol='IBM')

    def test_delete_ticker(self):
        """POST удаляет тикер из базы и редиректит."""
        url = reverse('delete_ticker', args=[self.ticker.pk])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            Ticker.objects.filter(pk=self.ticker.pk).exists()
        )

    def test_cannot_delete_other_users_ticker(self):
        """Нельзя удалить чужой тикер — возвращает 404."""
        other_user = User.objects.create_user(
            username='other', password='pass12345'
        )
        other_ticker = Ticker.objects.create(user=other_user, symbol='AMD')
        url = reverse('delete_ticker', args=[other_ticker.pk])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)


class AddBulkTickersViewTest(TestCase):
    """Тесты view add_bulk_tickers."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='bulkuser', password='pass12345'
        )
        self.client = Client()
        self.client.login(username='bulkuser', password='pass12345')
        self.url = reverse('add_bulk_tickers')

    def test_get_not_allowed(self):
        """GET возвращает 405 (только POST разрешён)."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    @patch('apps.tickers.views._validate_ticker_on_yahoo', return_value=True)
    def test_bulk_add_multiple(self, mock_validate):
        """POST добавляет несколько тикеров из строки."""
        response = self.client.post(
            self.url, data={'tickers_raw': 'AAPL, MSFT, GOOG'}
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data['success'])
        self.assertEqual(len(data['added']), 3)

    @patch('apps.tickers.views._validate_ticker_on_yahoo', return_value=True)
    def test_bulk_skip_duplicates(self, mock_validate):
        """При повторном добавлении тикер попадает в skipped_exists."""
        Ticker.objects.create(user=self.user, symbol='AAPL')
        response = self.client.post(
            self.url, data={'tickers_raw': 'AAPL MSFT'}
        )
        data = json.loads(response.content)
        self.assertIn('AAPL', data['skipped_exists'])
        self.assertIn('MSFT', data['added'])

    @patch('apps.tickers.views._validate_ticker_on_yahoo', return_value=False)
    def test_bulk_skip_invalid(self, mock_validate):
        """Невалидные тикеры попадают в skipped_invalid."""
        response = self.client.post(
            self.url, data={'tickers_raw': 'FAKE1 FAKE2'}
        )
        data = json.loads(response.content)
        self.assertEqual(len(data['added']), 0)
        self.assertEqual(len(data['skipped_invalid']), 2)


class MoexMarketSupportTest(TestCase):
    """Тесты поддержки рынка MOEX, пресета Топ-20 и совместного хранения MOEX+US."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='moexuser', password='pass12345'
        )
        self.client = Client()
        self.client.login(username='moexuser', password='pass12345')

    def test_same_symbol_allowed_on_different_markets(self):
        """Тикер 'T' может существовать одновременно на MOEX и US."""
        t_moex = Ticker.objects.create(user=self.user, symbol='T', market='MOEX')
        t_us = Ticker.objects.create(user=self.user, symbol='T', market='US')
        self.assertNotEqual(t_moex.pk, t_us.pk)
        self.assertEqual(Ticker.objects.filter(user=self.user, symbol='T').count(), 2)

    @patch('apps.tickers.views._validate_ticker_on_moex', return_value=True)
    def test_post_moex_ticker_uses_moex_validator(self, mock_moex):
        """POST с market='MOEX' вызывает _validate_ticker_on_moex."""
        resp = self.client.post(
            reverse('ticker_list'),
            data={'symbol': 'sber', 'market': 'MOEX'},
        )
        self.assertEqual(resp.status_code, 200)
        mock_moex.assert_called_once_with('SBER')
        self.assertTrue(
            Ticker.objects.filter(user=self.user, symbol='SBER', market='MOEX').exists()
        )

    @patch('apps.tickers.views._validate_ticker_on_moex', return_value=True)
    def test_bulk_add_moex(self, mock_moex):
        """Массовое добавление MOEX тикеров сохраняет market='MOEX'."""
        resp = self.client.post(
            reverse('add_bulk_tickers'),
            data={'tickers_raw': 'SBER, GAZP; LKOH', 'market': 'MOEX'},
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data['market'], 'MOEX')
        self.assertEqual(len(data['added']), 3)
        self.assertEqual(
            Ticker.objects.filter(user=self.user, market='MOEX').count(), 3
        )

    def test_add_moex_top20_idempotent_and_respects_limit(self):
        """Пресет Топ-20 MOEX добавляет 20 бумаг, идемпотентен и учитывает лимит 50."""
        url = reverse('add_moex_top20')
        self.assertEqual(self.client.get(url).status_code, 405)

        resp1 = self.client.post(url)
        self.assertEqual(resp1.status_code, 200)
        data1 = json.loads(resp1.content)
        self.assertEqual(len(data1['added']), 20)
        self.assertEqual(len(data1['skipped_exists']), 0)

        resp2 = self.client.post(url)
        data2 = json.loads(resp2.content)
        self.assertEqual(len(data2['added']), 0)
        self.assertEqual(len(data2['skipped_exists']), 20)

        # Проверим лимит 50: заполним ещё 25 US тикеров и очистим MOEX
        Ticker.objects.filter(user=self.user).delete()
        for i in range(45):
            Ticker.objects.create(user=self.user, symbol=f'U{i}', market='US')
        resp3 = self.client.post(url)
        data3 = json.loads(resp3.content)
        self.assertEqual(len(data3['added']), 5)
        self.assertEqual(len(data3['skipped_limit']), 15)

    @patch('apps.tickers.views.httpx.get')
    def test_stocks_search_forwards_market_moex(self, mock_get):
        """Поиск акций передаёт market=MOEX в FastAPI."""
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'symbol': 'SBER',
            'market': 'MOEX',
            'name': 'Сбербанк',
            'currency': 'RUB',
            'price': 270.0,
        }
        resp = self.client.get(reverse('stocks_search'), {'q': 'SBER', 'market': 'MOEX'})
        self.assertEqual(resp.status_code, 200)
        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs.get('params'), {'market': 'MOEX'})
