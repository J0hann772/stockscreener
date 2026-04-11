from django.urls import path

urlpatterns = [
    path('edit/<int:pk>/', views.strategy_edit, name='strategy_edit'),
]