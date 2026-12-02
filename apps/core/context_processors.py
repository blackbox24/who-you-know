from .notification_feed import build_app_notifications


def app_notifications(request):
    return build_app_notifications(request.user)
