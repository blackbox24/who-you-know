from django import forms

INPUT = "w-full rounded-lg border border-slate-300 px-3 py-2 focus:border-emerald-600 focus:ring-emerald-600"


def style_form_fields(form):
    for field in form.fields.values():
        if isinstance(field.widget, (forms.RadioSelect, forms.CheckboxInput)):
            field.widget.attrs.setdefault("class", "mr-2")
        else:
            field.widget.attrs.setdefault("class", INPUT)
        if isinstance(field.widget, forms.PasswordInput):
            field.widget.attrs["class"] = f"{field.widget.attrs['class']} pr-12"
            field.widget.attrs.setdefault("x-ref", "password")
            field.widget.attrs.setdefault("autocomplete", "new-password")


class StyledMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_form_fields(self)
