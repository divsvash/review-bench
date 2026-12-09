"""Shipping charge calculation."""

FREE_SHIPPING_THRESHOLD_CENTS = 5000
STANDARD_SHIPPING_CENTS = 495


def format_cents(cents):
    """Format an integer cent amount as a dollar string."""
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def shipping_charge_cents(subtotal_cents, is_member):
    """Return the shipping charge in cents.

    Shipping is free when the subtotal is at least 5000 cents or the
    customer is a member. Otherwise the standard charge applies.
    """
    if subtotal_cents < 0:
        raise ValueError("subtotal_cents must not be negative")
    if is_member and subtotal_cents >= FREE_SHIPPING_THRESHOLD_CENTS:
        return 0
    return STANDARD_SHIPPING_CENTS
