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
        self.fields["username"].widget.attrs.update(
            {
                "autocapitalize": "none",
                "autocomplete": "username",
                "placeholder": "Choose a username",
                "spellcheck": "false",
            }
        )
        self.fields["username"].help_text = "You can also sign in with your email address."
        self.fields["email"].widget.attrs.update(
            {"autocomplete": "email", "inputmode": "email", "placeholder": "you@example.com"}
        )
        self.fields["password1"].widget.attrs["autocomplete"] = "new-password"
        self.fields["password2"].label = "Confirm password"
        self.fields["password2"].widget.attrs["autocomplete"] = "new-password"


# Ghana mobile money telcos as returned by GET /bank?currency=GHS&type=mobile_money
GH_TELCOS = [("MTN", "MTN MoMo"), ("VOD", "Telecel Cash"), ("ATL", "AirtelTigo Money")]


class PayoutAccountForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = PayoutAccount
        fields = ("kind", "bank_code", "account_number", "account_name")
        labels = {
            "kind": "Payout method",
            "bank_code": "Network / bank code",
            "account_number": "Phone or account number",
        }
        help_texts = {
            "bank_code": "Mobile money: MTN, VOD or ATL. Bank accounts: use the code from Paystack's bank list."
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["bank_code"].widget.attrs["placeholder"] = "e.g. MTN, VOD or ATL"
        self.fields["bank_code"].widget.attrs["autocapitalize"] = "characters"
        self.fields["account_number"].widget.attrs["placeholder"] = "Enter phone or account number"
        self.fields["account_number"].widget.attrs["inputmode"] = "numeric"
        self.fields["account_name"].widget.attrs["placeholder"] = (
            "Name registered with your provider"
        )
        self.fields["account_name"].widget.attrs["autocomplete"] = "name"
