"""Offline tests: streak walk + event payload validation."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from app.api.v1.routers.events import ClientEvent, EventsBatch
from app.services.engagement import streak_from_weeks

TODAY = date(2026, 6, 7)  # ISO (2026, 23), a Sunday
THIS = (2026, 23)
LAST = (2026, 22)
TWO_BACK = (2026, 21)
THREE_BACK = (2026, 20)


def test_no_weeks_no_streak():
    assert streak_from_weeks(set(), TODAY) == {"weeks": 0, "active_this_week": False}


def test_active_week_counts():
    out = streak_from_weeks({THIS, LAST, TWO_BACK}, TODAY)
    assert out == {"weeks": 3, "active_this_week": True}


def test_current_week_grace_does_not_break_streak():
    out = streak_from_weeks({LAST, TWO_BACK}, TODAY)
    assert out == {"weeks": 2, "active_this_week": False}


def test_gap_breaks_the_walk():
    out = streak_from_weeks({THIS, TWO_BACK, THREE_BACK}, TODAY)
    assert out == {"weeks": 1, "active_this_week": True}


def test_year_boundary_walks_through_iso_weeks():
    # ISO week 1 of 2026 is preceded by week 1 of... the last week of 2025.
    jan = date(2026, 1, 7)
    iso = jan.isocalendar()
    this_week = (iso[0], iso[1])
    prev = date.fromisocalendar(*this_week, 1)
    prev_iso = (prev.replace(day=prev.day)).isocalendar()  # anchor sanity
    from app.services.engagement import _prev_iso_week
    last_week = _prev_iso_week(*this_week)
    out = streak_from_weeks({this_week, last_week}, jan)
    assert out["weeks"] == 2 and out["active_this_week"] is True
    assert prev_iso[0] == this_week[0]


def test_event_name_pattern_rejected():
    with pytest.raises(ValidationError):
        ClientEvent(name="Bad Name!")


def test_props_size_cap():
    with pytest.raises(ValidationError):
        ClientEvent(name="ok_event", props={"blob": "x" * 3000})


def test_batch_cap_at_fifty():
    ok = EventsBatch(events=[ClientEvent(name="app_open")] * 50)
    assert len(ok.events) == 50
    with pytest.raises(ValidationError):
        EventsBatch(events=[ClientEvent(name="app_open")] * 51)
