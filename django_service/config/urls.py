from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView, TemplateView

urlpatterns = [
    path('favicon.ico', RedirectView.as_view(url='/static/img/favicon.ico', permanent=True)),
    path('admin/', admin.site.urls),
    path('', TemplateView.as_view(template_name='index.html'), name='index'),
    path('howto/', TemplateView.as_view(template_name='howto.html'), name='howto'),
    path('auth/', include('apps.users.urls')),
    path('tickers/', include('apps.tickers.urls')),
    path('strategies/', include('apps.strategies.urls')),
    path('analysis/', include('apps.analysis.urls')),
]