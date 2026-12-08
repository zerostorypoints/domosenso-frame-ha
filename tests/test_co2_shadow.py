from datetime import datetime, timedelta, timezone
import importlib
from zoneinfo import ZoneInfo

import pytest

from test_timer_api import api_rig


RETURN = datetime(2026, 11, 25, 15, 30, tzinfo=timezone.utc)


def lab():
    api_rig()
    module = importlib.import_module('timer_package.co2_shadow')
    return module, module.ShadowStudy(threshold=1000, hold_seconds=900, max_age_seconds=300)


def tick(study, minutes, ppm=850, window='closed', *, scheduled=True):
    now = RETURN + timedelta(minutes=minutes)
    sample = (ppm, now) if ppm is not None else None
    study.observe(now, sample, window, RETURN if scheduled else None)
    return now


def first_slot(study):
    for minutes in range(-65, -45, 5):
        tick(study, minutes, 800 + (minutes + 65) * 4)
    return tick(study, -45, 880)


def fill(study, start=-44, finish=60, opening=None):
    for minutes in range(start, finish + 1):
        tick(study, minutes, 1040 if minutes >= -10 else 880,
             'tilted' if opening == minutes else 'closed')


def test_shadow_facts_and_rule_use_one_snapshot_and_keep_model_output_separate():
    _, study = lab()
    now = first_slot(study)
    job = study.job(now)
    assert job['facts'] == {
        'minutesToReturn': 45, 'ppm': 880, 'change20mPpm': 80,
        'thresholdPpm': 1000, 'windowClosedMinutes': 20,
        'comparableDays': 0, 'highDays': 0,
    }
    with pytest.raises(ValueError):
        study.submit(now, job['id'], 'show', ['history'])
    study.submit(now, job['id'], 'show', ['rising'])
    assert study.job(now) is None
    assert study.current['slots'][0]['baseline']
    assert study.current['slots'][0]['model'] == 'show'


def test_expired_or_cancelled_jobs_cannot_be_submitted():
    _, study = lab()
    now = first_slot(study)
    job = study.job(now)
    with pytest.raises(ValueError):
        study.submit(now + timedelta(minutes=2), job['id'], 'wait', [])
    tick(study, -44, scheduled=False)
    with pytest.raises(ValueError):
        study.submit(now + timedelta(minutes=1), job['id'], 'wait', [])
    assert study.job(now + timedelta(minutes=1)) is None
    assert not study.episodes[-1]['complete']


def test_horizon_labels_first_sample_of_sustained_high():
    _, study = lab()
    first_slot(study)
    fill(study)
    [episode] = study.episodes
    assert episode['complete'] and not episode['intervened']
    assert episode['threshold_at'] == (RETURN - timedelta(minutes=10)).isoformat()
    assert [row['eligible'] for row in episode['slots']] == [True, True, True]
    assert all(row['model'] is None for row in episode['slots'])


def test_window_and_gaps_are_recorded_and_tilt_invalidates_an_outstanding_job():
    _, study = lab()
    now = first_slot(study)
    job = study.job(now)
    tick(study, -44, 891, 'tilted')
    assert study.job(now + timedelta(minutes=1)) is None
    with pytest.raises(ValueError):
        study.submit(now + timedelta(minutes=1), job['id'], 'show', ['rising'])
    tick(study, -43, None)
    fill(study, start=-42)
    [episode] = study.episodes
    assert episode['intervened'] and not episode['complete']


def test_calendar_accepts_one_timed_window_and_rejects_overlaps_without_retaining_content():
    module, _ = lab()
    event = {'start': RETURN.isoformat(), 'end': (RETURN + timedelta(minutes=30)).isoformat(),
             'summary': 'Fictional text must be discarded'}
    all_day = {'start': '2026-11-25', 'end': '2026-11-26'}
    now = RETURN - timedelta(minutes=45)
    schedule = module.return_schedule([all_day, event], timezone.utc)
    assert schedule == [RETURN]
    assert module.selected_return(schedule, now) == RETURN
    nearby = event | {'start': (RETURN + timedelta(minutes=1)).isoformat()}
    assert module.selected_return(module.return_schedule([event, nearby], timezone.utc), now) is None


def test_shared_calendar_uses_only_the_latest_matching_end_in_each_local_day():
    module, _ = lab()
    def event(title, start, end):
        return {'summary': title, 'start': start, 'end': end, 'description': 'private details'}
    first = '2026-11-25T17:10:00+01:00'
    next_day = '2026-11-26T00:10:00+01:00'
    morning = '2026-11-25T12:00:00+01:00'
    events = [
        event('School A', '2026-11-25T08:00:00+01:00', morning),
        event('School A', '2026-11-25T13:45:00+01:00', '2026-11-25T16:10:00+01:00'),
        event('School A', '2026-11-25T13:45:00+01:00', '2026-11-25T16:20:00+01:00'),
        event(' SCHOOL B ', '2026-11-25T13:45:00+01:00', first),
        event('School B extra', '2026-11-25T17:15:00+01:00', '2026-11-25T18:30:00+01:00'),
        event('School A', '2026-11-25T23:50:00+01:00', next_day),
        event('School B', '2026-11-25', '2026-11-26'),
    ]
    schedule = module.return_schedule(events, ZoneInfo('Europe/Zurich'), ['School A', 'School B'])
    assert schedule == [module.timed_event(first), module.timed_event(next_day)]
    assert module.selected_return(schedule, module.timed_event(morning) - timedelta(minutes=45)) is None
    assert module.selected_return(schedule, module.timed_event(first) - timedelta(minutes=45)) == module.timed_event(first)


def test_finish_uses_last_report_before_horizon_when_tick_arrives_later():
    _, study = lab()
    first_slot(study)
    fill(study, finish=59)
    tick(study, 61, 800)
    [episode] = study.episodes
    assert episode['complete']
    assert episode['threshold_at'] == (RETURN - timedelta(minutes=10)).isoformat()


def test_similar_days_skip_intervened_and_incomplete_windows():
    _, study = lab()
    for days, complete, intervened, high in [
        (4, False, False, True), (3, True, True, True), (2, True, False, False), (1, True, False, True),
    ]:
        earlier = RETURN - timedelta(days=days)
        study.episodes.append({
            'return_at': earlier.isoformat(), 'complete': complete, 'intervened': intervened,
            'threshold_at': earlier.isoformat() if high else None, 'slots': [],
        })
    now = first_slot(study)
    job = study.job(now)
    assert job['facts']['comparableDays'] == 2 and job['facts']['highDays'] == 1
