from django.urls import path

from . import views


app_name = "quiz_statistics"

urlpatterns = [
    path("rankings/", views.rankings, name="rankings"),
    path("notifications/", views.notification_list, name="notifications"),
    path("awards/claim/", views.award_claim, name="award_claim"),
    path("awards/<int:pk>/confirm/", views.award_confirm, name="award_confirm"),
    path("notifications/<int:pk>/read/", views.notification_read, name="notification_read"),
]
