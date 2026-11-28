"""Teacher authoring URLs, mounted at /teach/ (namespace "teach")."""

from django.urls import path

from apps.levels import teach_views as level_views

from . import teach_views as views

app_name = "teach"

urlpatterns = [
    path("", views.home, name="home"),
    path("activities/<int:pk>/", views.activity, name="activity"),
    path("activities/<int:pk>/reorder/", views.reorder, name="reorder"),
    path("activities/<int:pk>/join-code/", views.new_join_code, name="join_code"),
    path("activities/<int:pk>/delete/", views.activity_delete, name="activity_delete"),
    path("activities/<int:pk>/students/<int:student_pk>/", views.student, name="student"),
    path("activities/<int:pk>/export.json", views.export, name="export"),
    path("activities/<int:activity_pk>/levels/new/", level_views.level_create, name="level_create"),
    path("levels/<int:pk>/", level_views.level_edit, name="level_edit"),
    path("levels/<int:pk>/delete/", level_views.level_delete, name="level_delete"),
]
