from django.urls import path

from . import views, webhooks

app_name = "payments"
urlpatterns = [
    path("milestones/<int:pk>/fund/", views.fund_milestone, name="fund"),
    path("callback/", views.payment_callback, name="callback"),
    path("webhooks/paystack/", webhooks.paystack_webhook, name="webhook"),
]
