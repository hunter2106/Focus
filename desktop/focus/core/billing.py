"""
What the billing screen says, as values.

The same seven statuses the database can hold, turned into the words
and the buttons for each one. Nothing here opens a socket, reads a
clock it was not handed, or touches a database.

One thing is deliberately absent: any opinion about whether somebody is
entitled. That is `Billing.entitled`, which came from the database,
which is also what the relay asks. A second copy of that rule here
would be a second copy to disagree with, and the day they disagree
somebody is locked out of something they paid for.

The words match android/.../core/Billing.kt and the page, and a test
holds all three to each other: one account described two different ways
on two screens is a support question nobody can answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

#: Every status the database can hold. Mirrors "ours" in
#: cloud/functions/billing/states.json, and a test checks that it does.
STATUSES = ("none", "trialing", "active", "past_due", "paused", "cancelled", "expired")

SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}


def saving(plan: "Plan", among: "list[Plan]") -> int:
    """
    What a longer term saves, as a whole percent, worked out rather
    than written down.

    A discount typed beside a price is a claim that stops being true the
    first time either figure changes, and nothing errors when it does.
    Zero means there is nothing worth saying, which is also the answer
    when the shorter term is missing or free.
    """
    if plan.period != "year":
        return 0
    monthly = [other for other in among if other.period == "month"]
    if not monthly or monthly[0].minor_units <= 0:
        return 0
    full = monthly[0].minor_units * 12
    if full <= plan.minor_units:
        return 0
    return round((1 - plan.minor_units / full) * 100)


@dataclass(frozen=True)
class Plan:
    """The plan on sale, so a price is never typed into a screen."""

    code: str
    minor_units: int
    currency: str
    period: str


@dataclass(frozen=True)
class Billing:
    """What my_billing() returned, or None when there is no row."""

    status: str
    plan_code: str = ""
    #: Milliseconds, or None for an open ended subscription.
    current_period_end: int | None = None
    cancel_at_period_end: bool = False
    grace_until: int | None = None
    #: The database's answer, never worked out again here.
    entitled: bool = False


@dataclass(frozen=True)
class Shown:
    head: str
    line: str
    can_subscribe: bool
    #: Whether there is anything left to cancel. Mirrors mayStop() in
    #: cloud/functions/billing/cancel.ts, and a test holds them to each
    #: other: a button that offers to cancel something already
    #: cancelled is a button that can only produce an error.
    can_stop: bool
    show_price: bool


def money(minor_units: int, currency: str) -> str:
    """
    The price, from minor units.

    Divided by a hundred here and nowhere else: the database stores
    9900, and every other place that wanted to show it would do its own
    division and one of them would get it wrong.
    """
    symbol = SYMBOLS.get(currency.upper(), f"{currency} ")
    whole, part = divmod(max(0, minor_units), 100)
    return f"{symbol}{whole}" if part == 0 else f"{symbol}{whole}.{part:02d}"


def per(period: str) -> str:
    """"a month" or "a year", for the line beside the price."""
    return "a year" if period == "year" else "a month"


def describe(row: Billing | None, on_the: Callable[[int], str]) -> Shown:
    """
    What the screen shows for a billing row.

    `on_the` turns a timestamp into words and is passed in rather than
    reached for, so a test can read the dates without a locale deciding
    what the assertion should be.
    """
    if row is None or row.status == "none":
        return Shown(
            head="Off",
            line="No subscription. Everything on your own network still works.",
            can_subscribe=True, can_stop=False, show_price=True,
        )

    ends = on_the(row.current_period_end) if row.current_period_end else None

    # Set to stop, whatever the status says.
    #
    # Checked once, here, rather than inside each status: the processor
    # reports a cancelled-at-cycle-end subscription as active with a
    # flag raised, and the same flag can arrive on a trial or on a
    # failed payment. Asking per status left three of them telling
    # somebody they renew on the day they stop, and offering a cancel
    # the relay then refused.
    if row.cancel_at_period_end:
        return Shown(
            head="On, ending" if row.entitled else "Off",
            line=(f"Cancelled. It keeps working until {ends}." if ends
                  else "Cancelled. It keeps working until the end of this period.")
                 if row.entitled
                 else "Cancelled. Everything on your own network still works.",
            can_subscribe=not row.entitled, can_stop=False, show_price=not row.entitled,
        )

    if row.status == "trialing":
        return Shown(
            head="On, on trial",
            line=f"Your trial runs until {ends}." if ends else "Your trial is running.",
            can_subscribe=False, can_stop=True, show_price=False,
        )
    if row.status == "active":
        return Shown(
            head="On",
            line=f"Renews on {ends}." if ends
                 else "Your phone can reach your PC from anywhere.",
            can_subscribe=False, can_stop=True, show_price=False,
        )
    if row.status == "past_due":
        # Still working, saying why, and saying until when. A bare
        # "payment failed" leaves somebody guessing how long they have,
        # which is the one thing they actually want to know.
        if row.entitled:
            until = on_the(row.grace_until) if row.grace_until else None
            line = ("The last payment did not go through. The relay keeps working"
                    + (f" until {until}" if until else "")
                    + " while that is sorted out.")
        else:
            line = "The last payment did not go through and the relay has stopped."
        return Shown(head="On, payment failed", line=line,
                     can_subscribe=False, can_stop=True, show_price=False)
    if row.status == "paused":
        return Shown(
            head="Paused",
            line=f"Paused. What you have paid for runs until {ends}." if ends else "Paused.",
            can_subscribe=False, can_stop=True, show_price=False,
        )
    if row.status == "cancelled":
        # Nothing left to stop. The processor is explicit about this:
        # "Once cancelled, you cannot renew or reactivate it."
        return Shown(
            head="On, ending" if row.entitled else "Off",
            line=f"Cancelled. It keeps working until {ends}." if row.entitled and ends
                 else "Cancelled. Everything on your own network still works.",
            can_subscribe=False, can_stop=False, show_price=False,
        )
    return Shown(
        head="Off",
        line="That subscription has run out. Everything on your own network still works.",
        can_subscribe=True, can_stop=False, show_price=True,
    )
