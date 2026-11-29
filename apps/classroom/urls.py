from django.urls import path

from . import views

app_name = "classroom"

urlpatterns = [
    # Teacher class tools
    path("teach/<int:pk>/", views.tools, name="tools"),
    path("teach/<int:pk>/groups/suggest/", views.suggest, name="suggest"),
    path("teach/<int:pk>/groups/new/", views.group_create, name="group_create"),
    path("teach/<int:pk>/groups/<int:group_pk>/rename/", views.group_rename, name="group_rename"),
    path("teach/<int:pk>/groups/<int:group_pk>/delete/", views.group_delete, name="group_delete"),
    path("teach/<int:pk>/groups/move/", views.member_move, name="member_move"),
    path("teach/<int:pk>/announce/", views.announce, name="announce"),
    path("teach/<int:pk>/announcements/<int:announcement_pk>/delete/", views.announcement_delete, name="announcement_delete"),
    path("teach/<int:pk>/help/", views.help_history, name="help_history"),
    path("teach/<int:pk>/help/<int:request_pk>/", views.help_chat, name="help_chat"),
    # Students' banner
    path("activities/<int:pk>/announcements/", views.feed, name="feed"),
]
