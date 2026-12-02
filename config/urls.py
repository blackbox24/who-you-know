from django.contrib import admin
from django.urls import include, path

from apps.accounts import views as account_views
from apps.core import views as core_views

urlpatterns = [
    path("", include("allauth.urls")),
    path("", core_views.home, name="home"),
    path("dashboard/", core_views.dashboard, name="dashboard"),
    path("transactions/", core_views.transactions, name="transactions"),
    path("notifications/mark/", core_views.notification_mark, name="notification_mark"),
    path("payout-account/", account_views.payout_account, name="payout_account"),
    path("projects/", include("apps.projects.urls")),
    path("payments/", include("apps.payments.urls")),
    path("disputes/", include("apps.disputes.urls")),
    path("admin/", admin.site.urls),
]
