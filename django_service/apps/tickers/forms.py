"""
Форма для добавления тикера.
"""
from django import forms
from .models import Ticker


class TickerForm(forms.ModelForm):
    """
    Форма для добавления нового тикера.

    Поддерживает выбор биржи (MOEX / US). Если market не передан,
    по умолчанию используется 'US' (обратная совместимость с тестами/API).
    """

    market = forms.ChoiceField(
        choices=Ticker.MARKET_CHOICES,
        required=False,
        initial='MOEX',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = Ticker
        fields = ['symbol', 'market']

    def clean_symbol(self):
        """Приводит символ тикера к верхнему регистру."""
        return self.cleaned_data['symbol'].upper()

    def clean_market(self):
        """Возвращает нормализованный код биржи (по умолчанию 'US')."""
        return (self.cleaned_data.get('market') or 'US').upper()
