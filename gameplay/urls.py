from django.urls import path
from . import views

app_name = "gameplay"

urlpatterns = [
    path('quiz/<int:pk>/start/', views.start, name='start'),
    path('quiz/<int:pk>/solo_room/', views.solo_room, name='solo_room'),
    path('quiz/<int:pk>/finish_solo/', views.finish_solo, name='finish_solo'),
    path('session/<int:pk>/play/', views.play, name='play'),
    path('session/<int:pk>/question/<int:question_pk>/media/', views.session_question_media, name='session_question_media'),
    path('session/<int:pk>/question/<int:question_pk>/fact/', views.session_question_media, {'fact': True}, name='session_fact_media'),
    path('session/<int:pk>/question/<int:question_pk>/media/start/', views.start_question_media, name='start_question_media'),
    path('session/<int:pk>/next/', views.next_question, name='next_question'),
    path('session/<int:pk>/result/', views.result, name='result'),
]
