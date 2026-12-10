import pytest

import app.pacing as pacing


def _async_value(value):
    async def _fn(*args, **kwargs):
        return value

    return _fn


@pytest.mark.unit
@pytest.mark.asyncio
async def test_jittered_sleep_records_delay(monkeypatch):
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(pacing, "jitter_delay", lambda *a, **k: 1.25)
    monkeypatch.setattr(pacing.asyncio, "sleep", fake_sleep)

    assert await pacing.jittered_sleep(1.0) == 1.25
    assert slept == [1.25]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_jittered_sleep_zero_skips_sleep(monkeypatch):
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(pacing, "jitter_delay", lambda *a, **k: 0.0)
    monkeypatch.setattr(pacing.asyncio, "sleep", fake_sleep)

    assert await pacing.jittered_sleep(0) == 0.0
    assert slept == []


@pytest.mark.unit
def test_jittered_sleep_sync(monkeypatch):
    slept = []
    monkeypatch.setattr(pacing, "jitter_delay", lambda *a, **k: 0.5)
    monkeypatch.setattr(pacing.time, "sleep", lambda delay: slept.append(delay))

    assert pacing.jittered_sleep_sync(1.0) == 0.5
    assert slept == [0.5]

    monkeypatch.setattr(pacing, "jitter_delay", lambda *a, **k: 0.0)
    assert pacing.jittered_sleep_sync(0) == 0.0
    assert slept == [0.5]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_download_stagger(monkeypatch):
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(pacing.random, "uniform", lambda lo, hi: lo)
    monkeypatch.setattr(pacing.asyncio, "sleep", fake_sleep)

    assert await pacing.download_stagger(0.2, 0.8) == 0.2
    assert slept == [0.2]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_download_stagger_zero_skips_sleep(monkeypatch):
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(pacing.asyncio, "sleep", fake_sleep)
    assert await pacing.download_stagger(0, 0) == 0.0
    assert slept == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_page_pacer_first_step_is_free(monkeypatch):
    monkeypatch.setattr(pacing, "jittered_sleep", _async_value(0.7))
    pacer = pacing.PagePacer(base=1.0, long_pause_every=None)

    assert await pacer.step() == 0.0
    assert await pacer.step() == 0.7


@pytest.mark.unit
@pytest.mark.asyncio
async def test_page_pacer_long_pause(monkeypatch):
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(pacing.random, "randint", lambda lo, hi: 1)
    monkeypatch.setattr(pacing.random, "uniform", lambda lo, hi: hi)
    monkeypatch.setattr(pacing.asyncio, "sleep", fake_sleep)

    pacer = pacing.PagePacer(
        base=1.0,
        long_pause_every=(1, 1),
        long_pause_range=(2.0, 3.0),
    )
    assert await pacer.step() == 0.0
    assert await pacer.step() == 3.0
    assert slept == [3.0]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_page_pacer_zero_base_is_free(monkeypatch):
    pacer = pacing.PagePacer(base=0.0, long_pause_every=None)
    assert await pacer.step() == 0.0
    assert await pacer.step() == 0.0
