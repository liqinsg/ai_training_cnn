"""Ordering rules for entry candidates.

A candidate is the tuple built by the trading bots:
``(-FINAL, FINAL, pair, oanda_instrument, direction, ...)``.
"""


def rank_candidates(candidates):
    """Return candidates with the highest FINAL first; ties keep scan order."""
    return sorted(candidates, key=lambda c: c[0])


def reserve_rotation_slot(candidates, trigger_oanda, open_pos_by_oanda):
    """Give the slot freed by rotation to the candidate that justified it.

    Keeps the trigger (moved to the front, so MAX_ENTRIES cannot be used up
    before it) and candidates on already-open instruments (reversals, which
    need no new slot). Other new entries are dropped for this run, so a weaker
    pair cannot take the slot if the trigger's order fails.
    """
    trigger = [c for c in candidates if c[3] == trigger_oanda]
    # Defensive retention: current callers pass `_new_pending`, which already
    # excludes flip ids, so this held branch is presently unreachable. Keep it
    # as a guardrail against future call-path changes during validation.
    held = [
        c
        for c in candidates
        if c[3] != trigger_oanda and open_pos_by_oanda.get(c[3], False)
    ]
    return trigger + held
