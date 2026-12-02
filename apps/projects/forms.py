from decimal import Decimal

from django import forms
from django.forms import inlineformset_factory

from apps.accounts.forms import StyledMixin

from .models import Milestone, Project


class ProjectForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Project
        fields = ("title", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class MilestoneForm(StyledMixin, forms.ModelForm):
    # Users type cedis; we store pesewas.
    amount_major = forms.DecimalField(
        label="Amount", min_value=Decimal("1.00"), decimal_places=2, max_digits=12
    )

    class Meta:
        model = Milestone
        fields = ("title", "description", "due_date")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
            "due_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        if self.instance.pk:
            self.fields["amount_major"].initial = self.instance.amount_major

    def save(self, commit=True):
        self.instance.amount = int(self.cleaned_data["amount_major"] * 100)
        return super().save(commit)


MilestoneFormSet = inlineformset_factory(
    Project, Milestone, form=MilestoneForm, extra=0, min_num=1, validate_min=True, can_delete=False
)


class SubmitWorkForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Milestone
        fields = ("submission_note", "submission_link")
        labels = {
            "submission_note": "What did you deliver?",
            "submission_link": "Link to the work (optional)",
        }
        widgets = {"submission_note": forms.Textarea(attrs={"rows": 3})}
