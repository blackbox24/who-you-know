from allauth.account.adapter import DefaultAccountAdapter
from django.http import HttpRequest
from django.urls import reverse


class WhoYouKnowAccountAdapter(DefaultAccountAdapter):
    def get_login_redirect_url(self, request: HttpRequest) -> str:
        user = request.user
        if user.is_freelancer and user.default_payout_account is None:
            return reverse("payout_account")
        return reverse("dashboard")
