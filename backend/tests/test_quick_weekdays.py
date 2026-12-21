import datetime as dt

from app.quick import parse


def test_due_weekday_follows_a_later_start_weekday():
    monday = dt.date(2026, 12, 21)
    q = parse("Plan trip start monday due fri", today=monday)
    assert q["start"] == "2026-12-28" and q["due"] == "2027-01-01"


def test_due_weekday_before_start_on_other_days_is_unchanged_when_in_order():
    wednesday = dt.date(2026, 12, 23)
    q = parse("Plan trip start monday due fri", today=wednesday)
    assert q["start"] == "2026-12-28" and q["due"] == "2027-01-01"
    q = parse("Plan trip start mon due wed", today=dt.date(2026, 12, 18))
    assert q["start"] == "2026-12-21" and q["due"] == "2026-12-23"


def test_explicit_due_date_is_never_moved():
    q = parse("Plan trip start monday due 2026-12-25", today=dt.date(2026, 12, 21))
    assert q["due"] == "2026-12-25"
