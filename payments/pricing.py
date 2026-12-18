"""What Skillifly sells and for how much. The only place prices are written.

Templates read them with ``{% load pricing %}``; payments.views re-exports PLAN_CATALOGUE.
"""
from datetime import datetime, timezone
from decimal import Decimal

# {plan_type: (amount_egp, subscription_name, subscription_days)}
PLAN_CATALOGUE = {
    'monthly':   ('99.00',  'Monthly',  30),
    'pro_annual': ('799.00', 'Annual',  365),
}

# Extra uploads, sold to annual subscribers on top of the plan's own 10 videos.
# Same tuple shape as a plan, but it is never a Subscription: see core.models.StoragePack.
# The key keeps its old name: it is in checkout URLs and stored on old receipts.
STORAGE_PLAN = 'storage_10gb'
STORAGE_PACK_VIDEOS = 10
STORAGE_CATALOGUE = {STORAGE_PLAN: ('100.00', 'Extra 10 videos', 365)}

# What a plan cost before today's price, as (valid until, amount). Reports compare a payment with
# the price of its own day; otherwise every old payment would look like a discount.
PAST_PRICES = {
    'pro_annual': [(datetime(2026, 12, 17, 17, 45, tzinfo=timezone.utc), '449.00')],
    STORAGE_PLAN: [(datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc), '250.00')],
}


def item(plan_type):
    """(amount, name, days) for a plan or a storage pack, or None."""
    return PLAN_CATALOGUE.get(plan_type) or STORAGE_CATALOGUE.get(plan_type)


def price_at(plan_type, at):
    """The list price on the day of a payment."""
    for until, amount in PAST_PRICES.get(plan_type, []):
        if at < until:
            return Decimal(amount)
    return Decimal(item(plan_type)[0])


def egp(value):
    """799.00 -> '799', 12.50 -> '12.50'."""
    value = Decimal(value)
    return f'{value:,.0f}' if value == value.to_integral_value() else f'{value:,.2f}'


def annual_saving():
    """What a year costs less than twelve months."""
    return Decimal(PLAN_CATALOGUE['monthly'][0]) * 12 - Decimal(PLAN_CATALOGUE['pro_annual'][0])
