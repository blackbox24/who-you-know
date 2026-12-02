from django.urls import path

from . import views

app_name = "disputes"
urlpatterns = [
    path("milestones/<int:pk>/raise/", views.raise_dispute, name="raise"),
    path("<int:pk>/respond/", views.respond_dispute, name="respond"),
    path("<int:pk>/resolve/<str:outcome>/", views.resolve_dispute, name="resolve"),
]
