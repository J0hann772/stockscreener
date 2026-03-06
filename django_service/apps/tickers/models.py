from django.db import models
from django.contrib.auth.models import User

class Ticker(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tickers', verbose_name='Пользователь')
    symbol = models.CharField(max_length=15, db_index=True, verbose_name='Тикер')
    added_at = models.DateTimeField(auto_now_add=True, verbose_name='Дата добавления')

    class Meta:
        verbose_name = 'Тикер'
        verbose_name_plural = 'Тикеры'
        unique_together = ('user', 'symbol')
        ordering = ['-added_at']

    def __str__(self):
        return f"{self.symbol} ({self.user.username})"
