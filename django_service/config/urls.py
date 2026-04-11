"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.urls import path, include
from django.views.generic import TemplateView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('auth/', include("apps.users.urls")),
    path('api/tickers/', include("apps.tickers.urls")),
    path('api/strategies/', include("apps.strategies.urls")),
    path('api/', include("apps.analysis.urls")),
    path('', TemplateView.as_view(template_name='index.html'), name='index'),
    path('auth/', include('apps.users.urls')),
    path('tickers/', include('apps.tickers.urls')),
    path('strategies/', include('apps.strategies.urls')),
    path('analysis/', include('apps.analysis.urls')),
]
