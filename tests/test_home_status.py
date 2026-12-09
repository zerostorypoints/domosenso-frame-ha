from datetime import datetime, timedelta, timezone
import importlib

import pytest

from test_timer_api import api_rig


START = datetime(2026, 11, 26, 15, tzinfo=timezone.utc)


def status(saved=None):
    api_rig()
    return importlib.import_module('timer_package.home_status').HomeStatus(
        label='Dining room', threshold=1000, max_age=timedelta(minutes=5), saved=saved,
    )


def observe(runtime, minute, *, ppm=940, trend=150, window='closed', planned=30, fresh=True):
    now = START + timedelta(minutes=minute)
    runtime.observe(now, (ppm, now) if ppm is not None else None, trend, window,
                    START + timedelta(minutes=planned) if planned is not None else None, fresh)
    return now


def recommend(runtime):
    now = observe(runtime, 0)
    job = runtime.job(now)
    runtime.submit(now, job['id'], 'show', ['rising', 'return_soon'], True)
    return now, runtime.snapshot(now)['recommendation']['id']


def test_window_change_hides_suggestion_and_keeps_feedback_available():
    runtime = status()
    now, recommendation = recommend(runtime)
    assert runtime.snapshot(now)['state'] == 'suggestion'
    now = observe(runtime, 1, window='tilted')
    snapshot = runtime.snapshot(now)
    assert snapshot['state'] == 'ventilating'
    assert snapshot['recommendation'] is None
    assert snapshot['feedbackId'] == recommendation
    assert runtime.job(now) is None


def test_a_new_reading_hides_old_advice_but_allows_reporting_an_observed_opening():
    runtime = status()
    _, recommendation = recommend(runtime)
    now = observe(runtime, 1, ppm=1040)
    assert runtime.snapshot(now)['recommendation'] is None
    assert runtime.snapshot(now)['feedbackId'] is None
    now = observe(runtime, 2, ppm=1050, window='tilted')
    assert runtime.snapshot(now)['feedbackId'] == recommendation


@pytest.mark.parametrize('change', [
    {'window': None}, {'planned': 33}, {'ppm': None}, {'fresh': False},
])
def test_changed_inputs_invalidate_a_pending_job(change):
    runtime = status()
    now = observe(runtime, 0)
    job = runtime.job(now)
    later = observe(runtime, 1, **change)
    with pytest.raises(ValueError):
        runtime.submit(later, job['id'], 'show', ['rising'], True)


def test_model_must_support_reasons_and_cannot_keep_expired_result():
    runtime = status()
    now = observe(runtime, 0)
    job = runtime.job(now)
    with pytest.raises(ValueError):
        runtime.submit(now, job['id'], 'show', ['ventilation_memory'], True)
    runtime.submit(now, job['id'], 'show', ['rising'], True)
    later = observe(runtime, 12)
    assert runtime.snapshot(later)['recommendation'] is None
    assert runtime.job(later)['id'] != job['id']


def test_verified_feedback_is_reused_after_restart():
    runtime = status()
    _, recommendation = recommend(runtime)
    now = observe(runtime, 1, ppm=960, window='tilted')
    runtime.feedback(now, recommendation, 'ventilated')
    runtime.feedback(now, recommendation, 'ventilated')
    for minute in range(2, 17):
        observe(runtime, minute, ppm=960 - 12 * (minute - 1), window='tilted')
    [outcome] = runtime.saved()['outcomes']
    assert (outcome['dropPpm'], outcome['minutes']) == (180, 15)
    restored = status(runtime.saved())
    now = observe(restored, 1440, ppm=940, planned=1470)
    assert restored.job(now)['facts']['lastVentilationDropPpm'] == 180
    assert restored.snapshot(now)['lastVentilation']['dropPpm'] == 180


def test_feedback_without_sensor_confirmation_creates_no_memory():
    runtime = status()
    now, recommendation = recommend(runtime)
    runtime.feedback(now, recommendation, 'ventilated')
    for minute in range(1, 18):
        observe(runtime, minute, ppm=860)
    assert runtime.saved()['outcomes'] == []


def test_stale_suggestion_cannot_create_feedback_when_window_is_unknown():
    runtime = status()
    _, recommendation = recommend(runtime)
    now = observe(runtime, 1, window=None)
    assert runtime.snapshot(now)['feedbackId'] is None
    with pytest.raises(ValueError):
        runtime.feedback(now, recommendation, 'ventilated')


def test_calendar_outage_hides_old_return_from_visible_facts():
    runtime = status()
    now = observe(runtime, 0, fresh=False)
    assert runtime.snapshot(now)['facts']['minutesToReturn'] is None


def test_defer_survives_restart_and_requests_new_analysis_when_due():
    runtime = status()
    now, recommendation = recommend(runtime)
    runtime.feedback(now, recommendation, 'defer')
    runtime.feedback(now + timedelta(seconds=10), recommendation, 'defer')
    restored = status(runtime.saved())
    before = observe(restored, 14)
    assert restored.job(before) is None
    assert restored.snapshot(before)['remindAt'] == (START + timedelta(minutes=15)).isoformat()
    due = observe(restored, 15)
    assert restored.job(due)
    assert restored.snapshot(due)['remindAt'] is None
