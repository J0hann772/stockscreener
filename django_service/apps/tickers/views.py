from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from .models import Ticker
from .forms import TickerForm

@login_required
def ticker_list(request):
    tickers = Ticker.objects.filter(user=request.user)
    
    if request.method == 'POST':
        form = TickerForm(request.POST)
        if form.is_valid():
            ticker = form.save(commit=False)
            ticker.user = request.user
            ticker.save()
            return redirect('ticker_list')
    else:
        form = TickerForm()
        
    return render(request, 'tickers/list.html', {'tickers': tickers, 'form': form})

@login_required
def delete_ticker(request, pk):
    ticker = get_object_or_404(Ticker, pk=pk, user=request.user)
    if request.method == 'POST':
        ticker.delete()
    return redirect('ticker_list')
