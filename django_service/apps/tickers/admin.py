from django.contrib import admin
from .models import Ticker

@admin.register(Ticker)
class TickerAdmin(admin.ModelAdmin):
    list_display = ('symbol', 'user', 'added_at')
    search_fields = ('symbol', 'user__username')
    list_filter = ('added_at',)
