from django.urls import path
from . import views

app_name = "quizzes"

urlpatterns = [
    path('menu/', views.menu, name='menu'),
    path('<int:pk>/', views.QuizDetailView.as_view(), name='quizzes_details'),
    path('<int:pk>/preview', views.QuizPreviewView.as_view(), name='quizzes_preview'),
    path('', views.QuizListView.as_view(), name='quizzes_list'),
    path('create/', views.QuizCreateView.as_view(), name='quizzes_create'),
    path('<int:series_id>/round/create/', views.QuizCreateView.as_view(), name='quizzes_create_for_series'),
    path('<int:pk>/delete/', views.QuizDeleteView.as_view(), name='quiz_delete'),
    path('round/<int:pk>/delete/', views.RoundDeleteView.as_view(), name='round_delete'),
    path('round/<int:pk>/update/', views.RoundUpdateView.as_view(), name='round_update'),
    path('question/<int:pk>/media/', views.author_question_media, name='author_question_media'),
    path('question/<int:pk>/fact/', views.author_question_media, {'fact': True}, name='author_fact_media'),
    path('quiz/<int:pk>/update/', views.QuizSeriesUpdateView.as_view(), name='quiz_update_main_info'),
]
