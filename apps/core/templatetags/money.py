from django import template
from django.contrib.humanize.templatetags.humanize import intcomma

register = template.Library()


@register.filter
def money(minor, currency="GHS"):
    """12345 -> 'GHS 123.45'"""
    try:
        return f"{currency} {intcomma(f'{int(minor) / 100:.2f}')}"
    except (TypeError, ValueError):
        return ""
