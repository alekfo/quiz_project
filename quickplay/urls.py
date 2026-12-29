from django.urls import path

from . import views


app_name = 'quickplay'

urlpatterns = [
    path('room/<int:pk>/question/<int:question_id>/fact/', views.fact_media, name='host_fact_media'),
    path('invite/<slug:token>/question/<int:question_id>/fact/', views.fact_media, name='player_fact_media'),
    path('quiz/<int:pk>/start/', views.start, name='start'),
    path('room/<int:pk>/', views.host_room, name='host_room'),
    path('room/<int:pk>/begin/', views.begin, name='begin'),
    path('room/<int:pk>/finish/', views.finish, name='finish'),
    path('room/<int:pk>/round/start/', views.launch_round, name='launch_round'),
    path('room/<int:pk>/round/next/', views.round_next, name='round_next'),
    path('room/<int:pk>/question/<int:question_id>/media/', views.question_media, name='question_media'),
    path('room/<int:pk>/question/<int:question_id>/media/finish/', views.media_finished, name='media_finished'),
    path('room/<int:pk>/question/<int:question_id>/close/', views.question_close, name='question_close'),
    path('room/<int:pk>/question/<int:question_id>/next/', views.question_next, name='question_next'),
    path('room/<int:pk>/players/<int:player_pk>/exclude/', views.exclude, name='exclude'),
    path('room/<int:pk>/rejoin/<uuid:request_id>/decision/', views.rejoin_decision, name='rejoin_decision'),
    path('invite/<slug:token>/', views.player_room, name='player_room'),
    path('invite/<slug:token>/entry/', views.invitation, name='invitation'),
    path('invite/<slug:token>/join/', views.join, name='join'),
    path('invite/<slug:token>/ready/', views.ready, name='ready'),
    path('invite/<slug:token>/question/<int:question_id>/answer/', views.answer, name='answer'),
    path('invite/<slug:token>/rejoin/', views.rejoin, name='rejoin'),
    path('invite/<slug:token>/rejoin/<uuid:request_id>/claim/', views.rejoin_claim, name='rejoin_claim'),
]
