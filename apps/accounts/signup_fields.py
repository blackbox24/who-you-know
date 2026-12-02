from django import forms
from django.http import HttpRequest

from .form_styling import StyledMixin
from .models import User


class WhoYouKnowSignupFields(StyledMixin, forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    role = forms.ChoiceField(choices=User.Role.choices, widget=forms.RadioSelect)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].widget.attrs.update(
            {"autocomplete": "given-name", "placeholder": "First name"}
        )
        self.fields["last_name"].widget.attrs.update(
            {"autocomplete": "family-name", "placeholder": "Last name"}
        )

    def signup(self, request: HttpRequest, user: User) -> None:
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.role = self.cleaned_data["role"]
        user.save(update_fields=["first_name", "last_name", "role"])
