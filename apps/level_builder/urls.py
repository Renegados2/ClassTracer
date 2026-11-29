"""Level builder URLs, mounted at /teach/build/ (namespace "level_builder")."""

from django.urls import path

from . import views

app_name = "level_builder"

urlpatterns = [
    path("activities/<int:activity_pk>/", views.describe, name="describe"),
    path("activities/<int:activity_pk>/review/", views.review, name="review"),
]
