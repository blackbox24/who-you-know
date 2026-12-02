from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from apps.payments import paystack

from .forms import GH_TELCOS, PayoutAccountForm, SignUpForm


def signup(request):
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "Welcome to Who You Know!")
        return redirect("payout_account" if user.is_freelancer else "dashboard")
    return render(request, "accounts/signup.html", {"form": form})


@login_required
def payout_account(request):
    current = request.user.default_payout_account
    form = PayoutAccountForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        acct = form.save(commit=False)
        acct.user = request.user
        acct.currency = settings.WHO_YOU_KNOW_CURRENCY
        acct.bank_name = dict(GH_TELCOS).get(acct.bank_code, acct.bank_code)
        if settings.PAYOUT_MODE == "paystack":
            try:
                data = paystack.create_recipient(
                    kind=acct.kind,
                    name=acct.account_name,
                    account_number=acct.account_number,
                    bank_code=acct.bank_code,
                    currency=acct.currency,
                )
            except paystack.PaystackError as exc:
                form.add_error(None, f"Paystack could not verify this account: {exc}")
                return render(
                    request, "accounts/payout_account.html", {"form": form, "current": current}
                )
            acct.paystack_recipient_code = data["recipient_code"]
        request.user.payout_accounts.update(is_default=False)
        acct.is_default = True
        acct.save()
        messages.success(request, "Payout account saved.")
        return redirect("dashboard")
    return render(request, "accounts/payout_account.html", {"form": form, "current": current})
