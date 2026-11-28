from django.urls import path

from . import views

app_name = "levels"

urlpatterns = [
    path("levels/<int:pk>/", views.play, name="play"),
    path("levels/<int:pk>/run/", views.run, name="run"),
    path("levels/<int:pk>/convert/", views.convert, name="convert"),
]
