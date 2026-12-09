"""Retrospective scoring for the CO₂ shadow pilot."""

from datetime import datetime, timedelta

EARLY_LEAD = timedelta(minutes=15)


def _offer_outcome(offer_at: datetime | None, threshold_at: datetime | None) -> str | None:
    if threshold_at is None:
        return 'unnecessary' if offer_at is not None else None
    if offer_at is None:
        return 'missed'
    return 'early' if threshold_at - offer_at >= EARLY_LEAD else 'late'


def score(episodes: list[dict]) -> dict:
    """Compare the reactive, baseline, and model policies on paired episodes.

    Each episode supplies an optional ISO timestamp of the first sample in a
    sustained high and the eligible slots used by the baseline and model.
    Model offers use their receipt timestamps when available. An intervention
    takes precedence over incomplete coverage in the counts.
    """
    episode_counts = {
        'total': len(episodes), 'incomplete': 0, 'intervened': 0,
        'missing_model': 0, 'comparable': 0,
    }
    arms = {
        arm: {'early': 0, 'late': 0, 'missed': 0, 'unnecessary': 0}
        for arm in ('A', 'B', 'C')
    }
    for episode in episodes:
        if episode['intervened']:
            episode_counts['intervened'] += 1
            continue
        if not episode['complete']:
            episode_counts['incomplete'] += 1
            continue

        slots = [slot for slot in episode['slots'] if slot['eligible']]
        if any(slot.get('model') is None for slot in slots):
            episode_counts['missing_model'] += 1
            continue

        episode_counts['comparable'] += 1
        threshold = episode['threshold_at']
        threshold_at = datetime.fromisoformat(threshold) if threshold is not None else None
        if threshold_at is not None:
            # The reactive policy can first offer after the sustained high is confirmed.
            arms['A']['late'] += 1

        first_offers = {
            'B': min(
                (datetime.fromisoformat(slot['at']) for slot in slots if slot['baseline']),
                default=None,
            ),
            'C': min(
                (
                    datetime.fromisoformat(slot.get('model_at') or slot['at'])
                    for slot in slots if slot['model'] == 'show'
                ),
                default=None,
            ),
        }
        for arm, offer_at in first_offers.items():
            outcome = _offer_outcome(offer_at, threshold_at)
            if outcome is not None:
                arms[arm][outcome] += 1

    advance = (
        episode_counts['comparable'] >= 20
        and arms['C']['early'] - arms['B']['early'] >= 3
        and arms['C']['unnecessary'] <= arms['B']['unnecessary']
    )
    return {'episodes': episode_counts, 'arms': arms, 'advance': advance}
