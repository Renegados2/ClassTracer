from django.urls import path

from . import views

app_name = "practice"

urlpatterns = [
    path("levels/<int:pk>/offer/", views.offer, name="offer"),
    path("levels/<int:pk>/start/", views.start, name="start"),
    path("levels/<int:pk>/review/", views.review, name="review"),
    path("rounds/<int:round_pk>/run/", views.run, name="run"),
]
