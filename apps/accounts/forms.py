from allauth.account.forms import LoginForm as AllauthLoginForm
from allauth.account.forms import SignupForm as AllauthSignupForm
from django import forms

from .form_styling import StyledMixin, style_form_fields
from .models import PayoutAccount


class WhoYouKnowLoginForm(StyledMixin, AllauthLoginForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["login"].label = "Username or email"
        self.fields["login"].widget.attrs.update(
            {
                "autocapitalize": "none",
                "spellcheck": "false",
                "placeholder": "Username or email",
            }
        )


class WhoYouKnowAllauthSignupForm(AllauthSignupForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_form_fields(self)


# Ghana mobile money telcos as returned by GET /bank?currency=GHS&type=mobile_money
GH_TELCOS = [("MTN", "MTN MoMo"), ("VOD", "Telecel Cash"), ("ATL", "AirtelTigo Money")]


class PayoutAccountForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = PayoutAccount
        fields = ("kind", "bank_code", "account_number", "account_name")
        labels = {"bank_code": "Network / bank code", "account_number": "Phone or account number"}
        help_texts = {
            "bank_code": "MoMo: MTN, VOD or ATL. Banks: the code from Paystack's bank list."
        }
