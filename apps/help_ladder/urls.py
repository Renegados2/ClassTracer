from django.urls import path

from . import views

app_name = "help_ladder"

# Mounted at /ladder/ (config/urls.py). static/js/help/ladder.js builds the config URL from it.
urlpatterns = [
    path("levels/<int:pk>/", views.config, name="config"),
    path("levels/<int:pk>/observe/", views.observe, name="observe"),
    path("levels/<int:pk>/hint/", views.hint, name="hint"),
    path("teach/levels/<int:pk>/hint/", views.edit_hint, name="edit_hint"),
]
