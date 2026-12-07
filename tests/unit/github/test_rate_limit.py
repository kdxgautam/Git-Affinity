from __future__ import annotations

import pytest

from git_affinity.errors import BudgetExhaustedError
from git_affinity.github.rate_limit import (
    RESET_MARGIN_SECONDS,
    RateLimitTracker,
    RequestBudget,
    SearchPacer,
    infer_resource,
)
from tests.unit.github.support import START_TIME, FakeTime


def test_budget_counts_and_raises_when_spent() -> None:
    budget = RequestBudget(2)
    budget.consume()
    budget.consume()
    assert (budget.used, budget.remaining, budget.limit) == (2, 0, 2)
    with pytest.raises(BudgetExhaustedError):
        budget.consume()
    assert budget.used == 2  # a refused request is not counted


def test_unlimited_budget() -> None:
    budget = RequestBudget(None)
    for _ in range(50):
        budget.consume()
    assert budget.used == 50
    assert budget.remaining is None


def test_budget_rejects_negative_limit() -> None:
    with pytest.raises(ValueError):
        RequestBudget(-1)


@pytest.mark.parametrize(
    ("path", "expected"),
    [("/search/repositories", "search"), ("/repos/a/b", "core"), ("/orgs/x/repos", "core")],
)
def test_infer_resource(path: str, expected: str) -> None:
    assert infer_resource(path) == expected


def test_tracker_records_per_resource_from_headers() -> None:
    tracker = RateLimitTracker()
    reset = int(START_TIME) + 30
    resource = tracker.update(
        {
            "x-ratelimit-resource": "search",
            "x-ratelimit-limit": "30",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": str(reset),
            "x-ratelimit-used": "30",
        },
        path="/search/repositories",
    )
    assert resource == "search"
    assert tracker.snapshot() == {
        "search": {"limit": 30, "remaining": 0, "reset": reset, "used": 30}
    }
    assert tracker.required_wait("search", START_TIME) == pytest.approx(30 + RESET_MARGIN_SECONDS)
    assert tracker.required_wait("core", START_TIME) == 0.0
    assert tracker.required_wait("search", reset + 5.0) == 0.0


def test_tracker_infers_resource_from_path_and_ignores_garbage() -> None:
    tracker = RateLimitTracker()
    assert tracker.update({"x-ratelimit-remaining": "17"}, path="/repos/a/b") == "core"
    assert tracker.update({"x-ratelimit-remaining": "x"}, path="/search/code") == "search"
    assert tracker.snapshot() == {"core": {"remaining": 17}}


def test_tracker_no_wait_when_remaining_positive() -> None:
    tracker = RateLimitTracker()
    tracker.update(
        {"x-ratelimit-remaining": "3", "x-ratelimit-reset": str(int(START_TIME) + 999)},
        path="/repos/a/b",
    )
    assert tracker.required_wait("core", START_TIME) == 0.0


async def test_search_pacer_spaces_starts() -> None:
    fake = FakeTime()
    pacer = SearchPacer(2.0, clock=fake.clock, sleep=fake.sleep)
    assert await pacer.wait_turn() == 0.0
    assert await pacer.wait_turn() == pytest.approx(2.0)
    fake.now += 10.0
    assert await pacer.wait_turn() == 0.0
    assert fake.sleeps == [pytest.approx(2.0)]
