from django.contrib import admin

from .models import AnalysisRun, TelegramAlertRequest


@admin.register(TelegramAlertRequest)
class TelegramAlertRequestAdmin(admin.ModelAdmin):
    list_display = ('telegram_handle', 'user', 'ticker', 'market', 'strategy_name', 'created_at')
    list_filter = ('market', 'created_at')
    search_fields = ('telegram_handle', 'user__username', 'ticker', 'strategy_name')
    readonly_fields = ('created_at',)


@admin.register(AnalysisRun)
class AnalysisRunAdmin(admin.ModelAdmin):
    list_display = ('user', 'strategy_name', 'tickers_analyzed', 'tickers_matched', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('user__username', 'strategy_name')
    readonly_fields = ('created_at',)
