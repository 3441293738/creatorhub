import pytest

from app.pacing import jitter_delay


@pytest.mark.unit
def test_zero_base_returns_zero():
    assert jitter_delay(0) == 0.0


@pytest.mark.unit
def test_ratio_bounds(monkeypatch):
    monkeypatch.setattr("app.pacing.random.uniform", lambda a, b: a)
    assert jitter_delay(10, ratio=0.5, min_delay=0) == pytest.approx(5.0)

    monkeypatch.setattr("app.pacing.random.uniform", lambda a, b: b)
    assert jitter_delay(10, ratio=0.5, min_delay=0) == pytest.approx(15.0)


@pytest.mark.unit
def test_ratio_is_clamped(monkeypatch):
    captured = {}

    def fake_uniform(a, b):
        captured["range"] = (a, b)
        return a

    monkeypatch.setattr("app.pacing.random.uniform", fake_uniform)
    assert jitter_delay(10, ratio=5.0, min_delay=0) == pytest.approx(1.0)
    assert captured["range"] == pytest.approx((0.1, 1.9))


@pytest.mark.unit
def test_min_and_max_delay(monkeypatch):
    monkeypatch.setattr("app.pacing.random.uniform", lambda a, b: a)
    assert jitter_delay(0.01, ratio=0, min_delay=0.2) == pytest.approx(0.2)

    monkeypatch.setattr("app.pacing.random.uniform", lambda a, b: b)
    assert jitter_delay(10, ratio=0.5, min_delay=0, max_delay=8) == pytest.approx(8.0)
