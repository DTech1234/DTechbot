from src.budget import CallBudget


def test_per_minute_limit_and_recovery(clock):
    b = CallBudget(2, 100, clock=clock)
    assert b.try_acquire() and b.try_acquire()
    assert not b.try_acquire()
    clock.advance(60)
    assert b.try_acquire()


def test_per_day_limit(clock):
    b = CallBudget(100, 3, clock=clock)
    for _ in range(3):
        assert b.try_acquire()
        clock.advance(61)
    assert not b.try_acquire()
    clock.advance(86400)
    assert b.try_acquire()


def test_refused_call_not_counted(clock):
    b = CallBudget(1, 100, clock=clock)
    assert b.try_acquire()
    for _ in range(5):
        assert not b.try_acquire()
    clock.advance(60)
    assert b.try_acquire()
    assert b.used_today == 2


def test_viewer_share_cap_leaves_room_for_others(clock):
    b = CallBudget(100, 10, clock=clock, viewer_share=0.6)
    assert sum(b.try_acquire("viewer") for _ in range(10)) == 6
    assert all(b.try_acquire() for _ in range(4))
    assert not b.try_acquire()


def test_viewer_calls_still_bounded_by_total(clock):
    b = CallBudget(100, 10, clock=clock)
    assert all(b.try_acquire() for _ in range(9))
    assert b.try_acquire("viewer")
    assert not b.try_acquire("viewer")  # total daily cap reached


def test_zero_budget_always_refuses(clock):
    assert not CallBudget(0, 10, clock=clock).try_acquire()
