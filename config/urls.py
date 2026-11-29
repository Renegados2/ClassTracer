from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("play/", include("apps.levels.urls")),
    path("teach/", include("apps.activities.teach_urls")),
    path("help/", include("apps.help.urls")),
    path("", include("apps.activities.urls")),
]

# --- level_builder (begin) ---
urlpatterns.append(path("teach/build/", include("apps.level_builder.urls")))
# --- level_builder (end) ---

# --- help_ladder (begin) ---
urlpatterns.append(path("ladder/", include("apps.help_ladder.urls")))
# --- help_ladder (end) ---

# --- practice (begin) ---
urlpatterns.append(path("play/practice/", include("apps.practice.urls")))
# --- practice (end) ---

# --- classroom (begin) ---
urlpatterns.append(path("classroom/", include("apps.classroom.urls")))
# --- classroom (end) ---

# --- favicon (begin) ---
# Browsers ask for /favicon.ico on their own (also on pages without base.html, e.g. JSON views).
from django.templatetags.static import static as _static  # noqa: E402
from django.views.generic import RedirectView  # noqa: E402

urlpatterns.append(path("favicon.ico", RedirectView.as_view(url=_static("img/favicon/favicon.ico"), permanent=True)))
# --- favicon (end) ---
