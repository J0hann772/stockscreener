from django.urls import path
from . import views

urlpatterns = [
    path('run/', views.run_analysis, name='analysis_run'),
]