"""Prices for templates: {% load pricing %} then {% price 'pro_annual' %} -> 799."""
from decimal import Decimal

from django import template

from payments import pricing

register = template.Library()


@register.simple_tag
def price(plan_type):
    return pricing.egp(pricing.item(plan_type)[0])


@register.simple_tag
def annual_saving():
    return pricing.egp(pricing.annual_saving())


@register.simple_tag
def annual_if_monthly():
    return pricing.egp(Decimal(pricing.PLAN_CATALOGUE['monthly'][0]) * 12)


@register.simple_tag
def annual_per_month():
    return pricing.egp(round(Decimal(pricing.PLAN_CATALOGUE['pro_annual'][0]) / 12))