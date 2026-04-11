"""
Формы для создания и редактирования стратегий и их условий.
"""
from django import forms
from .models import Strategy, StrategyCondition


class StrategyForm(forms.ModelForm):
    """
    Форма для создания/редактирования стратегии.

    Поля: название, описание, активность.
    """

    class Meta:
        model = Strategy
        fields = ['name', 'description', 'is_active']
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
        }


class StrategyConditionForm(forms.ModelForm):
    """
    Форма для одного условия стратегии.

    Поля: индикатор, оператор сравнения, значение.
    """

    class Meta:
        model = StrategyCondition
        fields = ['indicator', 'operator', 'value']


# Formset для создания нескольких условий стратегии за раз.
# extra=1 — одна пустая форма по умолчанию, can_delete — можно удалять условия.
StrategyConditionFormSet = forms.inlineformset_factory(
    Strategy, StrategyCondition, form=StrategyConditionForm,
    extra=1, can_delete=True
)
