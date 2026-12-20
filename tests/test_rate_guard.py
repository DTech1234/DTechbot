from src.rate_guard import SendRateGuard, truncate_text


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


def make(min_interval=20.0, **kw):
    clock = FakeClock()
    return SendRateGuard(min_interval, clock=clock, **kw), clock


def test_first_message_allowed():
    guard, _ = make()
    assert guard.try_acquire("oi").allowed


def test_min_interval_blocks_then_allows():
    guard, clock = make(20)
    assert guard.try_acquire("a").allowed
    clock.advance(5)
    d = guard.check("b")
    assert not d.allowed and d.reason == "interval"
    assert abs(d.retry_after_s - 15) < 1e-6
    clock.advance(15)
    assert guard.try_acquire("b").allowed


def test_blocked_attempt_is_not_recorded():
    guard, clock = make(20)
    guard.try_acquire("a")
    clock.advance(1)
    assert not guard.try_acquire("b").allowed
    clock.advance(19)  # 20 s after "a", not after the blocked "b"
    assert guard.try_acquire("b").allowed


def test_duplicate_within_30s_blocked_case_and_space_insensitive():
    guard, clock = make(min_interval=1)
    assert guard.try_acquire("GG  wp").allowed
    clock.advance(2)
    d = guard.check("gg wp")
    assert not d.allowed and d.reason == "duplicate"
    clock.advance(29)  # 31 s after the first
    assert guard.try_acquire("gg wp").allowed


def test_window_cap_20_per_30s():
    guard, clock = make(min_interval=0)
    for i in range(20):
        assert guard.try_acquire(f"m{i}").allowed
        clock.advance(1)  # 20 s elapsed
    d = guard.check("one more")
    assert not d.allowed and d.reason == "window_cap"
    assert abs(d.retry_after_s - 10) < 1e-6  # oldest leaves the window at t=30
    clock.advance(10)
    assert guard.try_acquire("one more").allowed


def test_window_cap_is_configurable_and_slides():
    guard, clock = make(min_interval=0, max_per_window=2, window_s=10)
    assert guard.try_acquire("a").allowed
    clock.advance(4)
    assert guard.try_acquire("b").allowed
    clock.advance(1)
    assert guard.check("c").reason == "window_cap"
    clock.advance(5)  # "a" is now 10 s old -> out of the window
    assert guard.try_acquire("c").allowed


def test_zero_interval_is_floored_to_one_second():
    guard, clock = make(min_interval=0)
    assert guard.try_acquire("a").allowed
    assert guard.check("b").reason == "interval"
    clock.advance(1)
    assert guard.try_acquire("b").allowed


def test_priority_uses_shorter_interval():
    guard, clock = make(20, priority_min_interval_s=3.0)
    assert guard.try_acquire("a").allowed
    clock.advance(2)
    assert not guard.check("b", priority=True).allowed
    clock.advance(1)
    assert guard.check("b").reason == "interval"
    assert guard.try_acquire("b", priority=True).allowed


def test_priority_still_obeys_duplicate_window_and_floor():
    guard, clock = make(20, priority_min_interval_s=0.0)  # floored to 1 s
    assert guard.try_acquire("a").allowed
    clock.advance(0.5)
    assert guard.check("b", priority=True).reason == "interval"
    clock.advance(0.5)
    assert guard.check("a", priority=True).reason == "duplicate"
    g2, c2 = make(0, priority_min_interval_s=1.0, max_per_window=1, window_s=10)
    assert g2.try_acquire("a").allowed
    c2.advance(2)
    assert g2.check("b", priority=True).reason == "window_cap"


def test_wait_s_ignores_duplicates_and_reports_priority():
    guard, clock = make(20, priority_min_interval_s=3.0)
    assert guard.wait_s() == 0.0
    guard.try_acquire("a")
    clock.advance(2)
    assert abs(guard.wait_s() - 18) < 1e-6
    assert abs(guard.wait_s(priority=True) - 1) < 1e-6
    clock.advance(1)
    assert guard.wait_s(priority=True) == 0.0
    assert guard.check("a", priority=True).reason == "duplicate"


def test_truncate_short_text_unchanged_and_whitespace_collapsed():
    assert truncate_text("  hello   world \n", 200) == "hello world"


def test_truncate_cuts_at_word_boundary_with_ellipsis():
    out = truncate_text("one two three four five six seven", 20)
    assert len(out) <= 20
    assert out.endswith("…")
    assert out.startswith("one two three")


def test_truncate_never_exceeds_twitch_limit():
    assert len(truncate_text("x" * 2000, 9999)) == 500


def test_truncate_single_long_word():
    out = truncate_text("a" * 50, 10)
    assert len(out) == 10 and out.endswith("…")
