"""Dates as people write them, in the interface's language. (Python's own names for months and days follow a setting of the whole
program's instead, and are English here.)"""

from __future__ import annotations

from .i18n import N_, tr

MONTHS = (N_("January"), N_("February"), N_("March"), N_("April"), N_("May"), N_("June"), N_("July"), N_("August"),
          N_("September"), N_("October"), N_("November"), N_("December"))
SHORT = (N_("Jan"), N_("Feb"), N_("Mar"), N_("Apr"), N_("May"), N_("Jun"), N_("Jul"), N_("Aug"), N_("Sep"), N_("Oct"), N_("Nov"),
         N_("Dec"))
WEEKDAYS = (N_("Monday"), N_("Tuesday"), N_("Wednesday"), N_("Thursday"), N_("Friday"), N_("Saturday"), N_("Sunday"))
DAYS = (N_("Mon"), N_("Tue"), N_("Wed"), N_("Thu"), N_("Fri"), N_("Sat"), N_("Sun"))


def long(d, year: bool = True) -> str:
    """December 1, 2026"""
    month = MONTHS[d.month - 1]
    if year:
        return tr("{month} {day}, {year}", month=tr(month), day=d.day, year=d.year)
    return tr("{month} {day}", month=tr(month), day=d.day)


def short(d, year: bool = False) -> str:
    """Dec 1"""
    month = SHORT[d.month - 1]
    if year:
        return tr("{mon} {day}, {year}", mon=tr(month), day=d.day, year=d.year)
    return tr("{mon} {day}", mon=tr(month), day=d.day)


def on_weekday(d) -> str:
    """Tuesday, December 1"""
    day = WEEKDAYS[d.weekday()]
    return tr("{weekday}, {date}", weekday=tr(day), date=long(d, False))


def on_day(d) -> str:
    """Tue, Dec 1"""
    day = DAYS[d.weekday()]
    return tr("{weekday}, {date}", weekday=tr(day), date=short(d))
