from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from apps.accounts import views as account_views
from apps.core import views as core_views

urlpatterns = [
    path("", core_views.home, name="home"),
    path("dashboard/", core_views.dashboard, name="dashboard"),
    path("signup/", account_views.signup, name="signup"),
    path("login/", auth_views.LoginView.as_view(template_name="accounts/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("payout-account/", account_views.payout_account, name="payout_account"),
    path("projects/", include("apps.projects.urls")),
    path("payments/", include("apps.payments.urls")),
    path("disputes/", include("apps.disputes.urls")),
    path("admin/", admin.site.urls),
]
