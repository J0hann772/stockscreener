from django.contrib import admin
from .models import Strategy, StrategyCondition

class StrategyConditionInline(admin.TabularInline):
    model = StrategyCondition
    extra = 1

@admin.register(Strategy)
class StrategyAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'is_active', 'created_at')
    search_fields = ('name', 'user__username')
    list_filter = ('is_active', 'created_at')
    inlines = [StrategyConditionInline]

@admin.register(StrategyCondition)
class StrategyConditionAdmin(admin.ModelAdmin):
    list_display = ('strategy', 'indicator', 'operator', 'value')
    search_fields = ('strategy__name', 'indicator')
    list_filter = ('indicator', 'operator')
