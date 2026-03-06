from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from .models import Strategy
from .forms import StrategyForm, StrategyConditionFormSet

@login_required
def strategy_list(request):
    strategies = Strategy.objects.filter(user=request.user)
    return render(request, 'strategies/list.html', {'strategies': strategies})

@login_required
def strategy_create(request):
    if request.method == 'POST':
        form = StrategyForm(request.POST)
        if form.is_valid():
            strategy = form.save(commit=False)
            strategy.user = request.user
            formset = StrategyConditionFormSet(request.POST, instance=strategy)
            
            if formset.is_valid():
                strategy.save()
                formset.save()
                return redirect('strategy_list')
    else:
        form = StrategyForm()
        formset = StrategyConditionFormSet()
        
    return render(request, 'strategies/form.html', {
        'form': form,
        'formset': formset,
        'title': 'Создать стратегию'
    })

@login_required
def strategy_delete(request, pk):
    strategy = get_object_or_404(Strategy, pk=pk, user=request.user)
    if request.method == 'POST':
        strategy.delete()
    return redirect('strategy_list')
