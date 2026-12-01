from django.urls import path

from . import views

app_name = "projects"
urlpatterns = [
    path("new/", views.project_create, name="create"),
    path("<int:pk>/", views.project_detail, name="detail"),
    path("join/<str:code>/", views.project_join, name="join"),
    path("milestones/<int:pk>/submit/", views.milestone_submit, name="submit"),
    path("milestones/<int:pk>/<str:decision>/", views.milestone_review, name="review"),
]
