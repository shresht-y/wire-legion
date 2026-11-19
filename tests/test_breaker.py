from wire_legion.breaker import BreakerConfig, CircuitBreaker, IterationResult


def test_progress_resets_no_progress_counter():
    b = CircuitBreaker(BreakerConfig(no_progress_threshold=3), start_commit="a")
    assert b.record(IterationResult("a")) is None
    assert b.record(IterationResult("a")) is None
    assert b.record(IterationResult("b")) is None  # new commit resets
    assert b.record(IterationResult("b")) is None
    assert b.record(IterationResult("b")) is None
    assert "no new commit in 3" in b.record(IterationResult("b"))


def test_same_error_trips():
    b = CircuitBreaker(BreakerConfig(no_progress_threshold=99, same_error_threshold=3), start_commit="a")
    for i in range(2):
        assert b.record(IterationResult(f"c{i}", ["npm test"])) is None
    assert "same failing checks 3 times" in b.record(IterationResult("c9", ["npm test"]))


def test_different_errors_do_not_trip():
    b = CircuitBreaker(BreakerConfig(no_progress_threshold=99, same_error_threshold=2), start_commit="a")
    assert b.record(IterationResult("c1", ["npm test"])) is None
    assert b.record(IterationResult("c2", ["lint"])) is None


def test_token_budget():
    b = CircuitBreaker(BreakerConfig(token_budget=1000), start_commit="a")
    assert b.record(IterationResult("b", tokens=600)) is None
    assert "token budget" in b.record(IterationResult("c", tokens=600))


def test_timeout_counts_as_no_progress():
    b = CircuitBreaker(BreakerConfig(no_progress_threshold=2), start_commit="a")
    assert b.record(IterationResult("b", timed_out=True)) is None
    assert b.record(IterationResult("c", timed_out=True)) is not None
