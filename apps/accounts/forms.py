from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import PayoutAccount, User

INPUT = "w-full rounded-lg border border-slate-300 px-3 py-2 focus:border-emerald-600 focus:ring-emerald-600"


class StyledMixin:
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in self.fields.values():
            f.widget.attrs.setdefault("class", INPUT)


class SignUpForm(StyledMixin, UserCreationForm):
    role = forms.ChoiceField(choices=User.Role.choices, widget=forms.RadioSelect)

    class Meta:
        model = User
        fields = ("first_name", "last_name", "username", "email", "role")

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["role"].widget.attrs["class"] = "mr-2"
        self.fields["email"].required = True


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
