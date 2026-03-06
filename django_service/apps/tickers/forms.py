from django import forms
from .models import Ticker

class TickerForm(forms.ModelForm):
    class Meta:
        model = Ticker
        fields = ['symbol']
        
    def clean_symbol(self):
        return self.cleaned_data['symbol'].upper()
