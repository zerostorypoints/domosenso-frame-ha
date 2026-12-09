"""Retrospective comparison of the three CO₂ shadow pilot policies."""

import importlib.util
import json
from pathlib import Path

import pytest

SCORER_PATH = (
    Path(__file__).parents[1] / 'custom_components/domosenso_frame/co2_shadow_score.py'
)
THRESHOLD = '2026-11-01T10:00:00Z'
EARLY_SLOT = '2026-11-01T09:30:00Z'


def score(episodes):
    assert SCORER_PATH.is_file(), 'CO₂ shadow scorer is missing'
    spec = importlib.util.spec_from_file_location('co2_shadow_score', SCORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.score(episodes)


def slot(at=EARLY_SLOT, *, eligible=True, baseline=False, model='skip'):
    return {'at': at, 'eligible': eligible, 'baseline': baseline, 'model': model}


def episode(*slots, threshold=THRESHOLD, complete=True, intervened=False):
    return {
        'return_at': '2026-11-01T09:00:00Z',
        'threshold_at': threshold,
        'complete': complete,
        'intervened': intervened,
        'slots': list(slots),
    }


@pytest.mark.parametrize('early_policy', ('B', 'C'))
def test_scores_first_eligible_offers_in_chronological_order(early_policy):
    result = score([episode(
        slot('2026-11-01T10:05:00Z', baseline=True, model='show'),
        slot(eligible=False, baseline=True, model='show'),
        slot('2026-11-01T11:45:00+02:00', baseline=early_policy == 'B',
             model='show' if early_policy == 'C' else 'skip'),
    )])

    for policy in ('A', 'B', 'C'):
        assert result['arms'][policy] == {
            'early': int(policy == early_policy), 'late': int(policy != early_policy),
            'missed': 0, 'unnecessary': 0,
        }


@pytest.mark.parametrize(('at', 'outcome'), [
    ('2026-11-01T09:45:00Z', 'early'),
    ('2026-11-01T09:45:01Z', 'late'),
    ('2026-11-01T10:00:00Z', 'late'),
])
def test_early_requires_fifteen_minutes_of_lead_time(at, outcome):
    result = score([episode(slot(at, baseline=True, model='show'))])

    for arm in ('B', 'C'):
        assert result['arms'][arm][outcome] == 1


def test_model_uses_result_receipt_time_for_lead_time():
    decision = slot(baseline=True, model='show') | {'model_at': '2026-11-01T10:45:01+01:00'}

    result = score([episode(decision)])

    assert result['arms']['B']['early'] == 1
    assert result['arms']['C']['early'] == 0
    assert result['arms']['C']['late'] == 1


def test_missed_positive_and_unnecessary_negative_use_one_count_per_episode():
    result = score([
        episode(slot(model='wait'), slot('2026-11-01T09:45:00Z', model='skip')),
        episode(
            slot(baseline=True, model='show'),
            slot('2026-11-01T09:45:00Z', baseline=True, model='show'),
            threshold=None,
        ),
        episode(threshold=None),
    ])

    assert result['arms'] == {
        'A': {'early': 0, 'late': 1, 'missed': 0, 'unnecessary': 0},
        'B': {'early': 0, 'late': 0, 'missed': 1, 'unnecessary': 1},
        'C': {'early': 0, 'late': 0, 'missed': 1, 'unnecessary': 1},
    }


def test_excludes_missing_model_even_after_an_offer_and_counts_exclusion_reasons():
    result = score([
        episode(slot(baseline=True, model='show'), complete=False),
        episode(slot(baseline=True, model='show'), intervened=True),
        episode(slot(model=None), complete=False, intervened=True),
        episode(
            slot(baseline=True, model='show'),
            slot('2026-11-01T09:45:00Z', model=None),
        ),
        episode(slot(eligible=False, model=None)),
    ])

    assert result['episodes'] == {
        'total': 5, 'incomplete': 1, 'intervened': 2, 'missing_model': 1, 'comparable': 1,
    }
    assert result['arms'] == {
        'A': {'early': 0, 'late': 1, 'missed': 0, 'unnecessary': 0},
        'B': {'early': 0, 'late': 0, 'missed': 1, 'unnecessary': 0},
        'C': {'early': 0, 'late': 0, 'missed': 1, 'unnecessary': 0},
    }


@pytest.mark.parametrize(('comparable', 'early_gain', 'negative_offer', 'advance'), [
    (19, 3, slot(baseline=True, model='show'), False),
    (20, 2, slot(baseline=True, model='show'), False),
    (20, 3, slot(baseline=True, model='show'), True),
    (20, 3, slot(model='show'), False),
    (20, 3, slot(baseline=True, model='wait'), True),
])
def test_gate_requires_paired_coverage_early_gain_and_no_additional_unnecessary_offers(
    comparable, early_gain, negative_offer, advance,
):
    episodes = (
        [episode(slot(model='show')) for _ in range(early_gain)]
        + [episode(slot(baseline=True, model='show'))]
        + [episode() for _ in range(comparable - early_gain - 2)]
        + [episode(negative_offer, threshold=None), episode(slot(model=None))]
    )

    result = score(episodes)

    assert result['episodes']['comparable'] == comparable
    assert result['advance'] is advance


def test_empty_report_has_json_serializable_zero_counts():
    result = score([])

    assert json.loads(json.dumps(result)) == result == {
        'episodes': {
            'total': 0, 'incomplete': 0, 'intervened': 0, 'missing_model': 0, 'comparable': 0,
        },
        'arms': {
            arm: {'early': 0, 'late': 0, 'missed': 0, 'unnecessary': 0} for arm in ('A', 'B', 'C')
        },
        'advance': False,
    }
