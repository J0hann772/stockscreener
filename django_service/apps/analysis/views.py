from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from apps.strategies.models import Strategy

@login_required
def run_analysis(request):
    strategies = Strategy.objects.filter(user=request.user)
    selected_strategy = request.GET.get('strategy')
    return render(request, 'analysis/run.html', {
        'strategies': strategies,
        'selected_strategy': selected_strategy
    })