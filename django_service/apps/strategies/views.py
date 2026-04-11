from django.shortcuts import get_object_or_404, redirect, render
from django.contrib.auth.decorators import login_required
from .models import Strategy
from .forms import StrategyForm, StrategyConditionFormSet


@login_required
def strategy_edit(request, pk):
    strategy = get_object_or_404(Strategy, pk=pk, user=request.user)
    if request.method == 'POST':
        form = StrategyForm(request.POST, instance=strategy)
        formset = StrategyConditionFormSet(request.POST, instance=strategy)
        if form.is_valid() and formset.is_valid():
            form.save()
            formset.save()
            return redirect('strategy_list')
    else:
        form = StrategyForm(instance=strategy)
        formset = StrategyConditionFormSet(instance=strategy)
    return render(request, 'strategies/form.html', {
        'form': form,
        'formset': formset,
        'title': 'Редактирование стратегии'
    })


from django.shortcuts import render

# Create your views here.
