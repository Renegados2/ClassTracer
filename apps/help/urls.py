from django.urls import path

from . import views

app_name = "help"

urlpatterns = [
    path("levels/<int:level_id>/request/", views.request_help, name="request"),
    path("requests/<int:pk>/", views.detail, name="detail"),
    path("requests/<int:pk>/messages/", views.messages, name="messages"),
    path("requests/<int:pk>/start/", views.start, name="start"),
    path("requests/<int:pk>/close/", views.close, name="close"),
    path("requests/<int:pk>/cancel/", views.cancel, name="cancel"),
    path("requests/<int:pk>/summary/", views.teacher_summary, name="summary"),
    path("inbox/", views.inbox, name="inbox"),
]
