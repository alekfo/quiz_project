"""
URL configuration for quiz_project project.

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
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView

urlpatterns = [
    path('', RedirectView.as_view(pattern_name='quizzes:menu', permanent=False)),
    path('admin/', admin.site.urls),
    path('quizzes/', include('quizzes.urls')),
    path('ai_generator/', include('ai_generator.urls')),
    path('users/', include('users.urls')),
    path('gameplay/', include('gameplay.urls')),
    path('multiplayer/', include('multiplayer.urls')),
    path('quickplay/', include('quickplay.urls')),
    path('social/', include('social.urls')),
    # Рейтинг: публичная таблица и личные места авторизованного посетителя.
    path('statistics/', include('quiz_statistics.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
