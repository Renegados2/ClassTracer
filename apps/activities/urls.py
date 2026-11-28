from django.urls import path

from . import views

app_name = "activities"

urlpatterns = [
    path("", views.home, name="home"),
    path("join/", views.join, name="join"),
    path("activities/<int:pk>/", views.detail, name="detail"),
]
